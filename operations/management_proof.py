"""Management proof-of-fire: every management path counts its fires.

Integration-design step 3 (joint m6): a silent management path is a
failure the loop cannot see -- TP2 and the time-stop fired zero times
on 3-5 Dec 2026 and nobody wrote a line about it, so the loop only
learned of the silence three days later, in a review. Each management
path therefore gets a counter, reviewed daily: did it fire at least
once when its condition held?

Four counters, fires vs opportunities, per day per management type
and per strategy (integration-design §3.1, §5 m6; scope adopted by
the user 2026-12-08: TP2, time-stop, breakeven, PLUS stop-loss hit;
registry step_down is explicitly out of scope -- a monthly governance
demotion, a different loop):

* tp2 -- opportunity: the manager first sees the TP2 price condition
  true for a position. Fire: the partial close executed (or observed
  already done after a restart).
* time_stop -- opportunity: the manager first sees the position's age
  reach `time_stop_seconds`. Fire: the time-stop close executed (or
  observed). A position with no `time_stop_seconds` in its attribution
  has NO opportunity; it is recorded once as an observation
  ("not_configured") -- the Dec-5 shape, where old decision records
  lacked the field entirely.
* breakeven -- opportunity: the manager first sees price >= 1R in
  favour. Fire: the stop moved to entry (or observed already there).
* stop_loss_hit -- fire: an exit deal whose VENUE close reason is SL
  (4) or SO (6). Derived at read time from the durable deals table,
  not recorded by the manager: the venue itself says why the deal
  closed, so no second write path can disagree with it. Opportunity
  (denominator): all exit-kind deals that day. The reader splits each
  hit by the fires recorded for that position BEFORE the hit, so
  learning can tell a stop hit after TP2 fired from a stop hit with
  nothing fired.

Recording only: this module never changes a decision, a threshold, or
a cap. Every record call is fail-closed (never raises into the trading
path); a failed durable write keeps the event in memory and is loud
(log + counter + bus event) at the `CanonicalState` seam, exactly like
the veto writer (`risk/veto_record.py`).

The day is a UTC calendar day, matching the daily DSPy review's own
convention ("trading day ... (UTC)") and the watches.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from core.logging import get_logger

log = get_logger("management_proof")

# ---------------------------------------------------------------------------
# Vocabulary
# ---------------------------------------------------------------------------

#: MT5 ENUM_DEAL_REASON codes (MetaTrader5 API), verified against the
#: published enumeration and empirically against fill prices/quantities
#: on 2026-12-23 (close-measurement-and-clock-audit-2026-12-23.md §0):
#: 0 CLIENT (terminal), 1 MOBILE, 2 WEB, 3 EXPERT, 4 SL, 5 TP,
#: 6 SO (stop-out), 7 ROLLOVER, 8 VMARGIN, 9 SPLIT. The venue's own
#: reason is the only ground truth for why a deal closed; a close
#: price near the stop is inference, not evidence.
MT5_DEAL_CLOSE_REASONS = {
    0: "client",
    1: "mobile",
    2: "web",
    3: "expert",
    4: "sl",
    5: "tp",
    6: "so",
    7: "rollover",
    8: "vmargin",
    9: "split",
}

#: The WRONG map this module shipped until the 2026-12-23 fix. Rows
#: ingested before the fix was deployed carry these inverted labels
#: and a NULL ``close_reason_raw``; rows ingested after it carry the
#: correct label AND the raw code. ``close_reason_raw`` presence is
#: therefore the era discriminator -- the same stored string means
#: different things on either side of the deploy, and no reader may
#: interpret a stored label without checking the raw code first.
#: Historical rows are NOT relabelled by the fix (that is a separate
#: governance decision); readers translate them through
#: ``interpret_stored_close_reason`` instead.
LEGACY_MT5_DEAL_CLOSE_REASONS = {
    0: "expert",
    1: "manual",
    2: "sl",
    3: "tp",
    4: "so",
    5: "rollover",
    6: "vmargin",
    7: "split",
}

#: Legacy stored label -> what it actually meant (inverse of the
#: wrong map, then through the correct one). Legacy raw 8/9 mapped
#: to None and were stored NULL, so they have no legacy label.
LEGACY_CLOSE_REASON_MEANING = {
    legacy_label: MT5_DEAL_CLOSE_REASONS[raw]
    for raw, legacy_label in LEGACY_MT5_DEAL_CLOSE_REASONS.items()
}

#: Close reasons that count as a stop-loss hit, in CORRECT vocabulary:
#: the stop fired (SL=4) or the broker stopped the position out (SO=6).
STOP_HIT_REASONS = ("sl", "so")
STOP_HIT_RAW_REASONS = (4, 6)

#: Exit-kind deals: legs that close (some of) a position. "inout"
#: closes the old position while opening the reverse one.
EXIT_DEAL_KINDS = ("exit", "out_by", "inout")

#: A fire counts as fired only with one of these outcomes. "failed"
#: (the broker refused the action) and "skipped_..." are attempts the
#: loop must see as MISSES with a reason, not as fires.
FIRED_OUTCOMES = ("ok", "observed")

#: Strategy label for events/deals that name no strategy. Unattributed
#: is a real value here, never a guessed strategy.
UNATTRIBUTED = "unattributed"


class ManagementAction(str, Enum):
    """The four counted management paths (user-adopted scope)."""

    TP2 = "tp2"
    TIME_STOP = "time_stop"
    BREAKEVEN = "breakeven"
    STOP_LOSS_HIT = "stop_loss_hit"

    @classmethod
    def coerce(cls, value: Any) -> Optional["ManagementAction"]:
        """Map any value onto a member; unknown/blank -> None."""
        raw = str(value or "").strip().lower()
        if not raw:
            return None
        try:
            return cls(raw)
        except ValueError:
            return None


class ProofKind(str, Enum):
    """What one proof event is: a condition held, an action fired, or
    a measurement note (a position with no time-stop configured)."""

    OPPORTUNITY = "opportunity"
    FIRE = "fire"
    OBSERVATION = "observation"


#: The fields a complete proof event always carries. `None` is a real
#: value here (an event with no strategy at record time), never a
#: missing key.
PROOF_EVENT_FIELDS = (
    "event_id", "account_id", "symbol", "strategy_id", "position_id",
    "action", "kind", "recorded_at", "detail",
)

#: The three manager-observed actions (stop-loss hit is derived from
#: deals at read time, never recorded by the manager).
MANAGER_ACTIONS = (
    ManagementAction.TP2.value,
    ManagementAction.TIME_STOP.value,
    ManagementAction.BREAKEVEN.value,
)


def deal_close_reason_raw(reason: Any) -> Optional[int]:
    """The venue's raw ENUM_DEAL_REASON code, or None if unreported.

    Stored beside the label (``close_reason_raw``) so a future map
    error is detectable from the row itself instead of silently
    inverting every reading, which is exactly what happened before
    2026-12-23.
    """
    if reason is None or reason == "" or isinstance(reason, bool):
        return None
    try:
        return int(reason)
    except (TypeError, ValueError):
        return None


def deal_close_reason(reason: Any) -> Optional[str]:
    """Map an MT5 deal `reason` onto its close-reason code.

    Returns None when the deal carries no reason (a test double, or a
    venue that does not report one) -- the durable row stays NULL and
    the reader reports the close as "unknown", never as a guessed
    reason. A reported code outside the known enumeration is kept
    and named ``unknown_<n>``: dropped, it would read as "no reason
    reported"; guessed, it would be a fabricated classification.
    """
    raw = deal_close_reason_raw(reason)
    if raw is None:
        return None
    return MT5_DEAL_CLOSE_REASONS.get(raw, f"unknown_{raw}")


def interpret_stored_close_reason(deal: Dict[str, Any]) -> Optional[str]:
    """A stored deal row's close reason in CORRECT vocabulary.

    Era discriminator is ``close_reason_raw``: present means the row
    was ingested after the 2026-12-23 map fix and its label is
    already correct (the raw code is authoritative either way);
    absent with a label means a pre-fix row whose label is inverted
    and must be translated through ``LEGACY_CLOSE_REASON_MEANING``.
    Absent label and absent raw stays None (unknown, never guessed).
    This translates at read time only -- stored rows are not
    rewritten; relabelling history is a separate decision.
    """
    raw = deal_close_reason_raw(deal.get("close_reason_raw"))
    if raw is not None:
        return MT5_DEAL_CLOSE_REASONS.get(raw, f"unknown_{raw}")
    label = str(deal.get("close_reason") or "").strip().lower()
    if not label:
        return None
    return LEGACY_CLOSE_REASON_MEANING.get(label, label)


def is_stop_hit(deal: Dict[str, Any]) -> bool:
    """True when the venue closed this exit at the stop (SL or SO),
    in either labelling era. Pre-fix rows stored SL as "so" and SO
    as "vmargin", so the old ("sl", "so") label check counted SL
    hits by accident and missed true stop-outs; raw-aware reading
    counts both eras correctly."""
    return interpret_stored_close_reason(deal) in STOP_HIT_REASONS


# ---------------------------------------------------------------------------
# Event construction + fail-closed recording
# ---------------------------------------------------------------------------


def _json_safe(detail: Any) -> Dict[str, Any]:
    """Coerce a detail payload to JSON-safe plain data.

    Non-scalar values become their string form rather than raising;
    the event is measurement, and a detail that cannot be stored must
    not block the trading path.
    """
    if not isinstance(detail, dict):
        return {}
    out: Dict[str, Any] = {}
    for key, value in detail.items():
        if value is None or isinstance(value, (bool, int, float, str)):
            out[str(key)] = value
        elif isinstance(value, (list, tuple)):
            out[str(key)] = [v if isinstance(v, (bool, int, float, str))
                             or v is None else str(v) for v in value]
        else:
            out[str(key)] = str(value)
    try:
        json.dumps(out)
    except (TypeError, ValueError):
        return {k: (v if isinstance(v, (bool, int, float, str))
                    or v is None else str(v)) for k, v in out.items()}
    return out


def proof_event_id(*, account_id: str, action: str, kind: str,
                   position_id: str) -> str:
    """Deterministic event id: one (position, action, kind) fires once.

    The account is part of the id because MT5 tickets are per-terminal;
    two accounts on different servers can share a ticket number.
    """
    return (f"{account_id or ''}:{action}:{kind}:{position_id}")


def build_proof_event(*, account_id: str = "",
                      symbol: str = "",
                      strategy_id: Optional[str] = None,
                      position_id: str = "",
                      action: Any = "",
                      kind: Any = ProofKind.FIRE.value,
                      detail: Optional[Dict[str, Any]] = None,
                      recorded_at: Optional[float] = None) -> Dict[str, Any]:
    """Build one complete proof event. No field is ever left blank.

    A value that does not exist at record time stays an explicit
    ``None`` (a position with no strategy in its attribution), never
    a fabricated value and never a silent omission.
    """
    action_value = (ManagementAction.coerce(action).value
                    if ManagementAction.coerce(action) is not None
                    else str(action or ""))
    kind_value = (str(kind or ProofKind.FIRE.value).strip().lower()
                  or ProofKind.FIRE.value)
    return {
        "event_id": proof_event_id(
            account_id=str(account_id or ""), action=action_value,
            kind=kind_value, position_id=str(position_id or "")),
        "account_id": str(account_id or ""),
        "symbol": str(symbol or ""),
        "strategy_id": (str(strategy_id).strip() if strategy_id else None),
        "position_id": str(position_id or ""),
        "action": action_value,
        "kind": kind_value,
        "recorded_at": (float(recorded_at) if recorded_at is not None
                        else time.time()),
        "detail": _json_safe(detail),
    }


def record_proof_event(state: Any, *, account_id: str = "",
                       symbol: str = "", strategy_id: Optional[str] = None,
                       position_id: str = "", action: Any = "",
                       kind: Any = ProofKind.FIRE.value,
                       detail: Optional[Dict[str, Any]] = None,
                       recorded_at: Optional[float] = None
                       ) -> Optional[Dict[str, Any]]:
    """Record one proof event through `state.record_management_event`.

    The single funnel every recording site calls. Fail-closed: any
    failure (no recorder on the state, a storage error, a bad value)
    is logged and swallowed -- the trading decision that triggered
    the recording proceeds unchanged. Returns the built event, or
    None only when even building it failed.
    """
    try:
        event = build_proof_event(
            account_id=account_id, symbol=symbol, strategy_id=strategy_id,
            position_id=position_id, action=action, kind=kind,
            detail=detail, recorded_at=recorded_at)
    except Exception:  # noqa: BLE001 - recording must never raise
        log.exception("proof event could not be built")
        return None
    try:
        recorder = getattr(state, "record_management_event", None)
        if recorder is None:
            log.warning("proof event has nowhere to go: state carries "
                        "no record_management_event "
                        f"({event['event_id']})")
            return event
        recorder(event)
    except Exception:  # noqa: BLE001 - recording must never raise
        log.exception("proof event could not be recorded "
                      f"({event['event_id']})")
    return event


# ---------------------------------------------------------------------------
# Day aggregation (pure: events + deals in, counters out)
# ---------------------------------------------------------------------------


def utc_day_bounds(date_str: str) -> Any:
    """(start, end) epoch bounds of one UTC calendar day, YYYY-MM-DD."""
    day = datetime.strptime(date_str, "%Y-%m-%d").replace(
        tzinfo=timezone.utc)
    return (day.timestamp(), (day + timedelta(days=1)).timestamp())


def previous_utc_day(today: Optional[datetime] = None) -> str:
    """YYYY-MM-DD of the previous UTC day (the day the morning review
    covers)."""
    now = today or datetime.now(timezone.utc)
    return (now.date() - timedelta(days=1)).isoformat()


def _in_window(ts: Any, day_start: float, day_end: float) -> bool:
    try:
        value = float(ts)
    except (TypeError, ValueError):
        return False
    return day_start <= value < day_end


def _fired_outcome(event: Dict[str, Any]) -> bool:
    return str((event.get("detail") or {}).get("outcome") or "") in FIRED_OUTCOMES


def _action_counter(events: List[Dict[str, Any]], action: str) -> Dict[str, Any]:
    """Fires vs opportunities for one manager action, one day."""
    opportunities = {
        str(e.get("position_id") or "")
        for e in events
        if e.get("action") == action and e.get("kind") == ProofKind.OPPORTUNITY.value
        and str(e.get("position_id") or "")
    }
    fired = {
        str(e.get("position_id") or "")
        for e in events
        if e.get("action") == action and e.get("kind") == ProofKind.FIRE.value
        and _fired_outcome(e) and str(e.get("position_id") or "")
    }
    missed = sorted(opportunities - fired)
    extra = sorted(fired - opportunities)
    total = len(opportunities)
    return {
        "opportunities": total,
        "fires": len(fired),
        "missed": len(missed),
        "missed_positions": missed,
        "fires_without_opportunity": len(extra),
        "fire_rate": (len(fired) / total) if total else None,
    }


def _stop_hit_split(events: List[Dict[str, Any]],
                    deals: List[Dict[str, Any]],
                    day_start: float, day_end: float) -> Dict[str, Any]:
    """Stop-loss hits among the day's exit deals, split by prior fires."""
    exits = [
        d for d in deals
        if str(d.get("deal_kind") or "").lower() in EXIT_DEAL_KINDS
        and _in_window(d.get("executed_at"), day_start, day_end)
    ]
    # Era-aware: pre-fix rows carry inverted labels and no raw code,
    # post-fix rows carry both. interpret/is_stop_hit translate the
    # legacy era at read time; stored rows are never rewritten here.
    unknown = [d for d in exits
               if interpret_stored_close_reason(d) is None]
    hits = [d for d in exits if is_stop_hit(d)]
    fires_by_position: Dict[str, List[Dict[str, Any]]] = {}
    for event in events:
        if event.get("kind") != ProofKind.FIRE.value or not _fired_outcome(event):
            continue
        fires_by_position.setdefault(
            str(event.get("position_id") or ""), []).append(event)
    after_tp2 = after_breakeven = after_time_stop = nothing_fired = 0
    hits_detail: List[Dict[str, Any]] = []
    for deal in hits:
        position_ref = str(deal.get("venue_position_ref") or "")
        executed_at = deal.get("executed_at")
        try:
            executed_at = float(executed_at) if executed_at is not None else None
        except (TypeError, ValueError):
            executed_at = None
        prior = [
            e for e in fires_by_position.get(position_ref, [])
            if executed_at is None
            or float(e.get("recorded_at") or 0.0) <= executed_at
        ]
        prior_actions = {str(e.get("action") or "") for e in prior}
        if ManagementAction.TP2.value in prior_actions:
            after_tp2 += 1
        if ManagementAction.BREAKEVEN.value in prior_actions:
            after_breakeven += 1
        if ManagementAction.TIME_STOP.value in prior_actions:
            after_time_stop += 1
        if not prior_actions:
            nothing_fired += 1
        hits_detail.append({
            "position_id": position_ref,
            "symbol": str(deal.get("symbol") or ""),
            "strategy_id": str(deal.get("strategy_id") or "") or None,
            "executed_at": executed_at,
            # Corrected vocabulary in both eras; the stored label and
            # raw code ride along so the translation stays auditable.
            "close_reason": interpret_stored_close_reason(deal) or "",
            "close_reason_stored": str(deal.get("close_reason") or ""),
            "close_reason_raw": deal_close_reason_raw(
                deal.get("close_reason_raw")),
            "prior_fires": sorted(prior_actions),
        })
    total_exits = len(exits)
    return {
        "exits": total_exits,
        "hits": len(hits),
        "hit_rate": (len(hits) / total_exits) if total_exits else None,
        "after_tp2": after_tp2,
        "after_breakeven": after_breakeven,
        "after_time_stop": after_time_stop,
        "nothing_fired": nothing_fired,
        "unknown_reason": len(unknown),
        "hits_detail": hits_detail,
    }


def _by_strategy(events: List[Dict[str, Any]],
                 stop_hits: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Per-strategy rollup: the same four counters, grouped."""
    strategies: Dict[str, Dict[str, Any]] = {}
    for action in MANAGER_ACTIONS:
        for event in events:
            if event.get("action") != action:
                continue
            sid = str(event.get("strategy_id") or "") or UNATTRIBUTED
            bucket = strategies.setdefault(sid, {
                "tp2": {"opportunities": 0, "fires": 0, "missed": 0},
                "time_stop": {"opportunities": 0, "fires": 0, "missed": 0},
                "breakeven": {"opportunities": 0, "fires": 0, "missed": 0},
                "stop_hits": 0,
            })
            position = str(event.get("position_id") or "")
            if not position:
                continue
            if event.get("kind") == ProofKind.OPPORTUNITY.value:
                bucket[action].setdefault("_opp", set()).add(position)
            elif (event.get("kind") == ProofKind.FIRE.value
                    and _fired_outcome(event)):
                bucket[action].setdefault("_fired", set()).add(position)
    for hit in stop_hits:
        sid = str(hit.get("strategy_id") or "") or UNATTRIBUTED
        bucket = strategies.setdefault(sid, {
            "tp2": {"opportunities": 0, "fires": 0, "missed": 0},
            "time_stop": {"opportunities": 0, "fires": 0, "missed": 0},
            "breakeven": {"opportunities": 0, "fires": 0, "missed": 0},
            "stop_hits": 0,
        })
        bucket["stop_hits"] += 1
    for bucket in strategies.values():
        for action in MANAGER_ACTIONS:
            counter = bucket[action]
            opp = counter.pop("_opp", set())
            fired = counter.pop("_fired", set())
            counter["opportunities"] = len(opp)
            counter["fires"] = len(fired)
            counter["missed"] = len(opp - fired)
    return strategies


def aggregate_day(events: List[Dict[str, Any]],
                  deals: List[Dict[str, Any]], *,
                  day_start: float, day_end: float) -> Dict[str, Any]:
    """Aggregate one UTC day of proof events + deals into counters.

    `events` are proof-event dicts (any source); `deals` are durable
    deal dicts (any source). Both are filtered to the day window by
    their own timestamps. A deal with no `executed_at` cannot be
    placed in a day and is excluded, never assigned to a day it may
    not belong to.
    """
    day_events = [
        e for e in (events or [])
        if _in_window(e.get("recorded_at"), day_start, day_end)
    ]
    actions = {
        action: _action_counter(day_events, action)
        for action in MANAGER_ACTIONS
    }
    no_time_stop = sorted({
        str(e.get("position_id") or "")
        for e in day_events
        if e.get("action") == ManagementAction.TIME_STOP.value
        and e.get("kind") == ProofKind.OBSERVATION.value
        and (e.get("detail") or {}).get("configured") is False
        and str(e.get("position_id") or "")
    })
    stop = _stop_hit_split(day_events, deals or [], day_start, day_end)
    return {
        "day_start": day_start,
        "day_end": day_end,
        "events_counted": len(day_events),
        "actions": actions,
        "no_time_stop_positions": no_time_stop,
        "stop_loss_hit": stop,
        "by_strategy": _by_strategy(day_events, stop["hits_detail"]),
    }


# ---------------------------------------------------------------------------
# Markdown rendering (the section the daily review pastes in)
# ---------------------------------------------------------------------------


def _rate(rate: Optional[float]) -> str:
    return f"{rate * 100:.0f}%" if rate is not None else "—"


def _positions(ids: List[str]) -> str:
    return ", ".join(f"`{pid}`" for pid in ids) if ids else "—"


_ACTION_LABELS = {
    "tp2": "TP2 partial",
    "time_stop": "Time-stop",
    "breakeven": "Breakeven move",
}


def render_markdown(agg: Dict[str, Any], *, date_label: str,
                    account_label: str = "") -> str:
    """Render the proof-of-fire section for one day, in English (the
    daily review's language). An empty day renders an honest empty
    state, never a fabricated zero that looks like measured silence.
    """
    title = f"## Management proof-of-fire — {date_label} (UTC)"
    if account_label:
        title += f" — account {account_label}"
    lines = [title, ""]
    actions = agg.get("actions") or {}
    if not agg.get("events_counted") and not (agg.get("stop_loss_hit") or {}).get("exits"):
        lines.append("No management opportunities, fires, or exit deals "
                     "recorded on this day — nothing to count, not a "
                     "measured zero.")
        return "\n".join(lines)
    lines.append("| Management path | Opportunities | Fired | Missed | Fire rate |")
    lines.append("|---|---|---|---|---|")
    for action in MANAGER_ACTIONS:
        counter = actions.get(action) or {}
        lines.append(
            f"| {_ACTION_LABELS[action]} | {counter.get('opportunities', 0)} "
            f"| {counter.get('fires', 0)} | {counter.get('missed', 0)} "
            f"| {_rate(counter.get('fire_rate'))} |")
    lines.append("")
    for action in MANAGER_ACTIONS:
        counter = actions.get(action) or {}
        missed = counter.get("missed_positions") or []
        if missed:
            lines.append(
                f"Missed {_ACTION_LABELS[action]}: "
                f"{len(missed)} position(s) — {_positions(missed)}.")
        extra = counter.get("fires_without_opportunity") or 0
        if extra:
            lines.append(
                f"{_ACTION_LABELS[action]}: {extra} fire(s) with no "
                "same-day opportunity recorded (condition met the "
                "previous day).")
    no_ts = agg.get("no_time_stop_positions") or []
    lines.append(
        f"Positions with no time-stop configured: {len(no_ts)}"
        + (f" — {_positions(no_ts)}." if no_ts else "."))
    stop = agg.get("stop_loss_hit") or {}
    lines.append(
        f"Stop-loss hits: {stop.get('hits', 0)} of {stop.get('exits', 0)} "
        f"exits ({_rate(stop.get('hit_rate'))}). After TP2: "
        f"{stop.get('after_tp2', 0)}; after breakeven: "
        f"{stop.get('after_breakeven', 0)}; after time-stop: "
        f"{stop.get('after_time_stop', 0)}; nothing fired before: "
        f"{stop.get('nothing_fired', 0)}.")
    unknown = stop.get("unknown_reason") or 0
    if unknown:
        lines.append(
            f"Unknown close reason: {unknown} exit(s) — deals ingested "
            "before close_reason capture, classified as neither hit nor "
            "not-hit.")
    by_strategy = agg.get("by_strategy") or {}
    if by_strategy:
        lines.append("")
        lines.append("### By strategy")
        lines.append("")
        lines.append("| Strategy | TP2 (opp/fired) | Time-stop (opp/fired) "
                     "| Breakeven (opp/fired) | Stop hits |")
        lines.append("|---|---|---|---|---|")
        for sid in sorted(by_strategy):
            bucket = by_strategy[sid]
            lines.append(
                f"| `{sid}` | {bucket['tp2']['opportunities']}/"
                f"{bucket['tp2']['fires']} | "
                f"{bucket['time_stop']['opportunities']}/"
                f"{bucket['time_stop']['fires']} | "
                f"{bucket['breakeven']['opportunities']}/"
                f"{bucket['breakeven']['fires']} | "
                f"{bucket['stop_hits']} |")
    return "\n".join(lines)
