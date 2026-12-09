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
    with pytest.raises(ValueError, match="no retest verdicts"):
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


# ---------------------------------------------------------------------------
# Charter road step 3: live-extract cutoff (a), veto->strategy join (b),
# engine-guard wiring (c), rank-queue wiring (d).
# ---------------------------------------------------------------------------

CUTOFF = 1796083200.0  # 2026-12-01 00:00 UTC (train_ranker.LIVE_CUTOFF_EPOCH)


class _FakeURL:
    def __init__(self, backend="postgresql"):
        self._backend = backend

    def get_backend_name(self):
        return self._backend


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return list(self._rows)


class _FakeConn:
    """A connection that records the SQL + bound params and applies the
    cutoff the way PostgreSQL would, so the test proves the code passes
    the cutoff -- not just that the SQL mentions it."""

    def __init__(self, rows):
        self._rows = rows
        self.seen = []

    def execute(self, stmt, params=None):
        sql = str(stmt)
        params = dict(params or {})
        self.seen.append((sql, params))
        if "round_trips" in sql:
            return _FakeResult(self._rows["trips"])
        if "risk_vetoes" in sql:
            cutoff = params.get("cutoff", float("inf"))
            return _FakeResult(
                [r for r in self._rows["vetoes"] if r[0] < cutoff])
        if "experiences" in sql:
            return _FakeResult(self._rows["experiences"])
        raise AssertionError(f"unexpected SQL: {sql}")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeEngine:
    def __init__(self, rows, backend="postgresql"):
        self.url = _FakeURL(backend)
        self._rows = rows
        self.conn = None

    def begin(self):
        self.conn = _FakeConn(self._rows)
        return self.conn


def _gate_check(strategy_id):
    return [{"name": "strategy_gate",
             "detail": {"strategy_id": strategy_id}}]


def test_live_extract_cutoff_excludes_post_cutoff_rows():
    tr = _load_train_ranker()
    rows = {
        "trips": [("BTCUSD", 30, 0.3333, -2.9163)],
        "vetoes": [
            (CUTOFF - 100.0, _gate_check("btcusd:ob_mitigation:v3")),
            (CUTOFF + 100.0, _gate_check("btcusd:ob_mitigation:v3")),
        ],
        "experiences": [("uuid-1", 5)],
    }
    engine = _FakeEngine(rows)
    live = tr._live_extract_pg(engine=engine, registry_ids={
        "btcusd:ob_mitigation:v3"})
    assert live["live_cutoff_epoch"] == CUTOFF
    assert live["live_cutoff_iso"] == "2026-12-01T00:00:00Z"
    assert live["trips_by_asset"]["BTCUSD"]["trips"] == 30
    # Only the pre-cutoff veto is counted; the post-cutoff one never
    # reaches the parser (the WHERE clause filters it).
    assert live["vetoes_by_strategy"] == {"btcusd:ob_mitigation:v3": 1}
    assert live["veto_attribution"] == {"attributed": 1,
                                        "unattributed": 0,
                                        "unknown_strategy": 0}
    sqls = [sql for sql, _ in engine.conn.seen]
    assert any("closed_at < :cutoff" in s for s in sqls)
    assert any("recorded_at < :cutoff" in s for s in sqls)
    assert any("timestamp < :cutoff" in s for s in sqls)
    assert all(params.get("cutoff") == CUTOFF
               for _sql, params in engine.conn.seen)


def test_veto_strategy_join_counts_attribution_honestly():
    tr = _load_train_ranker()
    rows = {
        "trips": [],
        "vetoes": [
            # Attributable: strategy_gate names a registry strategy.
            (CUTOFF - 10.0, _gate_check("btcusd:ob_mitigation:v3")),
            (CUTOFF - 20.0, _gate_check("btcusd:ob_mitigation:v3")),
            (CUTOFF - 30.0, _gate_check(
                "btcusd:ict_liquidity_sweep_reversal:v7")),
            # Attributable through a non-strategy_gate check (fallback).
            (CUTOFF - 40.0, [{"name": "other_gate",
                              "detail": {"strategy_id":
                                         "btcusd:ob_mitigation:v2"}}]),
            # JSON string form (TEXT column) parses the same way.
            (CUTOFF - 50.0, json.dumps(
                _gate_check("btcusd:ob_mitigation:v1"))),
            # Unattributable: the key is present but None.
            (CUTOFF - 60.0, _gate_check(None)),
            # Unattributable: no strategy_id in any check detail.
            (CUTOFF - 70.0, [{"name": "strategy_gate", "detail": {}}]),
            # Unknown: a strategy_id outside the registry.
            (CUTOFF - 80.0, _gate_check("eurusd:ob_mitigation:v9")),
        ],
        "experiences": [],
    }
    engine = _FakeEngine(rows)
    registry_ids = {"btcusd:ob_mitigation:v3",
                    "btcusd:ict_liquidity_sweep_reversal:v7",
                    "btcusd:ob_mitigation:v2",
                    "btcusd:ob_mitigation:v1"}
    live = tr._live_extract_pg(engine=engine, registry_ids=registry_ids)
    assert live["vetoes_by_strategy"] == {
        "btcusd:ob_mitigation:v3": 2,
        "btcusd:ict_liquidity_sweep_reversal:v7": 1,
        "btcusd:ob_mitigation:v2": 1,
        "btcusd:ob_mitigation:v1": 1,
    }
    assert live["veto_attribution"] == {"attributed": 5,
                                        "unattributed": 2,
                                        "unknown_strategy": 1}


def test_vetoes_map_to_assets_through_registry_entries():
    tr = _load_train_ranker()
    snapshot = {
        "registry_entries": [
            {"strategy_id": "btcusd:ob_mitigation:v3", "asset": "BTCUSD"},
            {"strategy_id": "xauusd:ob_mitigation:v0", "asset": "XAUUSD"},
        ],
        "live": {
            "trips_by_asset": {"BTCUSD": {"trips": 30, "win_rate": 0.33,
                                          "ev": -2.9}},
            "vetoes_by_strategy": {
                "btcusd:ob_mitigation:v3": 52,
                # Unknown strategy ids never reach a per-asset total.
                "eurusd:ob_mitigation:v9": 7,
            },
        },
    }
    assets = tr._live_assets_for_snapshot(snapshot)
    assert assets["BTCUSD"]["vetoes"] == 52
    assert assets["BTCUSD"]["trips"] == 30
    assert "EURUSD" not in assets
    assert assets.get("XAUUSD", {"vetoes": 0})["vetoes"] == 0


def test_apply_refuses_while_engine_runs(monkeypatch, fixture_data,
                                         tmp_path, capsys):
    tr = _load_train_ranker()
    import research.strategy_lab.model_registry as model_reg
    monkeypatch.setattr(model_reg, "model_engine_guard", lambda: True)
    data_dir, retest_path = fixture_data
    registry_path = tmp_path / "model_registry.json"
    rc = tr.main([
        "--data-dir", str(data_dir), "--retest", str(retest_path),
        "--snapshot-dir", str(tmp_path / "snaps"),
        "--model-registry", str(registry_path), "--apply",
    ])
    assert rc == 1
    assert "refusing --apply" in capsys.readouterr().out
    assert not registry_path.exists()


def test_rank_queue_without_approved_model_is_unchanged(
        fixture_data, tmp_path, capsys):
    tr = _load_train_ranker()
    data_dir, retest_path = fixture_data
    rc = tr.main([
        "--data-dir", str(data_dir), "--retest", str(retest_path),
        "--snapshot-dir", str(tmp_path / "snaps"),
        "--model-registry", str(tmp_path / "model_registry.json"),
        "--rank-queue",
    ])
    assert rc == 0
    out = capsys.readouterr().out
    assert "no active approved model; queue unchanged (input order)." in out
    # The fixture's candidate entries, in registry order.
    listed = [line.strip() for line in out.splitlines()
              if line.startswith("  ")]
    assert listed[0] == "btcusd:ict_liquidity_sweep_reversal:v0"
    assert len(listed) == 16


def _separable_fixture(tmp_path):
    """Registry + retest where the label is perfectly determined by the
    asset class (crypto passes, forex fails), so the retrained OOS is
    accepted by construction. 24 train rows, 8 test rows."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    entries = []
    for i in range(12):
        entries.append(_entry(
            f"btcusd:ict_liquidity_sweep_reversal:v{i}", "BTCUSD",
            "ict_liquidity_sweep_reversal", "crypto", 40 + i * 3,
            passed=True, ev=0.25))
    for i in range(12):
        entries.append(_entry(
            f"eurusd:ob_mitigation:v{i}", "EURUSD",
            "ob_mitigation", "forex", 35 + i * 2,
            passed=False, ev=-0.1))
    (data_dir / "registry.json").write_text(
        json.dumps(entries, ensure_ascii=False), encoding="utf-8")
    (data_dir / "results.json").write_text(json.dumps({
        "run_id": "run_fixture", "ran_at": "2026-11-29T17:25:32Z",
        "source": "mt5", "count": 3000}), encoding="utf-8")
    retest = {"results": {}}
    for i in range(4):
        retest["results"][f"btcusd:ict_liquidity_sweep_reversal:v{i}"] = {
            "passed": True, "trades": 60}
    for i in range(4):
        retest["results"][f"eurusd:ob_mitigation:v{i}"] = {
            "passed": False, "trades": 55}
    retest_path = tmp_path / "retest.json"
    retest_path.write_text(json.dumps(retest), encoding="utf-8")
    return data_dir, retest_path


def test_rank_queue_ranks_with_approved_model(tmp_path, capsys):
    tr = _load_train_ranker()
    from research.strategy_lab.model_registry import (
        MODEL_ID, ModelRegistry)
    data_dir, retest_path = _separable_fixture(tmp_path)
    snap_dir = tmp_path / "snaps"
    registry_path = tmp_path / "model_registry.json"
    # Dry-run first: freeze the snapshot the model will be retrained
    # from, and prove its OOS is accepted.
    rc = tr.main([
        "--data-dir", str(data_dir), "--retest", str(retest_path),
        "--snapshot-dir", str(snap_dir),
        "--model-registry", str(registry_path),
    ])
    assert rc == 0
    snaps = list(snap_dir.glob("*.json"))
    assert len(snaps) == 1
    snapshot = json.loads(snaps[0].read_text(encoding="utf-8"))
    _model, oos_metrics, _tr, _te = tr.retrain_from_snapshot(snapshot)
    assert oos_metrics["accepted"] is True
    # Register with the real OOS metrics and promote to production.
    reg = ModelRegistry(str(registry_path))
    reg.register(MODEL_ID, "2026-12-04-v1",
                 snapshot["snapshot_hash"], oos_metrics=oos_metrics)
    key = f"{MODEL_ID}@2026-12-04-v1"
    for _ in range(4):
        assert reg.promote(key) is True
    assert reg.active_model() is not None
    # --rank-queue now ranks: crypto candidates first.
    rc = tr.main([
        "--data-dir", str(data_dir), "--retest", str(retest_path),
        "--snapshot-dir", str(snap_dir),
        "--model-registry", str(registry_path), "--rank-queue",
    ])
    assert rc == 0
    out = capsys.readouterr().out
    assert f"ranked by {key}" in out
    ranked = [line.strip().split(": p=")[0] for line in out.splitlines()
              if line.startswith("  ") and ": p=" in line]
    assert len(ranked) == 24
    assert all(sid.startswith("btcusd:") for sid in ranked[:12])
    assert all(sid.startswith("eurusd:") for sid in ranked[12:])


def test_retrain_from_snapshot_is_deterministic(tmp_path):
    tr = _load_train_ranker()
    data_dir, retest_path = _separable_fixture(tmp_path)
    snapshot = tr.build_snapshot(data_dir, str(retest_path),
                                 include_pg=False)
    first = tr.retrain_from_snapshot(snapshot)[1]
    second = tr.retrain_from_snapshot(snapshot)[1]
    assert first == second


def test_find_snapshot_refuses_unknown_hash(tmp_path):
    tr = _load_train_ranker()
    with pytest.raises(ValueError, match="no snapshot"):
        tr.find_snapshot(tmp_path, "0" * 64)
