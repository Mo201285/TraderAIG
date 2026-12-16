"""Chart-alerts step (c): measure each alert's outcome from its own chart.

The evaluator chain (step 10) issues the recommendation; the push
(step (b)) writes the alert record + its 300-bar evaluation window
to the mirror. This module is the outcome job: it reads each open
alert, appends the venue bars issued since the alert, and measures
the outcome from those bars alone (design §3) -- entry on first
wick touch of the entry range (a gap entry fills at the open,
flagged), SL/TP on first wick touch after entry, TP1 moving the
stop to breakeven, TP2 closing 50%, expiry at the last close
before ``expires_at``, one candle touching both stop and target is
indeterminate.

The outcome is written once and never recomputed: a settled status
is final (design §4). The outcome never enters the growth ledger
as money or the proof-of-fire counters -- it is a recommendation
outcome, and the learning-core link is step (e), not this step.

Recommendations step 4 (design §6 step 4) generalises this job
to every pair, venue and account in the register: MT5 venues
("mt5", "fundednext-mt5") through the chain's MT5 adapter,
Match-Trader through its CLIs, and CEX ("cex") through the
chain's CEX adapter on OKX public candles. The job reads any
open record in the register whatever its runner -- december,
fundednext, cex, ... -- and measures it from its own venue's
bars; it never measures from Twelve Data, and it never measures
a revoked record (the register lists open/entered only, and the
job skips any other status it is handed). One venue key is one
server feed (the fundednext-mt5 precedent): two accounts on the
same venue/server share the venue's bars, and a future program
on a new MT5 server gets its own venue key.

Cadence: one pass every 5 minutes while open recommendations
exist (design §3.3) -- OUTCOME_JOB_CADENCE_SECONDS. No
scheduler is created here; scheduling is a separate user tap.

Gap entry beyond a target (step (c) §8.6, decided here): a gap
fill already beyond TP1 counts TP1 as hit at entry -- the stop
moves to breakeven from the next bar -- and a fill beyond TP2
counts TP2 as hit at entry too (+1.00R realised, half closed).
The price crossed the target before the position existed; the
target was achieved at entry, not missed. A touch entry never
gets this treatment: its fill is the nominal entry price inside
the range, and the entry bar is never checked for SL/TP.

No-TP recommendations (§3.7) stay unreachable in this step:
intake still requires numeric TP1/TP2, and measure_outcome
keeps its defensive no-TP path for the day a producer first
issues one. An entry never reached is "not entered": the alert
expires untouched, never a trade, never an R.

Measurement only: no order, no signal, no decision, no
governance. A missing or mismatched window, a stale feed, or a
bar source that refuses all fail the alert's pass closed -- the
alert stays open and the skip is recorded, never guessed.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from operations.alert_push import _parse_iso
from operations.live_state import (
    LIVE_STATE_CLOUD_SERVICE_TOKEN_ENV,
    LiveStateClient,
)
from operations.mirror import (
    MIRROR_VENUES,
    OPEN_ALERT_STATUSES,
    SETTLED_ALERT_STATUSES,
    append_alert_bars,
    apply_alert_outcome,
    timeframe_seconds,
    validate_alert_window,
)

__all__ = [
    "OutcomeError",
    "OUTCOME_JOB_CADENCE_SECONDS",
    "check_window_for_record",
    "measure_outcome",
    "OutcomeJob",
    "MirrorGateway",
    "ChainBarSource",
    "main",
]


#: Outcome-job cadence (design §3.3): one pass every 5 minutes
#: while open recommendations exist. A constant, not a
#: scheduler: no cron or scheduled task is created by this
#: module -- scheduling is a separate user tap.
OUTCOME_JOB_CADENCE_SECONDS = 300


class OutcomeError(Exception):
    """A refused or failed outcome measurement -- fail-closed, never silent."""


_BAR_KEYS = ("time", "open", "high", "low", "close", "volume", "tick_volume")


def _normalise_bar(bar: Any) -> Dict[str, Any]:
    """One venue bar as a plain dict (a VenueBar or a bar dict)."""
    if is_dataclass(bar) and not isinstance(bar, type):
        raw = asdict(bar)
    elif isinstance(bar, dict):
        raw = bar
    else:
        raise OutcomeError(
            "window_mismatch: venue bar must be a VenueBar or a dict")
    out: Dict[str, Any] = {}
    for key in _BAR_KEYS:
        value = raw.get(key)
        if value is None:
            raise OutcomeError(
                "window_mismatch: venue bar is missing %s" % key)
        out[key] = value
    return out


def _iso(moment: float) -> str:
    return datetime.fromtimestamp(
        float(moment), tz=timezone.utc).isoformat().replace("+00:00", "Z")


def measure_outcome(record: Dict[str, Any], bars: Sequence[Any], *,
                    now: Optional[float] = None) -> Dict[str, Any]:
    """Measure one alert's chart outcome (design §3) from its window bars.

    ``record`` is the stored alert record (the recommendation as
    issued); ``bars`` are the merged window bars (evaluation bars +
    appended post-issue bars), ascending, venue bars from the same
    venue/symbol/timeframe the evaluator used. Only bars opened
    after ``issued_at`` and before ``expires_at`` are eligible; a
    bar opened at or after expiry closes the window. Returns the
    outcome block (see ``operations.mirror.apply_alert_outcome``);
    raises OutcomeError on a corrupt record or an unusable bar
    list -- never a guessed outcome.
    """
    moment = time.time() if now is None else float(now)
    if not isinstance(record, dict):
        raise OutcomeError("record_invalid: alert record must be an object")
    direction = str(record.get("direction") or "")
    if direction not in ("long", "short"):
        raise OutcomeError("record_invalid: direction must be long or short")
    entry_range = record.get("entry_range")
    if not isinstance(entry_range, (list, tuple)) or len(entry_range) != 2:
        raise OutcomeError("record_invalid: entry_range must be [low, high]")
    try:
        range_low, range_high = float(entry_range[0]), float(entry_range[1])
        entry_price = float(record.get("entry"))
        stop_loss = float(record.get("stop_loss"))
        sl_distance = float(record.get("sl_distance"))
    except (TypeError, ValueError):
        raise OutcomeError(
            "record_invalid: entry/stop_loss/sl_distance must be numeric")
    if not range_low < range_high:
        raise OutcomeError(
            "record_invalid: entry_range low must be below high")
    if sl_distance <= 0:
        raise OutcomeError("record_invalid: sl_distance must be positive")
    tp1 = record.get("take_profit_1")
    tp2 = record.get("take_profit_2")
    no_tp = tp1 is None and tp2 is None
    try:
        if tp1 is not None:
            tp1 = float(tp1)
        if tp2 is not None:
            tp2 = float(tp2)
    except (TypeError, ValueError):
        raise OutcomeError(
            "record_invalid: take profits must be numeric or absent")
    if tp1 is None and tp2 is not None:
        raise OutcomeError(
            "record_invalid: take_profit_2 without take_profit_1")
    issued = _parse_iso(record.get("issued_at"))
    expires = _parse_iso(record.get("expires_at"))
    if issued is None or expires is None or not expires > issued:
        raise OutcomeError(
            "record_invalid: issued_at/expires_at must be ISO-8601 UTC "
            "with expiry after issue")
    normed = [_normalise_bar(bar) for bar in (bars or [])]
    if not normed:
        raise OutcomeError("window_mismatch: window holds no bars")
    previous: Optional[float] = None
    for bar in normed:
        opened = float(bar["time"])
        if previous is not None and opened <= previous:
            raise OutcomeError(
                "window_mismatch: window bars must be strictly increasing")
        previous = opened
    measured_from = {
        "venue": str(record.get("venue") or ""),
        "symbol": str(record.get("symbol") or ""),
        "timeframe": str(record.get("timeframe") or ""),
        "bars": len(normed),
        "window_start": float(normed[0]["time"]),
        "window_end": float(normed[-1]["time"]),
    }

    sign = 1.0 if direction == "long" else -1.0
    # -- helpers: every touch is a wick touch (design §3) ---------------
    def _touches_sl(bar: Dict[str, Any], level: float) -> bool:
        if direction == "long":
            return float(bar["low"]) <= level
        return float(bar["high"]) >= level

    def _touches_tp(bar: Dict[str, Any], level: float) -> bool:
        if direction == "long":
            return float(bar["high"]) >= level
        return float(bar["low"]) <= level

    def _touches_range(bar: Dict[str, Any]) -> bool:
        return (float(bar["low"]) <= range_high
                and float(bar["high"]) >= range_low)

    def _gaps_range(bar: Dict[str, Any]) -> bool:
        # The whole bar beyond the far side: the price jumped over
        # the entry range without trading in it.
        if direction == "long":
            return float(bar["low"]) > range_high
        return float(bar["high"]) < range_low

    def _beyond_target(price: float, level: float) -> bool:
        # The fill is already past the target: a long fills at or
        # above it, a short at or below it.
        if direction == "long":
            return price >= level
        return price <= level

    def _outcome(status: str, r_value: Optional[float],
                 realised: Optional[float], unrealised: Optional[float],
                 entry_bar: Optional[float], fill: Optional[float],
                 gap_entry: bool, exit_bar: Optional[float],
                 exit_price: Optional[float], path: List[str],
                 note: str) -> Dict[str, Any]:
        return {
            "status": status,
            "r": r_value,
            "realised_r": realised,
            "unrealised_r": unrealised,
            "entry_bar": entry_bar,
            "entry_price": fill,
            "gap_entry": gap_entry,
            "exit_bar": exit_bar,
            "exit_price": exit_price,
            "path": list(path),
            "decided_at": _iso(moment),
            "measured_from": dict(measured_from),
            "no_tp": no_tp,
            "note": note,
        }

    # -- scan: first the entry, then the management ---------------------
    entry_bar: Optional[float] = None
    fill: Optional[float] = None
    gap_entry = False
    path: List[str] = []
    for bar in normed:
        opened = float(bar["time"])
        if opened <= issued or opened >= expires:
            continue  # bars before issue, or at/after expiry, never count
        if _touches_range(bar):
            entry_bar = opened
            fill = entry_price
            path.append("entry")
            break
        if _gaps_range(bar):
            entry_bar = opened
            fill = float(bar["open"])
            gap_entry = True
            path.append("entry")
            path.append("gap_entry")
            break
    if entry_bar is None:
        if moment >= expires:
            return _outcome(
                "expired_untouched", None, None, None, None, None, False,
                None, None, [], "never entered before expiry")
        return _outcome(
            "open", None, None, None, None, None, False, None, None, [],
            "no entry yet")

    # -- management: the entry bar itself is never checked for SL/TP ---
    # A gap fill already beyond a target counts that target as hit
    # at entry (step 4): the price crossed it before the position
    # existed. TP1 moves the stop to breakeven; TP2 closes half at
    # 2R (+1.00R realised). A touch entry never gets this: its fill
    # is the nominal entry price inside the range.
    stop_level = stop_loss
    tp1_hit = False
    tp2_hit = False
    realised = 0.0
    open_fraction = 1.0
    if gap_entry and fill is not None:
        if tp1 is not None and _beyond_target(fill, tp1):
            tp1_hit = True
            stop_level = fill
            path.append("tp1")
        if tp2 is not None and tp1_hit and _beyond_target(fill, tp2):
            tp2_hit = True
            realised += 0.5 * 2.0
            open_fraction = 0.5
            path.append("tp2")
    for bar in normed:
        opened = float(bar["time"])
        if opened <= entry_bar or opened >= expires:
            continue
        hit_sl = _touches_sl(bar, stop_level)
        hit_tp1 = (not tp1_hit and tp1 is not None
                   and _touches_tp(bar, tp1))
        hit_tp2 = ((tp1_hit or hit_tp1) and not tp2_hit
                   and tp2 is not None and _touches_tp(bar, tp2))
        if hit_sl and (hit_tp1 or hit_tp2):
            # One candle touched both stop and target: the order
            # inside the candle is unknowable from bars alone
            # (design §3.8) -- indeterminate, no R, no EV entry.
            return _outcome(
                "indeterminate", None, None, None, entry_bar, fill,
                gap_entry, opened, None, path,
                "one bar touched both stop and next target")
        if hit_tp1:
            # TP1 moves the stop to breakeven (closes nothing). The
            # moved stop applies from the NEXT bar: this bar is
            # judged only against the stop in force at its start
            # (the first both-touch check above), never against the
            # breakeven it just created.
            tp1_hit = True
            stop_level = fill
            path.append("tp1")
        if hit_tp2:
            # TP2 closes half the position at 2R; the remainder
            # stays at the breakeven stop. The same bar may carry
            # TP1 and TP2 together (price crosses TP1 first).
            tp2_hit = True
            realised += 0.5 * 2.0
            open_fraction = 0.5
            path.append("tp2")
        if hit_sl:
            # The stop closes what is still open at the live stop
            # level: the original SL (-1R), breakeven after TP1
            # (0R), breakeven after TP2 (0R on the remainder).
            realised += open_fraction * sign * (
                stop_level - fill) / sl_distance
            return _outcome(
                "lost" if realised < 0 else "won",
                round(realised, 4), round(realised, 4), None, entry_bar,
                fill, gap_entry, opened, stop_level, path,
                "stop touched at %s" % (
                    "breakeven" if stop_level == fill else "stop loss"))
    # -- no stop/target hit: the alert is still live, or it expired ----
    if moment < expires:
        return _outcome(
            "entered", None, None, None, entry_bar, fill, gap_entry,
            None, None, path, "entered, still open")
    # Mark-to-market on what is still open, at the last close before
    # expiry (design §3.6): bars at/after expiry never count -- the
    # merged window may hold appended bars past expiry, so the last
    # eligible bar is the last one opened before expiry.
    eligible = [bar for bar in normed
                if issued < float(bar["time"]) < expires]
    if not eligible:
        raise OutcomeError(
            "window_mismatch: no eligible bar before expiry")
    last_bar = eligible[-1]
    last_close = float(last_bar["close"])
    unrealised = open_fraction * sign * (
        last_close - fill) / sl_distance
    r_total = realised + unrealised
    if not tp2_hit:
        note = "expired with position open: signed mark-to-market"
    else:
        note = "expired after TP2: half realised at 2R, remainder marked"
    return _outcome(
        "expired_open", round(r_total, 4), round(realised, 4),
        round(unrealised, 4), entry_bar, fill, gap_entry,
        float(last_bar["time"]), last_close, path, note)


def check_window_for_record(record: Dict[str, Any],
                            window: Dict[str, Any]) -> Optional[str]:
    """Return an error string, or None when the stored window IS the
    record's evaluation window plus its appended post-issue bars.

    The window must carry the record's venue/symbol/timeframe and
    alert_id, start at the bar_window_ref's first bar, and hold the
    ref's bar count as its first bars ending at the ref's last bar.
    A window that fails any of these is not this alert's window.
    """
    if not isinstance(window, dict):
        return "window must be an object"
    error = validate_alert_window(window)
    if error is not None:
        return error
    if str(window.get("alert_id") or "") != str(record.get("alert_id") or ""):
        return "window alert_id must match the record"
    if (str(window.get("venue") or "").strip().lower()
            != str(record.get("venue") or "").strip().lower()):
        return "window venue must match the record"
    if (str(window.get("symbol") or "").strip().upper()
            != str(record.get("symbol") or "").strip().upper()):
        return "window symbol must match the record"
    if (str(window.get("timeframe") or "").strip().upper()
            != str(record.get("timeframe") or "").strip().upper()):
        return "window timeframe must match the record"
    ref = record.get("bar_window_ref") or {}
    try:
        ref_bars = int(ref.get("bars"))
        ref_from = _parse_iso(ref.get("from"))
        ref_to = _parse_iso(ref.get("to"))
    except (TypeError, ValueError):
        return "bar_window_ref bars/from/to are required"
    if ref_from is None or ref_to is None:
        return "bar_window_ref bars/from/to are required"
    bars = window.get("bars") or []
    if len(bars) < ref_bars:
        return "window is truncated: fewer bars than bar_window_ref"
    if float(bars[0]["time"]) != ref_from:
        return "window must start at the first evaluation bar"
    if float(bars[ref_bars - 1]["time"]) != ref_to:
        return "window evaluation bars must end at bar_window_ref to"
    return None


class MirrorGateway:
    """The mirror as the outcome job sees it (LiveStateClient reads+writes).

    A fake with the same four methods stands in for tests.
    """

    def __init__(self, client: LiveStateClient) -> None:
        self._client = client

    @classmethod
    def from_env(cls, *, timeout: float = 10.0) -> "MirrorGateway":
        base_url = os.getenv("TRADERAIG_LIVE_STATE_CLOUD_URL", "").strip()
        token = os.getenv("TRADERAIG_LIVE_STATE_TOKEN", "").strip()
        if not base_url or not token:
            raise OutcomeError(
                "transport_unconfigured: TRADERAIG_LIVE_STATE_CLOUD_URL "
                "and TRADERAIG_LIVE_STATE_TOKEN are both required")
        service_token = os.getenv(
            LIVE_STATE_CLOUD_SERVICE_TOKEN_ENV, "").strip()
        if not service_token:
            raise OutcomeError(
                "transport_unconfigured: TRADERAIG_CLOUD_SERVICE_TOKEN "
                "is required for mirror reads")
        return cls(LiveStateClient(base_url, token, timeout=timeout,
                                  service_token=service_token))

    def list_open_alerts(self) -> List[Dict[str, Any]]:
        try:
            result = self._client.fetch_alerts(statuses=("open", "entered"))
        except Exception as exc:  # noqa: BLE001 -- the job must record the
            # refusal, not die on one alert's read.
            raise OutcomeError("mirror_unavailable: %s" % exc) from exc
        alerts = result.get("alerts")
        if not isinstance(alerts, list):
            raise OutcomeError("mirror_unavailable: alerts response has no list")
        out: List[Dict[str, Any]] = []
        for entry in alerts:
            payload = entry.get("payload") if isinstance(entry, dict) else None
            if isinstance(payload, dict):
                out.append(payload)
        return out

    def get_window(self, alert_id: str) -> Optional[Dict[str, Any]]:
        try:
            result = self._client.fetch_alert_window(alert_id)
        except Exception as exc:  # noqa: BLE001 -- see list_open_alerts.
            raise OutcomeError("mirror_unavailable: %s" % exc) from exc
        if result.get("state") == "missing" or result.get("payload") is None:
            return None
        return result["payload"]

    def append_window(self, alert_id: str,
                      bars: Sequence[Dict[str, Any]]) -> Optional[bool]:
        try:
            self._client.append_alert_window(alert_id, bars)
        except Exception as exc:  # noqa: BLE001 -- see list_open_alerts.
            if "HTTP 404" in str(exc):
                return None
            raise OutcomeError("append_failed: %s" % exc) from exc
        return True

    def apply_outcome(self, alert_id: str,
                      settled_record: Dict[str, Any]) -> Dict[str, Any]:
        try:
            return self._client.push_alert_outcome(settled_record)
        except Exception as exc:  # noqa: BLE001 -- see list_open_alerts.
            raise OutcomeError("settle_failed: %s" % exc) from exc


class ChainBarSource:
    """Venue bars through the evaluator chain's adapters.

    ``adapters`` maps a record venue name to an (adapter, account)
    pair; the adapter connects lazily on every fetch (path-only MT5
    attach re-verifies the terminal's login/server each time, so
    two terminals never share one process-wide attach). A venue
    with no wired adapter refuses by name -- never fabricated bars.
    Step 4 wires every register venue: "mt5" / "fundednext-mt5"
    through Mt5VenueAdapter, "match-trader" through
    MatchTraderVenueAdapter, "cex" through CexVenueAdapter on OKX
    public candles (never Twelve Data). One venue key is one
    server feed: two accounts on the same venue/server share the
    venue's bars. MT5 venues serve M1 and M15 (December alerts
    are M15); every other venue serves M1 only. An alert on a
    timeframe its venue cannot fetch is skipped, never measured
    on another timeframe's bars.
    """

    def __init__(self, adapters: Dict[str, Tuple[Any, Dict[str, Any]]]
                 ) -> None:
        self._adapters = dict(adapters or {})

    def fetch_bars(self, venue: str, symbol: str, timeframe: str, *,
                   after: float, now: float) -> List[Dict[str, Any]]:
        pair = self._adapters.get(str(venue or "").strip().lower())
        if pair is None:
            raise OutcomeError(
                "bar_source_unavailable: no adapter wired for venue %s"
                % venue)
        adapter, account = pair
        tf = str(timeframe or "").strip().upper()
        supported = getattr(adapter, "SUPPORTED_TIMEFRAMES", ("M1",))
        if tf not in tuple(str(t).strip().upper() for t in supported):
            raise OutcomeError(
                "unsupported timeframe for outcome bars: %s" % timeframe)
        try:
            adapter.connect(account)
            bars, _offset = adapter.fetch_bars(
                str(symbol).upper(), limit=300, now_s=float(now),
                timeframe=tf)
        except Exception as exc:  # noqa: BLE001 -- a bar read that
            # fails is a skipped alert, never an invented outcome.
            raise OutcomeError("bars_unavailable: %s" % exc) from exc
        out: List[Dict[str, Any]] = []
        for bar in bars:
            item = _normalise_bar(bar)
            if float(item["time"]) > float(after):
                out.append(item)
        out.sort(key=lambda bar: float(bar["time"]))
        return out


class OutcomeJob:
    """One outcome pass over the register's open alerts (design §4).

    ``mirror`` is a MirrorGateway (or a fake with the same four
    methods); ``bar_source`` is a ChainBarSource (or a fake with
    fetch_bars). The job never orders, never signals, never
    decides: it measures from stored venue bars and writes the
    outcome back. ``results`` holds one row per alert checked.
    """

    def __init__(self, mirror: Any, bar_source: Any) -> None:
        self._mirror = mirror
        self._bar_source = bar_source
        self.results: List[Dict[str, Any]] = []

    def run_once(self, *, now: Optional[float] = None) -> Dict[str, Any]:
        moment = time.time() if now is None else float(now)
        summary: Dict[str, Any] = {
            "checked": 0, "settled": 0, "entered": 0, "unchanged": 0,
            "skipped": [],
        }
        records = self._mirror.list_open_alerts()
        # -- 1. load each alert's stored window; refuse mismatches ----
        pending: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
        for record in records:
            alert_id = str(record.get("alert_id") or "")
            summary["checked"] += 1
            if str(record.get("status") or "") not in OPEN_ALERT_STATUSES:
                # Defence in depth: the gateway lists open/entered
                # only, but a revoked (or settled) record handed to
                # the job is never measured -- revocation is final,
                # and a settled outcome is never recomputed.
                summary["skipped"].append({
                    "alert_id": alert_id,
                    "reason": "not_open: status %s is never measured"
                              % str(record.get("status") or "")})
                continue
            try:
                window = self._mirror.get_window(alert_id)
            except OutcomeError as exc:
                summary["skipped"].append(
                    {"alert_id": alert_id, "reason": str(exc)})
                continue
            if window is None:
                summary["skipped"].append({
                    "alert_id": alert_id,
                    "reason": "window_missing: no stored window for "
                              "this alert"})
                continue
            error = check_window_for_record(record, window)
            if error is not None:
                summary["skipped"].append({
                    "alert_id": alert_id,
                    "reason": "window_mismatch: %s" % error})
                continue
            pending.append((record, window))
        # -- 2. fetch post-issue bars once per (venue, symbol, tf) ----
        groups: Dict[Tuple[str, str, str], float] = {}
        for record, window in pending:
            key = (str(record.get("venue") or "").strip().lower(),
                   str(record.get("symbol") or "").strip().upper(),
                   str(record.get("timeframe") or "").strip().upper())
            after = float(window.get("last_bar_time") or 0.0)
            groups[key] = after if key not in groups else min(groups[key], after)
        fetched: Dict[Tuple[str, str, str],
                      Tuple[Optional[List[Dict[str, Any]]], Optional[str]]] = {}
        for key, after in groups.items():
            venue, symbol, timeframe = key
            try:
                bars = self._bar_source.fetch_bars(
                    venue, symbol, timeframe, after=after, now=moment)
            except OutcomeError as exc:
                fetched[key] = (None, str(exc))
            else:
                fetched[key] = (bars, None)
        # -- 3. measure + settle each alert ---------------------------
        for record, window in pending:
            alert_id = str(record.get("alert_id") or "")
            stored_status = str(record.get("status") or "")
            key = (str(record.get("venue") or "").strip().lower(),
                   str(record.get("symbol") or "").strip().upper(),
                   str(record.get("timeframe") or "").strip().upper())
            bars, error = fetched[key]
            if error is not None:
                summary["skipped"].append(
                    {"alert_id": alert_id, "reason": error})
                continue
            last_bar = float(window.get("last_bar_time") or 0.0)
            new_bars = [bar for bar in (bars or [])
                        if float(bar["time"]) > last_bar]
            merged = window
            if new_bars:
                try:
                    merged = append_alert_bars(window, new_bars)
                except ValueError as exc:
                    summary["skipped"].append({
                        "alert_id": alert_id,
                        "reason": "window_full: %s" % exc})
                    continue
                try:
                    stored = self._mirror.append_window(alert_id, new_bars)
                except OutcomeError as exc:
                    summary["skipped"].append(
                        {"alert_id": alert_id, "reason": str(exc)})
                    continue
                if stored is None:
                    summary["skipped"].append({
                        "alert_id": alert_id,
                        "reason": "window_missing: no stored window "
                                  "for this alert"})
                    continue
            else:
                # No new bars: the feed may be quiet or dead. A
                # window whose last bar is older than 2x the
                # timeframe while the alert is still live means the
                # feed is dead -- pause, never measure on stale
                # bars. Past expiry the bars up to expiry are
                # complete, so settlement does not wait for the feed.
                expires = _parse_iso(record.get("expires_at"))
                step = timeframe_seconds(str(record.get("timeframe") or ""))
                if (expires is not None and moment < expires
                        and step > 0 and moment - last_bar > 2 * step):
                    summary["skipped"].append({
                        "alert_id": alert_id,
                        "reason": "window_stale: last bar is %ds old"
                                  % int(moment - last_bar)})
                    continue
            try:
                outcome = measure_outcome(
                    record, merged.get("bars") or [], now=moment)
            except OutcomeError as exc:
                summary["skipped"].append(
                    {"alert_id": alert_id, "reason": str(exc)})
                continue
            if outcome["status"] == stored_status:
                summary["unchanged"] += 1
                self.results.append({
                    "alert_id": alert_id, "action": "unchanged",
                    "status": stored_status, "r": None, "reason": None})
                continue
            try:
                settled = apply_alert_outcome(record, outcome,
                                              decided_at=moment)
            except ValueError as exc:
                summary["skipped"].append({
                    "alert_id": alert_id,
                    "reason": "outcome_invalid: %s" % exc})
                continue
            try:
                self._mirror.apply_outcome(alert_id, settled)
            except OutcomeError as exc:
                summary["skipped"].append(
                    {"alert_id": alert_id, "reason": str(exc)})
                continue
            if outcome["status"] in SETTLED_ALERT_STATUSES:
                # Per-execution scorecard (design 2026-12-16 §6):
                # settled recommendations only, flag-gated
                # (default off), visibility only, fail-safe -- a
                # scorecard must never break settlement.
                try:
                    from operations.per_execution_wiring import (
                        record_recommendation_settlement)
                    record_recommendation_settlement(settled)
                except Exception:  # noqa: BLE001
                    pass
            if outcome["status"] in SETTLED_ALERT_STATUSES:
                summary["settled"] += 1
                action = "settled"
            else:
                summary["entered"] += 1
                action = "entered"
            self.results.append({
                "alert_id": alert_id, "action": action,
                "status": outcome["status"], "r": outcome.get("r"),
                "reason": None})
        return summary


def _load_json_arg(path: str, what: str) -> Dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise OutcomeError("%s is unreadable: %s" % (what, exc)) from exc
    if not isinstance(data, dict):
        raise OutcomeError("%s must be a JSON object" % what)
    return data


def _subprocess_json(cmd: Sequence[str], *, timeout: int = 120) -> Any:
    """Run a connector CLI and parse its JSON stdout (the
    FundingPips evaluator's _run_json shape)."""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise OutcomeError(
            "match-trader transport failed: %s" % exc) from exc
    if proc.returncode != 0:
        raise OutcomeError(
            "match-trader transport failed: %s"
            % (proc.stderr or "").strip()[:200])
    try:
        return json.loads(proc.stdout)
    except ValueError as exc:
        raise OutcomeError(
            "match-trader transport returned non-JSON") from exc


def _rest_callable(mt_path: str) -> Callable[..., Any]:
    def _rest(*args: Any) -> Any:
        payload = _subprocess_json(
            [sys.executable, mt_path] + [str(a) for a in args])
        if payload.get("http_status") != 200:
            raise OutcomeError(
                "REST %s -> %s: %s" % (
                    " ".join(str(a) for a in args),
                    payload.get("http_status"),
                    str(payload.get("body"))[:300]))
        return payload["body"]
    return _rest


def _mcp_callable(mcp_path: str) -> Callable[..., Any]:
    def _mcp(name: str, arguments: Dict[str, Any]) -> Any:
        handle, path = tempfile.mkstemp(suffix=".json")
        try:
            with os.fdopen(handle, "w") as file:
                json.dump(arguments, file)
            result = _subprocess_json([
                sys.executable, mcp_path, "call-tool", "--name", name,
                "--arguments-file", path])
        finally:
            os.unlink(path)
        if result.get("isError"):
            raise OutcomeError("MCP tool %s returned isError: %s"
                               % (name, result))
        if result.get("structuredContent") is not None:
            return result["structuredContent"]
        return json.loads(result["content"][0]["text"])
    return _mcp


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="operations.alert_outcome",
        description="Recommendations step 4: measure each open "
                    "recommendation's outcome from its own stored "
                    "venue window (every venue/account in the "
                    "register; never Twelve Data). One pass every "
                    "5 minutes while open recommendations exist.")
    parser.add_argument(
        "--account-config", action="append", default=[],
        help="one account JSON per venue (login, server, venue, "
             "terminal_path); repeatable, one per MT5 venue -- a "
             "second config for the same venue replaces the first "
             "(one venue key is one server feed)")
    parser.add_argument(
        "--mt-path", default=None,
        help="Match-Trader REST CLI (mt.py); needed only for the "
             "match-trader venue")
    parser.add_argument(
        "--mcp-path", default=None,
        help="Match-Trader MCP CLI (mcp_client.py); needed only for "
             "the match-trader venue")
    parser.add_argument(
        "--cex-profile", default=None,
        help="CEX account profile name in the registry "
             "(config/account_profiles.json); needed only for the "
             "cex venue -- without it, cex alerts skip as "
             "bar_source_unavailable")
    parser.add_argument(
        "--cex-registry", default=None,
        help="CEX profile registry path (default: "
             "config/account_profiles.json)")
    parser.add_argument(
        "--cex-paper-equity", type=float, default=None,
        help="configured equity seed for a CEX paper profile")
    parser.add_argument(
        "--timeout", type=float, default=10.0,
        help="mirror bridge timeout in seconds (default 10)")
    parser.add_argument(
        "--format", default="text", choices=("text", "json"),
        help="report format (default text)")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Exit 0 on a completed pass (skipped alerts are rows, not a
    failure), 2 when the job itself cannot run -- the evaluators'
    contract, so a blind pass fails loudly instead of measuring on
    an assumption."""
    args = _parse_args(argv)
    try:
        from operations.evaluator_chain import (
            CexVenueAdapter, MatchTraderVenueAdapter, Mt5VenueAdapter)

        adapters: Dict[str, Tuple[Any, Dict[str, Any]]] = {}
        for config_path in args.account_config:
            account = _load_json_arg(config_path, "account config")
            venue = str(account.get("venue") or "").strip().lower()
            if venue not in MIRROR_VENUES:
                raise OutcomeError(
                    "account config venue must be one of %s: %s"
                    % (", ".join(MIRROR_VENUES), venue))
            if not account.get("terminal_path"):
                raise OutcomeError(
                    "account config has no terminal_path: %s" % config_path)
            adapters[venue] = (Mt5VenueAdapter(), account)
        if args.mt_path or args.mcp_path:
            if not (args.mt_path and args.mcp_path):
                raise OutcomeError(
                    "--mt-path and --mcp-path are needed together")
            if not (Path(args.mt_path).exists()
                    and Path(args.mcp_path).exists()):
                raise OutcomeError(
                    "match-trader CLIs not found: %s / %s"
                    % (args.mt_path, args.mcp_path))
            adapters["match-trader"] = (
                MatchTraderVenueAdapter(
                    rest=_rest_callable(args.mt_path),
                    mcp=_mcp_callable(args.mcp_path)),
                {"venue": "match-trader"})
        if args.cex_profile:
            # The CEX adapter is built exactly as the CEX evaluator
            # builds it (operations/cex_evaluator): the profile
            # from the registry, the m8 bind as the lazy venue
            # factory, the chain account dict. The bind itself
            # runs lazily in connect(), on the first fetch for a
            # cex alert -- wiring the profile costs no exchange
            # call, and a bind refusal becomes bars_unavailable
            # for those alerts, never invented bars.
            from operations.account_profile import load_profile
            from operations.cex_evaluator import (
                _bind_profile, build_cex_account)

            cex_profile = load_profile(
                args.cex_profile,
                Path(args.cex_registry) if args.cex_registry else None)

            def _cex_factory(profile=cex_profile):
                return _bind_profile(profile)

            adapters["cex"] = (
                CexVenueAdapter(
                    venue=None, venue_factory=_cex_factory,
                    profile=cex_profile,
                    paper_equity=args.cex_paper_equity),
                build_cex_account(cex_profile, args.cex_paper_equity))
        job = OutcomeJob(
            MirrorGateway.from_env(timeout=args.timeout),
            ChainBarSource(adapters))
        summary = job.run_once()
    except OutcomeError as exc:
        print(json.dumps({"verdict": "ERROR", "error": str(exc),
                          "generated_at_utc": _iso(time.time())},
                         ensure_ascii=False))
        return 2
    except Exception as exc:  # noqa: BLE001 -- the CLI must fail
        # loudly, never with a traceback as the only record.
        print(json.dumps({"verdict": "ERROR", "code": "unknown",
                          "error": str(exc)[:500],
                          "generated_at_utc": _iso(time.time())},
                         ensure_ascii=False))
        return 2
    if args.format == "json":
        out = dict(summary)
        out["results"] = list(job.results)
        print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
    else:
        print(f"outcome pass -- checked {summary['checked']}, "
              f"settled {summary['settled']}, entered {summary['entered']}, "
              f"unchanged {summary['unchanged']}, "
              f"skipped {len(summary['skipped'])}")
        for row in job.results:
            if row.get("r") is not None:
                print(f"{row['action']} {row['alert_id']} "
                      f"{row['status']} R={row['r']:+.2f}")
            else:
                print(f"{row['action']} {row['alert_id']} {row['status']}")
        for row in summary["skipped"]:
            print(f"SKIPPED {row['alert_id']}: {row['reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
