"""Chart-alerts step (b): push the evaluator's alert event to the mirror.

The evaluator chain (step 10) builds the alert event and hands it to an
optional ``alert_sink``; it never pushes anything itself. This module is
the push: the watch side of step (b).

Flow, one alert at a time::

    chain run -- alert event + evaluation bars
        -> AlertPusher.push(event, bars)
        -> validate the event (design §1 shape)
        -> build the evaluation window (operations.mirror.build_alert_window)
        -> check the window IS the evaluation window (same venue / symbol /
           timeframe, same bar count, same first/last bar, fresh at issue)
        -> transport.push_alert_window(window)   (POST /mirror/alert-window)
        -> transport.push_alert_record(record)   (POST /mirror/alert)
        -> mark the alert pushed in the state file

The window is written BEFORE the record: a record without its window is
unmeasurable (design §5: a result with no stored window is never
recorded), so a record is never pushed alone. A record push that fails
after the window succeeded leaves partial progress in the state file;
the next push retries the record only.

Edge-triggered, once per alert: the state file (``alert_push_state.json``,
schema 1) holds every pushed ``alert_id``. A re-issued alert — the same
key on a later run — is skipped, never re-pushed. The state is never
pruned: the register is permanent (design §10.1) and a pushed alert that
left the state would be pushed twice.

Why the sink, not a re-fetch: only the chain process holds the
evaluation bars. A watch that re-fetched the bars afterwards would get a
different window (the forming bar completed, the window shifted by a
bar), and the design demands the window BE the evaluation window — the
single source of truth for the outcome. So the chain's sink receives the
event AND the evaluation bars (step-10 seam, extended by this step);
no other path builds a window.

Fail-closed throughout: an invalid event, a window that does not match
the event, stale evaluation bars, or a transport failure refuses the
push (``AlertPushError``) and stores nothing. A failing sink is noted by
the chain, never fatal to the run.

Display-only: the push never places an order, never touches a live
account, never grants anything. Readiness (§10.4) is computed live at
display time by ``compute_readiness`` — it is never stored in the
record, and losing readiness never stops the measurement.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from operations.mirror import (
    MIRROR_VENUES,
    build_alert_record,
    build_alert_window,
    timeframe_seconds,
)

PUSH_STATE_SCHEMA = 1
PUSH_STATE_FILENAME = "alert_push_state.json"

_BAR_KEYS = ("time", "open", "high", "low", "close", "volume", "tick_volume")


class AlertPushError(Exception):
    """A refused or failed alert push (fail-closed, never silent)."""


def _parse_iso(text: Any) -> Optional[float]:
    """ISO-8601 UTC text -> epoch seconds, or None when unparseable."""
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        parsed = datetime.fromisoformat(
            text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _normalise_bar(bar: Any) -> Dict[str, Any]:
    """One venue bar (VenueBar or dict) -> the §3.2b bar dict."""
    if is_dataclass(bar) and not isinstance(bar, type):
        raw = asdict(bar)
    elif isinstance(bar, dict):
        raw = bar
    else:
        raise AlertPushError(
            "window_mismatch: venue bar must be a VenueBar or a dict")
    out: Dict[str, Any] = {}
    for key in _BAR_KEYS:
        value = raw.get(key)
        if value is None:
            raise AlertPushError(
                f"window_mismatch: venue bar is missing {key}")
        out[key] = value
    return out


def validate_alert_event(event: Any) -> Optional[str]:
    """Return an error string, or None when the event is pushable.

    The event must be the chain's §1 shape: the recommendation fields
    plus ``alert_id`` (== the dedup ``key``), ``issued_at`` and
    ``bar_window_ref``. Anything missing or inconsistent is a corrupt
    event, never a defaulted one.
    """
    if not isinstance(event, dict):
        return "alert event must be an object"
    alert_id = str(event.get("alert_id") or "").strip()
    if not alert_id:
        return "alert_id is required"
    if str(event.get("key") or "") != alert_id:
        return "alert_id must equal the dedup key"
    if str(event.get("status") or "") != "open":
        return "status must be open at intake"
    venue = str(event.get("venue") or "").strip().lower()
    if venue not in MIRROR_VENUES:
        return f"unsupported venue: {venue}"
    symbol = str(event.get("symbol") or "").strip().upper()
    if not symbol:
        return "symbol is required"
    # The chain's event carries the timeframe only in the
    # bar_window_ref (design §1); a top-level value wins when present.
    ref_timeframe = (event.get("bar_window_ref") or {}).get("timeframe")
    timeframe = str(event.get("timeframe") or ref_timeframe
                    or "").strip().upper()
    if timeframe not in ("M1", "M5", "M15", "M30", "H1", "H4", "D1"):
        return f"unsupported timeframe: {timeframe}"
    if str(event.get("strategy_id") or "").strip() == "":
        return "strategy_id is required"
    if str(event.get("direction") or "") not in ("long", "short"):
        return "direction must be long or short"
    entry_range = event.get("entry_range")
    if (not isinstance(entry_range, (list, tuple))
            or len(entry_range) != 2):
        return "entry_range must be [low, high]"
    try:
        low, high = float(entry_range[0]), float(entry_range[1])
    except (TypeError, ValueError):
        return "entry_range must be numeric"
    if not low < high:
        return "entry_range low must be below high"
    for field in ("stop_loss", "take_profit_1", "take_profit_2"):
        try:
            float(event.get(field))
        except (TypeError, ValueError):
            return f"{field} must be numeric"
    try:
        lots = float(event.get("lots"))
        risk_usd = float(event.get("risk_usd"))
    except (TypeError, ValueError):
        return "lots and risk_usd must be numeric"
    if lots <= 0:
        return "lots must be positive"
    if risk_usd <= 0:
        return "risk_usd must be positive"
    issued = _parse_iso(event.get("issued_at"))
    if issued is None:
        return "issued_at must be ISO-8601 UTC"
    expires = _parse_iso(event.get("expires_at"))
    if expires is None:
        return "expires_at must be ISO-8601 UTC"
    if not expires > issued:
        return "expires_at must be after issued_at"
    if _parse_iso(event.get("entry_bar_time")) is None:
        return "entry_bar_time must be ISO-8601 UTC"
    ref = event.get("bar_window_ref")
    if not isinstance(ref, dict):
        return "bar_window_ref must be an object"
    if str(ref.get("venue") or "").strip().lower() != venue:
        return "bar_window_ref venue must match the event venue"
    if str(ref.get("symbol") or "").strip().upper() != symbol:
        return "bar_window_ref symbol must match the event symbol"
    if str(ref.get("timeframe") or "").strip().upper() != timeframe:
        return "bar_window_ref timeframe must match the event timeframe"
    try:
        bar_count = int(ref.get("bars"))
    except (TypeError, ValueError):
        return "bar_window_ref bars must be a positive count"
    if bar_count <= 0:
        return "bar_window_ref bars must be a positive count"
    if _parse_iso(ref.get("from")) is None:
        return "bar_window_ref from must be ISO-8601 UTC"
    if _parse_iso(ref.get("to")) is None:
        return "bar_window_ref to must be ISO-8601 UTC"
    return None


def check_window_matches_event(event: Dict[str, Any],
                               window: Dict[str, Any]) -> Optional[str]:
    """Return an error string, or None when the window IS the event's
    evaluation window.

    The window must carry the same venue / symbol / timeframe, the same
    bar count, the same first and last bar as the event's
    ``bar_window_ref``, and its last bar must be fresh at issue time:
    no bar after ``issued_at`` (a post-issue bar is not an evaluation
    bar) and no last bar older than 2x the timeframe before issue (a
    stale evaluation). A window that fails any of these is not the
    evaluation window, and the push refuses it.
    """
    ref = event.get("bar_window_ref") or {}
    if str(window.get("venue") or "").strip().lower() != \
            str(ref.get("venue") or "").strip().lower():
        return "window venue must match bar_window_ref"
    if str(window.get("symbol") or "").strip().upper() != \
            str(ref.get("symbol") or "").strip().upper():
        return "window symbol must match bar_window_ref"
    if str(window.get("timeframe") or "").strip().upper() != \
            str(ref.get("timeframe") or "").strip().upper():
        return "window timeframe must match bar_window_ref"
    bars = window.get("bars") or []
    if len(bars) != int(ref.get("bars") or 0):
        return "window bar count must match bar_window_ref"
    issued = _parse_iso(event.get("issued_at"))
    first = _parse_iso(ref.get("from"))
    last = _parse_iso(ref.get("to"))
    if issued is None or first is None or last is None:
        return "bar_window_ref times must be ISO-8601 UTC"
    if float(window.get("window_start") or 0.0) != first:
        return "window_start must be the first evaluation bar"
    if float(window.get("window_end") or 0.0) != last:
        return "window_end must be the last evaluation bar"
    last_bar = float(window.get("last_bar_time") or 0.0)
    if last_bar >= issued:
        return "window holds a bar at or after issued_at"
    step = timeframe_seconds(str(window.get("timeframe") or ""))
    if issued - last_bar > 2 * step:
        return "evaluation bars were stale at issue time"
    return None


def compute_readiness(event: Dict[str, Any], *, now: float,
                      bars_after_issue: Sequence[Any],
                      risk_lines_ok: bool, position_open: bool,
                      invalidated: bool) -> Dict[str, Any]:
    """The five live readiness conditions (design §10.4), computed at
    display time and never stored.

    ``bars_after_issue`` are the venue bars since ``issued_at`` (dicts
    or VenueBars with time/high/low); ``risk_lines_ok``,
    ``position_open`` and ``invalidated`` are the caller's live reads
    (risk lines green, no open position on the symbol, invalidation not
    triggered). Losing a condition returns ``ready: False`` with the
    failed condition codes — it never cancels the measurement: the
    alert stays ``open`` and its chart outcome is still measured.
    """
    failed: List[str] = []
    issued = _parse_iso(event.get("issued_at"))
    entry_range = event.get("entry_range") or []
    try:
        low, high = float(entry_range[0]), float(entry_range[1])
    except (TypeError, ValueError, IndexError):
        low, high = 0.0, 0.0
    # 1. the entry range has not been touched yet (wick overlap, either
    # direction: a wick overlapping the range is a touch for a long and
    # for a short alike — the range is the same interval both ways).
    for raw in bars_after_issue or []:
        try:
            bar = _normalise_bar(raw)
        except AlertPushError:
            continue
        if issued is not None and float(bar["time"]) <= issued:
            continue
        if float(bar["low"]) <= high and float(bar["high"]) >= low:
            failed.append("entry_touched")
            break
    # 2. expiry is still alive.
    expires = _parse_iso(event.get("expires_at"))
    if expires is None or float(now) >= expires:
        failed.append("expired")
    # 3. the stop and targets are still valid (not invalidated).
    if invalidated:
        failed.append("invalidated")
    # 4. the risk lines are green.
    if not risk_lines_ok:
        failed.append("risk_line_breach")
    # 5. no open position on the same symbol in the same account.
    if position_open:
        failed.append("position_open")
    return {"ready": not failed, "failed": failed}


def _received_at(result: Any, payload: Dict[str, Any]) -> float:
    """The mirror's receipt stamp, or the payload's own collected_at."""
    if isinstance(result, dict):
        try:
            return float(result.get("received_at")
                         or payload.get("collected_at") or 0.0)
        except (TypeError, ValueError):
            return float(payload.get("collected_at") or 0.0)
    return float(payload.get("collected_at") or 0.0)


class AlertPusher:
    """Edge-triggered push of alert events + their evaluation windows.

    ``transport`` is any object with ``push_alert_window(payload)`` and
    ``push_alert_record(payload)`` (the production transport is
    ``LiveStateClient``; tests inject a fake). The pusher never places
    an order and never touches a live account — it only publishes the
    display record and its bars to the mirror.
    """

    def __init__(self, transport: Any, *, published_by: str,
                 state_path: Optional[Any] = None) -> None:
        self._transport = transport
        self._published_by = str(published_by or "").strip()
        if not self._published_by:
            raise AlertPushError("published_by is required")
        self._state_path = (Path(str(state_path))
                            if state_path is not None else None)
        self._state = self._load_state()
        self.receipts: List[Dict[str, Any]] = []

    @classmethod
    def from_env(cls, *, published_by: str,
                 state_path: Optional[Any] = None) -> "AlertPusher":
        """Build the production pusher from the bridge env (the same
        env ``scripts/live_state_sync.py`` reads). Missing env is a
        refusal, never a push to a void."""
        from operations.live_state import LiveStateClient

        base_url = os.getenv(
            "TRADERAIG_LIVE_STATE_CLOUD_URL", "").strip()
        token = os.getenv("TRADERAIG_LIVE_STATE_TOKEN", "").strip()
        if not base_url or not token:
            raise AlertPushError(
                "transport_unconfigured: TRADERAIG_LIVE_STATE_CLOUD_URL "
                "and TRADERAIG_LIVE_STATE_TOKEN are both required")
        return cls(LiveStateClient(base_url, token),
                   published_by=published_by, state_path=state_path)

    # -- state (the edge trigger) --------------------------------------

    def _load_state(self) -> Dict[str, Any]:
        if self._state_path is None:
            return {"schema": PUSH_STATE_SCHEMA, "pushed": {}}
        try:
            data = json.loads(self._state_path.read_text(
                encoding="utf-8"))
        except FileNotFoundError:
            return {"schema": PUSH_STATE_SCHEMA, "pushed": {}}
        except (OSError, ValueError) as exc:
            raise AlertPushError(
                f"push state unreadable: {exc}") from exc
        if not isinstance(data, dict) \
                or data.get("schema") != PUSH_STATE_SCHEMA \
                or not isinstance(data.get("pushed"), dict):
            raise AlertPushError(
                "push state has an unknown schema -- delete the file "
                "to reset the pushed set")
        return data

    def _save_state(self) -> None:
        if self._state_path is None:
            return
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(
            dir=str(self._state_path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(self._state, handle, indent=2,
                          ensure_ascii=False)
            os.replace(tmp, self._state_path)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def _mark(self, alert_id: str, *, window_received_at: Optional[float],
              record_received_at: Optional[float], now: float) -> None:
        pushed = self._state.setdefault("pushed", {})
        entry = pushed.setdefault(alert_id, {})
        if window_received_at is not None:
            entry["window_received_at"] = window_received_at
        if record_received_at is not None:
            entry["record_received_at"] = record_received_at
        entry["pushed_at"] = float(now)
        self._save_state()

    # -- the push ---------------------------------------------------------

    def push(self, event: Dict[str, Any], bars: Sequence[Any], *,
             now: Optional[float] = None) -> Dict[str, Any]:
        """Push one alert: its evaluation window, then its record.

        Returns a receipt ``{alert_id, pushed, skipped,
        window_received_at, record_received_at, window_bars, error}``.
        Raises ``AlertPushError`` on any refusal or transport failure;
        nothing is stored on a refusal, and a record failure after a
        pushed window leaves the window marked so the retry pushes the
        record only.
        """
        moment = time.time() if now is None else float(now)
        error = validate_alert_event(event)
        if error is not None:
            raise AlertPushError(f"event_invalid: {error}")
        alert_id = str(event["alert_id"])
        prior = (self._state.get("pushed") or {}).get(alert_id) or {}
        if prior.get("record_received_at") is not None:
            receipt = {
                "alert_id": alert_id, "pushed": False,
                "skipped": "already_pushed",
                "window_received_at": prior.get("window_received_at"),
                "record_received_at": prior.get("record_received_at"),
                "window_bars": 0, "error": None,
            }
            self.receipts.append(receipt)
            return receipt
        issued = _parse_iso(event.get("issued_at"))
        ref = event.get("bar_window_ref") or {}
        timeframe = str(event.get("timeframe") or ref.get("timeframe")
                        or "")
        try:
            window = build_alert_window(
                alert_id, str(event["venue"]), str(event["symbol"]),
                timeframe, bars, issued_at=issued,
                published_by=self._published_by, collected_at=moment)
        except ValueError as exc:
            raise AlertPushError(f"window_mismatch: {exc}") from exc
        error = check_window_matches_event(event, window)
        if error is not None:
            raise AlertPushError(f"window_mismatch: {error}")
        window_received_at = prior.get("window_received_at")
        if window_received_at is None:
            try:
                result = self._transport.push_alert_window(window)
            except Exception as exc:  # noqa: BLE001 -- transport
                # failure is a refusal, never a partial push.
                raise AlertPushError(
                    f"transport_failed: {exc}") from exc
            window_received_at = _received_at(result, window)
        try:
            record = build_alert_record(
                event, published_by=self._published_by,
                collected_at=moment)
        except ValueError as exc:
            raise AlertPushError(f"event_invalid: {exc}") from exc
        try:
            result = self._transport.push_alert_record(record)
        except Exception as exc:  # noqa: BLE001 -- the window is
            # already stored; mark the partial progress so the retry
            # pushes the record only.
            self._mark(alert_id,
                       window_received_at=window_received_at,
                       record_received_at=None, now=moment)
            raise AlertPushError(f"transport_failed: {exc}") from exc
        record_received_at = _received_at(result, record)
        self._mark(alert_id, window_received_at=window_received_at,
                   record_received_at=record_received_at, now=moment)
        receipt = {
            "alert_id": alert_id, "pushed": True, "skipped": None,
            "window_received_at": window_received_at,
            "record_received_at": record_received_at,
            "window_bars": len(window.get("bars") or []),
            "error": None,
        }
        self.receipts.append(receipt)
        return receipt

    def make_sink(self) -> Callable[[Dict[str, Any], Sequence[Any]],
                                     Dict[str, Any]]:
        """The chain's ``alert_sink``: (event, evaluation bars).

        Returns the push receipt. Raises ``AlertPushError`` on refusal
        or transport failure — the chain notes that, never fatal to the
        run. An already-pushed alert returns its skip receipt, never a
        raise, so a re-issued alert does not read as a failure.
        """

        def _sink(event: Dict[str, Any],
                  bars: Sequence[Any]) -> Dict[str, Any]:
            return self.push(event, bars)

        return _sink
