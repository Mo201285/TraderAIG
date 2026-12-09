"""Model Registry tests (machine-learning-integration bundle §3.5, §4.4).

The registry mirrors StrategyRegistry on purpose so the same ReviewLoop
state machine applies to models: one active model, hash-mandatory
registration, OOS-gated promotion, governed demotion.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest

from research.strategy_lab.contracts import PromotionStage
from research.strategy_lab.model_registry import (
    MODEL_ID,
    ModelRegistry,
)


def _register(reg, version="2026-12-04-v1", oos_accepted=True, **kw):
    return reg.register(
        MODEL_ID, version, "deadbeef" * 8,
        features=["asset_is_crypto"],
        feature_importances={"asset_is_crypto": 0.5},
        oos_metrics={"accepted": oos_accepted, "auc": 0.75,
                     "calibration_error": 0.05},
        **kw)


def test_register_requires_snapshot_hash():
    reg = ModelRegistry()
    with pytest.raises(ValueError, match="snapshot hash"):
        reg.register(MODEL_ID, "2026-12-04-v1", "")
    with pytest.raises(ValueError, match="snapshot hash"):
        reg.register(MODEL_ID, "2026-12-04-v1", "   ")


def test_register_same_version_twice_refused():
    reg = ModelRegistry()
    _register(reg)
    with pytest.raises(ValueError, match="already exists"):
        _register(reg)


def test_register_starts_in_research():
    reg = ModelRegistry()
    entry = _register(reg)
    assert entry.stage is PromotionStage.RESEARCH
    assert entry.key == "candidate-ranker@2026-12-04-v1"
    assert reg.active_model() is None


def test_promote_to_validated_requires_accepted_oos():
    reg = ModelRegistry()
    _register(reg, oos_accepted=False)
    key = "candidate-ranker@2026-12-04-v1"
    assert reg.promote(key)  # research -> candidate needs no OOS proof
    assert reg.get(key).stage is PromotionStage.CANDIDATE
    assert reg.promote(key) is False  # candidate -> validated: OOS refused
    assert reg.get(key).stage is PromotionStage.CANDIDATE
    assert reg.promotion_block_reason(key) == "oos_not_accepted"


def test_promote_full_ladder_with_accepted_oos():
    reg = ModelRegistry()
    _register(reg)
    key = "candidate-ranker@2026-12-04-v1"
    assert reg.promote(key)
    assert reg.promote(key)
    assert reg.promote(key)
    assert reg.promote(key)
    assert reg.get(key).stage is PromotionStage.PRODUCTION
    assert reg.active_model() is reg.get(key)
    assert reg.promote(key) is False  # production is the top


def test_one_active_model_supersedes_the_old():
    reg = ModelRegistry()
    _register(reg, version="2026-12-04-v1")
    _register(reg, version="2026-12-11-v1")
    first = "candidate-ranker@2026-12-04-v1"
    second = "candidate-ranker@2026-12-11-v1"
    for _ in range(4):
        assert reg.promote(first)
    assert reg.active_model().key == first
    for _ in range(4):
        assert reg.promote(second)
    assert reg.active_model().key == second
    assert reg.get(first).stage is PromotionStage.PAPER
    assert "superseded#candidate-ranker@2026-12-11-v1" in reg.get(first).history


def test_step_down_is_one_stage_and_never_quarantines():
    reg = ModelRegistry()
    _register(reg)
    key = "candidate-ranker@2026-12-04-v1"
    for _ in range(3):
        assert reg.promote(key)
    assert reg.get(key).stage is PromotionStage.PAPER
    assert reg.step_down(key, reason="retest")
    assert reg.get(key).stage is PromotionStage.VALIDATED
    assert reg.step_down(key, reason="retest")
    assert reg.step_down(key, reason="retest")
    assert reg.get(key).stage is PromotionStage.RESEARCH
    assert reg.step_down(key, reason="retest") is False


def test_demote_quarantines_and_reinstate_needs_accepted_oos():
    reg = ModelRegistry()
    _register(reg)
    key = "candidate-ranker@2026-12-04-v1"
    assert reg.promote(key)
    assert reg.promote(key)
    assert reg.get(key).stage is PromotionStage.VALIDATED
    assert reg.demote(key, reason="oos_failed")
    assert reg.get(key).stage is PromotionStage.QUARANTINED
    assert reg.promote(key) is False
    # A failing evaluation attached now cannot reinstate it.
    reg.attach_evaluation(key, {"accepted": False, "auc": 0.4})
    assert reg.reinstate(key) is False
    reg.attach_evaluation(key, {"accepted": True, "auc": 0.8})
    assert reg.reinstate(key)
    assert reg.get(key).stage is PromotionStage.VALIDATED


def test_attach_failing_evaluation_quarantines_live_model():
    reg = ModelRegistry()
    _register(reg)
    key = "candidate-ranker@2026-12-04-v1"
    for _ in range(4):
        assert reg.promote(key)
    assert reg.get(key).stage is PromotionStage.PRODUCTION
    assert reg.attach_evaluation(key, {"accepted": False, "auc": 0.3})
    assert reg.get(key).stage is PromotionStage.QUARANTINED
    assert "quarantine#oos_evaluation_failed" in reg.get(key).history
    assert reg.active_model() is None


def test_save_and_load_round_trip(tmp_path):
    path = tmp_path / "model_registry.json"
    reg = ModelRegistry(str(path))
    _register(reg)
    assert path.exists()
    loaded = ModelRegistry(str(path))
    assert loaded.load() == 1
    entry = loaded.get("candidate-ranker@2026-12-04-v1")
    assert entry is not None
    assert entry.training_snapshot_hash == "deadbeef" * 8
    assert entry.stage is PromotionStage.RESEARCH


def test_load_refuses_hashless_entry(tmp_path):
    path = tmp_path / "model_registry.json"
    path.write_text(
        '[{"model_id": "candidate-ranker", "version": "2026-12-04-v1", '
        '"training_snapshot_hash": "", "stage": "research"}]',
        encoding="utf-8")
    reg = ModelRegistry(str(path))
    with pytest.raises(ValueError, match="snapshot hash"):
        reg.load()
