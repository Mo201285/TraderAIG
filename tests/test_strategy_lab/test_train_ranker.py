"""Training script tests (machine-learning-integration bundle §5.1).

End-to-end on fixture data in tmp dirs: snapshot freezing with a recorded
SHA-256, time-ordered training + OOS evaluation, dry-run registering
nothing, --apply registering a RESEARCH-stage model with its hash and
metrics. The live DB is never touched here.
"""

import importlib.util
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_train_ranker():
    spec = importlib.util.spec_from_file_location(
        "train_ranker", REPO_ROOT / "scripts" / "train_ranker.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _entry(strategy_id, asset, family, instrument_type, samples, passed,
           ev=0.1, pf=1.2):
    return {
        "strategy_id": strategy_id,
        "asset": asset,
        "family": family,
        "instrument_type": instrument_type,
        "stage": "candidate",
        "validation": {
            "strategy_id": strategy_id, "asset": asset, "samples": samples,
            "win_rate": 0.5, "expected_value": ev, "profit_factor": pf,
            "max_drawdown": 1.0, "avg_mae_r": -0.5, "avg_mfe_r": 0.5,
            "oos_ev": 0.05 if passed else -0.1,
            "walkforward_wins": 3, "walkforward_folds": 4,
            "monte_carlo_survival": 0.8, "passed": passed,
            "gates": {"sample_size": True, "positive_ev": passed,
                      "profit_factor": passed, "oos_pass": passed,
                      "walkforward": True, "drawdown": True,
                      "survivability": True},
        },
    }


@pytest.fixture()
def fixture_data(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    entries = []
    for i in range(12):
        entries.append(_entry(
            f"btcusd:ict_liquidity_sweep_reversal:v{i}", "BTCUSD",
            "ict_liquidity_sweep_reversal", "crypto", 40 + i * 3,
            passed=(i % 3 == 0), ev=0.25 if i % 3 == 0 else -0.05))
    for i in range(4):
        entries.append(_entry(
            f"eurusd:ob_mitigation:v{i}", "EURUSD", "ob_mitigation",
            "forex", 35 + i * 2, passed=(i == 1), ev=0.2 if i == 1 else -0.1))
    (data_dir / "registry.json").write_text(
        json.dumps(entries, ensure_ascii=False), encoding="utf-8")
    (data_dir / "results.json").write_text(json.dumps({
        "run_id": "run_fixture", "ran_at": "2026-11-29T17:25:32Z",
        "source": "mt5", "count": 3000}), encoding="utf-8")
    retest = {"results": {
        "btcusd:ict_liquidity_sweep_reversal:v0": {"passed": True,
                                                  "trades": 60},
        "btcusd:ict_liquidity_sweep_reversal:v1": {"passed": False,
                                                  "trades": 60},
        "eurusd:ob_mitigation:v1": {"passed": True, "trades": 55},
        "eurusd:ob_mitigation:v2": {"passed": False, "trades": 55},
    }}
    retest_path = tmp_path / "retest.json"
    retest_path.write_text(json.dumps(retest), encoding="utf-8")
    return data_dir, retest_path


def test_snapshot_freezes_with_hash_and_trains(fixture_data, tmp_path):
    data_dir, retest_path = fixture_data
    tr = _load_train_ranker()
    snapshot = tr.build_snapshot(data_dir, str(retest_path), include_pg=False)
    assert len(snapshot["snapshot_hash"]) == 64
    assert len(snapshot["registry_entries"]) == 16
    assert len(snapshot["retest_verdicts"]) == 4
    assert snapshot["live_included"] is False
    train_rows, test_rows = tr.build_rows(snapshot)
    assert len(train_rows) == 16
    assert sum(1 for r in train_rows if r["label"]) == 5
    assert len(test_rows) == 4
    assert sum(1 for r in test_rows if r["label"]) == 2


def test_dry_run_registers_nothing(fixture_data, tmp_path, capsys):
    data_dir, retest_path = fixture_data
    tr = _load_train_ranker()
    rc = tr.main([
        "--data-dir", str(data_dir), "--retest", str(retest_path),
        "--snapshot-dir", str(tmp_path / "snaps"),
        "--model-registry", str(tmp_path / "model_registry.json"),
    ])
    assert rc == 0
    out = capsys.readouterr().out
    assert "snapshot hash:" in out
    assert "OOS metrics:" in out
    assert "dry-run: nothing registered." in out
    assert not (tmp_path / "model_registry.json").exists()
    snaps = list((tmp_path / "snaps").glob("*.json"))
    assert len(snaps) == 1
    saved = json.loads(snaps[0].read_text(encoding="utf-8"))
    printed_hash = [line.split("snapshot hash: ")[1].strip()
                    for line in out.splitlines()
                    if line.startswith("snapshot hash: ")][0]
    assert saved["snapshot_hash"] == printed_hash
    assert len(printed_hash) == 64


def test_apply_registers_research_model_with_hash(fixture_data, tmp_path):
    data_dir, retest_path = fixture_data
    tr = _load_train_ranker()
    registry_path = tmp_path / "model_registry.json"
    rc = tr.main([
        "--data-dir", str(data_dir), "--retest", str(retest_path),
        "--snapshot-dir", str(tmp_path / "snaps"),
        "--model-registry", str(registry_path), "--apply",
    ])
    assert rc == 0
    from research.strategy_lab.model_registry import ModelRegistry
    from research.strategy_lab.contracts import PromotionStage
    reg = ModelRegistry(str(registry_path))
    assert reg.load() == 1
    entry = reg.list()[0]
    assert entry.stage is PromotionStage.RESEARCH
    assert len(entry.training_snapshot_hash) == 64
    assert entry.oos_metrics.get("accepted") in (True, False)
    assert entry.features
    assert reg.active_model() is None


def test_missing_retest_window_refuses(fixture_data, tmp_path):
    data_dir, _retest_path = fixture_data
    tr = _load_train_ranker()
    with pytest.raises(ValueError, match="no Dec 3 retest verdicts"):
        tr.build_snapshot(data_dir, None, include_pg=False)


def test_pg_extract_refuses_silent_sqlite_fallback(tmp_path):
    # An empty .env must never silently freeze an empty SQLite live
    # section and call it live data: the extract refuses outright.
    tr = _load_train_ranker()
    empty_env = tmp_path / ".env"
    empty_env.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="not postgresql"):
        tr._live_extract_pg(str(empty_env))


def test_snapshot_hash_changes_when_data_changes(fixture_data, tmp_path):
    data_dir, retest_path = fixture_data
    tr = _load_train_ranker()
    first = tr.build_snapshot(data_dir, str(retest_path), include_pg=False)
    entries = json.loads((data_dir / "registry.json").read_text(
        encoding="utf-8"))
    entries[0]["validation"]["samples"] += 1
    (data_dir / "registry.json").write_text(
        json.dumps(entries, ensure_ascii=False), encoding="utf-8")
    second = tr.build_snapshot(data_dir, str(retest_path), include_pg=False)
    assert first["snapshot_hash"] != second["snapshot_hash"]


def test_train_ranker_fails_closed_without_sklearn(monkeypatch):
    import research.strategy_lab.ranker as ranker_mod
    rows = [{
        "candidate_id": f"c{i}",
        "features": {name: float(i) for name in ranker_mod.FEATURE_NAMES},
        "label": (i % 2 == 0),
    } for i in range(12)]
    monkeypatch.setitem(sys.modules, "sklearn", None)
    monkeypatch.setitem(sys.modules, "sklearn.linear_model", None)
    monkeypatch.setitem(sys.modules, "sklearn.pipeline", None)
    monkeypatch.setitem(sys.modules, "sklearn.preprocessing", None)
    with pytest.raises(RuntimeError, match="scikit-learn is not installed"):
        ranker_mod.train_ranker(rows)
