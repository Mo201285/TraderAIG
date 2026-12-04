"""ReviewLoop over the model registry (bundle §3.5, §5.3).

The loop itself is unchanged: it is generic over the registry, and the
model registry implements the same interface (get / list /
promotion_block_reason / promote / demote / step_down / reinstate).
These tests prove the loop applies model transitions behind the engine
guard -- applied when no engine runs, deferred while one does -- using an
explicit guard so the tests never depend on live engine state.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.quality import ReviewLoop
from research.strategy_lab.contracts import PromotionStage
from research.strategy_lab.model_registry import MODEL_ID, ModelRegistry


def _accepted_model(reg, version="2026-12-04-v1"):
    return reg.register(
        MODEL_ID, version, "deadbeef" * 8,
        features=["asset_is_crypto"],
        oos_metrics={"accepted": True, "auc": 0.75,
                     "calibration_error": 0.05})


def _key(version="2026-12-04-v1"):
    return f"{MODEL_ID}@{version}"


def test_review_loop_promotes_model_when_no_engine_runs():
    reg = ModelRegistry()
    _accepted_model(reg)
    loop = ReviewLoop(reg, engine_guard=lambda asset: False)
    result = loop.apply("promote", _key())
    assert result["applied"] is True
    assert reg.get(_key()).stage is PromotionStage.CANDIDATE
    assert result["to_stage"] == "candidate"


def test_review_loop_defers_while_engine_runs():
    reg = ModelRegistry()
    _accepted_model(reg)
    loop = ReviewLoop(reg, engine_guard=lambda asset: True)
    result = loop.apply("promote", _key())
    assert result["applied"] is False
    assert result["reason"] == "engine_running"
    assert reg.get(_key()).stage is PromotionStage.RESEARCH


def test_review_loop_step_down_and_quarantine_on_models():
    reg = ModelRegistry()
    _accepted_model(reg)
    loop = ReviewLoop(reg, engine_guard=lambda asset: False)
    assert loop.apply("promote", _key())["applied"] is True
    assert loop.apply("promote", _key())["applied"] is True
    assert reg.get(_key()).stage is PromotionStage.VALIDATED
    # "demote" in ReviewLoop is the governed one-step-down.
    result = loop.apply("demote", _key(), reason="retest")
    assert result["applied"] is True
    assert result["to_stage"] == "candidate"
    assert reg.get(_key()).stage is PromotionStage.CANDIDATE
    # "quarantine" is the governed sink.
    assert loop.apply("promote", _key())["applied"] is True
    assert loop.apply("promote", _key())["applied"] is True
    assert reg.get(_key()).stage is PromotionStage.PAPER
    result = loop.apply("quarantine", _key(), reason="oos_regression")
    assert result["applied"] is True
    assert result["to_stage"] == "quarantined"


def test_review_loop_refuses_promote_without_accepted_oos():
    reg = ModelRegistry()
    reg.register(MODEL_ID, "2026-12-04-v1", "deadbeef" * 8,
                 oos_metrics={"accepted": False, "auc": 0.4})
    loop = ReviewLoop(reg, engine_guard=lambda asset: False)
    assert loop.apply("promote", _key())["applied"] is True
    result = loop.apply("promote", _key())
    assert result["applied"] is False
    assert result["reason"] == "oos_not_accepted"
    assert reg.get(_key()).stage is PromotionStage.CANDIDATE


def test_review_loop_unknown_model_is_not_applied():
    reg = ModelRegistry()
    loop = ReviewLoop(reg, engine_guard=lambda asset: False)
    result = loop.apply("promote", "candidate-ranker@2099-01-01-v1")
    assert result["applied"] is False
    assert result["reason"] == "unknown_strategy"


def test_review_loop_queue_lists_model_promotion_candidates():
    reg = ModelRegistry()
    _accepted_model(reg)
    loop = ReviewLoop(reg, engine_guard=lambda asset: False)
    queue = loop.queue([])
    promotions = [i for i in queue["items"]
                  if i["kind"] == "promote"
                  and i["strategy_id"] == _key()]
    assert len(promotions) == 1
    assert promotions[0]["from_stage"] == "research"
    assert promotions[0]["to_stage"] == "candidate"
    assert promotions[0]["eligible"] is True


# ---------------------------------------------------------------------------
# Charter road step 3 (c): with no explicit guard, a model registry gets
# the any-engine model guard -- the asset-scoped default guard can never
# fire for a model (entry.asset == ""), so without this wiring a model
# transition would apply while an engine runs.
# ---------------------------------------------------------------------------

def test_review_loop_uses_model_guard_when_none_injected(monkeypatch):
    reg = ModelRegistry()
    _accepted_model(reg)
    monkeypatch.setattr("operations.quality._model_engine_guard",
                        lambda asset: True)
    loop = ReviewLoop(reg)  # no explicit guard: the model guard answers
    result = loop.apply("promote", _key())
    assert result["applied"] is False
    assert result["reason"] == "engine_running"
    assert reg.get(_key()).stage is PromotionStage.RESEARCH
    queue = loop.queue([])
    promotions = [i for i in queue["items"]
                  if i["kind"] == "promote"
                  and i["strategy_id"] == _key()]
    assert len(promotions) == 1
    assert promotions[0]["engine_running"] is True


def test_review_loop_applies_model_when_model_guard_clear(monkeypatch):
    reg = ModelRegistry()
    _accepted_model(reg)
    monkeypatch.setattr("operations.quality._model_engine_guard",
                        lambda asset: False)
    loop = ReviewLoop(reg)
    result = loop.apply("promote", _key())
    assert result["applied"] is True
    assert reg.get(_key()).stage is PromotionStage.CANDIDATE


def test_review_loop_keeps_default_guard_for_strategy_registry(tmp_path):
    # The duck-type must not misfire: a strategy registry has no
    # active_model, so it keeps the asset-scoped default guard.
    from operations.quality import default_engine_guard
    from research.strategy_lab.registry import StrategyRegistry
    loop = ReviewLoop(StrategyRegistry(str(tmp_path / "registry.json")))
    assert loop._engine_guard is default_engine_guard


def test_explicit_guard_still_wins_over_model_guard(monkeypatch):
    reg = ModelRegistry()
    _accepted_model(reg)
    monkeypatch.setattr("operations.quality._model_engine_guard",
                        lambda asset: True)
    loop = ReviewLoop(reg, engine_guard=lambda asset: False)
    result = loop.apply("promote", _key())
    assert result["applied"] is True
