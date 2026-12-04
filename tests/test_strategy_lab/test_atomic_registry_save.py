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
import subprocess
import time
from unittest import mock

import pytest

from research.strategy_lab.contracts import (
    PromotionStage,
    StrategyFamily,
)
from research.strategy_lab.model_registry import (
    MODEL_ID,
    ModelRegistry,
)
from research.strategy_lab.registry import StrategyRegistry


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
