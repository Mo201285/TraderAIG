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
# Lab summaries are small (~2 KB), so their 24h history remains cheap:
# last 288 pushes = 24h at a 5-minute push (design §10.6).
MIRROR_MAX_SNAPSHOTS = 288
# Venue-candle and account-trip payloads are full snapshots (~39 KB and
# ~61 KB measured 2026-12-20) and every read returns the latest row only.
# Retaining 288 per stream across 42 chart streams grew the cloud DB to
# ~495 MB and filled the EC2 disk, failing the backup's weekly copy.
# Keep one hour (12 pushes) for these display-only streams instead.
MIRROR_VENUE_MAX_SNAPSHOTS = 12
MIRROR_TRIPS_MAX_SNAPSHOTS = 12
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
# Chart display stream: the cloud has no MT5 terminal, so its chart
# reads device-mirrored venue bars as its PRIMARY source (TwelveData
# is the named fallback). Symbols mirror CHART_SYMBOLS plus the
# December pair; timeframes mirror CHART_TIMEFRAMES so every chart
# timeframe can serve venue bars. Freshness still gates selection:
# at the 5-minute push cadence an M1 window is usually stale and the
# chart falls back by name rather than presenting it as live.
CHART_MIRROR_SYMBOLS = ("EURUSD", "GBPUSD", "ETHUSD", "BTCUSD",
                        "XAUUSD", "USDCAD")
CHART_MIRROR_TIMEFRAMES = ("M1", "M5", "M15", "M30", "H1", "H4", "D1")
# Venue keys for the venue-candles stream (chart-alerts design §2):
# the stream key is (venue, symbol, timeframe). "mt5" is the December
# FTTrading terminals; "match-trader" is FundingPips (Match-Trader);
# "fundednext-mt5" is the FundedNext MT5 terminal (FundedNext-Server3).
# The venue names the bars' source terminal, not the account: the
# FundedNext account is reached over MCP (fundednext-mcp), but its bars
# come from the MT5 terminal, so the bar venue is fundednext-mt5.
# Recommendations step 4: "cex" joins the register. A CEX
# recommendation is a recommendation like any other -- its alert
# record and its 300-bar evaluation window enter the register
# through the same intake, and the outcome job measures it from
# OKX public candles, never Twelve Data. One venue key is one
# server feed: "fundednext-mt5" exists as its own key for exactly
# this reason, so a future program on a new MT5 server gets its
# own venue key rather than sharing "mt5".
MIRROR_VENUES = ("mt5", "match-trader", "fundednext-mt5", "cex")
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
    # Clock provenance rides along when the producer labelled it:
    # venue bar times are raw server epochs, and a display consumer
    # must be able to see that instead of reading them as UTC.
    # Absent stays absent (older producers), never invented.
    if raw.get("clock_source"):
        out["clock_source"] = str(raw["clock_source"])
    if raw.get("server_utc_offset_seconds") is not None:
        out["server_utc_offset_seconds"] = float(
            raw["server_utc_offset_seconds"])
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
# ``revoked`` is the terminal state for an open/entered alert whose
# clearance was withdrawn or blocked (step 3): it is never measured
# after, and it is set only through the revocation transition,
# never through an outcome.
ALERT_STATUSES = (
    "open", "entered", "won", "lost", "expired_open",
    "expired_untouched", "indeterminate", "revoked",
)
# NEW statuses: the alert is still live, its outcome not yet
# decided. FINISHED statuses: the outcome job (step (c)) has
# settled the alert; a settled status is final, never
# recomputed on a different window (design §4).
OPEN_ALERT_STATUSES = ("open", "entered")
SETTLED_ALERT_STATUSES = ("won", "lost", "expired_open",
                         "expired_untouched", "indeterminate", "revoked")
# Settled statuses that carry a chart-measured outcome (step (c)):
# the learning link (step (e)) reads only these. ``revoked`` is
# settled but never measured -- a revoked alert has a revocation
# block, no outcome block, and contributes no R anywhere.
MEASURED_ALERT_STATUSES = ("won", "lost", "expired_open",
                          "expired_untouched", "indeterminate")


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


def _check_alert_record_fields(data, *, require_open=True):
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
    if require_open:
        if str(data.get("status") or "") != "open":
            return "status must be open at intake"
    elif str(data.get("status") or "") not in ALERT_STATUSES:
        return "alert status must be one of %s" % (
            ", ".join(ALERT_STATUSES),)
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
    runner = data.get("runner")
    if runner is not None:
        if not isinstance(runner, str) or len(runner) > 64:
            return "runner must be a string of at most 64 characters"
    return None


def build_alert_record(event, *, published_by, collected_at=None):
    """Package one alert event for the mirror register (design §1/§10).

    The record is the event itself — the recommendation as issued,
    status ``open`` — wrapped in the mirror envelope. It references its
    evaluation window by ``alert_id``; the bars live in the window
    payload (POST /mirror/alert-window), never here. The record is
    display only: it carries the proposed size and risk for reading,
    never an order. The envelope ``source`` stays ``device``; the
    runner that issued the recommendation (the event's ``source``,
    e.g. ``evaluator-chain:fundednext``) is recorded as ``runner``
    (step 3).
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
        "runner": str(record.get("source") or "").strip(),
    }
    payload["content_hash"] = content_hash(payload)
    return payload


def validate_alert_record(payload):
    """Return an error string, or None when the record is acceptable."""
    error = _validate_envelope(payload, "alert")
    if error is not None:
        return error
    return _check_alert_record_fields(payload, require_open=False)
# ---------------------------------------------------------------------------
# Alert outcomes (chart-alerts step (c), design §3/§4)
# ---------------------------------------------------------------------------

def _iso_utc(moment):
    """Epoch seconds -> ISO-8601 UTC text."""
    return datetime.fromtimestamp(
        float(moment), tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _check_outcome_block(outcome):
    """Validate the outcome block the job measured (design §3).

    The block is the evidence: the status, the chart-measured R,
    the entry/exit bars, which rule fired. R is chart-measured
    only -- it never enters the growth ledger as money or the
    proof-of-fire counters (step (e) links it to learning core as
    recommendation_outcome).
    """
    if not isinstance(outcome, dict):
        return "outcome must be an object"
    status = str(outcome.get("status") or "")
    if status not in ALERT_STATUSES:
        return "outcome status must be one of %s" % (
            ", ".join(ALERT_STATUSES),)
    for key in ("r", "realised_r", "unrealised_r", "entry_price",
                "exit_price"):
        value = outcome.get(key)
        if value is not None and not isinstance(value, (int, float)):
            return "outcome %s must be numeric or absent" % key
    for key in ("entry_bar", "exit_bar"):
        value = outcome.get(key)
        if value is not None and not isinstance(value, (int, float)):
            return "outcome %s must be an epoch time or absent" % key
    if not isinstance(outcome.get("path"), list):
        return "outcome path must be a list"
    if not isinstance(outcome.get("gap_entry"), bool):
        return "outcome gap_entry must be a boolean"
    if not isinstance(outcome.get("no_tp"), bool):
        return "outcome no_tp must be a boolean"
    measured_from = outcome.get("measured_from")
    if not isinstance(measured_from, dict):
        return "outcome measured_from must be an object"
    for key in ("venue", "symbol", "timeframe"):
        if not str(measured_from.get(key) or "").strip():
            return "outcome measured_from %s is required" % key
    if not isinstance(measured_from.get("bars"), int):
        return "outcome measured_from bars must be an integer"
    if _parse_iso_utc(outcome.get("decided_at")) is None:
        return "outcome decided_at must be ISO-8601 UTC"
    # -- the status/R shape, per status (design §3) ---------------------
    if status in ("open", "entered"):
        if outcome.get("r") is not None:
            return "outcome r must be absent while the alert is open"
        if outcome.get("realised_r") is not None:
            return "outcome realised_r must be absent while open"
        if outcome.get("unrealised_r") is not None:
            return "outcome unrealised_r must be absent while open"
        if outcome.get("exit_bar") is not None:
            return "outcome exit_bar must be absent while open"
    if status == "open":
        if outcome.get("entry_bar") is not None:
            return "outcome entry_bar must be absent while open"
        if outcome.get("entry_price") is not None:
            return "outcome entry_price must be absent while open"
    if status in ("entered", "won", "lost", "expired_open",
                  "indeterminate"):
        if outcome.get("entry_bar") is None:
            return "outcome entry_bar is required once entered"
        if outcome.get("entry_price") is None:
            return "outcome entry_price is required once entered"
    if status in ("won", "lost"):
        if outcome.get("r") is None:
            return "outcome r is required for a closed alert"
        if outcome.get("realised_r") is None:
            return "outcome realised_r is required for a closed alert"
        if outcome.get("unrealised_r") is not None:
            return "outcome unrealised_r must be absent once closed"
        if outcome.get("exit_bar") is None:
            return "outcome exit_bar is required for a closed alert"
    if status == "expired_open":
        if outcome.get("r") is None:
            return "outcome r is required for expired_open"
        if outcome.get("realised_r") is None:
            return "outcome realised_r is required for expired_open"
        if outcome.get("unrealised_r") is None:
            return "outcome unrealised_r is required for expired_open"
        if outcome.get("exit_bar") is None:
            return "outcome exit_bar is required for expired_open"
    if status == "expired_untouched":
        if outcome.get("r") is not None:
            return "outcome r must be absent for expired_untouched"
        if outcome.get("entry_bar") is not None:
            return "outcome entry_bar must be absent for expired_untouched"
        if outcome.get("exit_bar") is not None:
            return "outcome exit_bar must be absent for expired_untouched"
    if status == "indeterminate":
        if outcome.get("r") is not None:
            return "outcome r must be absent for indeterminate"
        if outcome.get("exit_bar") is None:
            return "outcome exit_bar is required for indeterminate"
    return None


def apply_alert_outcome(record, outcome, *, decided_at=None):
    """Settle (or move) an alert record with the measured outcome.

    Pure: returns the new payload, never mutates the record. The
    status may only move forward -- open -> entered, or open/entered
    -> a settled status (design §10). A settled record is final:
    applying another outcome to it raises. The content hash is
    recomputed; the outcome block is stored as measured.
    """
    if not isinstance(record, dict):
        raise ValueError("alert record must be an object")
    error = _check_outcome_block(outcome)
    if error is not None:
        raise ValueError(error)
    current = str(record.get("status") or "")
    new_status = str(outcome.get("status") or "")
    if new_status == "revoked":
        raise ValueError(
            "revocation uses apply_alert_revocation, not an outcome")
    if current in SETTLED_ALERT_STATUSES:
        raise ValueError(
            "alert is already settled (%s): the outcome is final"
            % current)
    if current == "open" and new_status not in ("entered",) + \
            SETTLED_ALERT_STATUSES:
        raise ValueError(
            "alert cannot move from open to %s" % new_status)
    if current == "entered" and new_status not in \
            SETTLED_ALERT_STATUSES:
        raise ValueError(
            "alert cannot move from entered to %s" % new_status)
    if current not in OPEN_ALERT_STATUSES:
        raise ValueError("alert status %s is not a live status" % current)
    settled = dict(record)
    settled["status"] = new_status
    settled["outcome"] = dict(outcome)
    if decided_at is not None:
        settled["outcome"]["decided_at"] = _iso_utc(decided_at)
    settled["content_hash"] = content_hash(settled)
    error = validate_settled_alert_record(
        settled, stored_status=current, stored=record)
    if error is not None:
        raise ValueError(error)
    return settled


def validate_settled_alert_record(payload, *, stored_status,
                                  stored=None):
    """Validate a settled alert record against its stored record.

    ``stored_status`` is the status the record had before the
    outcome; the new status must be a forward move from it
    (open -> entered / settled, entered -> settled). ``stored``,
    when given, is the pre-outcome record: the identity fields
    (alert_id, venue, symbol, timeframe, account, strategy_id,
    direction, entry, entry_range, stop_loss, sl_distance,
    take_profit_1/2, lots, risk_usd, issued_at, expires_at,
    bar_window_ref) must be unchanged -- an outcome settles the
    alert, it never rewrites the recommendation.
    """
    if not isinstance(payload, dict):
        return "alert record must be an object"
    error = _check_alert_record_fields(payload, require_open=False)
    if error is not None:
        return error
    error = _check_outcome_block(payload.get("outcome"))
    if error is not None:
        return error
    current = str(payload.get("status") or "")
    if current == "revoked":
        return "revoked is not an outcome status: use revocation"
    if stored_status in SETTLED_ALERT_STATUSES:
        return "alert is already settled (%s): the outcome is final" % (
            stored_status,)
    if stored_status == "open" and current not in ("entered",) + \
            SETTLED_ALERT_STATUSES:
        return "alert cannot move from open to %s" % current
    if stored_status == "entered" and current not in \
            SETTLED_ALERT_STATUSES:
        return "alert cannot move from entered to %s" % current
    if stored_status not in OPEN_ALERT_STATUSES:
        return "alert status %s is not a live status" % stored_status
    if str(payload.get("outcome", {}).get("status") or "") != current:
        return "outcome status must match the record status"
    if stored is not None:
        for key in ("alert_id", "venue", "symbol", "timeframe",
                    "account", "strategy_id", "direction", "entry",
                    "entry_range", "stop_loss", "sl_distance",
                    "take_profit_1", "take_profit_2", "lots",
                    "risk_usd", "issued_at", "expires_at",
                    "bar_window_ref", "runner"):
            if payload.get(key) != stored.get(key):
                return "alert %s must not change with the outcome" % key
    return _validate_envelope(payload, "alert")


# ---------------------------------------------------------------------------
# Alert revocation (recommendations step 3, design §2.6)
# ---------------------------------------------------------------------------

def _check_revocation_block(revocation):
    """Validate the revocation block (step 3).

    The block is the evidence: the reason the clearance was withdrawn
    or the strategy blocked, who revoked it, and when. A revocation
    never measures an outcome -- the alert is never measured after.
    """
    if not isinstance(revocation, dict):
        return "revocation must be an object"
    if str(revocation.get("status") or "") != "revoked":
        return "revocation status must be revoked"
    if not str(revocation.get("reason") or "").strip():
        return "revocation reason is required"
    if _parse_iso_utc(revocation.get("revoked_at")) is None:
        return "revocation revoked_at must be ISO-8601 UTC"
    if not isinstance(revocation.get("revoked_by"), str):
        return "revocation revoked_by must be a string"
    return None


def apply_alert_revocation(record, revocation):
    """Revoke an open/entered alert (step 3).

    Pure: returns the new payload, never mutates the record. Only an
    open or entered alert can be revoked -- a settled record is final,
    and a revoked record stays revoked. The revocation block is stored
    as recorded; the content hash is recomputed. The alert is never
    measured after revocation.
    """
    if not isinstance(record, dict):
        raise ValueError("alert record must be an object")
    error = _check_revocation_block(revocation)
    if error is not None:
        raise ValueError(error)
    current = str(record.get("status") or "")
    if current in SETTLED_ALERT_STATUSES:
        raise ValueError(
            "alert is already settled (%s): the revocation is final"
            % current)
    if current not in OPEN_ALERT_STATUSES:
        raise ValueError("alert status %s is not a live status" % current)
    revoked = dict(record)
    revoked["status"] = "revoked"
    revoked["revocation"] = dict(revocation)
    revoked["content_hash"] = content_hash(revoked)
    error = validate_revoked_alert_record(
        revoked, stored_status=current, stored=record)
    if error is not None:
        raise ValueError(error)
    return revoked


def validate_revoked_alert_record(payload, *, stored_status,
                                  stored=None):
    """Validate a revoked alert record against its stored record.

    ``stored_status`` is the status the record had before the
    revocation; only open/entered may move to revoked. ``stored``,
    when given, is the pre-revocation record: the identity fields
    must be unchanged -- a revocation ends the alert, it never
    rewrites the recommendation.
    """
    if not isinstance(payload, dict):
        return "alert record must be an object"
    error = _check_alert_record_fields(payload, require_open=False)
    if error is not None:
        return error
    error = _check_revocation_block(payload.get("revocation"))
    if error is not None:
        return error
    current = str(payload.get("status") or "")
    if stored_status in SETTLED_ALERT_STATUSES:
        return "alert is already settled (%s): the revocation is final" % (
            stored_status,)
    if stored_status not in OPEN_ALERT_STATUSES:
        return "alert status %s is not a live status" % stored_status
    if current != "revoked":
        return "revoked record status must be revoked"
    if str(payload.get("revocation", {}).get("status") or "") != current:
        return "revocation status must match the record status"
    if stored is not None:
        for key in ("alert_id", "venue", "symbol", "timeframe",
                    "account", "strategy_id", "direction", "entry",
                    "entry_range", "stop_loss", "sl_distance",
                    "take_profit_1", "take_profit_2", "lots",
                    "risk_usd", "issued_at", "expires_at",
                    "bar_window_ref", "runner"):
            if payload.get(key) != stored.get(key):
                return "revocation must not change %s" % key
    return _validate_envelope(payload, "alert")


# ---------------------------------------------------------------------------
# Account round-trips mirror (per-trade execution table on the cloud)
# ---------------------------------------------------------------------------
# The cloud's own persistence holds no device trips, so the account
# page table read 0 closed trades there. The device pushes a sanitized
# per-account window: alias only, opaque hashed account key, whitelisted
# trip fields. No login/server/credential ever crosses; display only,
# the cloud never governs from it.

TRIP_MIRROR_KEYS = (
    "trip_number", "symbol", "side", "quantity", "net_true",
    "executor", "strategy_id", "management", "opened_at", "closed_at",
    "outcome",
)
_TRIP_FORBIDDEN_KEYS = frozenset({
    "account", "account_id", "login", "venue_login", "server",
    "password", "credential", "email", "owner", "exit_deal_id",
    "round_trip_id",
})
TRIP_MIRROR_MAX = 200


def account_mirror_key(venue: str, login: str, server: str = "") -> str:
    """Opaque stream key over the canonical venue identity.

    The link key is (venue, login, server) -- the one identity both
    sides hold. The device's managed account_id and the cloud's
    account record id are different opaque uuids for the same
    account, so keying the mirror by either id renders an empty
    table while the mirrored rows sit present and correct (proven
    live 2026-12-18: 200 trips per account mirrored, table empty).
    Only the hash crosses; the login/server themselves never do.
    """
    venue = str(venue or "").strip().lower()
    login = str(login or "").strip()
    server = str(server or "").strip()
    if not venue or not login:
        raise ValueError(
            "account mirror identity unresolved: venue and login required")
    canonical = "%s|%s|%s" % (venue, login, server)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_account_trips(venue: str, login: str, server: str,
                        account_alias: str, trips,
                        *, published_by: str,
                        collected_at: Optional[float] = None,
                        totals: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    collected = time.time() if collected_at is None else float(collected_at)
    rows = []
    for trip in list(trips or [])[:TRIP_MIRROR_MAX]:
        rows.append({k: trip.get(k) for k in TRIP_MIRROR_KEYS})
    payload: Dict[str, Any] = {
        "schema": MIRROR_SCHEMA,
        "kind": "account-trips",
        "source": "device",
        "published_by": published_by,
        "collected_at": collected,
        "content_hash": "",
        "account_key": account_mirror_key(venue, login, server),
        "account_alias": str(account_alias or ""),
        "trips": rows,
        "totals": dict(totals or {}),
    }
    payload["content_hash"] = content_hash(payload)
    return payload


def validate_account_trips(payload: Any) -> Optional[str]:
    error = _validate_envelope(payload, "account-trips")
    if error is not None:
        return error
    if not str(payload.get("account_key") or ""):
        return "account_key is required"
    if not str(payload.get("account_alias") or ""):
        return "account_alias is required"
    trips = payload.get("trips")
    if not isinstance(trips, list):
        return "trips must be a list"
    if len(trips) > TRIP_MIRROR_MAX:
        return "trips exceeds mirror max"
    for trip in trips:
        if not isinstance(trip, dict):
            return "trip must be an object"
        leaked = _TRIP_FORBIDDEN_KEYS & set(trip)
        if leaked:
            return "trip carries forbidden field: %s" % sorted(leaked)[0]
        unknown = set(trip) - set(TRIP_MIRROR_KEYS)
        if unknown:
            return "trip carries unknown field: %s" % sorted(unknown)[0]
    leaked = _TRIP_FORBIDDEN_KEYS & set(payload)
    if leaked:
        return "payload carries forbidden field: %s" % sorted(leaked)[0]
    return None
