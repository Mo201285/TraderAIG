"""Generation-loops panel must read live registries, never stale constants.

2026-12-26 repair carried into the repo: the producer hardcoded
``bf_registry``/``template_index`` behind a fresh ``as_of`` timestamp, so the
operator panel presented stale counts as live. Counts now come from the
governing registry files at production time; an unreadable source is a
named unavailable (``None``), never zero and never the old constant.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PRODUCER_PATH = REPO_ROOT / "scripts" / "operator_panels_producer.py"

spec = importlib.util.spec_from_file_location(
    "operator_panels_producer", PRODUCER_PATH)
producer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(producer)

ALLOWED = {"bf_registry", "template_index", "bf_slots_empty",
           "bf_slots_total", "nc_registry", "nc_slots_empty",
           "nc_slots_total", "production_strategies", "survivors",
           "holdout_opened", "note"}
FORBIDDEN = {"account_id", "login", "balance", "equity", "order_id",
             "ticket", "position_id", "deal_id"}


def _goal(tmp_path, *, bf_lines=5, nc_lines=3, templates=4):
    hf = tmp_path / "hidden_files"
    (hf / "proof-funnel").mkdir(parents=True)
    (hf / "proof-funnel" / "trial-registry.jsonl").write_text(
        "".join('{"trial": %d}\n' % i for i in range(bf_lines)),
        encoding="utf-8")
    nc_dir = hf / "next-month-competition-generation"
    nc_dir.mkdir(parents=True)
    (nc_dir / "trial-registry.jsonl").write_text(
        "".join('{"trial": %d}\n' % i for i in range(nc_lines)),
        encoding="utf-8")
    (nc_dir / "loop-run-1-scheduled-summary.json").write_text(
        json.dumps({"slots_left_empty": "12 of 12"}), encoding="utf-8")
    bf_dir = hf / "brightfunded-sealed-generation"
    bf_dir.mkdir(parents=True)
    (bf_dir / "run1-summary.json").write_text(
        json.dumps({"slots_empty": {"a": 20, "b": 16}}), encoding="utf-8")
    prod = tmp_path / "files" / "brightfunded-free-1k" / "production"
    prod.mkdir(parents=True)
    (prod / "template_index.json").write_text(
        json.dumps({"entries": [{}] * templates}), encoding="utf-8")
    return str(tmp_path)


def test_live_counts_match_governing_files(tmp_path):
    panel = producer.generation_loops_panel(_goal(tmp_path))
    d = panel["data"]
    assert set(d) == ALLOWED
    assert not (set(d) & FORBIDDEN)
    assert d["bf_registry"] == 5
    assert d["nc_registry"] == 3
    assert d["template_index"] == 4
    assert d["bf_slots_empty"] == 36 and d["nc_slots_empty"] == 12
    assert d["production_strategies"] == 0 and d["survivors"] == 0
    assert d["holdout_opened"] is False
    assert "live count" in panel["source"]


def test_counts_follow_registry_growth(tmp_path):
    goal = _goal(tmp_path, bf_lines=5)
    assert producer.generation_loops_panel(goal)["data"]["bf_registry"] == 5
    registry = (tmp_path / "hidden_files" / "proof-funnel"
                / "trial-registry.jsonl")
    with registry.open("a", encoding="utf-8") as f:
        f.write('{"trial": 99}\n')
    assert producer.generation_loops_panel(goal)["data"]["bf_registry"] == 6


def test_unreadable_registry_is_none_not_stale(tmp_path):
    assert producer.count_lines("/nonexistent/trial-registry.jsonl") is None
    panel = producer.generation_loops_panel(str(tmp_path / "empty-goal"))
    d = panel["data"]
    assert d["bf_registry"] is None
    assert d["nc_registry"] is None
    assert d["template_index"] is None
    assert "unavailable, not zero" in d["note"]


def test_no_hardcoded_stale_counts_in_source():
    src = PRODUCER_PATH.read_text(encoding="utf-8")
    assert "52882" not in src
    assert '"template_index": 237' not in src
    assert '"bf_registry": 52894' not in src
