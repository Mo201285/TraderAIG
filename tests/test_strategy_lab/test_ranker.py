"""Candidate ranker tests (machine-learning-integration bundle §3.2, §3.7).

Covers the leakage discipline (no gate-defining metric is a feature), the
4-element fail-closed verdict, the OOS acceptance bars, and the hard line
that ranking never writes to the strategy registry.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest

from research.strategy_lab import ranker as ranker_mod
from research.strategy_lab.ranker import (
    FEATURE_NAMES,
    RankerVerdict,
    build_verdict,
    evaluate_oos,
    extract_candidate_features,
    rank_candidates,
    train_ranker,
)


def _entry(strategy_id="btcusd:ict_liquidity_sweep_reversal:v1",
           asset="BTCUSD", family="ict_liquidity_sweep_reversal",
           instrument_type="crypto", samples=60, passed=True):
    return {
        "strategy_id": strategy_id,
        "asset": asset,
        "family": family,
        "instrument_type": instrument_type,
        "validation": {
            "samples": samples,
            "expected_value": 0.25,
            "profit_factor": 1.6,
            "win_rate": 0.55,
            "oos_ev": 0.2,
            "walkforward_wins": 3,
            "monte_carlo_survival": 0.9,
            "max_drawdown": 1.2,
            "passed": passed,
        },
    }


def _rows(n=12):
    rows = []
    for i in range(n):
        entry = _entry(
            strategy_id=f"btcusd:ict_liquidity_sweep_reversal:v{i}",
            samples=40 + i * 3, passed=(i % 3 == 0))
        rows.append({
            "candidate_id": entry["strategy_id"],
            "features": extract_candidate_features(entry),
            "label": bool(entry["validation"]["passed"]),
        })
    return rows


def test_features_never_carry_gate_defining_metrics():
    features = extract_candidate_features(_entry())
    assert set(features) == set(FEATURE_NAMES)
    for forbidden in ("expected_value", "profit_factor", "win_rate",
                      "oos_ev", "walkforward_wins", "monte_carlo_survival",
                      "max_drawdown"):
        assert forbidden not in features


def test_feature_extraction_one_hot_and_variant():
    features = extract_candidate_features(
        _entry(strategy_id="eurusd:ob_mitigation:v7", asset="EURUSD",
               family="ob_mitigation", instrument_type="forex", samples=25))
    assert features["asset_is_forex"] == 1.0
    assert features["asset_is_crypto"] == 0.0
    assert features["family_ob_mitigation"] == 1.0
    assert features["family_ict_liquidity_sweep_reversal"] == 0.0
    assert features["variant_index"] == 7.0
    assert features["log_samples"] > 0


def test_train_refuses_too_few_rows_and_single_class():
    with pytest.raises(ValueError, match="at least 10"):
        train_ranker(_rows(5))
    single = _rows(12)
    for row in single:
        row["label"] = True
    with pytest.raises(ValueError, match="only one class"):
        train_ranker(single)


def test_train_produces_fitted_model_with_importances():
    model = train_ranker(_rows(12))
    importances = ranker_mod.model_feature_importances(model)
    assert set(importances) == set(FEATURE_NAMES)
    assert all(v >= 0 for v in importances.values())


def test_verdict_carries_all_four_mandatory_elements():
    model = train_ranker(_rows(12))
    verdict = build_verdict(
        model, "candidate-ranker", "2026-12-04-v1", "aabbcc" * 8,
        "btcusd:ict_liquidity_sweep_reversal:v1",
        extract_candidate_features(_entry()),
        {"accepted": True, "auc": 0.75, "calibration_error": 0.05})
    assert len(verdict.top_features) == 5
    assert 0.0 <= verdict.probability <= 1.0
    assert 0.0 <= verdict.confidence <= 1.0
    assert verdict.training_snapshot_hash == "aabbcc" * 8
    assert verdict.oos_metrics["auc"] == 0.75
    d = verdict.as_dict()
    assert d["candidate_id"].endswith("v1")


def test_verdict_refuses_missing_elements():
    model = train_ranker(_rows(12))
    features = extract_candidate_features(_entry())
    oos = {"accepted": True, "auc": 0.75}
    with pytest.raises(ValueError, match="snapshot hash"):
        build_verdict(model, "candidate-ranker", "2026-12-04-v1", "",
                      "x", features, oos)
    with pytest.raises(ValueError, match="OOS metrics"):
        build_verdict(model, "candidate-ranker", "2026-12-04-v1",
                      "aabbcc" * 8, "x", features, {})
    bad = RankerVerdict("candidate-ranker", "2026-12-04-v1", "aabbcc" * 8,
                        "x", 0.7, 0.7, top_features=[], oos_metrics=oos)
    with pytest.raises(ValueError, match="fewer than 5"):
        bad.validate()


def test_rank_candidates_orders_highest_first():
    model = train_ranker(_rows(12))
    verdicts = rank_candidates(
        model, "candidate-ranker", "2026-12-04-v1", "aabbcc" * 8,
        _rows(12), {"accepted": True, "auc": 0.75})
    assert len(verdicts) == 12
    probs = [v.probability for v in verdicts]
    assert probs == sorted(probs, reverse=True)


def test_evaluate_oos_acceptance_bars():
    model = train_ranker(_rows(12))
    test_rows = _rows(4)
    metrics = evaluate_oos(model, test_rows)
    assert metrics["n_test"] == 4
    assert 0.0 <= metrics["auc"] <= 1.0
    assert "accepted" in metrics
    assert metrics["acceptance_rule"].startswith("auc >=")


def test_evaluate_oos_rejects_perfectly_wrong_ranking():
    # A model that ranks every fail above every pass has AUC 0. The
    # anti-model scores from the variant_index feature (even = label True
    # rows get the low probability), one row per predict_proba call.
    variant_idx = FEATURE_NAMES.index("variant_index")

    class _AntiModel:
        def predict_proba(self, X):
            return [[0.9, 0.1] if row[variant_idx] % 2 == 0 else [0.1, 0.9]
                    for row in X]

    rows = []
    for i in range(4):
        features = {name: 0.0 for name in FEATURE_NAMES}
        features["variant_index"] = float(i)
        rows.append({
            "candidate_id": f"c{i}",
            "features": features,
            "label": (i % 2 == 0),
        })
    metrics = evaluate_oos(_AntiModel(), rows)
    assert metrics["auc"] == 0.0
    assert metrics["accepted"] is False


def test_evaluate_oos_refuses_empty_window():
    model = train_ranker(_rows(12))
    with pytest.raises(ValueError, match="empty test window"):
        evaluate_oos(model, [])


def test_ranking_never_touches_the_strategy_registry(tmp_path):
    # The ranker module imports no registry and writes no registry file:
    # ranking a queue must leave a strategy registry file byte-identical.
    from research.strategy_lab.registry import StrategyRegistry
    from research.strategy_lab.contracts import StrategyFamily
    path = tmp_path / "registry.json"
    reg = StrategyRegistry(str(path))
    reg.register("s1", "h", StrategyFamily.OB_MITIGATION, "XAUUSD")
    before = path.read_bytes()
    model = train_ranker(_rows(12))
    rank_candidates(model, "candidate-ranker", "2026-12-04-v1",
                    "aabbcc" * 8, _rows(4), {"accepted": True, "auc": 0.75})
    assert path.read_bytes() == before


# ---------------------------------------------------------------------------
# Charter road step 3 (d): the lab queue ranks by the ACTIVE APPROVED
# model only; with no approved model it stays exactly as today.
# ---------------------------------------------------------------------------

def _approved_production_model():
    from research.strategy_lab.model_registry import (
        MODEL_ID, ModelRegistry)
    reg = ModelRegistry()
    reg.register(MODEL_ID, "2026-12-04-v1", "aabbcc" * 8,
                 oos_metrics={"accepted": True, "auc": 0.9,
                              "calibration_error": 0.02})
    key = f"{MODEL_ID}@2026-12-04-v1"
    for _ in range(4):
        assert reg.promote(key) is True
    return reg, reg.get(key)


def test_active_approved_model_returns_production_only():
    from research.strategy_lab.model_registry import (
        MODEL_ID, ModelRegistry)
    reg = ModelRegistry()
    assert ranker_mod.active_approved_model(reg) is None
    reg.register(MODEL_ID, "2026-12-04-v1", "aabbcc" * 8,
                 oos_metrics={"accepted": True, "auc": 0.9})
    # Research stage: accepted OOS, but not production -- ranks nothing.
    assert ranker_mod.active_approved_model(reg) is None
    _reg, entry = _approved_production_model()
    assert ranker_mod.active_approved_model(_reg) is entry
    # Production but unaccepted (mutated in memory -- promotion itself
    # would never produce this state): ranks nothing.
    entry.oos_metrics = {"accepted": False, "auc": 0.4}
    assert ranker_mod.active_approved_model(_reg) is None


def test_rank_lab_queue_without_model_keeps_input_order():
    entries = [_entry(strategy_id=f"c{i}") for i in range(6)]
    result = ranker_mod.rank_lab_queue(entries, {})
    assert result["ranked_by"] == "none"
    assert result["reason"] == "no active approved model"
    assert result["order"] == [f"c{i}" for i in range(6)]
    assert result["verdicts"] == []


def test_rank_lab_queue_with_unaccepted_oos_keeps_input_order():
    model = train_ranker(_rows(12))
    _reg, entry = _approved_production_model()
    entries = [_entry(strategy_id=f"c{i}") for i in range(6)]
    result = ranker_mod.rank_lab_queue(
        entries, {}, model=model, model_entry=entry,
        oos_metrics={"accepted": False, "auc": 0.4})
    assert result["ranked_by"] == "none"
    assert result["order"] == [f"c{i}" for i in range(6)]
    assert result["verdicts"] == []


def test_rank_lab_queue_ranks_with_approved_model():
    model = train_ranker(_rows(12))
    _reg, entry = _approved_production_model()
    entries = [_entry(strategy_id=f"c{i}") for i in range(6)]
    oos = {"accepted": True, "auc": 0.75, "calibration_error": 0.05}
    result = ranker_mod.rank_lab_queue(
        entries, {}, model=model, model_entry=entry, oos_metrics=oos)
    assert result["ranked_by"] == "model"
    assert result["reason"] == f"ranked by {entry.key}"
    assert len(result["verdicts"]) == 6
    probs = [v.probability for v in result["verdicts"]]
    assert probs == sorted(probs, reverse=True)
    assert result["order"] == [v.candidate_id
                               for v in result["verdicts"]]
