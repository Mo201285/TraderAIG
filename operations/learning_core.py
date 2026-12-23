"""Shared learning core — one durable evidence + lesson store for the loop.

Integration-design step 5 (design §1/§3.2/§5 joint م1, §6 step 5):
the loop's learning joint. Every account's measured evidence — growth
ledger rows (step 4), management proof-of-fire counters (step 3),
veto/refusal rows (step 1), exit deals and round trips — is aggregated
here into a live ledger per strategy per regime, and the lessons the
daily review and the weekly verdict draw from it are recorded here in
the sprint-ledger shape (day, what happened, lesson in testable form,
what changed, pending decision + owner).

This core is NOT the research Evidence Plane
(`research/evidence_plane.py`): that plane stores external evidence
(papers, GitHub, macro prints) on a trust ladder. It is NOT the lab's
learning proposals (`research/strategy_lab/learning_proposals.py`):
those are in-memory OOS draft specs. This is the LIVE evidence
ledger — per strategy per regime, from live trades, vetoes and
management fires, attributable to its account.

PROPOSE ONLY. Learning proposes, governance alone decides (design §7,
charter §3 principle 2). This module records evidence and proposed
lessons; it never promotes or demotes a strategy, never changes a
threshold, cap, guard or management rule, and never touches trading
logic. There is deliberately no `apply_*`, `promote_*`, `demote_*`
or `set_threshold` function here: a lesson carries
``status="proposed"`` and ``requires_governance=True``, and the only
status change the core records is the bookkeeping that governance
itself acted (`record_lesson_status`).

Honesty rules, same as steps 1–4: a field the evidence does not
establish is None and is listed in `unknown`, never a guessed zero.
Trips are not independent signals (122 December trips ≈ 28 signals),
so `independent_signals` stays None and sample adequacy is never
claimed from a trip count. A regime is recorded only when a label is
supplied — the regime map on venue candles is the weekly verdict's
derivation (step 6 owns the signal-source migration); the core never
derives a regime itself. `bar_source` is "cloud" today (verified
2026-12-06: December signals come from Twelve Data/Binance, not the
venue) and "venue" after step 6.
"""
from __future__ import annotations

import hashlib
import logging
import time
from enum import Enum
from typing import Any, Dict, Iterable, List, Optional, Sequence

from operations.management_proof import (
    EXIT_DEAL_KINDS,
    UNATTRIBUTED,
    interpret_stored_close_reason,
    ManagementAction,
    aggregate_day as aggregate_proof_day,
    previous_utc_day,
    utc_day_bounds,
)

logger = logging.getLogger("operations.learning_core")

__all__ = [
    "BAR_SOURCE_CLOUD",
    "BAR_SOURCE_VENUE",
    "DEFAULT_BAR_SOURCE",
    "MIN_INDEPENDENT_SIGNALS",
    "LessonStatus",
    "aggregate_day_evidence",
    "build_lesson",
    "coerce_bar_source",
    "lesson_id_for",
    "previous_utc_day",
    "record_evidence_day",
    "record_lesson",
    "record_lesson_status",
    "render_markdown",
    "rollup_by_management",
    "rollup_window",
    "utc_day_bounds",
]

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

#: Bar provenance. "cloud" is the verified fact today (signals from
#: Twelve Data/Binance, 2026-12-06); "venue" is the step-6 target.
BAR_SOURCE_CLOUD = "cloud"
BAR_SOURCE_VENUE = "venue"
BAR_SOURCES = (BAR_SOURCE_CLOUD, BAR_SOURCE_VENUE)
DEFAULT_BAR_SOURCE = BAR_SOURCE_CLOUD

#: Design §4: EV > 0 and PF > 1 on >= 20 independent signals before a
#: strategy is judged. Trips are not signals, so this bar is checked
#: against `independent_signals`, never against a trip count.
MIN_INDEPENDENT_SIGNALS = 20

#: Money epsilon, same as the growth ledger: |net| at or below this
#: is a breakeven, not a win or a loss.
MONEY_EPSILON = 0.005

#: Lesson sources: who recorded the lesson. The daily DSPy review and
#: the weekly regime-split verdict are the loop's readers; "sprint"
#: is the 14-day sprint ledger's seed lessons.
#: "recommendation_outcome" is the recommendations step-5 proposal
#: source: drafts built from measured recommendation outcomes, always
#: status "proposed" until governance moves them.
#: "alpha_decay" is the institutional-balance decay monitor source:
#: descriptive live-vs-documented EV checks, proposed only, never
#: an automatic demotion.
LESSON_SOURCES = ("daily_review", "weekly_verdict", "sprint",
                  "manual", "recommendation_outcome", "alpha_decay")


class LessonStatus(str, Enum):
    """A lesson's standing. Only governance moves a lesson out of
    "proposed" — the core records the move, it never makes it."""

    PROPOSED = "proposed"
    WATCHING = "watching"  # documented "watch another week", with review_by
    ACTED = "acted"  # governance changed something because of it
    REJECTED = "rejected"  # governance judged it wrong / not actionable

    @classmethod
    def from_value(cls, value: Any) -> "LessonStatus":
        """Strict: blank -> PROPOSED; anything else unknown -> ValueError.

        A lesson is a deliberate governance record, not a measurement
        arriving from a dozen code paths — a mistyped status must be
        loud, not silently coerced (contrast `VetoReasonCode.coerce`).
        """
        raw = str(value or "").strip().lower()
        if not raw:
            return cls.PROPOSED
        try:
            return cls(raw)
        except ValueError:
            raise ValueError(
                f"unknown lesson status {value!r}; expected one of "
                f"{[m.value for m in cls]}") from None


#: The fields a complete evidence row always carries. `None` is a real
#: value here (a field with no measurement), never a missing key.
EVIDENCE_FIELDS = (
    "account_id", "strategy_id", "regime", "day", "bar_source",
    "trips", "wins", "losses", "breakevens", "net_pnl",
    "gross_win", "gross_loss", "profit_factor", "ev_per_trip_usd",
    "ev_per_trip_r", "independent_signals",
    "vetoes_total", "vetoes_by_reason",
    "tp2_opportunities", "tp2_fires", "tp2_missed", "tp2_fire_rate",
    "time_stop_opportunities", "time_stop_fires", "time_stop_missed",
    "time_stop_fire_rate",
    "breakeven_opportunities", "breakeven_fires", "breakeven_missed",
    "breakeven_fire_rate",
    "stop_hits", "stop_hits_after_tp2", "stop_hits_after_breakeven",
    "stop_hits_after_time_stop", "stop_hits_nothing_fired",
    "stop_hit_rate", "unknown_reason_exits",
    "equity_end", "trailing_dd_pct", "target_progress_pct",
    "feed_health_pct", "evaluator_coverage_pct",
    "symbols", "unknown", "source", "computed_at",
)

#: The fields a complete lesson always carries. `None` is a real value
#: here (no change yet, no pending decision), never a missing key.
#: A lesson with no `what_changed` stays incomplete per the sprint
#: rule until it is filled — by a change, or by a documented
#: "watch another week" decision (status "watching" + `review_by`).
LESSON_FIELDS = (
    "lesson_id", "day", "account_id", "strategy_id", "regime",
    "statement", "evidence_refs", "what_changed", "pending_decision",
    "owner", "review_by", "status", "source", "decided_by",
    "decided_at", "recorded_at", "requires_governance",
)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def coerce_bar_source(value: Any) -> str:
    """Coerce a bar-source label; unknown values are refused loudly.

    The core must never silently label cloud evidence as venue
    evidence (or the reverse): the whole point of the provenance
    field is that step 6 can be audited.
    """
    raw = str(value or "").strip().lower()
    if raw in BAR_SOURCES:
        return raw
    raise ValueError(
        f"unknown bar_source {value!r}; expected one of {list(BAR_SOURCES)}")


def _clean_regime(value: Any) -> Optional[str]:
    """A regime label, verbatim, or None when no label was supplied.

    The vocabulary is the lab's `{trend}/{volatility}` (e.g.
    "bearish/high") and the weekly verdict's labels, accepted as
    given. The core is not the regime authority, so it never
    validates the vocabulary and never invents a label.
    """
    raw = str(value or "").strip()
    return raw or None


def _clean_strategy(value: Any) -> Optional[str]:
    raw = str(value or "").strip()
    return raw or None


def _opt_float(value: Any) -> Optional[float]:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if number != number:  # NaN is not a measurement
        return None
    return number


def _opt_int(value: Any) -> Optional[int]:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _in_window(ts: Any, day_start: float, day_end: float) -> bool:
    """True when a timestamp falls inside [day_start, day_end).

    A timestamp that is missing or unparseable cannot be placed in a
    day and is excluded, never assigned to a day it may not belong to.
    """
    try:
        stamp = float(ts) if ts is not None else None
    except (TypeError, ValueError):
        return False
    return stamp is not None and day_start <= stamp < day_end


def _round2(value: Optional[float]) -> Optional[float]:
    return round(value, 2) if value is not None else None


def _round4(value: Optional[float]) -> Optional[float]:
    return round(value, 4) if value is not None else None


# ---------------------------------------------------------------------------
# Lessons (the sprint-ledger shape, durable)
# ---------------------------------------------------------------------------


def lesson_id_for(*, day: str, statement: str,
                  strategy_id: Optional[str] = None,
                  regime: Optional[str] = None) -> str:
    """Deterministic lesson id: the same lesson recorded twice is
    the same row, never a duplicate (the repository upserts by id)."""
    digest = hashlib.sha256(
        "|".join((str(day or ""), strategy_id or "", regime or "",
                  str(statement or "").strip())).encode("utf-8")
    ).hexdigest()[:12]
    return f"lesson-{digest}"


def build_lesson(*, day: str, statement: str,
                 strategy_id: Optional[str] = None,
                 regime: Optional[str] = None,
                 account_id: str = "",
                 evidence_refs: Optional[Dict[str, Any]] = None,
                 pending_decision: Optional[str] = None,
                 owner: str = "",
                 review_by: Optional[str] = None,
                 source: str = "daily_review",
                 recorded_at: Optional[float] = None,
                 lesson_id: Optional[str] = None) -> Dict[str, Any]:
    """Build one complete lesson. No field is ever left blank.

    `statement` must be a testable lesson ("X happens when Y"), never
    an empty string: a lesson with nothing to say is not a lesson.
    `account_id` "" means the lesson generalises across accounts
    (the shared ledger); a per-account lesson names its account.
    `status` is always "proposed" at build time — only governance
    moves it, via `record_lesson_status`.
    """
    text = str(statement or "").strip()
    if not text:
        raise ValueError("a lesson needs a non-empty statement")
    if str(source or "").strip() not in LESSON_SOURCES:
        raise ValueError(
            f"unknown lesson source {source!r}; expected one of "
            f"{list(LESSON_SOURCES)}")
    sid = _clean_strategy(strategy_id)
    label = _clean_regime(regime)
    return {
        "lesson_id": (
            lesson_id
            or lesson_id_for(day=day, statement=text,
                             strategy_id=sid, regime=label)),
        "day": str(day or ""),
        "account_id": str(account_id or ""),
        "strategy_id": sid,
        "regime": label,
        "statement": text,
        "evidence_refs": dict(evidence_refs or {}),
        "what_changed": None,
        "pending_decision": (
            str(pending_decision).strip() if pending_decision else None),
        "owner": str(owner or "").strip(),
        "review_by": (
            str(review_by).strip() if review_by else None),
        "status": LessonStatus.PROPOSED.value,
        "source": str(source or "daily_review").strip(),
        "decided_by": None,
        "decided_at": None,
        "recorded_at": (
            float(recorded_at) if recorded_at is not None
            else time.time()),
        # A lesson is a proposal until governance says otherwise.
        # There is no code path in this module that acts on one.
        "requires_governance": True,
    }


def record_lesson(state: Any, *, day: str, statement: str,
                  strategy_id: Optional[str] = None,
                  regime: Optional[str] = None,
                  account_id: str = "",
                  evidence_refs: Optional[Dict[str, Any]] = None,
                  pending_decision: Optional[str] = None,
                  owner: str = "",
                  review_by: Optional[str] = None,
                  source: str = "daily_review") -> Dict[str, Any]:
    """Record one lesson through `state.record_learning_lesson`.

    The single funnel the daily review / weekly verdict calls. The
    fail-closed seam lives in `core.state` (same rule as vetoes and
    proof events): the lesson stays in memory either way, a storage
    failure is loud (error log + bus event + counter), and nothing
    here ever raises into the caller's path.
    """
    lesson = build_lesson(
        day=day, statement=statement, strategy_id=strategy_id,
        regime=regime, account_id=account_id,
        evidence_refs=evidence_refs, pending_decision=pending_decision,
        owner=owner, review_by=review_by, source=source)
    state.record_learning_lesson(lesson)
    return lesson


def record_lesson_status(session: Any, lesson_id: str, status: Any, *,
                         what_changed: Optional[str] = None,
                         decided_by: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Record governance's verdict on a lesson. Bookkeeping only.

    This changes the lesson's `status` (and, when given, what the
    verdict changed and who decided it) — it does NOT perform the
    change the lesson proposes. Applying a lesson (a promotion, a
    threshold move, a management change) is a governance action
    taken outside this module, by the user alone.
    """
    from persistence.repositories import LearningLessonRepository

    wanted = LessonStatus.from_value(status)
    repo = LearningLessonRepository(session)
    lesson = repo.get(str(lesson_id or ""))
    if lesson is None:
        return None
    lesson["status"] = wanted.value
    if what_changed is not None:
        lesson["what_changed"] = str(what_changed).strip() or None
    if decided_by is not None:
        lesson["decided_by"] = str(decided_by).strip() or None
    lesson["decided_at"] = time.time()
    repo.save(lesson)
    return lesson


# ---------------------------------------------------------------------------
# Evidence aggregation: one row per (account, strategy, regime, day)
# ---------------------------------------------------------------------------


def _empty_counters() -> Dict[str, Any]:
    return {
        "trips": 0, "wins": 0, "losses": 0, "breakevens": 0,
        "net_pnl": 0.0, "gross_win": 0.0, "gross_loss": 0.0,
    }


def _empty_fire_block() -> Dict[str, Any]:
    return {"opportunities": 0, "fires": 0, "missed": 0,
            "fire_rate": None}


def _rate(fires: int, opportunities: int) -> Optional[float]:
    """A fire rate is a measurement only when there was something to
    fire on. 0 opportunities -> None, never 0.0 and never 1.0."""
    if opportunities <= 0:
        return None
    return round(fires / opportunities, 4)


def _profit_factor(gross_win: float, gross_loss: float) -> Optional[float]:
    """PF is undefined without losses. Gross loss 0 with wins ->
    None (a ratio over zero is not "infinite"), never an invented
    number."""
    if gross_loss <= 0:
        return None
    return round(gross_win / gross_loss, 4)


def aggregate_day_evidence(
        *, day: str, day_start: float, day_end: float,
        ledger_rows: Iterable[Dict[str, Any]],
        proof_events: Iterable[Dict[str, Any]],
        vetoes: Iterable[Dict[str, Any]],
        deals: Iterable[Dict[str, Any]],
        round_trips: Iterable[Dict[str, Any]],
        regime: Optional[str] = None,
        bar_source: str = DEFAULT_BAR_SOURCE) -> List[Dict[str, Any]]:
    """Aggregate one day's measured evidence into per-strategy rows.

    Inputs are the stores steps 1–4 already built, passed in by the
    caller (the CLI reads them; a review reader may pass in-memory
    lists — this function touches no database and never writes):
    * `ledger_rows`: per-account growth ledger rows for the day
      (step 4) — the account-level context (equity, trailing DD,
      target progress) each strategy row carries.
    * `proof_events` + `deals`: management proof-of-fire counters
      (step 3, `aggregate_day`) — per-strategy opportunities, fires,
      stop-hit split, unknown-reason exits.
    * `vetoes`: veto/refusal rows for the day (step 1,
      `RiskVetoRepository.list_for_day`).
    * `round_trips`: closed round trips in the day
      (`RoundTripRepository.list_closed_between`) — the per-strategy
      trip evidence.

    One row per (account, strategy, regime, day). Per-account
    evidence stays attributable to its account: the fleet view is
    computed on read by `rollup_window`, never by blending rows.
    A row with zero trips is still a row when the day produced
    vetoes or management evidence for that strategy — absence of
    trades is itself evidence (a blocked strategy, a silent day).
    """
    source = coerce_bar_source(bar_source)
    label = _clean_regime(regime)
    computed_at = time.time()

    ledger_by_account: Dict[str, Dict[str, Any]] = {}
    for row in ledger_rows or []:
        account = str((row or {}).get("account_id") or "")
        ledger_by_account.setdefault(account, row or {})

    events_by_account: Dict[str, List[Dict[str, Any]]] = {}
    for event in proof_events or []:
        account = str((event or {}).get("account_id") or "")
        events_by_account.setdefault(account, []).append(event or {})

    deals_by_account: Dict[str, List[Dict[str, Any]]] = {}
    for deal in deals or []:
        account = str((deal or {}).get("account_id") or "")
        deals_by_account.setdefault(account, []).append(deal or {})

    vetoes_by_account: Dict[str, List[Dict[str, Any]]] = {}
    for veto in vetoes or []:
        if not _in_window((veto or {}).get("recorded_at"),
                          day_start, day_end):
            continue
        account = str((veto or {}).get("account_id") or "")
        vetoes_by_account.setdefault(account, []).append(veto or {})

    trips_by_account: Dict[str, List[Dict[str, Any]]] = {}
    for trip in round_trips or []:
        if not _in_window((trip or {}).get("closed_at"),
                          day_start, day_end):
            continue
        account = str((trip or {}).get("account_id") or "")
        trips_by_account.setdefault(account, []).append(trip or {})

    accounts = sorted(set(ledger_by_account) | set(events_by_account)
                      | set(deals_by_account) | set(vetoes_by_account)
                      | set(trips_by_account))
    rows: List[Dict[str, Any]] = []

    for account in accounts:
        ledger = ledger_by_account.get(account, {})
        proof_agg = aggregate_proof_day(
            events_by_account.get(account, []),
            deals_by_account.get(account, []),
            day_start=day_start, day_end=day_end)
        proof_by_strategy = proof_agg.get("by_strategy", {}) or {}

        trips_by_strategy: Dict[str, Dict[str, Any]] = {}
        for trip in trips_by_account.get(account, []):
            sid = _clean_strategy(trip.get("strategy_id")) or UNATTRIBUTED
            bucket = trips_by_strategy.setdefault(sid, _empty_counters())
            net = _opt_float(trip.get("net_pnl"))
            bucket["trips"] += 1
            if net is None:
                # A closed trip with no measured net is counted, not
                # scored — its P&L is unknown, not zero.
                continue
            bucket["net_pnl"] += net
            if net > MONEY_EPSILON:
                bucket["wins"] += 1
                bucket["gross_win"] += net
            elif net < -MONEY_EPSILON:
                bucket["losses"] += 1
                bucket["gross_loss"] += -net
            else:
                bucket["breakevens"] += 1

        vetoes_by_strategy: Dict[str, Dict[str, Any]] = {}
        for veto in vetoes_by_account.get(account, []):
            sid = _clean_strategy(veto.get("strategy_id")) or UNATTRIBUTED
            bucket = vetoes_by_strategy.setdefault(
                sid, {"total": 0, "by_reason": {}})
            bucket["total"] += 1
            reason = str(veto.get("reason_code") or "").strip() or "unknown"
            bucket["by_reason"][reason] = (
                bucket["by_reason"].get(reason, 0) + 1)

        strategies = sorted(set(trips_by_strategy) | set(proof_by_strategy)
                            | set(vetoes_by_strategy))

        # Per-strategy exit counts, from the day's exit deals (the
        # same exit filter the proof reader uses). These give the
        # per-strategy stop-hit rate its denominator (exits with a
        # known reason) and the unknown-reason exit count — neither
        # exists in the per-strategy proof bucket, which carries only
        # the three action counters and a stop-hit count.
        exits_by_strategy: Dict[str, Dict[str, int]] = {}
        for deal in deals_by_account.get(account, []):
            if str(deal.get("deal_kind") or "").lower() \
                    not in EXIT_DEAL_KINDS:
                continue
            if not _in_window(deal.get("executed_at"),
                              day_start, day_end):
                continue
            exit_sid = _clean_strategy(deal.get("strategy_id")) or UNATTRIBUTED
            exit_bucket = exits_by_strategy.setdefault(
                exit_sid, {"total": 0, "unknown_reason": 0})
            exit_bucket["total"] += 1
            # Era-aware: a legacy inverted label and a reported
            # unknown_<n> code are both known-reported reasons;
            # only no label and no raw code is unknown.
            if interpret_stored_close_reason(deal) is None:
                exit_bucket["unknown_reason"] += 1

        for sid in strategies:
            trip = trips_by_strategy.get(sid, _empty_counters())
            veto = vetoes_by_strategy.get(sid, {"total": 0,
                                                "by_reason": {}})
            proof = proof_by_strategy.get(sid, {})

            fires: Dict[str, Dict[str, Any]] = {}
            for action in ("tp2", "time_stop", "breakeven"):
                block = proof.get(action) or {}
                opp = int(block.get("opportunities") or 0)
                fired = int(block.get("fires") or 0)
                fires[action] = {
                    "opportunities": opp, "fires": fired,
                    "missed": int(block.get("missed") or 0),
                    "fire_rate": _rate(fired, opp),
                }

            stop_detail = [
                hit for hit in (
                    proof_agg.get("stop_loss_hit") or {}).get(
                        "hits_detail", []) or []
                if (_clean_strategy(
                    (hit or {}).get("strategy_id")) or UNATTRIBUTED) == sid
            ]
            stop_total = len(stop_detail)
            after_tp2 = sum(
                1 for hit in stop_detail
                if ManagementAction.TP2.value in (hit.get("prior_fires") or []))
            after_breakeven = sum(
                1 for hit in stop_detail
                if ManagementAction.BREAKEVEN.value
                in (hit.get("prior_fires") or []))
            after_time_stop = sum(
                1 for hit in stop_detail
                if ManagementAction.TIME_STOP.value
                in (hit.get("prior_fires") or []))
            nothing_fired = sum(
                1 for hit in stop_detail
                if not (hit.get("prior_fires") or []))
            # A stop-hit rate is a measurement only over exits with a
            # known reason (counted per strategy from the day's exit
            # deals, above); stop hits on unknown-reason exits are
            # counted separately and never folded into the rate.
            exits_for_strategy = exits_by_strategy.get(sid, {})
            known_exits = (exits_for_strategy.get("total", 0)
                           - exits_for_strategy.get("unknown_reason", 0))
            stop_hit_rate = (
                round(stop_total / known_exits, 4)
                if known_exits > 0 else None)

            symbols = sorted({
                str(deal.get("symbol") or "").strip()
                for deal in deals_by_account.get(account, [])
                if str(deal.get("symbol") or "").strip()
                and (_clean_strategy(deal.get("strategy_id"))
                     or UNATTRIBUTED) == sid
            })

            unknown: List[str] = [
                # No counter exists yet for any of these (design §6):
                # trips are not independent signals, the feed-health
                # counter is step 2's follow-up, and evaluator
                # coverage is the evaluator chain's (step 10).
                "independent_signals", "feed_health_pct",
                "evaluator_coverage_pct",
                # Live trips carry no R multiple, so the R-multiple
                # expectancy is unmeasured until the lab binds one.
                "ev_per_trip_r",
            ]
            if label is None:
                unknown.append("regime")
            if account not in ledger_by_account:
                unknown.extend(["equity_end", "trailing_dd_pct",
                                "target_progress_pct"])

            rows.append({
                "account_id": account,
                "strategy_id": sid,
                "regime": label,
                "day": str(day or ""),
                "bar_source": source,
                "trips": trip["trips"],
                "wins": trip["wins"],
                "losses": trip["losses"],
                "breakevens": trip["breakevens"],
                "net_pnl": _round2(trip["net_pnl"]),
                "gross_win": _round2(trip["gross_win"]),
                "gross_loss": _round2(trip["gross_loss"]),
                "profit_factor": _profit_factor(
                    trip["gross_win"], trip["gross_loss"]),
                "ev_per_trip_usd": (
                    _round2(trip["net_pnl"] / trip["trips"])
                    if trip["trips"] > 0 else None),
                "ev_per_trip_r": None,
                "independent_signals": None,
                "vetoes_total": veto["total"],
                "vetoes_by_reason": dict(veto["by_reason"]),
                "tp2_opportunities": fires["tp2"]["opportunities"],
                "tp2_fires": fires["tp2"]["fires"],
                "tp2_missed": fires["tp2"]["missed"],
                "tp2_fire_rate": fires["tp2"]["fire_rate"],
                "time_stop_opportunities": fires["time_stop"]["opportunities"],
                "time_stop_fires": fires["time_stop"]["fires"],
                "time_stop_missed": fires["time_stop"]["missed"],
                "time_stop_fire_rate": fires["time_stop"]["fire_rate"],
                "breakeven_opportunities": fires["breakeven"]["opportunities"],
                "breakeven_fires": fires["breakeven"]["fires"],
                "breakeven_missed": fires["breakeven"]["missed"],
                "breakeven_fire_rate": fires["breakeven"]["fire_rate"],
                "stop_hits": stop_total,
                "stop_hits_after_tp2": after_tp2,
                "stop_hits_after_breakeven": after_breakeven,
                "stop_hits_after_time_stop": after_time_stop,
                "stop_hits_nothing_fired": nothing_fired,
                "stop_hit_rate": stop_hit_rate,
                "unknown_reason_exits": int(
                    exits_by_strategy.get(sid, {}).get("unknown_reason", 0)),
                "equity_end": _opt_float(ledger.get("equity_end")),
                "trailing_dd_pct": _opt_float(
                    ledger.get("trailing_dd_pct")),
                "target_progress_pct": _opt_float(
                    ledger.get("target_progress_pct")),
                "feed_health_pct": None,
                "evaluator_coverage_pct": None,
                "symbols": symbols,
                "unknown": unknown,
                "source": "learning_core",
                "computed_at": computed_at,
            })

    rows.sort(key=lambda row: (row["account_id"], row["strategy_id"],
                               row["regime"] or ""))
    return rows


# ---------------------------------------------------------------------------
# Read-side rollups: fleet and window views, computed on read
# ---------------------------------------------------------------------------


def _rollup_key(row: Dict[str, Any]) -> tuple:
    return (row.get("strategy_id") or UNATTRIBUTED,
            row.get("regime") or None)


def rollup_window(rows: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Roll up stored day rows into per-strategy/per-regime windows.

    Sums are recomputed from the raw totals (PF from gross sums, fire
    rates from summed opportunities/fires) — a rate is never averaged
    across days. The result carries `sample_adequate: None` always:
    adequacy is judged on independent signals, and the core still
    has no signal counter. `per_account` keeps the fleet view
    attributable: the fleet total is a sum, never a blended row.
    """
    grouped: Dict[tuple, Dict[str, Any]] = {}
    for row in rows or []:
        key = _rollup_key(row or {})
        bucket = grouped.setdefault(key, {
            "strategy_id": key[0],
            "regime": key[1],
            "days": set(),
            "accounts": set(),
            "bar_sources": set(),
            "trips": 0, "wins": 0, "losses": 0, "breakevens": 0,
            "net_pnl": 0.0, "gross_win": 0.0, "gross_loss": 0.0,
            "vetoes_total": 0, "vetoes_by_reason": {},
            "tp2_opportunities": 0, "tp2_fires": 0, "tp2_missed": 0,
            "time_stop_opportunities": 0, "time_stop_fires": 0,
            "time_stop_missed": 0,
            "breakeven_opportunities": 0, "breakeven_fires": 0,
            "breakeven_missed": 0,
            "stop_hits": 0, "stop_hits_after_tp2": 0,
            "stop_hits_after_breakeven": 0,
            "stop_hits_after_time_stop": 0,
            "stop_hits_nothing_fired": 0,
            "unknown_reason_exits": 0,
            "per_account": {},
        })
        bucket["days"].add(row.get("day") or "")
        bucket["accounts"].add(row.get("account_id") or "")
        bucket["bar_sources"].add(row.get("bar_source") or "")
        for field in ("trips", "wins", "losses", "breakevens",
                      "vetoes_total", "tp2_opportunities", "tp2_fires",
                      "tp2_missed", "time_stop_opportunities",
                      "time_stop_fires", "time_stop_missed",
                      "breakeven_opportunities", "breakeven_fires",
                      "breakeven_missed", "stop_hits",
                      "stop_hits_after_tp2", "stop_hits_after_breakeven",
                      "stop_hits_after_time_stop",
                      "stop_hits_nothing_fired", "unknown_reason_exits"):
            bucket[field] += int(row.get(field) or 0)
        for field in ("net_pnl", "gross_win", "gross_loss"):
            bucket[field] += float(row.get(field) or 0.0)
        for reason, count in (row.get("vetoes_by_reason") or {}).items():
            bucket["vetoes_by_reason"][reason] = (
                bucket["vetoes_by_reason"].get(reason, 0) + int(count))
        per_account = bucket["per_account"].setdefault(
            row.get("account_id") or "", {
                "trips": 0, "net_pnl": 0.0, "gross_win": 0.0,
                "gross_loss": 0.0})
        per_account["trips"] += int(row.get("trips") or 0)
        per_account["net_pnl"] += float(row.get("net_pnl") or 0.0)
        per_account["gross_win"] += float(row.get("gross_win") or 0.0)
        per_account["gross_loss"] += float(row.get("gross_loss") or 0.0)

    out: List[Dict[str, Any]] = []
    for key in sorted(grouped, key=lambda k: (k[0], k[1] or "")):
        bucket = grouped[key]
        for account, account_bucket in bucket["per_account"].items():
            account_bucket["net_pnl"] = _round2(
                account_bucket["net_pnl"])
            account_bucket["profit_factor"] = _profit_factor(
                account_bucket["gross_win"], account_bucket["gross_loss"])
            account_bucket.pop("gross_win")
            account_bucket.pop("gross_loss")
        out.append({
            "strategy_id": key[0],
            "regime": key[1],
            "days_covered": sorted(day for day in bucket["days"] if day),
            "accounts": sorted(bucket["accounts"]),
            "bar_sources": sorted(bucket["bar_sources"]),
            "trips": bucket["trips"],
            "wins": bucket["wins"],
            "losses": bucket["losses"],
            "breakevens": bucket["breakevens"],
            "net_pnl": _round2(bucket["net_pnl"]),
            "profit_factor": _profit_factor(
                bucket["gross_win"], bucket["gross_loss"]),
            "ev_per_trip_usd": (
                _round2(bucket["net_pnl"] / bucket["trips"])
                if bucket["trips"] > 0 else None),
            "ev_per_trip_r": None,
            # Trips are not independent signals: the core cannot
            # certify a sample as adequate, whatever the trip count.
            "independent_signals": None,
            "sample_adequate": None,
            "vetoes_total": bucket["vetoes_total"],
            "vetoes_by_reason": dict(bucket["vetoes_by_reason"]),
            "tp2_opportunities": bucket["tp2_opportunities"],
            "tp2_fires": bucket["tp2_fires"],
            "tp2_missed": bucket["tp2_missed"],
            "tp2_fire_rate": _rate(bucket["tp2_fires"],
                                   bucket["tp2_opportunities"]),
            "time_stop_opportunities": bucket["time_stop_opportunities"],
            "time_stop_fires": bucket["time_stop_fires"],
            "time_stop_missed": bucket["time_stop_missed"],
            "time_stop_fire_rate": _rate(
                bucket["time_stop_fires"],
                bucket["time_stop_opportunities"]),
            "breakeven_opportunities": bucket["breakeven_opportunities"],
            "breakeven_fires": bucket["breakeven_fires"],
            "breakeven_missed": bucket["breakeven_missed"],
            "breakeven_fire_rate": _rate(
                bucket["breakeven_fires"],
                bucket["breakeven_opportunities"]),
            "stop_hits": bucket["stop_hits"],
            "stop_hits_after_tp2": bucket["stop_hits_after_tp2"],
            "stop_hits_after_breakeven": bucket["stop_hits_after_breakeven"],
            "stop_hits_after_time_stop": bucket["stop_hits_after_time_stop"],
            "stop_hits_nothing_fired": bucket["stop_hits_nothing_fired"],
            "unknown_reason_exits": bucket["unknown_reason_exits"],
            "per_account": bucket["per_account"],
            "unknown": ["independent_signals", "feed_health_pct",
                        "evaluator_coverage_pct", "ev_per_trip_r"],
            "source": "learning_core",
        })
    return out


def rollup_by_management(rows: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """Roll stored rows up by management action (TP2 / time-stop /
    breakeven) across strategies — the daily review's "did management
    fire" view, and the counter-evidence for the design §3.1 event
    flow (stop hits split by which management fired before them)."""
    totals: Dict[str, Any] = {
        "trips": 0, "stop_hits": 0, "stop_hits_after_tp2": 0,
        "stop_hits_after_breakeven": 0, "stop_hits_after_time_stop": 0,
        "stop_hits_nothing_fired": 0, "unknown_reason_exits": 0,
        "strategies": set(), "accounts": set(),
    }
    for action in ("tp2", "time_stop", "breakeven"):
        totals[action] = {"opportunities": 0, "fires": 0, "missed": 0}
    for row in rows or []:
        totals["trips"] += int(row.get("trips") or 0)
        totals["strategies"].add(row.get("strategy_id") or UNATTRIBUTED)
        totals["accounts"].add(row.get("account_id") or "")
        for field in ("stop_hits", "stop_hits_after_tp2",
                      "stop_hits_after_breakeven",
                      "stop_hits_after_time_stop",
                      "stop_hits_nothing_fired",
                      "unknown_reason_exits"):
            totals[field] += int(row.get(field) or 0)
        for action in ("tp2", "time_stop", "breakeven"):
            block = totals[action]
            block["opportunities"] += int(
                row.get(f"{action}_opportunities") or 0)
            block["fires"] += int(row.get(f"{action}_fires") or 0)
            block["missed"] += int(row.get(f"{action}_missed") or 0)
    for action in ("tp2", "time_stop", "breakeven"):
        block = totals[action]
        block["fire_rate"] = _rate(block["fires"],
                                   block["opportunities"])
    totals["strategies"] = sorted(totals["strategies"])
    totals["accounts"] = sorted(totals["accounts"])
    return totals


# ---------------------------------------------------------------------------
# Fail-closed writes + the review reader
# ---------------------------------------------------------------------------


def record_evidence_day(row: Dict[str, Any], *, session: Any = None) -> bool:
    """Store one aggregated evidence row. Fail-closed: a storage
    failure is logged and returns False; it never raises into the
    trading path (same rule as vetoes, proof events and ledger rows).
    """
    from persistence.repositories import LearningEvidenceRepository

    try:
        LearningEvidenceRepository(session).save_day(dict(row))
        return True
    except Exception:  # noqa: BLE001 - fail-closed by design
        logger.exception(
            "learning core: failed to store evidence row "
            "%s/%s/%s",
            row.get("account_id"), row.get("strategy_id"),
            row.get("day"))
        return False


def _fmt_pct(value: Optional[float]) -> str:
    return f"{value * 100:.1f}%" if value is not None else "—"


def _fmt_money(value: Optional[float]) -> str:
    return f"${value:,.2f}" if value is not None else "—"


def _fmt_number(value: Optional[float]) -> str:
    return f"{value:.2f}" if value is not None else "—"


def _fmt_rate(value: Optional[float]) -> str:
    return _fmt_pct(value) if value is not None else "n/a"


def render_markdown(rows: Sequence[Dict[str, Any]],
                    lessons: Sequence[Dict[str, Any]],
                    *, title: str) -> str:
    """Render the learning-core section the daily review pastes.

    `rows` are day rows (from `aggregate_day_evidence` or the store)
    or window rollups from `rollup_window` — both carry the same
    trip/veto/fire fields. Honest empty state when there is nothing:
    "no evidence recorded" means nothing was measured, never a
    measured zero. The section proposes; it never recommends an
    action — lessons are listed as proposed, for governance to judge.
    """
    lines = [f"## {title}", ""]
    if not rows:
        lines.append("No learning evidence recorded for this period — "
                     "nothing was measured, not a measured zero.")
        lines.append("")
    else:
        sources = sorted({str(row.get("bar_source") or "") for row in rows
                          if row.get("bar_source")})
        lines.append(
            f"Evidence from {len(rows)} row(s); bar source: "
            f"{', '.join(sources) or 'unknown'} "
            f"(cloud = Twelve Data/Binance, venue = step 6). "
            "Trips are not independent signals — sample adequacy is "
            "not claimed from a trip count.")
        lines.append("")
        lines.append("| Strategy | Regime | Acct | Trips | Net | PF | "
                     "EV/trip | Vetoes | TP2 | TS | BE | Stop hits |")
        lines.append("|---|---|---|---:|---:|---:|---:|---:|---:|---:|"
                     "---:|---:|")
        for row in rows:
            # Day rows carry one account_id; window rollups carry the
            # list of accounts they sum over.
            account_label = (
                row.get("account_id")
                or ", ".join(row.get("accounts") or [])
                or "unattributed")
            lines.append(
                f"| {row.get('strategy_id') or UNATTRIBUTED} | "
                f"{row.get('regime') or 'unknown'} | "
                f"{account_label} | "
                f"{row.get('trips') or 0} | "
                f"{_fmt_money(row.get('net_pnl'))} | "
                f"{_fmt_number(row.get('profit_factor'))} | "
                f"{_fmt_money(row.get('ev_per_trip_usd'))} | "
                f"{row.get('vetoes_total') or 0} | "
                f"{_fmt_rate(row.get('tp2_fire_rate'))} | "
                f"{_fmt_rate(row.get('time_stop_fire_rate'))} | "
                f"{_fmt_rate(row.get('breakeven_fire_rate'))} | "
                f"{row.get('stop_hits') or 0} |")
        lines.append("")
        unmeasured = sorted({
            field
            for row in rows
            for field in (row.get("unknown") or [])
        })
        if unmeasured:
            lines.append("Unmeasured in this period: "
                         + ", ".join(unmeasured) + ".")
            lines.append("")

    proposed = [lesson for lesson in lessons
                if (lesson or {}).get("status") == LessonStatus.PROPOSED.value]
    watching = [lesson for lesson in lessons
                if (lesson or {}).get("status") == LessonStatus.WATCHING.value]
    other = [lesson for lesson in lessons
             if (lesson or {}).get("status") not in (
                 LessonStatus.PROPOSED.value, LessonStatus.WATCHING.value)]
    if proposed or watching:
        lines.append("### Proposed lessons (governance decides)")
        lines.append("")
        for lesson in proposed + watching:
            scope = (
                f"{lesson.get('strategy_id') or 'all strategies'}"
                f" / {lesson.get('regime') or 'any regime'}"
                f" / {lesson.get('account_id') or 'all accounts'}")
            pending = lesson.get("pending_decision")
            owner = lesson.get("owner")
            lines.append(f"- [{lesson.get('lesson_id')}] "
                         f"{lesson.get('statement')} "
                         f"({scope}, {lesson.get('day')})")
            if pending:
                lines.append(
                    f"  Pending decision: {pending}"
                    + (f" — owner: {owner}" if owner else ""))
            if lesson.get("review_by"):
                lines.append(f"  Review by: {lesson['review_by']}")
        lines.append("")
    if other:
        lines.append(f"{len(other)} lesson(s) already decided "
                     f"(acted / rejected) — see the lesson store.")
        lines.append("")
    if not proposed and not watching and not other:
        lines.append("No lessons recorded yet.")
        lines.append("")
    return "\n".join(lines)
