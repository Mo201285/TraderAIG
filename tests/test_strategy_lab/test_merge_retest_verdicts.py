"""Merge-rule tests (charter road step 3).

The Dec 4 cycle's per-asset windows are not uniform -- the worker
serves only the history its terminal holds -- so the merge must qualify
each window before accepting its verdicts: a 2024 EURUSD window is not
a retest of this cycle, and a USDCAD window overlapping validation by
28% is not OOS evidence. Newest qualifying verdict wins; a rejected
window falls back to an older qualifying one, and a rejection with no
fallback leaves the asset with no rows. Nothing is silently dropped.
"""

import importlib.util
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_merge():
    spec = importlib.util.spec_from_file_location(
        "merge_retest_verdicts",
        REPO_ROOT / "scripts" / "merge_retest_verdicts.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _verdict(strategy_id, asset, passed, trades=60):
    return {"strategy_id": strategy_id, "asset": asset,
            "passed": passed, "trades": trades,
            "expected_value": 0.2 if passed else -0.2,
            "profit_factor": 1.5 if passed else 0.7}


def _file(path, windows, results):
    path.write_text(json.dumps(
        {"results": results, "windows": windows}, ensure_ascii=False),
        encoding="utf-8")


def _window(fetched_range):
    return {"fetched_range_utc": fetched_range,
            "fetched": 5000, "strategies_reported": 2,
            "disjoint_from_validation": True}


def test_newest_qualifying_window_wins(tmp_path):
    mod = _load_merge()
    old = tmp_path / "retest_mt5_dec3.json"
    new = tmp_path / "retest_mt5_dec4.json"
    _file(old, {"BTCUSD": _window("2026-12-01 00:23 -> 2026-12-03 12:26")},
          {"btcusd:ict_liquidity_sweep_reversal:v3":
           _verdict("btcusd:ict_liquidity_sweep_reversal:v3", "BTCUSD", False)})
    _file(new, {"BTCUSD": _window("2026-12-01 09:02 -> 2026-12-04 20:24")},
          {"btcusd:ict_liquidity_sweep_reversal:v3":
           _verdict("btcusd:ict_liquidity_sweep_reversal:v3", "BTCUSD", True)})
    merged = mod.merge_retest_files([str(old), str(new)])
    row = merged["results"]["btcusd:ict_liquidity_sweep_reversal:v3"]
    assert row["passed"] is True
    assert row["merge_source"] == "retest_mt5_dec4.json"
    assert merged["merge"]["per_asset"]["BTCUSD"]["decision"] == "accepted"


def test_small_overlap_qualifies(tmp_path):
    # NZDUSD Dec 4: 180/5686 minutes (3.2%) before the validation end.
    mod = _load_merge()
    cycle = tmp_path / "retest_mt5_dec4.json"
    _file(cycle, {"NZDUSD": _window("2026-11-30 21:39 -> 2026-12-04 20:25")},
          {"nzdusd:ict_liquidity_sweep_reversal:v7":
           _verdict("nzdusd:ict_liquidity_sweep_reversal:v7", "NZDUSD", False)})
    merged = mod.merge_retest_files([str(cycle)])
    assert merged["merge"]["per_asset"]["NZDUSD"]["decision"] == "accepted"
    assert merged["merge"]["per_asset"]["NZDUSD"]["overlap_fraction"] == 0.0317
    assert "nzdusd:ict_liquidity_sweep_reversal:v7" in merged["results"]


def test_large_overlap_falls_back_to_older_cycle(tmp_path):
    # USDCAD Dec 4 overlaps validation by 27.9% -> rejected; the Dec 3
    # verdict (0.3% overlap) stands, and the rejection is recorded.
    mod = _load_merge()
    old = tmp_path / "retest_mt5_dec3.json"
    new = tmp_path / "retest_mt5_dec4.json"
    _file(old, {"USDCAD": _window("2026-12-01 00:27 -> 2026-12-03 12:27")},
          {"usdcad:ict_liquidity_sweep_reversal:v7":
           _verdict("usdcad:ict_liquidity_sweep_reversal:v7", "USDCAD", True)})
    _file(new, {"USDCAD": _window("2026-11-30 01:16 -> 2026-12-03 12:57")},
          {"usdcad:ict_liquidity_sweep_reversal:v7":
           _verdict("usdcad:ict_liquidity_sweep_reversal:v7", "USDCAD", True,
                    trades=81)})
    merged = mod.merge_retest_files([str(old), str(new)])
    row = merged["results"]["usdcad:ict_liquidity_sweep_reversal:v7"]
    assert row["merge_source"] == "retest_mt5_dec3.json"
    assert row["trades"] == 60  # the Dec 3 verdict, not the Dec 4 one
    rec = merged["merge"]["per_asset"]["USDCAD"]
    assert rec["decision"] == "accepted"
    assert len(rec.get("rejected_newer", [])) == 1
    assert rec["rejected_newer"][0]["overlap_fraction"] == 0.2794


def test_ancient_window_rejected_with_no_fallback(tmp_path):
    # EURUSD Dec 4 is 2024 bars: the window ends before validation, so
    # no verdict from it may enter the test set, and there is no older
    # EURUSD cycle to fall back to.
    mod = _load_merge()
    cycle = tmp_path / "retest_mt5_dec4.json"
    _file(cycle, {"EURUSD": _window("2024-08-15 17:22 -> 2024-08-21 04:44")},
          {"eurusd:ob_mitigation:v3":
           _verdict("eurusd:ob_mitigation:v3", "EURUSD", True)})
    merged = mod.merge_retest_files([str(cycle)])
    assert merged["results"] == {}
    rec = merged["merge"]["per_asset"]["EURUSD"]
    assert rec["decision"] == "rejected"
    assert "before the validation end" in rec["reason"]


def test_cli_writes_merged_file(tmp_path):
    mod = _load_merge()
    cycle = tmp_path / "retest_mt5_dec4.json"
    _file(cycle, {"BTCUSD": _window("2026-12-01 09:02 -> 2026-12-04 20:24")},
          {"btcusd:ob_mitigation:v3":
           _verdict("btcusd:ob_mitigation:v3", "BTCUSD", True)})
    out = tmp_path / "merged.json"
    assert mod.main(["--inputs", str(cycle), "--output", str(out)]) == 0
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["merge"]["strategies"] == 1
    assert saved["merge"]["passed"] == 1


def test_window_starting_at_validation_end_accepted(tmp_path):
    # The Match-Trader retest window starts exactly at the validation
    # end (2026-12-01 00:39): 0% overlap, so it is accepted, not
    # treated as overlapping the validation window.
    mod = _load_merge()
    cycle = tmp_path / "retest_matchtrader_dec7.json"
    _file(cycle, {"EURUSD": _window("2026-12-01 00:39 -> 2026-12-07 02:30")},
          {"eurusd:ob_mitigation:v3":
           _verdict("eurusd:ob_mitigation:v3", "EURUSD", True)})
    merged = mod.merge_retest_files([str(cycle)])
    rec = merged["merge"]["per_asset"]["EURUSD"]
    assert rec["decision"] == "accepted"
    assert rec["overlap_fraction"] == 0.0
    assert "eurusd:ob_mitigation:v3" in merged["results"]


def test_window_without_range_rejected(tmp_path):
    # A window that records no fetched range cannot be placed against
    # the validation end: rejected, and its verdicts never enter.
    mod = _load_merge()
    cycle = tmp_path / "retest_matchtrader_dec7.json"
    window = {"fetched": 5000, "strategies_reported": 2,
              "disjoint_from_validation": True}
    _file(cycle, {"EURUSD": window},
          {"eurusd:ob_mitigation:v3":
           _verdict("eurusd:ob_mitigation:v3", "EURUSD", True)})
    merged = mod.merge_retest_files([str(cycle)])
    assert merged["results"] == {}
    rec = merged["merge"]["per_asset"]["EURUSD"]
    assert rec["decision"] == "rejected"
    assert "no fetched range" in rec["reason"]
