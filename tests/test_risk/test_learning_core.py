"""Shared learning core (integration-design step 5).

(a) aggregation: one day's evidence from the step 1-4 stores into
    per-strategy / per-regime / per-account rows (trips, vetoes,
    proof-of-fire counters, stop-hit split, ledger account context);
(b) rollups: window (fleet) and by-management views, computed on
    read, with sample adequacy never claimed from a trip count;
(c) lessons: complete-by-construction, deterministic ids, the
    propose-only boundary, and the fail-closed state seam;
(d) repositories: evidence upsert + reads, lesson save/list/status,
    veto list_for_day;
(e) the markdown section the daily review pastes in, including the
    honest empty state.
"""
from __future__ import annotations

import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import delete

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import operations.learning_core as core_mod  # noqa: E402
from core.state import CanonicalState, state  # noqa: E402
from operations.learning_core import (  # noqa: E402
    EVIDENCE_FIELDS,
    LESSON_FIELDS,
    LessonStatus,
    aggregate_day_evidence,
    build_lesson,
    coerce_bar_source,
    lesson_id_for,
    record_evidence_day,
    record_lesson,
    record_lesson_status,
    render_markdown,
    rollup_by_management,
    rollup_window,
    utc_day_bounds,
)
from operations.management_proof import (  # noqa: E402
    ManagementAction,
    ProofKind,
    build_proof_event,
)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models import VetoRecordDB  # noqa: E402
from persistence.repositories import (  # noqa: E402
    LearningEvidenceRepository,
    LearningLessonRepository,
    RiskVetoRepository,
)

ACCOUNT = "1556265"
ACCOUNT_B = "1848210"
STRATEGY_V3 = "btcusd:ict_liquidity_sweep_reversal:v3"
STRATEGY_V1 = "btcusd:ict_liquidity_sweep_reversal:v1"
DAY = "2026-12-06"
DAY_NEXT = "2026-12-07"


def _uid(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


@pytest.fixture(autouse=True)
def _reset_canonical_state():
    """Hermetic tests: never bleed canonical state into other files
    via the module-global singleton `state`."""
    state.__dict__.clear()
    state.__dict__.update(CanonicalState().__dict__)
    yield
    state.__dict__.clear()
    state.__dict__.update(CanonicalState().__dict__)


def _day_bounds(day=DAY):
    return utc_day_bounds(day)


def _trip(*, trip_id, net, strategy=STRATEGY_V3, at, account=ACCOUNT):
    return {
        "round_trip_id": trip_id, "account_id": account, "symbol": "BTCUSD",
        "strategy_id": strategy, "status": "closed", "net_pnl": net,
        "closed_at": at,
    }


_CORRECT_RAW = {"client": 0, "mobile": 1, "web": 2, "expert": 3,
                "sl": 4, "tp": 5, "so": 6, "rollover": 7,
                "vmargin": 8, "split": 9}


def _exit_deal(*, deal_id, position_ref, reason, at, strategy=STRATEGY_V3,
               account=ACCOUNT, symbol="BTCUSD", raw="auto"):
    if raw == "auto":
        raw = _CORRECT_RAW.get(reason)
    return {
        "deal_id": deal_id, "account_id": account,
        "venue_position_ref": position_ref, "symbol": symbol,
        "deal_kind": "exit", "executed_at": at,
        "close_reason": reason, "close_reason_raw": raw,
        "strategy_id": strategy,
    }


def _event(*, position_id, action, kind, recorded_at,
           strategy_id=STRATEGY_V3, outcome="ok", account_id=ACCOUNT):
    detail = {"outcome": outcome} if kind == "fire" else {}
    return build_proof_event(
        account_id=account_id, symbol="BTCUSD", strategy_id=strategy_id,
        position_id=position_id, action=action, kind=kind, detail=detail,
        recorded_at=recorded_at)


def _veto(*, decision_id, at, strategy=STRATEGY_V3, account=ACCOUNT,
          reason_code="position_cap"):
    return {
        "decision_id": decision_id, "recorded_at": at,
        "account_id": account, "strategy_id": strategy,
        "reason_code": reason_code,
    }


def _ledger_row(*, account=ACCOUNT, day=DAY, equity_end=100500.0,
                trailing_dd_pct=1.2, target_progress_pct=0.5):
    return {
        "account_id": account, "day": day, "equity_end": equity_end,
        "trailing_dd_pct": trailing_dd_pct,
        "target_progress_pct": target_progress_pct,
    }


def _aggregate(**overrides):
    day_start, day_end = _day_bounds()
    kwargs = {
        "day": DAY, "day_start": day_start, "day_end": day_end,
        "ledger_rows": [], "proof_events": [], "vetoes": [],
        "deals": [], "round_trips": [],
    }
    kwargs.update(overrides)
    return aggregate_day_evidence(**kwargs)


def _one_row(rows, strategy=STRATEGY_V3, account=ACCOUNT):
    matches = [r for r in rows
               if r["strategy_id"] == strategy and r["account_id"] == account]
    assert len(matches) == 1, f"expected one row, got {len(matches)}: {rows}"
    return matches[0]


# ---------------------------------------------------------------------------
# (a) aggregation
# ---------------------------------------------------------------------------


def test_basic_day_merges_trips_vetoes_proof_and_ledger():
    day_start, day_end = _day_bounds()
    rows = _aggregate(
        ledger_rows=[_ledger_row()],
        proof_events=[
            _event(position_id="POS-A", action=ManagementAction.TP2.value,
                   kind=ProofKind.OPPORTUNITY.value,
                   recorded_at=day_start + 100),
            _event(position_id="POS-A", action=ManagementAction.TP2.value,
                   kind=ProofKind.FIRE.value, recorded_at=day_start + 200),
            _event(position_id="POS-B",
                   action=ManagementAction.TIME_STOP.value,
                   kind=ProofKind.OPPORTUNITY.value,
                   recorded_at=day_start + 300),
        ],
        vetoes=[_veto(decision_id="d1", at=day_start + 50)],
        round_trips=[
            _trip(trip_id="t1", net=100.0, at=day_start + 400),
            _trip(trip_id="t2", net=-40.0, at=day_start + 500),
        ],
    )
    row = _one_row(rows)
    assert set(row) == set(EVIDENCE_FIELDS)
    assert row["regime"] is None  # no label supplied: unknown, not invented
    assert row["bar_source"] == "cloud"  # the verified fact today
    assert (row["trips"], row["wins"], row["losses"],
            row["breakevens"]) == (2, 1, 1, 0)
    assert row["net_pnl"] == 60.0
    assert (row["gross_win"], row["gross_loss"]) == (100.0, 40.0)
    assert row["profit_factor"] == 2.5
    assert row["ev_per_trip_usd"] == 30.0
    assert row["ev_per_trip_r"] is None
    assert row["independent_signals"] is None
    assert row["vetoes_total"] == 1
    assert row["vetoes_by_reason"] == {"position_cap": 1}
    assert (row["tp2_opportunities"], row["tp2_fires"],
            row["tp2_missed"], row["tp2_fire_rate"]) == (1, 1, 0, 1.0)
    assert (row["time_stop_opportunities"], row["time_stop_fires"],
            row["time_stop_missed"],
            row["time_stop_fire_rate"]) == (1, 0, 1, 0.0)
    assert (row["breakeven_opportunities"], row["breakeven_fires"],
            row["breakeven_missed"],
            row["breakeven_fire_rate"]) == (0, 0, 0, None)
    assert row["stop_hits"] == 0
    assert row["unknown_reason_exits"] == 0
    assert row["equity_end"] == 100500.0
    assert row["trailing_dd_pct"] == 1.2
    assert row["target_progress_pct"] == 0.5
    assert row["feed_health_pct"] is None
    assert row["evaluator_coverage_pct"] is None
    assert row["symbols"] == []
    assert row["unknown"] == ["independent_signals", "feed_health_pct",
                              "evaluator_coverage_pct", "ev_per_trip_r",
                              "regime"]


def test_regime_carried_verbatim_and_venue_bar_source():
    day_start, _ = _day_bounds()
    rows = _aggregate(
        round_trips=[_trip(trip_id="t1", net=10.0, at=day_start + 10)],
        regime="bearish/high", bar_source="venue")
    row = _one_row(rows)
    assert row["regime"] == "bearish/high"
    assert row["bar_source"] == "venue"
    assert "regime" not in row["unknown"]


def test_invalid_bar_source_refused():
    with pytest.raises(ValueError, match="unknown bar_source"):
        coerce_bar_source("twelvedata")
    day_start, _ = _day_bounds()
    with pytest.raises(ValueError, match="unknown bar_source"):
        _aggregate(
            round_trips=[_trip(trip_id="t1", net=10.0, at=day_start + 10)],
            bar_source="twelvedata")


def test_unattributed_bucket_for_strategy_less_evidence():
    day_start, _ = _day_bounds()
    rows = _aggregate(
        vetoes=[_veto(decision_id="d1", at=day_start + 10, strategy=None)],
        round_trips=[_trip(trip_id="t1", net=-5.0, at=day_start + 20,
                           strategy=None)])
    row = _one_row(rows, strategy="unattributed")
    assert row["trips"] == 1
    assert row["vetoes_total"] == 1
    assert row["net_pnl"] == -5.0


def test_zero_trip_strategy_still_gets_a_row():
    day_start, _ = _day_bounds()
    rows = _aggregate(
        vetoes=[_veto(decision_id="d1", at=day_start + 10)])
    row = _one_row(rows)
    assert row["trips"] == 0
    assert row["net_pnl"] == 0.0  # a measured zero: no closed trips
    assert row["profit_factor"] is None
    assert row["ev_per_trip_usd"] is None
    assert row["vetoes_total"] == 1


def test_trip_with_no_measured_net_is_counted_not_scored():
    day_start, _ = _day_bounds()
    rows = _aggregate(
        round_trips=[_trip(trip_id="t1", net=None, at=day_start + 10)])
    row = _one_row(rows)
    assert row["trips"] == 1
    assert (row["wins"], row["losses"], row["breakevens"]) == (0, 0, 0)
    assert row["net_pnl"] == 0.0
    assert row["profit_factor"] is None


def test_accounts_never_blended():
    day_start, _ = _day_bounds()
    rows = _aggregate(
        round_trips=[
            _trip(trip_id="t1", net=100.0, at=day_start + 10),
            _trip(trip_id="t2", net=50.0, at=day_start + 20,
                  account=ACCOUNT_B),
        ])
    assert len(rows) == 2
    assert _one_row(rows, account=ACCOUNT)["net_pnl"] == 100.0
    assert _one_row(rows, account=ACCOUNT_B)["net_pnl"] == 50.0
    rolled = rollup_window(rows)
    assert len(rolled) == 1
    assert rolled[0]["net_pnl"] == 150.0
    assert rolled[0]["per_account"][ACCOUNT]["net_pnl"] == 100.0
    assert rolled[0]["per_account"][ACCOUNT_B]["net_pnl"] == 50.0


def test_stop_hit_split_per_strategy_and_known_exit_rate():
    day_start, _ = _day_bounds()
    rows = _aggregate(
        proof_events=[
            _event(position_id="POS-1", action=ManagementAction.TP2.value,
                   kind=ProofKind.FIRE.value, recorded_at=day_start + 100),
        ],
        deals=[
            # v3: one stop hit after a TP2 fire + one TP exit (known).
            _exit_deal(deal_id="x1", position_ref="POS-1", reason="sl",
                       at=day_start + 200),
            _exit_deal(deal_id="x2", position_ref="POS-3", reason="tp",
                       at=day_start + 300),
            # v1: one stop hit with no prior fire + one unknown exit.
            _exit_deal(deal_id="x3", position_ref="POS-2", reason="sl",
                       at=day_start + 400, strategy=STRATEGY_V1),
            _exit_deal(deal_id="x4", position_ref="POS-4", reason=None,
                       at=day_start + 500, strategy=STRATEGY_V1),
        ],
    )
    v3 = _one_row(rows, strategy=STRATEGY_V3)
    assert v3["stop_hits"] == 1
    assert v3["stop_hits_after_tp2"] == 1
    assert v3["stop_hits_nothing_fired"] == 0
    assert v3["stop_hit_rate"] == 0.5  # 1 hit over 2 known exits
    assert v3["unknown_reason_exits"] == 0
    assert v3["symbols"] == ["BTCUSD"]
    v1 = _one_row(rows, strategy=STRATEGY_V1)
    assert v1["stop_hits"] == 1
    assert v1["stop_hits_after_tp2"] == 0
    assert v1["stop_hits_nothing_fired"] == 1
    assert v1["stop_hit_rate"] == 1.0  # unknown exit excluded from the rate
    assert v1["unknown_reason_exits"] == 1


def test_evidence_outside_the_day_is_ignored():
    day_start, day_end = _day_bounds()
    rows = _aggregate(
        vetoes=[_veto(decision_id="d-old", at=day_start - 3600),
                _veto(decision_id="d-new", at=day_end + 3600)],
        round_trips=[
            _trip(trip_id="t-old", net=999.0, at=day_start - 3600),
            _trip(trip_id="t-new", net=999.0, at=day_end + 3600),
        ],
        proof_events=[
            _event(position_id="POS-OLD",
                   action=ManagementAction.TP2.value,
                   kind=ProofKind.OPPORTUNITY.value,
                   recorded_at=day_start - 3600),
        ],
    )
    assert rows == []


def test_no_ledger_row_means_account_context_unknown():
    day_start, _ = _day_bounds()
    rows = _aggregate(
        round_trips=[_trip(trip_id="t1", net=10.0, at=day_start + 10)])
    row = _one_row(rows)
    assert row["equity_end"] is None
    assert row["trailing_dd_pct"] is None
    assert row["target_progress_pct"] is None
    assert "equity_end" in row["unknown"]
    assert "trailing_dd_pct" in row["unknown"]
    assert "target_progress_pct" in row["unknown"]


# ---------------------------------------------------------------------------
# (b) rollups
# ---------------------------------------------------------------------------


def test_rollup_window_sums_and_recomputes_rates():
    day_start, _ = _day_bounds()
    day2_start, _ = _day_bounds(DAY_NEXT)
    rows = (
        _aggregate(
            round_trips=[
                _trip(trip_id="t1", net=100.0, at=day_start + 10),
                _trip(trip_id="t2", net=-40.0, at=day_start + 20),
            ],
            vetoes=[
                _veto(decision_id="d1", at=day_start + 30,
                      reason_code="position_cap"),
                _veto(decision_id="d2", at=day_start + 40,
                      reason_code="spread_zero"),
            ],
            proof_events=[
                _event(position_id="POS-A",
                       action=ManagementAction.TP2.value,
                       kind=ProofKind.OPPORTUNITY.value,
                       recorded_at=day_start + 50),
                _event(position_id="POS-A",
                       action=ManagementAction.TP2.value,
                       kind=ProofKind.FIRE.value,
                       recorded_at=day_start + 60),
            ],
            regime="bearish/high")
        + _aggregate(
            day=DAY_NEXT, day_start=day2_start,
            day_end=day2_start + 86400,
            round_trips=[
                _trip(trip_id="t3", net=20.0, at=day2_start + 10),
            ],
            vetoes=[
                _veto(decision_id="d3", at=day2_start + 30,
                      reason_code="position_cap"),
            ],
            proof_events=[
                _event(position_id="POS-B",
                       action=ManagementAction.TP2.value,
                       kind=ProofKind.OPPORTUNITY.value,
                       recorded_at=day2_start + 50),
            ],
            regime="bearish/high")
    )
    rolled = rollup_window(rows)
    assert len(rolled) == 1
    window = rolled[0]
    assert window["strategy_id"] == STRATEGY_V3
    assert window["regime"] == "bearish/high"
    assert window["days_covered"] == [DAY, DAY_NEXT]
    assert window["accounts"] == [ACCOUNT]
    assert (window["trips"], window["wins"], window["losses"]) == (3, 2, 1)
    assert window["net_pnl"] == 80.0
    # PF recomputed from gross sums (120/40), never averaged.
    assert window["profit_factor"] == 3.0
    assert window["ev_per_trip_usd"] == 26.67
    assert window["vetoes_total"] == 3
    assert window["vetoes_by_reason"] == {"position_cap": 2,
                                          "spread_zero": 1}
    assert (window["tp2_opportunities"], window["tp2_fires"],
            window["tp2_fire_rate"]) == (2, 1, 0.5)
    # Trips are not independent signals: adequacy is never claimed.
    assert window["independent_signals"] is None
    assert window["sample_adequate"] is None


def test_rollup_window_splits_by_regime():
    day_start, _ = _day_bounds()
    rows = (
        _aggregate(
            round_trips=[_trip(trip_id="t1", net=10.0, at=day_start + 10)],
            regime="bearish/high")
        + _aggregate(
            round_trips=[_trip(trip_id="t2", net=20.0, at=day_start + 20)],
            regime="bullish/low")
    )
    rolled = rollup_window(rows)
    assert len(rolled) == 2
    assert {r["regime"] for r in rolled} == {"bearish/high", "bullish/low"}
    assert {r["net_pnl"] for r in rolled} == {10.0, 20.0}


def test_rollup_by_management():
    day_start, _ = _day_bounds()
    rows = _aggregate(
        round_trips=[_trip(trip_id="t1", net=10.0, at=day_start + 10)],
        proof_events=[
            _event(position_id="POS-A", action=ManagementAction.TP2.value,
                   kind=ProofKind.OPPORTUNITY.value,
                   recorded_at=day_start + 50),
            _event(position_id="POS-A", action=ManagementAction.TP2.value,
                   kind=ProofKind.FIRE.value, recorded_at=day_start + 60),
            _event(position_id="POS-B",
                   action=ManagementAction.TIME_STOP.value,
                   kind=ProofKind.OPPORTUNITY.value,
                   recorded_at=day_start + 70),
        ],
        deals=[
            _exit_deal(deal_id="x1", position_ref="POS-1", reason="sl",
                       at=day_start + 200),
        ],
    )
    totals = rollup_by_management(rows)
    assert totals["trips"] == 1
    assert totals["strategies"] == [STRATEGY_V3]
    assert totals["tp2"] == {"opportunities": 1, "fires": 1, "missed": 0,
                             "fire_rate": 1.0}
    assert totals["time_stop"]["opportunities"] == 1
    assert totals["time_stop"]["fire_rate"] == 0.0
    assert totals["breakeven"]["opportunities"] == 0
    assert totals["breakeven"]["fire_rate"] is None
    assert totals["stop_hits"] == 1
    assert totals["stop_hits_nothing_fired"] == 1


# ---------------------------------------------------------------------------
# (c) lessons + the propose-only boundary + the fail-closed seam
# ---------------------------------------------------------------------------


def test_build_lesson_complete_by_construction():
    lesson = build_lesson(
        day=DAY, statement="TP2 fires on longs but the stop still "
        "hits first when no breakeven fired.",
        strategy_id=STRATEGY_V3, regime="bearish/high",
        account_id=ACCOUNT,
        evidence_refs={"evidence_rows": [f"{ACCOUNT}/{STRATEGY_V3}/{DAY}"]},
        pending_decision="Adopt breakeven-after-TP2?", owner="governance",
        review_by="2026-12-13", source="daily_review")
    assert set(lesson) == set(LESSON_FIELDS)
    assert lesson["status"] == LessonStatus.PROPOSED.value
    assert lesson["requires_governance"] is True
    assert lesson["what_changed"] is None
    assert lesson["decided_by"] is None
    assert lesson["decided_at"] is None
    assert lesson["lesson_id"].startswith("lesson-")


def test_build_lesson_blank_statement_refused():
    with pytest.raises(ValueError, match="non-empty statement"):
        build_lesson(day=DAY, statement="   ")


def test_build_lesson_unknown_source_refused():
    with pytest.raises(ValueError, match="unknown lesson source"):
        build_lesson(day=DAY, statement="Something happened.",
                     source="telegram")


def test_lesson_id_deterministic():
    first = lesson_id_for(day=DAY, statement="Same lesson.",
                          strategy_id=STRATEGY_V3, regime="bearish/high")
    second = lesson_id_for(day=DAY, statement="Same lesson.",
                           strategy_id=STRATEGY_V3, regime="bearish/high")
    other = lesson_id_for(day=DAY, statement="A different lesson.",
                          strategy_id=STRATEGY_V3, regime="bearish/high")
    assert first == second
    assert first != other


def test_lesson_status_values():
    assert LessonStatus.from_value("") == LessonStatus.PROPOSED
    assert LessonStatus.from_value("acted") == LessonStatus.ACTED
    with pytest.raises(ValueError, match="unknown lesson status"):
        LessonStatus.from_value("promoted")


def test_record_lesson_via_state_keeps_it_in_memory():
    lesson = record_lesson(
        state, day=DAY,
        statement="December longs lose when the cloud signal sits "
        "3% above the venue.",
        strategy_id=STRATEGY_V3, regime="bearish/high",
        account_id=ACCOUNT)
    assert lesson in state.risk.learning_lessons
    assert lesson["status"] == "proposed"


def test_record_lesson_fail_closed_when_persist_fails(monkeypatch):
    monkeypatch.setattr(
        CanonicalState, "_persist_learning_lesson",
        staticmethod(lambda lesson: False))
    lesson = record_lesson(
        state, day=DAY, statement="A lesson whose write fails.")
    assert lesson in state.risk.learning_lessons
    assert state.risk.learning_core_persist_failures == 1


def test_propose_only_no_apply_promote_demote_surface():
    names = set(dir(core_mod))
    forbidden = {
        "apply_lesson", "apply_proposal", "promote_strategy",
        "demote_strategy", "set_threshold", "set_cap", "change_guard",
        "enforce_lesson", "act_on_lesson",
    }
    assert not (names & forbidden)
    # Even a lesson that *says* "promote" stays a proposal.
    lesson = build_lesson(day=DAY, statement="Promote v3 to production.",
                          strategy_id=STRATEGY_V3)
    assert lesson["status"] == "proposed"
    assert lesson["requires_governance"] is True


def test_record_lesson_status_updates_and_stamps():
    session = bind_test_session()
    lesson = build_lesson(day=DAY, statement="Watch v3 one more week.",
                          strategy_id=STRATEGY_V3)
    LearningLessonRepository(session).save(lesson)
    updated = record_lesson_status(
        session, lesson["lesson_id"], "acted",
        what_changed="Breakeven-after-TP2 adopted.",
        decided_by="governance")
    assert updated is not None
    assert updated["status"] == "acted"
    assert updated["what_changed"] == "Breakeven-after-TP2 adopted."
    assert updated["decided_by"] == "governance"
    assert updated["decided_at"] is not None
    assert LearningLessonRepository(session).get(
        lesson["lesson_id"])["status"] == "acted"


def test_record_lesson_status_unknown_id_returns_none():
    session = bind_test_session()
    assert record_lesson_status(session, "lesson-nope", "acted") is None


def test_record_lesson_status_unknown_status_refused():
    session = bind_test_session()
    lesson = build_lesson(day=DAY, statement="A lesson.")
    LearningLessonRepository(session).save(lesson)
    with pytest.raises(ValueError, match="unknown lesson status"):
        record_lesson_status(session, lesson["lesson_id"], "promoted")


# ---------------------------------------------------------------------------
# (d) repositories
# ---------------------------------------------------------------------------


def test_evidence_repo_round_trip_upsert_and_reads():
    # A unique day: bind_test_session() shares one in-memory DB
    # across the file, so a repo test must never assert global counts
    # on a day other tests also write (test-isolation skill).
    repo_day = "2026-12-20"
    session = bind_test_session()
    repo = LearningEvidenceRepository(session)
    day_start, day_end = _day_bounds(repo_day)
    rows = _aggregate(
        day=repo_day, day_start=day_start, day_end=day_end,
        round_trips=[_trip(trip_id="t1", net=100.0, at=day_start + 10)],
        regime="bearish/high")
    row = rows[0]
    repo.save_day(row)
    stored = repo.get_day(ACCOUNT, STRATEGY_V3, "bearish/high", repo_day)
    assert stored is not None
    assert stored["net_pnl"] == 100.0
    assert stored["regime"] == "bearish/high"
    assert stored["unknown"] == row["unknown"]
    # Upsert: a re-run rewrites the same row, never duplicates it.
    row["net_pnl"] = 120.0
    repo.save_day(row)
    assert repo.get_day(ACCOUNT, STRATEGY_V3, "bearish/high",
                        repo_day)["net_pnl"] == 120.0
    assert len(repo.list_for_day(repo_day)) == 1
    assert len(repo.list_for_strategy(
        STRATEGY_V3, start_day=repo_day, end_day="2026-12-21")) == 1
    assert len(repo.list_for_window(repo_day, "2026-12-21")) == 1
    assert repo.get_day(ACCOUNT, STRATEGY_V3, "bullish/low",
                        repo_day) is None


def test_evidence_repo_requires_keys():
    session = bind_test_session()
    repo = LearningEvidenceRepository(session)
    with pytest.raises(ValueError, match="needs account_id"):
        repo.save_day({"strategy_id": STRATEGY_V3, "day": DAY})
    with pytest.raises(ValueError, match="needs account_id"):
        repo.save_day({"account_id": ACCOUNT, "day": DAY})
    with pytest.raises(ValueError, match="needs account_id"):
        repo.save_day({"account_id": ACCOUNT, "strategy_id": STRATEGY_V3})


def test_lesson_repo_round_trip_and_list_filters():
    # Unique days (see the evidence test): the shared test DB holds
    # every lesson this file saved, so counts are filtered to the
    # days this test owns, never asserted globally.
    lesson_day = "2026-12-20"
    lesson_day_next = "2026-12-21"
    session = bind_test_session()
    repo = LearningLessonRepository(session)
    first = build_lesson(day=lesson_day, statement="First lesson.",
                         strategy_id=STRATEGY_V3, account_id=ACCOUNT)
    second = build_lesson(day=lesson_day_next, statement="Second lesson.",
                          strategy_id=STRATEGY_V1)
    repo.save(first)
    repo.save(second)
    # Idempotent by lesson_id: re-saving the same lesson is one row.
    repo.save(first)
    mine = [lesson for lesson in repo.list()
            if lesson["day"] in (lesson_day, lesson_day_next)]
    assert len(mine) == 2
    assert repo.get(first["lesson_id"])["statement"] == "First lesson."
    assert repo.get("lesson-nope") is None
    assert len(repo.list(strategy_id=STRATEGY_V3)) >= 1
    assert first["lesson_id"] in {
        lesson["lesson_id"]
        for lesson in repo.list(strategy_id=STRATEGY_V3)}
    assert len([lesson for lesson in repo.list(account_id=ACCOUNT)
                if lesson["day"] == lesson_day]) == 1
    assert len([lesson for lesson in repo.list(account_id="")
                if lesson["day"] == lesson_day_next]) == 1
    assert len([lesson for lesson in repo.list(status="proposed")
                if lesson["day"] in (lesson_day, lesson_day_next)]) == 2
    assert len([lesson for lesson in repo.list(status="acted")
                if lesson["day"] in (lesson_day, lesson_day_next)]) == 0
    updated = repo.update_status(first["lesson_id"], "watching",
                                 decided_by="governance")
    assert updated["status"] == "watching"
    assert updated["requires_governance"] is True  # still needs a verdict
    assert repo.update_status("lesson-nope", "acted") is None


def test_lesson_repo_requires_id_and_statement():
    session = bind_test_session()
    repo = LearningLessonRepository(session)
    with pytest.raises(ValueError, match="needs a lesson_id"):
        repo.save({"statement": "No id."})
    with pytest.raises(ValueError, match="non-empty statement"):
        repo.save({"lesson_id": "lesson-x", "statement": "  "})


def test_veto_repo_list_for_day():
    # A unique day window (see the evidence test): other test files
    # save vetoes into the same shared test DB. The strategy and
    # reason codes are test-only too. And the rows are deleted again
    # in the finally: test_veto_row_completeness counts vetoes per
    # (strategy, reason) globally, so any row left behind would
    # break its counts (test-isolation skill: restore shared state
    # after each test).
    session = bind_test_session()
    repo = RiskVetoRepository(session)
    day_start, day_end = _day_bounds("2026-12-20")
    decision_ids = ("d-in", "d-out", "d-other")
    try:
        repo.save({"decision_id": "d-in", "recorded_at": day_start + 100,
                   "account_id": ACCOUNT,
                   "strategy_id": "learning-core-test-strategy",
                   "reason_code": "learning_core_test"})
        repo.save({"decision_id": "d-out", "recorded_at": day_start - 100,
                   "account_id": ACCOUNT,
                   "strategy_id": "learning-core-test-strategy",
                   "reason_code": "learning_core_test"})
        repo.save({"decision_id": "d-other",
                   "recorded_at": day_start + 200,
                   "account_id": ACCOUNT_B,
                   "strategy_id": "learning-core-test-strategy",
                   "reason_code": "learning_core_test_other"})
        # Filter to this test's own rows: the window day is not
        # unique once it becomes "today" -- any other file's veto
        # saved without recorded_at gets the DB-default now and
        # lands in this window (CI #642 on 2026-12-20: a leftover
        # d-2 from test_persistence_roundtrip). The window logic
        # is still proven on the owned rows (d-out excluded).
        rows = [r for r in repo.list_for_day(day_start, day_end)
                if r["decision_id"] in decision_ids]
        assert [r["decision_id"] for r in rows] == ["d-in", "d-other"]
        assert [r["decision_id"] for r in
                repo.list_for_day(day_start, day_end,
                                  account_id=ACCOUNT)
                if r["decision_id"] in decision_ids] == ["d-in"]
    finally:
        session.execute(delete(VetoRecordDB).where(
            VetoRecordDB.decision_id.in_(decision_ids)))
        session.commit()


def test_record_evidence_day_fail_closed(monkeypatch):
    class _RaisingRepo:
        def __init__(self, session=None):
            raise RuntimeError("store down")

    monkeypatch.setattr(
        "persistence.repositories.LearningEvidenceRepository", _RaisingRepo)
    assert record_evidence_day({"account_id": ACCOUNT,
                                "strategy_id": STRATEGY_V3,
                                "day": DAY}) is False


# ---------------------------------------------------------------------------
# (e) markdown
# ---------------------------------------------------------------------------


def test_render_markdown_honest_empty():
    text = render_markdown([], [], title="Learning evidence 2026-12-06")
    assert "No learning evidence recorded" in text
    assert "nothing was measured, not a measured zero" in text
    assert "No lessons recorded yet." in text


def test_render_markdown_day_table_and_lessons():
    day_start, _ = _day_bounds()
    rows = _aggregate(
        round_trips=[_trip(trip_id="t1", net=100.0, at=day_start + 10)],
        regime="bearish/high")
    proposed = build_lesson(day=DAY, statement="Watch v3 one more week.",
                            strategy_id=STRATEGY_V3,
                            pending_decision="Promote v3?",
                            owner="governance")
    acted = dict(build_lesson(day=DAY, statement="Already decided.",
                              strategy_id=STRATEGY_V3))
    acted["status"] = "acted"
    text = render_markdown(rows, [proposed, acted],
                           title="Learning evidence 2026-12-06")
    assert STRATEGY_V3 in text
    assert "bearish/high" in text
    assert "$100.00" in text
    assert "cloud" in text
    assert "not claimed from a trip count" in text
    assert "Proposed lessons (governance decides)" in text
    assert "Watch v3 one more week." in text
    assert "Pending decision: Promote v3?" in text
    assert "1 lesson(s) already decided" in text
    assert "Already decided." not in text  # decided lessons are counted, not listed


def test_render_markdown_rollup_rows():
    rolled = rollup_window(_aggregate(
        round_trips=[
            _trip(trip_id="t1", net=100.0, at=_day_bounds()[0] + 10),
        ],
        regime="bearish/high"))
    text = render_markdown(rolled, [],
                           title="Learning evidence 2026-12-06 → 2026-12-07")
    assert STRATEGY_V3 in text
    assert ACCOUNT in text  # rollups carry the accounts list, not one id
    assert "No lessons recorded yet." in text
