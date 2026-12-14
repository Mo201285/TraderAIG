"""Atomic registry saves (fix/atomic-registry-save).

The 2026-12-04 registry.json corruption happened twice with the same
signature (a stray trailing "]" after the valid list close): the old
_save() truncated the file in place, so a crash mid-write left a torn
file. Both registries now write to a temp file in the same directory
and rename it onto the target, so a crash mid-write leaves the
previous file intact and parseable.

Fail-before: the crash tests fail on the old code -- with no
os.replace call the replace-crash never fires, and with a dump crash
the old code had already truncated the file to zero bytes.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import json
import os
import random
import subprocess
import time
from unittest import mock

import pytest

from research.strategy_lab import registry as registry_module
from research.strategy_lab.contracts import (
    PromotionStage,
    StrategyFamily,
    ValidationReport,
)
from research.strategy_lab.model_registry import (
    MODEL_ID,
    ModelRegistry,
)
from research.strategy_lab.registry import StrategyRegistry
from scripts.strategy_lab_run import _sync_registry_entry, run_all


def _seed_strategy(tmp_path):
    path = tmp_path / "registry.json"
    reg = StrategyRegistry(str(path))
    reg.register("s1", "h", StrategyFamily.OB_MITIGATION, "XAUUSD")
    reg.register("s2", "h", StrategyFamily.OB_MITIGATION, "EURUSD")
    return reg, path


def _seed_model(tmp_path):
    path = tmp_path / "model_registry.json"
    reg = ModelRegistry(str(path))
    reg.register(MODEL_ID, "2026-12-04-v1", "deadbeef" * 8,
                 features=["asset_is_crypto"],
                 feature_importances={"asset_is_crypto": 0.5},
                 oos_metrics={"accepted": True, "auc": 0.75,
                              "calibration_error": 0.05})
    return reg, path


def _assert_intact(path, original_bytes):
    assert path.read_bytes() == original_bytes
    assert json.loads(path.read_text(encoding="utf-8")) is not None
    assert not list(path.parent.glob(".tmp-*.json"))


# ---------------------------------------------------------------------------
# Crash mid-write: the original file survives byte-identical
# ---------------------------------------------------------------------------


def test_strategy_replace_crash_keeps_original(tmp_path):
    reg, path = _seed_strategy(tmp_path)
    original = path.read_bytes()
    with mock.patch.object(os, "replace",
                           side_effect=RuntimeError("simulated crash")):
        with pytest.raises(RuntimeError, match="simulated crash"):
            reg._save()
    _assert_intact(path, original)


def test_strategy_dump_crash_keeps_original(tmp_path):
    reg, path = _seed_strategy(tmp_path)
    original = path.read_bytes()
    with mock.patch("research.strategy_lab.registry.json.dump",
                    side_effect=RuntimeError("simulated crash")):
        with pytest.raises(RuntimeError, match="simulated crash"):
            reg._save()
    _assert_intact(path, original)


def test_model_replace_crash_keeps_original(tmp_path):
    reg, path = _seed_model(tmp_path)
    original = path.read_bytes()
    with mock.patch.object(os, "replace",
                           side_effect=RuntimeError("simulated crash")):
        with pytest.raises(RuntimeError, match="simulated crash"):
            reg._save()
    _assert_intact(path, original)


def test_model_dump_crash_keeps_original(tmp_path):
    reg, path = _seed_model(tmp_path)
    original = path.read_bytes()
    with mock.patch("research.strategy_lab.model_registry.json.dump",
                    side_effect=RuntimeError("simulated crash")):
        with pytest.raises(RuntimeError, match="simulated crash"):
            reg._save()
    _assert_intact(path, original)


# ---------------------------------------------------------------------------
# Round-trip: same bytes format, same entries, same order
# ---------------------------------------------------------------------------


def test_strategy_round_trip_format_identical(tmp_path):
    reg, path = _seed_strategy(tmp_path)
    payload = [e.as_dict() for e in reg._entries.values()]
    raw = path.read_text(encoding="utf-8")
    assert raw == json.dumps(payload, indent=2, ensure_ascii=False)
    assert json.loads(raw) == payload
    loaded = StrategyRegistry(str(path))
    assert loaded.load() == 2
    assert [e.strategy_id for e in loaded._entries.values()] == [
        "s1", "s2"]
    assert loaded.get("s1").stage is PromotionStage.RESEARCH


def test_model_round_trip_format_identical(tmp_path):
    reg, path = _seed_model(tmp_path)
    reg.register(MODEL_ID, "2026-12-04-v2", "cafebabe" * 8,
                 features=["asset_is_crypto"],
                 feature_importances={"asset_is_crypto": 0.5},
                 oos_metrics={"accepted": True, "auc": 0.7,
                              "calibration_error": 0.06})
    payload = [e.as_dict() for e in reg._entries.values()]
    raw = path.read_text(encoding="utf-8")
    assert raw == json.dumps(payload, indent=2, ensure_ascii=False)
    assert json.loads(raw) == payload
    loaded = ModelRegistry(str(path))
    assert loaded.load() == 2
    assert [e.key for e in loaded._entries.values()] == [
        "candidate-ranker@2026-12-04-v1",
        "candidate-ranker@2026-12-04-v2"]


def test_save_without_path_is_a_noop():
    StrategyRegistry()._save()
    ModelRegistry()._save()


# ---------------------------------------------------------------------------
# Concurrent writers: every read parses, always (no torn reads)
# ---------------------------------------------------------------------------

_WORKER_SCRIPT = """
import sys
sys.path.insert(0, sys.argv[1])
from research.strategy_lab.contracts import StrategyFamily
from research.strategy_lab.registry import StrategyRegistry

root, target, worker, count = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
reg = StrategyRegistry(target)
reg.load()
for i in range(count):
    reg.register("w%d-s%d" % (worker, i), "h",
                 StrategyFamily.OB_MITIGATION, "XAUUSD")
"""


def test_parallel_writers_never_tear_a_read(tmp_path):
    """Four processes save the same file while a reader polls it.

    Every read must parse: the rename makes each read see the old or
    the new file, never a half-written one. (This is a property check,
    not the fail-before proof -- the crash tests above are the
    deterministic proof. The final content is last-writer-wins by
    design -- its exact size depends on the interleaving, so the test
    asserts coherence (parses, known ids, all seeds, no duplicates),
    not an exact count.)
    """
    repo_root = str(Path(__file__).resolve().parents[2])
    target = tmp_path / "registry.json"
    reg, _ = _seed_strategy(tmp_path)
    for i in range(38):
        reg.register("seed-%02d" % i, "h",
                     StrategyFamily.OB_MITIGATION, "XAUUSD")
    worker_script = tmp_path / "atomic_writer.py"
    worker_script.write_text(_WORKER_SCRIPT, encoding="utf-8")
    procs = [
        subprocess.Popen(
            [sys.executable, str(worker_script), repo_root,
             str(target), str(w), "25"])
        for w in range(4)
    ]
    reads = 0
    deadline = time.time() + 60
    try:
        while any(p.poll() is None for p in procs):
            if time.time() > deadline:
                raise AssertionError("parallel writers timed out")
            try:
                # Read through the production load(): its bounded
                # PermissionError retry is the path under test -- a
                # transient open failure must not escape, and if the
                # retry is ever exhausted the test must fail loudly.
                StrategyRegistry(str(target)).load()
                reads += 1
            except FileNotFoundError:
                pass
            time.sleep(0.001)
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
    assert all(p.wait() == 0 for p in procs)
    assert reads > 0, "reader never got a successful read"
    final_reg = StrategyRegistry(str(target))
    final_reg.load()
    final = [e.as_dict() for e in final_reg._entries.values()]
    # Last-writer-wins with load-at-start: each worker's save holds the
    # seeds plus whatever it had loaded plus its own 25, so the final
    # count depends on the interleaving (65..140). What is fixed: the
    # file parses, every id is known, seeds are all present, no id is
    # duplicated -- the snapshot is always coherent, never torn.
    ids = [e["strategy_id"] for e in final]
    assert 65 <= len(final) <= 140
    assert len(set(ids)) == len(ids)
    seeds = {"s1", "s2"} | {"seed-%02d" % i for i in range(38)}
    assert seeds <= set(ids)
    assert all(i in seeds or (i.startswith("w") and "-s" in i)
               for i in ids)


# ---------------------------------------------------------------------------
# Retry with backoff: survives a hold longer than the old 1s bound
# ---------------------------------------------------------------------------


def _flaky_replace_hold(path, hold_seconds, clock, attempts):
    """os.replace fake: PermissionError until the simulated clock passes
    the hold, then the real replace. Counts attempts. The clock only
    advances through the fake sleep, so no real time passes.
    """
    real_replace = os.replace

    def flaky(src, dst):
        attempts["n"] += 1
        if dst == str(path) and clock["t"] < hold_seconds:
            raise PermissionError("simulated hold")
        return real_replace(src, dst)

    return flaky


def test_replace_retry_survives_hold_longer_than_old_bound(tmp_path):
    """A 5s hold no longer fails the save; the old 1s bound would.

    The old retry was 20 x 50ms = 1s total. The simulated clock holds
    the destination for 5s (a scanner locking the file, as cycle 1
    saw); the new backoff spans ~17s, so the write lands. Fail-before:
    on the old code the retry exhausts after 1s of simulated time and
    the save raises PermissionError.
    """
    reg, path = _seed_strategy(tmp_path)
    clock = {"t": 0.0}
    attempts = {"n": 0}

    def fake_sleep(seconds):
        clock["t"] += seconds

    with mock.patch.object(
            os, "replace",
            side_effect=_flaky_replace_hold(path, 5.0, clock, attempts)):
        with mock.patch.object(time, "sleep", side_effect=fake_sleep):
            reg._save()
    assert attempts["n"] > 1
    assert clock["t"] > 1.0  # the hold outlasted the old 1s bound
    loaded = StrategyRegistry(str(path))
    assert loaded.load() == 2
    assert loaded.get("s1").stage is PromotionStage.RESEARCH


def test_model_replace_retry_survives_hold_longer_than_old_bound(tmp_path):
    """Same hold, model registry: the mirrored helper shares the fix."""
    reg, path = _seed_model(tmp_path)
    clock = {"t": 0.0}
    attempts = {"n": 0}

    def fake_sleep(seconds):
        clock["t"] += seconds

    with mock.patch.object(
            os, "replace",
            side_effect=_flaky_replace_hold(path, 5.0, clock, attempts)):
        with mock.patch.object(time, "sleep", side_effect=fake_sleep):
            reg._save()
    assert attempts["n"] > 1
    assert clock["t"] > 1.0
    loaded = ModelRegistry(str(path))
    assert loaded.load() == 1  # _seed_model registers one version


# ---------------------------------------------------------------------------
# Batched saves: one write per variant / per asset, nothing lost
# ---------------------------------------------------------------------------


def _counting_write(calls):
    """Wrap the real _atomic_write_json, recording each target path."""
    real_write = registry_module._atomic_write_json

    def counting(path_arg, payload):
        calls.append(str(path_arg))
        return real_write(path_arg, payload)

    return counting


def _passing_report(sid, asset="XAUUSD"):
    return ValidationReport(strategy_id=sid, asset=asset, passed=True,
                            gates={"positive_ev": True})


def test_batch_saves_writes_once_for_register_attach_promote(tmp_path):
    """Three mutating calls inside batch_saves cost exactly one write."""
    path = tmp_path / "registry.json"
    reg = StrategyRegistry(str(path))
    calls = []
    with mock.patch.object(registry_module, "_atomic_write_json",
                           side_effect=_counting_write(calls)):
        with reg.batch_saves():
            reg.register("s1", "h", StrategyFamily.OB_MITIGATION, "XAUUSD",
                         timeframe="M15")
            reg.attach_validation("s1", _passing_report("s1"))
            reg.promote("s1", _passing_report("s1"))
    assert len(calls) == 1
    loaded = StrategyRegistry(str(path))
    assert loaded.load() == 1
    entry = loaded.get("s1")
    assert entry.stage is PromotionStage.CANDIDATE
    assert entry.validation is not None and entry.validation.passed


def test_batch_saves_nests_and_flushes_once_at_outer_exit(tmp_path):
    path = tmp_path / "registry.json"
    reg = StrategyRegistry(str(path))
    calls = []
    with mock.patch.object(registry_module, "_atomic_write_json",
                           side_effect=_counting_write(calls)):
        with reg.batch_saves():
            reg.register("s1", "h", StrategyFamily.OB_MITIGATION, "XAUUSD")
            with reg.batch_saves():
                reg.attach_validation("s1", _passing_report("s1"))
            assert calls == []  # inner exit: still deferred
        assert len(calls) == 1
    loaded = StrategyRegistry(str(path))
    assert loaded.load() == 1
    assert loaded.get("s1").validation is not None


def test_batch_saves_flushes_on_exception(tmp_path):
    """A crash mid-batch still lands the mutations made before it.

    That matches the old behaviour, where each mutation was already
    on disk before the failure point; the batch only coalesces the
    writes, it never drops them.
    """
    path = tmp_path / "registry.json"
    reg = StrategyRegistry(str(path))
    calls = []
    with mock.patch.object(registry_module, "_atomic_write_json",
                           side_effect=_counting_write(calls)):
        with pytest.raises(RuntimeError, match="boom"):
            with reg.batch_saves():
                reg.register("s1", "h", StrategyFamily.OB_MITIGATION,
                             "XAUUSD")
                raise RuntimeError("boom")
    assert len(calls) == 1
    loaded = StrategyRegistry(str(path))
    assert loaded.load() == 1


def test_sync_registry_entry_writes_once_per_variant(tmp_path):
    """One _sync_registry_entry call costs one registry write."""
    path = tmp_path / "registry.json"
    reg = StrategyRegistry(str(path))
    calls = []
    with mock.patch.object(registry_module, "_atomic_write_json",
                           side_effect=_counting_write(calls)):
        _sync_registry_entry(reg, "xauusd:ob_mitigation:v0:m15", "h",
                             StrategyFamily.OB_MITIGATION, "XAUUSD",
                             _passing_report("xauusd:ob_mitigation:v0:m15"))
    assert len(calls) == 1
    entry = reg.get("xauusd:ob_mitigation:v0:m15")
    assert entry.stage is PromotionStage.CANDIDATE
    assert entry.validation is not None and entry.validation.passed


def _synthetic_csv(path, bars=3000, seed=7):
    rng = random.Random(seed)
    price = 50000.0
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("timestamp,open,high,low,close,volume,tick_volume\n")
        for i in range(bars):
            price *= 1 + rng.uniform(-0.0004, 0.0004)
            o = price
            c = price * (1 + rng.uniform(-0.0004, 0.0004))
            fh.write("%d,%.2f,%.2f,%.2f,%.2f,10,10\n"
                     % (1767000000 + i * 60, o, max(o, c) * 1.0001,
                        min(o, c) * 0.9999, c))


def test_run_all_writes_registry_once_per_asset(tmp_path):
    """A full asset run (40 variants) costs one registry write."""
    _synthetic_csv(tmp_path / "ethusd.csv")
    calls = []
    with mock.patch.object(registry_module, "_atomic_write_json",
                           side_effect=_counting_write(calls)):
        summary = run_all(source="csv", count=3000,
                          csv_path=tmp_path / "ethusd.csv",
                          output_dir=tmp_path, assets=["ethusd"],
                          generation_guard=True)
    assert summary["assets"]["ethusd"]["variant_count"] == 40
    registry_calls = [c for c in calls if c.endswith("registry.json")]
    assert len(registry_calls) == 1
    reg = StrategyRegistry(tmp_path / "registry.json")
    # Only variants with observations get an entry (24 of 40 here);
    # every synced variant has exactly one validation report.
    assert reg.load() == len(summary["validation_reports"])
    assert all(e.validation is not None for e in reg.list())
