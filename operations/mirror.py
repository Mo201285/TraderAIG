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
                        served_from: str = "mt5-cache") -> Dict[str, Any]:
    """Package one venue window for display (design §3.2b).

    ``candles`` is the worker's ``/worker/candles`` output: the venue
    MT5 bars, already served from the worker's cache. No second MT5
    attach happens anywhere in this path.
    """
    collected = time.time() if collected_at is None else float(collected_at)
    symbol = _canonical_symbol(symbol)
    timeframe = _canonical_timeframe(timeframe)
    bars = [_bar_to_dict(bar) for bar in (candles or [])]
    step = _TIMEFRAME_SECONDS.get(timeframe, 900)
    payload: Dict[str, Any] = {
        "schema": MIRROR_SCHEMA,
        "kind": "venue-candles",
        "source": "device",
        "published_by": published_by,
        "collected_at": collected,
        "content_hash": "",
        "symbol": symbol,
        "timeframe": timeframe,
        "venue": "mt5",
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
    if payload.get("venue") != "mt5":
        return "venue must be mt5"
    symbol = _canonical_symbol(payload.get("symbol") or "")
    if not symbol:
        return "symbol is required"
    timeframe = _canonical_timeframe(payload.get("timeframe") or "")
    if timeframe not in _TIMEFRAME_SECONDS:
        return f"unsupported timeframe: {timeframe}"
    bars = payload.get("bars")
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
