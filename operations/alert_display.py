"""Display-only rules for the chart-alert register (design §10, step (d)).

Read-only, by construction: this module never orders, never settles
an alert, never recomputes an outcome, never touches an account and
never writes anywhere. It turns stored alert records + stored venue
windows + live reads into what the register shows: the NEW/FINISHED
groups, the live expiry countdown, the five display-time readiness
conditions, and the chart price lines. Every function is pure, so the
same rules are testable here and mirrored in the dashboard's
``src/lib/alertDisplay.ts`` — one rule, two renderings, no second
source of truth for what "ready" means.

Readiness (design §10.4) is a display-time answer to "can I still
enter this recommendation now?". It is never stored, and losing a
condition never cancels the measurement: the alert stays ``open``
and its chart outcome is still measured by the outcome job.
Conditions 1-3 are computable from the stored window bars + the
client clock. Conditions 4-5 need a per-account live read; when the
alert's account is NOT covered by that read, the condition is
``unknown`` and the overall readiness is ``unknown`` — never guessed,
never shown "ready", never blocked as "not ready" (decided
2026-12-08).

Condition 3 (not invalidated) is read from the bars as a candle
CLOSE beyond the stop after issue — that is the invalidation text
itself (design §1: "close of a candle beyond the stop"). It is
deliberately not the outcome rule (wick touch, design §3): the
outcome measures what the market filled; invalidation is the
recommendation's own kill-switch, and it speaks in closes.
"""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from operations.mirror import OPEN_ALERT_STATUSES, SETTLED_ALERT_STATUSES

# The register's groups (design §10.1): NEW is still live, FINISHED
# is settled by the outcome job. A record whose status is neither is
# corrupt for display — it belongs to no group and is dropped, never
# guessed into one.
NEW_GROUP_STATUSES = OPEN_ALERT_STATUSES
FINISHED_GROUP_STATUSES = SETTLED_ALERT_STATUSES

# Readiness condition states. "unknown" is a first-class answer: the
# layer shows غير معروف rather than inventing a pass or a fail.
CONDITION_PASS = "pass"
CONDITION_FAIL = "fail"
CONDITION_UNKNOWN = "unknown"

READINESS_READY = "ready"
READINESS_NOT_READY = "not_ready"
READINESS_UNKNOWN = "unknown"

# Readiness condition codes (design §10.4, in order).
READINESS_CONDITIONS = (
    "entry_untouched",
    "expiry_alive",
    "not_invalidated",
    "risk_lines_green",
    "no_open_position",
)


def parse_iso_utc(text: Any) -> Optional[float]:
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


def _epoch(value: Any) -> Optional[float]:
    """An epoch number, or None when the value is not one."""
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out


def group_alerts(entries: Sequence[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """Split register entries into the NEW and FINISHED groups (§10.1).

    ``entries`` are mirror register entries (each with a ``payload``
    holding the alert record). NEW is ``open``/``entered``, newest
    issued first. FINISHED is the settled statuses, newest settled
    first (by the outcome's ``decided_at`` -- or the revocation's
    ``revoked_at`` for a revoked record -- falling back to
    ``issued_at`` when a settled record carries no decision stamp).
    Entries whose status is neither are dropped — never guessed into
    a group. The input is never mutated, and no record's status is
    ever changed here: grouping is a read, not a settlement.
    """
    new: List[Dict[str, Any]] = []
    finished: List[Dict[str, Any]] = []
    for entry in entries or []:
        payload = entry.get("payload") if isinstance(entry, dict) else None
        if not isinstance(payload, dict):
            continue
        status = str(payload.get("status") or "")
        if status in NEW_GROUP_STATUSES:
            new.append(entry)
        elif status in FINISHED_GROUP_STATUSES:
            finished.append(entry)
        # Any other status belongs to no group: dropped, never guessed.
    def _issued(entry: Dict[str, Any]) -> float:
        payload = entry.get("payload") or {}
        parsed = parse_iso_utc(payload.get("issued_at"))
        return parsed if parsed is not None else 0.0

    def _decided(entry: Dict[str, Any]) -> float:
        payload = entry.get("payload") or {}
        outcome = payload.get("outcome")
        decided = None
        if isinstance(outcome, dict):
            decided = parse_iso_utc(outcome.get("decided_at"))
        if decided is None:
            revocation = payload.get("revocation")
            if isinstance(revocation, dict):
                decided = parse_iso_utc(revocation.get("revoked_at"))
        if decided is None:
            decided = _issued(entry)
        return decided

    new.sort(key=_issued, reverse=True)
    finished.sort(key=_decided, reverse=True)
    return {"new": new, "finished": finished}


def format_countdown(expires_at: Any, now: float) -> Dict[str, Any]:
    """The live expiry countdown for a card (§10.2).

    ``expires_at`` is an epoch number (or ISO text). Returns
    ``{"text": ..., "expired": bool}`` — "2h 14m" above an hour,
    "14m 32s" above a minute, "32s" below it, "expired" at or past
    expiry. An unparseable expiry is "unknown", never a guessed
    countdown.
    """
    if isinstance(expires_at, str):
        expires = parse_iso_utc(expires_at)
    else:
        expires = _epoch(expires_at)
    if expires is None:
        return {"text": "unknown", "expired": False}
    remaining = float(expires) - float(now)
    if remaining <= 0:
        return {"text": "expired", "expired": True}
    total = int(remaining)
    hours, rem = divmod(total, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours:
        return {"text": f"{hours}h {minutes:02d}m", "expired": False}
    if minutes:
        return {"text": f"{minutes}m {seconds:02d}s", "expired": False}
    return {"text": f"{seconds}s", "expired": False}


def _bars_after_issue(bars: Sequence[Any], issued: Optional[float]) -> List[Dict[str, Any]]:
    """Bars opened after the alert was issued, as plain dicts."""
    out: List[Dict[str, Any]] = []
    for raw in bars or []:
        if isinstance(raw, dict):
            bar = raw
        else:
            bar = {
                "time": getattr(raw, "time", None),
                "open": getattr(raw, "open", None),
                "high": getattr(raw, "high", None),
                "low": getattr(raw, "low", None),
                "close": getattr(raw, "close", None),
            }
        when = _epoch(bar.get("time"))
        if when is None:
            continue
        if issued is not None and when <= issued:
            continue
        try:
            out.append({
                "time": when,
                "open": float(bar["open"]),
                "high": float(bar["high"]),
                "low": float(bar["low"]),
                "close": float(bar["close"]),
            })
        except (KeyError, TypeError, ValueError):
            continue
    return out


def compute_display_readiness(
        alert: Dict[str, Any], bars: Sequence[Any], *,
        now: float, account_covered: bool,
        risk_breaches: Optional[int] = None,
        position_open: Optional[bool] = None) -> Dict[str, Any]:
    """The five live readiness conditions (design §10.4), at display time.

    ``bars`` are the stored window bars (dicts or VenueBars with
    time/open/high/low/close); only bars opened after ``issued_at``
    count. ``account_covered`` says whether the alert's account was
    found by the per-account live read; ``risk_breaches`` is the
    caller risk state's breach count (None when that read was not
    live); ``position_open`` says whether an open position on the
    alert's symbol exists in that account (None when unknown).

    Returns ``{"conditions": {code: "pass" | "fail" | "unknown", ...},
    "overall": ..., "reasons": {code: named_reason}}`` where every
    unknown condition carries a named reason code (never a bare
    unknown the reader cannot act on). The overall is
    ``unknown`` when any condition is unknown, ``not_ready`` when any
    is failed, ``ready`` only when all five pass. Losing a condition
    never cancels the measurement — the caller keeps the alert open
    and the outcome job still measures it.
    """
    issued = parse_iso_utc(alert.get("issued_at"))
    expires = parse_iso_utc(alert.get("expires_at"))
    after = _bars_after_issue(bars, issued)

    # 1. The entry range has not been touched yet (wick overlap, either
    # direction — the range is the same interval for a long and a short
    # alike, as in step (b)'s compute_readiness).
    entry_range = alert.get("entry_range") or []
    try:
        low, high = float(entry_range[0]), float(entry_range[1])
        range_ok = low < high
    except (TypeError, ValueError, IndexError):
        range_ok = False
    reasons: Dict[str, str] = {}
    if not range_ok:
        entry_state = CONDITION_UNKNOWN
        reasons["entry_untouched"] = "entry_range_missing"
    elif not after:
        entry_state = CONDITION_UNKNOWN
        reasons["entry_untouched"] = "no_bars_after_issue"
    else:
        touched = any(
            bar["low"] <= high and bar["high"] >= low for bar in after)
        entry_state = CONDITION_FAIL if touched else CONDITION_PASS

    # 2. Expiry is still alive.
    if expires is None:
        expiry_state = CONDITION_UNKNOWN
        reasons["expiry_alive"] = "expiry_missing"
    else:
        expiry_state = CONDITION_FAIL if float(now) >= expires else CONDITION_PASS

    # 3. The stop and targets are still valid — not invalidated. The
    # invalidation text (§1) is a candle CLOSE beyond the stop.
    try:
        stop = float(alert.get("stop_loss"))
        stop_ok = True
    except (TypeError, ValueError):
        stop_ok = False
    direction = str(alert.get("direction") or "")
    if not stop_ok or direction not in ("long", "short"):
        invalidated_state = CONDITION_UNKNOWN
        reasons["not_invalidated"] = "stop_or_direction_missing"
    elif not after:
        invalidated_state = CONDITION_UNKNOWN
        reasons["not_invalidated"] = "no_bars_after_issue"
    else:
        if direction == "long":
            closed_beyond = any(bar["close"] <= stop for bar in after)
        else:
            closed_beyond = any(bar["close"] >= stop for bar in after)
        invalidated_state = CONDITION_FAIL if closed_beyond else CONDITION_PASS

    # 4. The risk lines are green. No per-account live daily-loss read
    # exists in the dashboard API, so the input is the caller risk
    # state: a breach there is a real risk-line failure on the device
    # the account trades on, and failing is the conservative direction.
    # An uncovered account never shows green on a device-wide read.
    if not account_covered:
        risk_state = CONDITION_UNKNOWN
        reasons["risk_lines_green"] = "account_not_covered_by_live_read"
    elif risk_breaches is None:
        risk_state = CONDITION_UNKNOWN
        reasons["risk_lines_green"] = "risk_read_unavailable"
    else:
        risk_state = CONDITION_FAIL if risk_breaches > 0 else CONDITION_PASS

    # 5. No open position on the same symbol in the same account.
    if not account_covered:
        position_state = CONDITION_UNKNOWN
        reasons["no_open_position"] = "account_not_covered_by_live_read"
    elif position_open is None:
        position_state = CONDITION_UNKNOWN
        reasons["no_open_position"] = "position_read_unavailable"
    else:
        position_state = CONDITION_FAIL if position_open else CONDITION_PASS

    conditions = {
        "entry_untouched": entry_state,
        "expiry_alive": expiry_state,
        "not_invalidated": invalidated_state,
        "risk_lines_green": risk_state,
        "no_open_position": position_state,
    }
    values = list(conditions.values())
    if CONDITION_UNKNOWN in values:
        overall = READINESS_UNKNOWN
    elif CONDITION_FAIL in values:
        overall = READINESS_NOT_READY
    else:
        overall = READINESS_READY
    return {"conditions": conditions, "overall": overall,
            "reasons": reasons}


def alert_chart_lines(alert: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The alert's price lines for its window chart (design §1).

    Entry range as two dashed neutral lines (a zone, not one line),
    the stop as a solid red line, TP1 dashed green (moves the stop to
    breakeven) and TP2 solid green. Pure descriptors — the renderer
    maps ``style``/``kind`` to colours; nothing here draws, orders,
    or measures.
    """
    entry_range = alert.get("entry_range") or []
    try:
        low, high = float(entry_range[0]), float(entry_range[1])
        if not low < high:
            return []
    except (TypeError, ValueError, IndexError):
        return []
    try:
        lines = [
            {"price": low, "kind": "entry_low", "style": "dashed",
             "title": "entry low"},
            {"price": high, "kind": "entry_high", "style": "dashed",
             "title": "entry high"},
            {"price": float(alert["stop_loss"]), "kind": "stop_loss",
             "style": "solid", "title": "SL"},
            {"price": float(alert["take_profit_1"]),
             "kind": "take_profit_1", "style": "dashed", "title": "TP1"},
            {"price": float(alert["take_profit_2"]),
             "kind": "take_profit_2", "style": "solid", "title": "TP2"},
        ]
    except (KeyError, TypeError, ValueError):
        return []
    return lines


def is_alert_for_chart(alert: Dict[str, Any], symbol: str,
                       timeframe: str) -> bool:
    """An alert lives on its own symbol and timeframe only (§1).

    An AUDUSD M1 alert never shows on an XAUUSD chart or an M15
    frame — showing it there would measure it on candles its
    recommendation was never built on. Absence is honesty here.
    """
    return (
        str(alert.get("symbol") or "").strip().upper()
        == str(symbol or "").strip().upper()
        and str(alert.get("timeframe") or "").strip().upper()
        == str(timeframe or "").strip().upper()
    )


def entry_bar_epoch(alert: Dict[str, Any]) -> Optional[float]:
    """The signal bar's epoch time, or None when it is unparseable."""
    return parse_iso_utc(alert.get("entry_bar_time"))
