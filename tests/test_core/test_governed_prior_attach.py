"""The governed-prior attach step must use the system's live floor.

Resolution (live_only), the Risk Governor (_PROMOTION_FLOOR = "paper") and
the live engine's start gate all treat PAPER as promotion-cleared for live
orders. The pipeline's attach step once demanded PRODUCTION instead, which
silently stripped the linkage of every paper-stage prior after resolution
had already succeeded -- the engine started on paper-cleared strategies,
deliberated, resolved them, and then executed nothing because its own
candidates arrived at the executor unlinked.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.contracts import TradeDirection
from core.pipeline import TradingLoop
from decision.thesis import TradeCandidate


class _Prior:
    def __init__(self, strategy_id="btcusd:ict_liquidity_sweep_reversal:v1",
                 stage="paper"):
        self.strategy_id = strategy_id
        self.stage = stage

    @property
    def is_live_eligible(self):
        return self.stage in ("paper", "production")

    def as_dict(self):
        return {"strategy_id": self.strategy_id, "stage": self.stage}


def _candidate():
    return TradeCandidate(
        candidate_id="c1", thesis_id="t1", symbol="BTCUSD",
        direction=TradeDirection.LONG, entry=100.0, stop_loss=99.0,
        take_profit=102.0, size=0.01, risk_reward=2.0, confidence=0.7,
    )


def _loop():
    return TradingLoop("BTCUSD", enable_execution=False)


def test_paper_stage_prior_attaches():
    cand = _loop()._attach_governed_prior(_candidate(), _Prior(stage="paper"))
    assert cand.strategy_id == "btcusd:ict_liquidity_sweep_reversal:v1"
    assert cand.strategy_stage == "paper"
    assert cand.strategy_edge is not None


def test_production_stage_prior_attaches():
    cand = _loop()._attach_governed_prior(
        _candidate(), _Prior(stage="production"))
    assert cand.strategy_id is not None
    assert cand.strategy_stage == "production"


def test_below_paper_prior_is_stripped():
    cand = _candidate()
    cand.strategy_id = "stale:linkage"
    cand.strategy_stage = "paper"
    out = _loop()._attach_governed_prior(cand, _Prior(stage="validated"))
    assert out.strategy_id is None
    assert out.strategy_stage is None


def test_candidate_stage_prior_is_stripped():
    out = _loop()._attach_governed_prior(
        _candidate(), _Prior(stage="candidate"))
    assert out.strategy_id is None


def test_missing_prior_strips_linkage():
    cand = _candidate()
    cand.strategy_id = "stale:linkage"
    out = _loop()._attach_governed_prior(cand, None)
    assert out.strategy_id is None
    assert out.strategy_stage is None


def test_paper_prior_without_strategy_id_is_stripped():
    out = _loop()._attach_governed_prior(
        _candidate(), _Prior(strategy_id="", stage="paper"))
    assert out.strategy_id is None
