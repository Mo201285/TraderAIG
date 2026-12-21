"""Governance strategy blocklist + pre-discount exposure check (risk/governor.py).

Dec 9 2026, USDCAD v7: a 7.73-lot candidate passed a 5.0-lot exposure cap
as 3.87 lots (the single-source discount halved the order AFTER sizing)
and lost -$1,055.56 (ticket 62248004). There was no block at all -- the
"block" was an observation (184 candidates, 0 orders) plus a pending
decision, never encoded anywhere. These tests pin both halves of the fix:
the blocklist gate in `veto_reason`, and the exposure check judging the
pre-discount size.
"""

import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.contracts import TradeDirection
from core.state import AccountState, CanonicalState, MarketState
from decision.candidate import TradeCandidate
from risk.governor import RiskDecision, RiskDecisionKind, RiskGovernor

V7 = "usdcad:ict_liquidity_sweep_reversal:v7"
OTHER = "usdcad:ict_liquidity_sweep_reversal:v3"


def _state(equity=101308.0):
    s = CanonicalState()
    s.set_account(AccountState(login=1848210, balance=equity, equity=equity))
    # Live USDCAD tick economics: 1 pip = $7.00 per lot at ~1.43, so the
    # 18.7-pip stop risks $130.91/lot and a $1,013 budget sizes 7.73 lots.
    s.upsert_market(MarketState(symbol="USDCAD", bid=1.4296, ask=1.4297,
                                spread=0.0001, last_price=1.42968,
                                last_tick_time=1.0, tick_size=0.0001,
                                tick_value=7.0, volume_min=0.01,
                                volume_step=0.01, volume_max=100.0))
    return s


def _candidate(strategy_id=V7, size=3.87, pre_discount_size=7.73):
    c = TradeCandidate(
        candidate_id="c-dec9", thesis_id="t1", symbol="USDCAD",
        direction=TradeDirection.SHORT, entry=1.42968, stop_loss=1.43155,
        take_profit=1.42332, size=size, risk_reward=2.0, confidence=0.9,
        strategy_id=strategy_id, strategy_stage="paper",
    )
    if pre_discount_size is not None:
        c.pre_discount_size = pre_discount_size
    return c


def _write_blocks(path, entries):
    path.write_text(json.dumps({"version": 1, "blocks": entries}),
                    encoding="utf-8")


def _v7_entry(**overrides):
    entry = {
        "strategy_id": V7,
        "blocked_by": "owner",
        "blocked_at": "2026-12-10",
        "reason": "untradable stop placement; see investigation report",
        "expires_at": None,
    }
    entry.update(overrides)
    return entry


def _iso(days):
    return (datetime.now(timezone.utc) + timedelta(days=days)).date().isoformat()


def _governor(blocks_path, state=None):
    return RiskGovernor(state_ref=state or _state(),
                        governance_blocks_path=blocks_path)


def _block_check(decision):
    return next(c for c in decision.checks if c["name"] == "strategy_blocked")


def _exposure_check(decision):
    return next(c for c in decision.checks if c["name"] == "symbol_exposure")


def _veto_code(state):
    assert len(state.risk.vetoes) == 1
    return state.risk.vetoes[0]["reason_code"]


def test_blocked_v7_vetoed_with_block_reason(tmp_path):
    """The block vetoes even when every numeric check would pass."""
    blocks = tmp_path / "blocks.json"
    _write_blocks(blocks, [_v7_entry()])
    s = _state()
    g = _governor(blocks, s)
    # Pre-discount size UNDER the cap: the exposure check would pass, so
    # only the block can be what vetoes here.
    d = g.veto_reason(_candidate(size=2.0, pre_discount_size=4.0))
    assert d.kind == RiskDecisionKind.VETOED
    assert "blocked by governance decision" in d.reason
    assert d.checks[0]["name"] == "strategy_blocked"  # the gate runs first
    check = _block_check(d)
    assert check["passed"] is False
    assert check["detail"]["blocked_by"] == "owner"
    assert check["detail"]["strategy_id"] == V7
    assert _veto_code(s) == "strategy_blocked"


def test_dec9_candidate_refused_by_the_block(tmp_path):
    """The exact Dec 9 numbers: the block refuses it before any numeric
    check runs (the decision short-circuits, like the evaluation halt).
    The exposure fix would have refused it too, on its own -- see
    test_exposure_refuses_pre_discount_over_cap."""
    blocks = tmp_path / "blocks.json"
    _write_blocks(blocks, [_v7_entry()])
    s = _state()
    g = _governor(blocks, s)
    d = g.veto_reason(_candidate())
    assert d.kind == RiskDecisionKind.VETOED
    assert _veto_code(s) == "strategy_blocked"
    assert _block_check(d)["passed"] is False
    # The shadow trading-windows measurement is appended even on this
    # short-circuit; it always passes and adds no veto reason.
    assert [c["name"] for c in d.checks] == ["strategy_blocked",
                                             "evaluation_halt",
                                             "trading_windows_shadow"]


def test_exposure_refuses_pre_discount_over_cap(tmp_path):
    """No blocks at all: the exposure fix alone refuses the Dec 9 shape
    (7.73 > 5.0 while the discounted 3.87 <= 5.0)."""
    blocks = tmp_path / "blocks.json"
    _write_blocks(blocks, [])
    s = _state()
    g = _governor(blocks, s)
    d = g.veto_reason(_candidate(strategy_id=OTHER))
    assert d.kind == RiskDecisionKind.VETOED
    assert "symbol exposure limit exceeded" in d.reason
    check = _exposure_check(d)
    assert check["passed"] is False
    assert check["detail"]["proposed"] == 7.73
    assert check["detail"]["proposed_post_discount"] == 3.87
    assert check["detail"]["max"] == 5.0
    assert _veto_code(s) == "symbol_exposure"


def test_exposure_passes_without_pre_discount(tmp_path):
    """The old path: a candidate that never sized through the pipeline
    carries no pre-discount size, so the check falls back to the order
    size -- exactly as before the fix. This pins the fallback AND proves
    the fix (not the fixture) is what refuses the case above."""
    blocks = tmp_path / "blocks.json"
    _write_blocks(blocks, [])
    s = _state()
    g = _governor(blocks, s)
    d = g.veto_reason(_candidate(strategy_id=OTHER, pre_discount_size=None))
    assert d.kind == RiskDecisionKind.APPROVED
    assert _exposure_check(d)["detail"]["proposed"] == 3.87


def test_non_blocked_strategy_under_cap_passes(tmp_path):
    """Regression: the gate blocks one strategy, not the symbol, and the
    exposure fix refuses nothing under the cap."""
    blocks = tmp_path / "blocks.json"
    _write_blocks(blocks, [_v7_entry()])
    s = _state()
    g = _governor(blocks, s)
    d = g.veto_reason(_candidate(strategy_id=OTHER, size=1.5,
                                 pre_discount_size=3.0))
    assert d.kind == RiskDecisionKind.APPROVED
    check = _block_check(d)
    assert check["passed"] is True
    assert check["detail"]["active"] is False


def test_unlinked_candidate_not_blocked(tmp_path):
    """No strategy linkage: the block check stands aside (a block names a
    strategy; there is nothing to match)."""
    blocks = tmp_path / "blocks.json"
    _write_blocks(blocks, [_v7_entry()])
    s = _state()
    g = _governor(blocks, s)
    d = g.veto_reason(_candidate(strategy_id=None, size=1.5,
                                 pre_discount_size=3.0))
    assert d.kind == RiskDecisionKind.APPROVED
    assert _block_check(d)["detail"]["active"] is False


def test_missing_blocks_file_means_no_blocks(tmp_path):
    """Backward compatible: checkouts without the file behave as before."""
    s = _state()
    g = _governor(tmp_path / "does-not-exist.json", s)
    d = g.veto_reason(_candidate(size=2.0, pre_discount_size=4.0))
    assert d.kind == RiskDecisionKind.APPROVED


def test_malformed_blocks_file_means_no_blocks(tmp_path):
    blocks = tmp_path / "blocks.json"
    blocks.write_text("{not json", encoding="utf-8")
    s = _state()
    g = _governor(blocks, s)
    d = g.veto_reason(_candidate(size=2.0, pre_discount_size=4.0))
    assert d.kind == RiskDecisionKind.APPROVED


def test_expired_block_does_not_veto(tmp_path):
    blocks = tmp_path / "blocks.json"
    _write_blocks(blocks, [_v7_entry(expires_at=_iso(-1))])
    s = _state()
    g = _governor(blocks, s)
    d = g.veto_reason(_candidate(size=2.0, pre_discount_size=4.0))
    assert d.kind == RiskDecisionKind.APPROVED


def test_unexpired_block_vetoes(tmp_path):
    blocks = tmp_path / "blocks.json"
    _write_blocks(blocks, [_v7_entry(expires_at=_iso(30))])
    s = _state()
    g = _governor(blocks, s)
    d = g.veto_reason(_candidate(size=2.0, pre_discount_size=4.0))
    assert d.kind == RiskDecisionKind.VETOED
    assert _veto_code(s) == "strategy_blocked"


def test_new_block_takes_effect_without_restart(tmp_path):
    """The governor re-reads the file when it changes: a block added
    after construction vetoes the next candidate."""
    blocks = tmp_path / "blocks.json"
    _write_blocks(blocks, [])
    s = _state()
    g = _governor(blocks, s)
    d = g.veto_reason(_candidate(size=2.0, pre_discount_size=4.0))
    assert d.kind == RiskDecisionKind.APPROVED
    _write_blocks(blocks, [_v7_entry()])
    now = time.time() + 2
    os.utime(blocks, (now, now))  # force the mtime change
    d = g.veto_reason(_candidate(size=2.0, pre_discount_size=4.0))
    assert d.kind == RiskDecisionKind.VETOED
    assert _veto_code(s) == "strategy_blocked"


def test_shipped_blocks_file_contains_v7():
    """The committed file of record carries the v7 block as decided."""
    path = (Path(__file__).resolve().parents[2] / "config"
            / "governance_blocks.json")
    raw = json.loads(path.read_text(encoding="utf-8"))
    entries = {e["strategy_id"]: e for e in raw["blocks"]}
    assert V7 in entries
    entry = entries[V7]
    assert entry["blocked_by"] == "owner"
    assert entry["blocked_at"] == "2026-12-10"
    assert entry["expires_at"] is None
    assert "62248004" in entry["reason"]


def test_pre_discount_size_survives_opportunity_round_trip(tmp_path):
    """The execution-time re-check must judge the same size the
    screen-time check did: the opportunity carries the pre-discount
    size, and rebuild restores it."""
    from decision.opportunity import (OpportunityBoard, OpportunityEngine,
                                      rebuild_candidate)

    engine = OpportunityEngine(
        board=OpportunityBoard(path=tmp_path / "board.json"))
    c = _candidate(strategy_id=OTHER)
    decision = RiskDecision(decision_id="d1", candidate_id=c.candidate_id,
                            kind=RiskDecisionKind.APPROVED,
                            reason="all checks passed", checks=[])
    opp = engine.screen(c, decision, source="test")
    assert opp.pre_discount_size == 7.73
    assert opp.size == 3.87
    rebuilt = rebuild_candidate(opp)
    assert rebuilt.pre_discount_size == 7.73
    assert rebuilt.size == 3.87
