"""Cloud mirror: display-only snapshots the device publishes (design §3).

One-way, read-only. The cloud NEVER governs from these snapshots: no
step_down, no evaluation module, no ReviewLoop, no stage change reads
them. Every snapshot carries its provenance (source, published_by,
collected_at, received_at, content_hash); a snapshot whose hash does
not match its body is refused at receipt and never stored.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import datetime, timezone
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from operations.live_state import SNAPSHOT_MAX_AGE_SECONDS, snapshot_state

MIRROR_SCHEMA = 1
# Last 288 pushes per stream = 24h at a 5-minute push (design §10.6).
MIRROR_MAX_SNAPSHOTS = 288
MIRROR_MAX_AGE_SECONDS = SNAPSHOT_MAX_AGE_SECONDS

# Validation evidence carried for each paper entry in the lab summary
# (design §3.1). Nothing governable beyond this display subset.
PAPER_VALIDATION_KEYS = (
    "expected_value",
    "profit_factor",
    "oos_ev",
    "samples",
    "walkforward_wins",
    "walkforward_folds",
    "monte_carlo_survival",
    "win_rate",
)

# December engines only (design §11.4): the venue stream covers the
# symbols the live engines trade, nothing else.
MIRROR_VENUE_SYMBOLS = ("BTCUSD", "USDCAD")
MIRROR_VENUE_TIMEFRAME = "M15"
MIRROR_VENUE_COUNT = 300
# Venue keys for the venue-candles stream (chart-alerts design §2):
# the stream key is (venue, symbol, timeframe). "mt5" is the December
# FTTrading terminals; "match-trader" is FundingPips (Match-Trader);
# "fundednext-mt5" is the FundedNext MT5 terminal (FundedNext-Server3).
# The venue names the bars' source terminal, not the account: the
# FundedNext account is reached over MCP (fundednext-mcp), but its bars
# come from the MT5 terminal, so the bar venue is fundednext-mt5.
MIRROR_VENUES = ("mt5", "match-trader", "fundednext-mt5")
# Largest alert window the mirror stores: 300 evaluation bars plus the
# post-issue bars until expiry (about 60 M1 bars for a one-hour window).
# An append past this is refused, never silently truncated.
MIRROR_ALERT_WINDOW_MAX_BARS = 1000

_TIMEFRAME_SECONDS = {
    "M1": 60,
    "M5": 300,
    "M15": 900,
    "M30": 1800,
    "H1": 3600,
    "H4": 14400,
    "D1": 86400,
}

_BAR_KEYS = ("time", "open", "high", "low", "close", "volume", "tick_volume")


def canonical_payload(payload: Dict[str, Any]) -> str:
    """Canonical JSON for hashing: sorted keys, tight separators."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)


def content_hash(payload: Dict[str, Any]) -> str:
    """sha256 of the canonical payload, excluding transport fields.

    ``content_hash`` itself and ``received_at`` (stamped by the cloud on
    receipt) are never part of the hashed body, so the device and the
    cloud compute the same digest over the same bytes.
    """
    body = {k: v for k, v in payload.items()
            if k not in ("content_hash", "received_at")}
    return hashlib.sha256(canonical_payload(body).encode("utf-8")).hexdigest()


def mirror_state(received_at: Optional[float], *,
                 now: Optional[float] = None,
                 max_age_seconds: float = MIRROR_MAX_AGE_SECONDS) -> str:
    """fresh | stale | missing for a stored mirror row.

    Same 300s rule as the live-state snapshots: a stored snapshot is
    fresh while its received_at is within the window, stale after it,
    missing when nothing was ever received.
    """
    return snapshot_state(
        {"received_at": received_at} if received_at is not None else None,
        now=now, max_age_seconds=max_age_seconds)


def _validate_envelope(payload: Any, kind: str) -> Optional[str]:
    """Envelope checks shared by both mirror kinds.

    Structural + hash checks only. Freshness is a read-time property,
    never a receipt rejection: a stale snapshot is stored and shown
    as stale.
    """
    if not isinstance(payload, dict):
        return "payload must be an object"
    if payload.get("schema") != MIRROR_SCHEMA:
        return "unsupported mirror schema"
    if payload.get("kind") != kind:
        return f"kind must be {kind}"
    if payload.get("source") != "device":
        return "source must be device"
    if not str(payload.get("published_by") or "").strip():
        return "published_by is required"
    if not isinstance(payload.get("collected_at"), (int, float)):
        return "collected_at must be an epoch number"
    digest = payload.get("content_hash")
    if not isinstance(digest, str) or not digest:
        return "content_hash is required"
    if not hmac.compare_digest(digest, content_hash(payload)):
        return "content_hash does not match the payload"
    return None


def _canonical_symbol(symbol: str) -> str:
    return str(symbol or "").strip().upper()


def _canonical_timeframe(timeframe: str) -> str:
    return str(timeframe or "").strip().upper()


def _canonical_venue(venue: str) -> str:
    return str(venue or "").strip().lower()


def timeframe_seconds(timeframe: str) -> int:
    """Seconds per bar for a timeframe (M15 -> 900 when unknown)."""
    return _TIMEFRAME_SECONDS.get(_canonical_timeframe(timeframe), 900)


# ---------------------------------------------------------------------------
# Lab summary (design §3.1)
# ---------------------------------------------------------------------------


def build_lab_summary(registry_path, *, published_by: str,
                      collected_at: Optional[float] = None) -> Dict[str, Any]:
    """Summarise the live lab registry for display (design §3.1).

    Reads registry.json only. Returns the §3.1 snapshot: counts per
    stage/asset, the paper list with its validation subset, and the
    registry's own sha256 + byte size, so the cloud can prove the
    summary matches the file it describes. The full registry (245
    entries) is never carried.
    """
    path = Path(registry_path)
    raw = path.read_bytes()
    entries = json.loads(raw.decode("utf-8"))
    if not isinstance(entries, list):
        raise ValueError("registry.json is not a list of entries")
    collected = time.time() if collected_at is None else float(collected_at)
    stages: Dict[str, int] = {}
    assets: Dict[str, int] = {}
    paper: List[Dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        stage = str(entry.get("stage") or "unknown")
        asset = str(entry.get("asset") or "unknown")
        stages[stage] = stages.get(stage, 0) + 1
        assets[asset] = assets.get(asset, 0) + 1
        if stage == "paper":
            validation = entry.get("validation") or {}
            if not isinstance(validation, dict):
                validation = {}
            paper.append({
                "strategy_id": entry.get("strategy_id"),
                "asset": entry.get("asset"),
                "family": entry.get("family"),
                "stage": "paper",
                "variant_hash": entry.get("variant_hash"),
                "validation": {
                    key: validation[key]
                    for key in PAPER_VALIDATION_KEYS
                    if key in validation
                },
            })
    paper.sort(key=lambda item: str(item.get("strategy_id") or ""))
    payload: Dict[str, Any] = {
        "schema": MIRROR_SCHEMA,
        "kind": "lab-summary",
        "source": "device",
        "published_by": published_by,
        "collected_at": collected,
        "content_hash": "",
        "registry": {
            "entries": len(entries),
            "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "stages": stages,
            "assets": assets,
        },
        "paper": paper,
        "fresh_until": collected + MIRROR_MAX_AGE_SECONDS,
    }
    payload["content_hash"] = content_hash(payload)
    return payload


def validate_lab_summary(payload: Any) -> Optional[str]:
    """Return an error string, or None when the snapshot is acceptable."""
    error = _validate_envelope(payload, "lab-summary")
    if error is not None:
        return error
    registry = payload.get("registry")
    if not isinstance(registry, dict):
        return "registry block is required"
    if not isinstance(registry.get("entries"), int):
        return "registry.entries must be an integer"
    if not isinstance(registry.get("sha256"), str) or not registry["sha256"]:
        return "registry.sha256 is required"
    if not isinstance(payload.get("paper"), list):
        return "paper must be a list"
    for entry in payload["paper"]:
        if not isinstance(entry, dict) or not entry.get("strategy_id"):
            return "paper entries need a strategy_id"
        if entry.get("stage") != "paper":
            return "paper entries must be stage paper"
        if not isinstance(entry.get("validation"), dict):
            return "paper entries need a validation object"
    return None


# ---------------------------------------------------------------------------
# Venue candles (design §3.2b)
# ---------------------------------------------------------------------------


def _bar_to_dict(bar: Any) -> Dict[str, Any]:
    """Normalise a Candle object or dict to the §3.2b bar shape."""
    if is_dataclass(bar) and not isinstance(bar, type):
        raw = asdict(bar)
    elif isinstance(bar, dict):
        raw = bar
    else:
        raise ValueError("venue bar must be a Candle or a dict")
    out = {}
    for key in _BAR_KEYS:
        value = raw.get(key)
        if value is None:
            raise ValueError(f"venue bar is missing {key}")
        out[key] = value
    return out


def build_venue_candles(symbol: str, timeframe: str, candles,
                        *, published_by: str,
                        collected_at: Optional[float] = None,
                        fetched_at: Optional[float] = None,
                        served_from: str = "mt5-cache",
                        venue: str = "mt5") -> Dict[str, Any]:
    """Package one venue window for display (design §3.2b).

    ``candles`` is the worker's ``/worker/candles`` output: the venue
    MT5 bars, already served from the worker's cache. No second MT5
    attach happens anywhere in this path. ``venue`` names the source
    terminal (chart-alerts design §2); it defaults to "mt5" for the
    December push and the existing callers.
    """
    collected = time.time() if collected_at is None else float(collected_at)
    symbol = _canonical_symbol(symbol)
    timeframe = _canonical_timeframe(timeframe)
    venue = _canonical_venue(venue)
    if venue not in MIRROR_VENUES:
        raise ValueError(f"unsupported venue: {venue}")
    bars = [_bar_to_dict(bar) for bar in (candles or [])]
    step = timeframe_seconds(timeframe)
    payload: Dict[str, Any] = {
        "schema": MIRROR_SCHEMA,
        "kind": "venue-candles",
        "source": "device",
        "published_by": published_by,
        "collected_at": collected,
        "content_hash": "",
        "symbol": symbol,
        "timeframe": timeframe,
        "venue": venue,
        "served_from": served_from,
        "fetched_at": fetched_at if fetched_at is not None else collected,
        "bars": bars,
        "last_bar_time": bars[-1]["time"] if bars else None,
        "last_close": bars[-1]["close"] if bars else None,
        # 2x timeframe rule (design §3.2b): M15 -> 30 min.
        "fresh_until": collected + 2 * step,
    }
    payload["content_hash"] = content_hash(payload)
    return payload


def validate_venue_candles(payload: Any) -> Optional[str]:
    """Return an error string, or None when the snapshot is acceptable."""
    error = _validate_envelope(payload, "venue-candles")
    if error is not None:
        return error
    venue = _canonical_venue(payload.get("venue") or "")
    if venue not in MIRROR_VENUES:
        return f"unsupported venue: {venue}"
    symbol = _canonical_symbol(payload.get("symbol") or "")
    if not symbol:
        return "symbol is required"
    timeframe = _canonical_timeframe(payload.get("timeframe") or "")
    if timeframe not in _TIMEFRAME_SECONDS:
        return f"unsupported timeframe: {timeframe}"
    error = _validate_bar_list(payload.get("bars"))
    if error is not None:
        return error
    return None

def _validate_bar_list(bars: Any) -> Optional[str]:
    """Shared bar-shape check: non-empty, strictly increasing times."""
    if not isinstance(bars, list) or not bars:
        return "bars must be a non-empty list"
    previous_time = None
    for bar in bars:
        if not isinstance(bar, dict):
            return "bars must be objects"
        for key in _BAR_KEYS:
            if key not in bar or bar[key] is None:
                return f"bar is missing {key}"
        try:
            bar_time = float(bar["time"])
        except (TypeError, ValueError):
            return "bar time must be numeric"
        if previous_time is not None and bar_time <= previous_time:
            return "bar times must be strictly increasing"
        previous_time = bar_time
    return None


# ---------------------------------------------------------------------------
# Alert bar windows (chart-alerts design §2.2)
# ---------------------------------------------------------------------------


def build_alert_window(alert_id: str, venue: str, symbol: str,
                       timeframe: str, bars,
                       *, issued_at: float, published_by: str,
                       collected_at: Optional[float] = None) -> Dict[str, Any]:
    """Package one alert's evaluation bar window (design §2.2).

    The window is the last 300 bars the evaluator evaluated the signal
    on, written to the mirror WITH the alert: the alert carries its bars
    with it. The stored window is the single source of truth for the
    outcome measurement (§3); the general 5-minute venue push is slower
    than M1 and never serves as that source. The alert record itself
    (entry range, SL, TPs) is emitted by the evaluator in step (b) and
    references this window by alert_id; this function stores bars only.
    """
    collected = time.time() if collected_at is None else float(collected_at)
    alert_id = str(alert_id or "").strip()
    if not alert_id:
        raise ValueError("alert_id is required")
    venue = _canonical_venue(venue)
    if venue not in MIRROR_VENUES:
        raise ValueError(f"unsupported venue: {venue}")
    symbol = _canonical_symbol(symbol)
    timeframe = _canonical_timeframe(timeframe)
    if timeframe not in _TIMEFRAME_SECONDS:
        raise ValueError(f"unsupported timeframe: {timeframe}")
    bars = [_bar_to_dict(bar) for bar in (bars or [])]
    error = _validate_bar_list(bars)
    if error is not None:
        raise ValueError(error)
    if len(bars) > MIRROR_ALERT_WINDOW_MAX_BARS:
        raise ValueError(
            f"alert window exceeds {MIRROR_ALERT_WINDOW_MAX_BARS} bars")
    step = timeframe_seconds(timeframe)
    payload: Dict[str, Any] = {
        "schema": MIRROR_SCHEMA,
        "kind": "alert-window",
        "source": "device",
        "published_by": published_by,
        "collected_at": collected,
        "content_hash": "",
        "alert_id": alert_id,
        "venue": venue,
        "symbol": symbol,
        "timeframe": timeframe,
        "issued_at": float(issued_at),
        "bars": bars,
        "window_start": bars[0]["time"],
        "window_end": bars[-1]["time"],
        "last_bar_time": bars[-1]["time"],
        "last_close": bars[-1]["close"],
        # 2x timeframe rule (design §3.2b), from the last stored bar:
        # no new bar within two steps means the window has gone stale
        # and measurement stops (fail-closed, design §5).
        "fresh_until": float(bars[-1]["time"]) + 2 * step,
    }
    payload["content_hash"] = content_hash(payload)
    return payload


def validate_alert_window(payload: Any) -> Optional[str]:
    """Return an error string, or None when the window is acceptable."""
    error = _validate_envelope(payload, "alert-window")
    if error is not None:
        return error
    if not str(payload.get("alert_id") or "").strip():
        return "alert_id is required"
    venue = _canonical_venue(payload.get("venue") or "")
    if venue not in MIRROR_VENUES:
        return f"unsupported venue: {venue}"
    symbol = _canonical_symbol(payload.get("symbol") or "")
    if not symbol:
        return "symbol is required"
    timeframe = _canonical_timeframe(payload.get("timeframe") or "")
    if timeframe not in _TIMEFRAME_SECONDS:
        return f"unsupported timeframe: {timeframe}"
    if not isinstance(payload.get("issued_at"), (int, float)):
        return "issued_at must be an epoch number"
    bars = payload.get("bars")
    error = _validate_bar_list(bars)
    if error is not None:
        return error
    if len(bars) > MIRROR_ALERT_WINDOW_MAX_BARS:
        return f"alert window exceeds {MIRROR_ALERT_WINDOW_MAX_BARS} bars"
    if payload.get("window_start") != bars[0]["time"]:
        return "window_start must be the first bar time"
    if payload.get("window_end") != bars[-1]["time"]:
        return "window_end must be the last bar time"
    return None


def append_alert_bars(window: Dict[str, Any], new_bars) -> Dict[str, Any]:
    """Append post-issue bars to a stored alert window (design §2.2).

    Pure: returns a new payload, the stored one untouched. Bars at or
    before the last stored bar time are dropped (idempotent re-append:
    the outcome job may re-fetch the last bar). New bars must be
    strictly increasing among themselves; an append past the cap is
    refused, never silently truncated. The hash, last bar and
    fresh_until are recomputed; every other field is carried unchanged.
    """
    if not isinstance(window, dict) or window.get("kind") != "alert-window":
        raise ValueError("window must be an alert-window payload")
    timeframe = _canonical_timeframe(window.get("timeframe") or "")
    step = _TIMEFRAME_SECONDS.get(timeframe)
    if step is None:
        raise ValueError(f"unsupported timeframe: {timeframe}")
    bars = [_bar_to_dict(bar) for bar in (new_bars or [])]
    error = _validate_bar_list(bars) if bars else None
    if error is not None:
        raise ValueError(error)
    stored = list(window.get("bars") or [])
    last_time = float(stored[-1]["time"]) if stored else float("-inf")
    fresh = [bar for bar in bars if float(bar["time"]) > last_time]
    if not fresh:
        return dict(window)
    merged = stored + fresh
    if len(merged) > MIRROR_ALERT_WINDOW_MAX_BARS:
        raise ValueError(
            f"alert window exceeds {MIRROR_ALERT_WINDOW_MAX_BARS} bars")
    out = dict(window)
    out["bars"] = merged
    out["window_end"] = merged[-1]["time"]
    out["last_bar_time"] = merged[-1]["time"]
    out["last_close"] = merged[-1]["close"]
    out["fresh_until"] = float(merged[-1]["time"]) + 2 * step
    out["content_hash"] = ""
    out["content_hash"] = content_hash(out)
    return out


def alert_window_state(last_bar_time: Optional[float], timeframe: str, *,
                       now: Optional[float] = None) -> str:
    """fresh | stale | missing for a stored alert window.

    Bar recency, not receipt recency: the bars are the measurement
    input, so a window is fresh while its last bar is within 2x the
    timeframe, stale after that, missing when it holds no bar at all.
    """
    if last_bar_time is None:
        return "missing"
    step = timeframe_seconds(timeframe)
    moment = time.time() if now is None else float(now)
    return "fresh" if moment - float(last_bar_time) <= 2 * step else "stale"

# ---------------------------------------------------------------------------
# Alert records (chart-alerts design §1/§10, step (b))
# ---------------------------------------------------------------------------

# The register's statuses (design §1): an alert is born ``open``; the
# outcome job (step (c)) moves it from there. Intake accepts ``open``
# only — a pushed record claiming a settled outcome at birth is corrupt.
ALERT_STATUSES = (
    "open", "entered", "won", "lost", "expired_open",
    "expired_untouched", "indeterminate",
)


def _parse_iso_utc(text):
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


def _check_alert_record_fields(data):
    """Field checks shared by build_alert_record and validate_alert_record."""
    if not str(data.get("alert_id") or "").strip():
        return "alert_id is required"
    venue = _canonical_venue(data.get("venue") or "")
    if venue not in MIRROR_VENUES:
        return f"unsupported venue: {venue}"
    symbol = _canonical_symbol(data.get("symbol") or "")
    if not symbol:
        return "symbol is required"
    timeframe = _canonical_timeframe(data.get("timeframe") or "")
    if timeframe not in _TIMEFRAME_SECONDS:
        return f"unsupported timeframe: {timeframe}"
    if str(data.get("status") or "") != "open":
        return "status must be open at intake"
    if not str(data.get("account") or "").strip():
        return "account is required"
    if not str(data.get("strategy_id") or "").strip():
        return "strategy_id is required"
    if str(data.get("direction") or "") not in ("long", "short"):
        return "direction must be long or short"
    entry_range = data.get("entry_range")
    if not isinstance(entry_range, (list, tuple)) or len(entry_range) != 2:
        return "entry_range must be [low, high]"
    try:
        low, high = float(entry_range[0]), float(entry_range[1])
    except (TypeError, ValueError):
        return "entry_range must be numeric"
    if not low < high:
        return "entry_range low must be below high"
    for field in ("entry", "stop_loss", "sl_distance", "take_profit_1",
                  "take_profit_2"):
        try:
            float(data.get(field))
        except (TypeError, ValueError):
            return f"{field} must be numeric"
    try:
        lots = float(data.get("lots"))
        risk_usd = float(data.get("risk_usd"))
    except (TypeError, ValueError):
        return "lots and risk_usd must be numeric"
    if lots <= 0:
        return "lots must be positive"
    if risk_usd <= 0:
        return "risk_usd must be positive"
    if _parse_iso_utc(data.get("issued_at")) is None:
        return "issued_at must be ISO-8601 UTC"
    if _parse_iso_utc(data.get("expires_at")) is None:
        return "expires_at must be ISO-8601 UTC"
    if _parse_iso_utc(data.get("entry_bar_time")) is None:
        return "entry_bar_time must be ISO-8601 UTC"
    ref = data.get("bar_window_ref")
    if not isinstance(ref, dict):
        return "bar_window_ref must be an object"
    if _canonical_venue(ref.get("venue") or "") != venue:
        return "bar_window_ref venue must match the record venue"
    if _canonical_symbol(ref.get("symbol") or "") != symbol:
        return "bar_window_ref symbol must match the record symbol"
    if _canonical_timeframe(ref.get("timeframe") or "") != timeframe:
        return "bar_window_ref timeframe must match the record timeframe"
    try:
        bar_count = int(ref.get("bars"))
    except (TypeError, ValueError):
        return "bar_window_ref bars must be a positive count"
    if bar_count <= 0:
        return "bar_window_ref bars must be a positive count"
    if _parse_iso_utc(ref.get("from")) is None:
        return "bar_window_ref from must be ISO-8601 UTC"
    if _parse_iso_utc(ref.get("to")) is None:
        return "bar_window_ref to must be ISO-8601 UTC"
    return None


def build_alert_record(event, *, published_by, collected_at=None):
    """Package one alert event for the mirror register (design §1/§10).

    The record is the event itself — the recommendation as issued,
    status ``open`` — wrapped in the mirror envelope. It references its
    evaluation window by ``alert_id``; the bars live in the window
    payload (POST /mirror/alert-window), never here. The record is
    display only: it carries the proposed size and risk for reading,
    never an order.
    """
    collected = time.time() if collected_at is None else float(collected_at)
    if not isinstance(event, dict):
        raise ValueError("alert event must be an object")
    if str(event.get("status") or "") != "open":
        raise ValueError("status must be open at intake")
    record = dict(event)
    record["status"] = "open"
    if not record.get("timeframe"):
        # The chain's event carries the timeframe only in the
        # bar_window_ref (design §1); the record needs it top-level.
        record["timeframe"] = (
            record.get("bar_window_ref") or {}).get("timeframe")
    error = _check_alert_record_fields(record)
    if error is not None:
        raise ValueError(error)
    payload = {
        "schema": MIRROR_SCHEMA,
        "kind": "alert",
        "source": "device",
        "published_by": str(published_by or "").strip(),
        "collected_at": collected,
        "content_hash": "",
        "alert_id": str(record["alert_id"]).strip(),
        "venue": _canonical_venue(record.get("venue")),
        "symbol": _canonical_symbol(record.get("symbol")),
        "timeframe": _canonical_timeframe(record.get("timeframe")),
        "account": str(record.get("account") or "").strip(),
        "strategy_id": str(record.get("strategy_id") or "").strip(),
        "direction": str(record.get("direction")),
        "entry": record.get("entry"),
        "entry_range": [float(record["entry_range"][0]),
                        float(record["entry_range"][1])],
        "entry_bar_time": str(record.get("entry_bar_time")),
        "issued_at": str(record.get("issued_at")),
        "expires_at": str(record.get("expires_at")),
        "stop_loss": record.get("stop_loss"),
        "sl_distance": record.get("sl_distance"),
        "take_profit_1": record.get("take_profit_1"),
        "take_profit_2": record.get("take_profit_2"),
        "lots": record.get("lots"),
        "risk_usd": record.get("risk_usd"),
        "reason": dict(record.get("reason") or {}),
        "invalidation": str(record.get("invalidation") or ""),
        "condition": record.get("condition"),
        "bar_window_ref": dict(record.get("bar_window_ref") or {}),
        "status": "open",
    }
    payload["content_hash"] = content_hash(payload)
    return payload


def validate_alert_record(payload):
    """Return an error string, or None when the record is acceptable."""
    error = _validate_envelope(payload, "alert")
    if error is not None:
        return error
    return _check_alert_record_fields(payload)
