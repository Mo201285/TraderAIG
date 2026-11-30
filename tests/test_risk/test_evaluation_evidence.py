"""Durable reconciliation/health evidence for evaluation halts.

The facts brief reads `evaluation_evidence` rows instead of parsing logs:
a halt-time snapshot (reconciliation verdict + state health) is written
with the halt row, the brief's reconciliation/health sections come from
those rows, and a halt with no rows keeps the honest fallback note.
"""

import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.contracts import TradeDirection  # noqa: E402
from core.state import AccountState, CanonicalState, MarketState, PositionState  # noqa: E402
from decision.candidate import TradeCandidate  # noqa: E402
from persistence.db import bind_test_session  # noqa: E402
from persistence.repositories import EvaluationEvidenceRepository  # noqa: E402
from risk.evaluation import (  # noqa: E402
    EvaluationHaltStore,
    gather_facts_evidence,
    generate_facts_brief,
    snapshot_halt_evidence,
)
from risk.governor import RiskGovernor  # noqa: E402


def _unique_account():
    return f"acct-evidence-{uuid.uuid4().hex[:12]}"


def _state(peak=100000.0, equity=90000.0, daily_pnl=-200.0, n_open=1):
    s = CanonicalState()
    s.set_account(AccountState(login=1394844, balance=peak, equity=peak))
    s.set_account(AccountState(login=1394844, balance=equity, equity=equity))
    s.risk.daily_pnl = daily_pnl
    s.upsert_market(MarketState(symbol="BTCUSD", bid=97000.0, ask=97010.0,
                                spread=10.0, last_price=97005.0, last_tick_time=1.0,
                                tick_size=0.1, tick_value=1.0,
                                volume_min=0.01, volume_step=0.01, volume_max=100.0))
    for i in range(n_open):
        s.add_position(PositionState(
            position_id=f"p{i}", symbol="BTCUSD", direction=TradeDirection.LONG,
            volume=0.01, entry_price=97000.0, current_price=97000.0))
    return s


def _candidate():
    return TradeCandidate(
        candidate_id="c1", thesis_id="t1", symbol="BTCUSD",
        direction=TradeDirection.LONG, entry=97005.0, stop_loss=96000.0,
        take_profit=99000.0, size=0.01, risk_reward=2.0, confidence=0.8)


def _store():
    return EvaluationHaltStore(session=bind_test_session())


def _evidence_rows():
    return [
        {"kind": "reconciliation",
         "payload": {"attempted": 11701, "last_ok": True,
                     "last_at": 1700000090.0, "mismatch_count": 2,
                     "mismatches": [{"type": "missing_remote",
                                     "position_id": "p1",
                                     "symbol": "BTCUSD"}]}},
        {"kind": "health",
         "payload": {"peak_equity": 100000.0, "daily_pnl": -200.0,
                     "account_equity": 90000.0, "open_positions": 1,
                     "open_symbols": ["BTCUSD"],
                     "markets": {"BTCUSD": {"last_price": 97005.0,
                                            "spread": 10.0,
                                            "tick_age_seconds": 3.0}}}},
    ]


def _halt():
    return {"halt_id": "halt_evidence_test", "account_id": "acct-evidence",
            "trigger": "trailing_drawdown", "halted_at": 1700000100.0,
            "peak_equity_at_halt": 100000.0, "current_equity_at_halt": 90000.0,
            "drawdown_pct_at_halt": 0.10, "daily_pnl_at_halt": -200.0,
            "open_positions_at_halt": 1, "open_symbols_at_halt": ["BTCUSD"]}


# -- snapshot ---------------------------------------------------------------

def test_snapshot_halt_evidence_has_reconciliation_and_health():
    rows = snapshot_halt_evidence(_state())
    by_kind = {r["kind"]: r["payload"] for r in rows}
    assert set(by_kind) == {"reconciliation", "health"}
    recon = by_kind["reconciliation"]
    assert set(recon) >= {"attempted", "last_ok", "last_at",
                          "mismatch_count", "mismatches"}
    assert isinstance(recon["attempted"], int) and recon["attempted"] >= 0
    health = by_kind["health"]
    assert health["peak_equity"] == 100000.0
    assert health["daily_pnl"] == -200.0
    assert health["account_equity"] == 90000.0
    assert health["open_positions"] == 1
    assert health["open_symbols"] == ["BTCUSD"]
    market = health["markets"]["BTCUSD"]
    assert market["last_price"] == 97005.0
    assert market["spread"] == 10.0
    assert market["tick_age_seconds"] is not None


def test_snapshot_never_raises_without_a_state():
    assert snapshot_halt_evidence(None) == []


# -- store + repository ------------------------------------------------------

def test_record_and_list_evidence_round_trip():
    store = _store()
    account_id = _unique_account()
    halt = store.open_halt(account_id, trigger="trailing_drawdown")
    saved = store.record_evidence(halt["halt_id"], _evidence_rows())
    assert len(saved) == 2
    assert all(r["evidence_id"].startswith("ev_") for r in saved)
    assert all(r["halt_id"] == halt["halt_id"] for r in saved)
    listed = store.list_evidence(halt["halt_id"])
    assert [r["kind"] for r in listed] == ["reconciliation", "health"]
    assert listed[0]["payload"]["attempted"] == 11701
    assert listed[1]["payload"]["account_equity"] == 90000.0
    repo = EvaluationEvidenceRepository(bind_test_session())
    assert len(repo.list_for_halt(halt["halt_id"])) == 2
    assert len(repo.list_for_account(account_id)) == 2
    assert repo.list_for_halt("halt_does_not_exist") == []


def test_record_evidence_rejects_bad_rows_and_unknown_halt():
    store = _store()
    account_id = _unique_account()
    halt = store.open_halt(account_id, trigger="trailing_drawdown")
    saved = store.record_evidence(halt["halt_id"], [
        {"kind": "nonsense", "payload": {}},
        {"kind": "health", "payload": "not-a-dict"},
        {"kind": "health", "payload": {"account_equity": 90000.0}},
    ])
    assert len(saved) == 1
    assert saved[0]["kind"] == "health"
    assert store.record_evidence("halt_does_not_exist", _evidence_rows()) == []
    assert store.list_evidence("halt_does_not_exist") == []


def test_open_halt_with_evidence_writes_rows_once():
    store = _store()
    account_id = _unique_account()
    halt = store.open_halt(account_id, trigger="trailing_drawdown",
                           daily_pnl=-200.0, peak_equity=100000.0,
                           current_equity=90000.0,
                           evidence=_evidence_rows())
    assert len(store.list_evidence(halt["halt_id"])) == 2
    # Idempotent re-open returns the same halt and writes nothing twice.
    again = store.open_halt(account_id, trigger="trailing_drawdown",
                            evidence=_evidence_rows())
    assert again["halt_id"] == halt["halt_id"]
    assert len(store.list_evidence(halt["halt_id"])) == 2


# -- facts brief --------------------------------------------------------------

def test_brief_populated_from_evidence_rows():
    halt = _halt()
    evidence = {"round_trips": [], "vetoes": [], "limits": {},
                "open_positions": [],
                "evidence": [
                    {"kind": "reconciliation", "recorded_at": 1700000100.0,
                     "payload": _evidence_rows()[0]["payload"]},
                    {"kind": "health", "recorded_at": 1700000100.0,
                     "payload": _evidence_rows()[1]["payload"]},
                ]}
    brief = generate_facts_brief(halt, evidence)
    recon = brief["axes"]["execution_quality"]["reconciliation"]
    assert recon["attempted"] == 11701
    assert recon["last_ok"] is True
    assert recon["mismatch_count"] == 2
    assert recon["mismatches"][0]["position_id"] == "p1"
    assert recon["evidence_rows"] == 1
    health = brief["axes"]["operations"]["health"]
    assert health["account_equity"] == 90000.0
    assert health["markets"]["BTCUSD"]["spread"] == 10.0
    assert health["evidence_rows"] == 1
    notes = " ".join(brief["evidence_notes"])
    assert "evaluation_evidence" in notes
    assert "not parsed here" not in notes


def test_brief_without_evidence_rows_keeps_honest_fallback():
    brief = generate_facts_brief(_halt(), {"round_trips": [], "vetoes": [],
                                           "limits": {}, "open_positions": []})
    assert brief["axes"]["execution_quality"]["reconciliation"] is None
    assert brief["axes"]["operations"]["health"] is None
    notes = " ".join(brief["evidence_notes"])
    assert "not parsed here" in notes


def test_gather_facts_evidence_reads_halt_rows():
    session = bind_test_session()
    store = EvaluationHaltStore(session=session)
    account_id = _unique_account()
    halt = store.open_halt(account_id, trigger="trailing_drawdown",
                           daily_pnl=-200.0, peak_equity=100000.0,
                           current_equity=90000.0)
    store.record_evidence(halt["halt_id"], _evidence_rows())
    gathered = gather_facts_evidence(account_id, halt, session=session)
    assert len(gathered["evidence"]) == 2
    assert gathered["evidence"][0]["kind"] == "reconciliation"


# -- governor wiring ----------------------------------------------------------

def test_governor_halt_opens_with_evidence_rows():
    store = _store()
    account_id = _unique_account()
    state = _state()
    governor = RiskGovernor(
        state_ref=state,
        evaluation_scope_resolver=lambda: {"account_id": account_id,
                                           "is_real": True},
        evaluation_halt_store=store)
    decision = governor.veto_reason(_candidate())
    assert decision is not None
    halt = store.get_open_halt(account_id)
    assert halt is not None
    rows = store.list_evidence(halt["halt_id"])
    assert {r["kind"] for r in rows} == {"reconciliation", "health"}
