"""Tests for signal_fingerprint_gate. Run: python3 test_signal_fingerprint_gate.py"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from signal_fingerprint_gate import (  # noqa: E402
    fingerprint, load_prior, check_candidate, signal_fingerprint,
    canonical_signal_spec)


def test_normalization():
    a = {"symbol": "eurusd", "direction_sign": 1, "stop_mult": 1.0, "rule": "x"}
    b = {"rule": "x", "stop_mult": 1, "direction": 1, "symbol": " EURUSD "}
    assert fingerprint(a) == fingerprint(b)


def test_audit_groups_reproduced():
    index, cards = load_prior(HERE)
    groups = [v for v in index.values()
              if len({x["card_id"] for x in v if x["kind"] == "canonical"}) > 1]
    assert len(groups) == 8, len(groups)
    assert len(cards) >= 144


def test_duplicate_candidate_rejected_novel_passes():
    doc = json.loads((HERE / "batch-38-bf114-bf116-sealed-cards-2026-12-22.json")
                     .read_text(encoding="utf-8"))
    card = [c for c in doc["cards"] if c["card_id"].startswith("BF115")][0]
    with tempfile.TemporaryDirectory() as td:
        dup = Path(td) / "dup.json"
        dup.write_text(json.dumps({"cards": [
            {"card_id": "BF999_copy", "canonical": card["canonical"]}]}))
        assert check_candidate(dup, HERE)["rejected"] is True
        novel = Path(td) / "novel.json"
        novel.write_text(json.dumps({"cards": [{"card_id": "BF998", "canonical": {
            "symbol": "EURUSD", "rule": "never_seen_xyz", "direction": 1,
            "entry_hour": 3, "hold_hours": 5, "stop_mult": 1.0,
            "max_per_day": 1}}]}))
        assert check_candidate(novel, HERE)["rejected"] is False
        r = subprocess.run([sys.executable, str(HERE / "signal_fingerprint_gate.py"),
                            "check", str(dup)], capture_output=True, text=True)
        assert r.returncode == 2


def _sealed_card(filename, prefix):
    doc = json.loads((HERE / filename).read_text(encoding="utf-8"))
    return [c for c in doc["cards"] if c["card_id"].startswith(prefix)][0]


def test_run174_pair_same_signal_under_different_names_rejected():
    # BF6232 (exploitation) / BF6247 (exploration): identical canonical
    # signal, different rule/*_mech family names. Passed the old gate.
    a = _sealed_card("batch-2077-bf6231-bf6233-sealed-cards-2026-12-22.json",
                     "BF6232")
    b = _sealed_card("batch-2082-bf6246-bf6248-sealed-cards-2026-12-22.json",
                     "BF6247")
    assert a["canonical"] != b["canonical"]  # names differ
    assert signal_fingerprint(a["canonical"]) == \
        signal_fingerprint(b["canonical"])
    assert "rule" not in canonical_signal_spec(b["canonical"])
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        # Renamed copy under a new family/slot vs the full sealed prior.
        cand = dict(b, card_id="BF9999_renamed_copy", slot="diversity",
                    family_class="brand_new_family")
        p = td / "cand.json"
        p.write_text(json.dumps({"cards": [cand]}))
        report = check_candidate(p, HERE)
        assert report["rejected"] is True
        hits = [e["card_id"] for r in report["results"]
                for e in r.get("duplicate_signal_of_prior", [])]
        assert any(h.startswith("BF6232") for h in hits), hits
        # Cross-slot duplicate inside one batch, empty prior.
        empty = td / "empty"
        empty.mkdir()
        p2 = td / "batch.json"
        p2.write_text(json.dumps({"cards": [a, b]}))
        report2 = check_candidate(p2, empty)
        assert report2["rejected"] is True
        verdicts = {r["card_id"][:6]: r["verdict"]
                    for r in report2["results"] if r["kind"] == "canonical"}
        assert verdicts == {"BF6232": "pass",
                            "BF6247": "REJECT_duplicate_signal"}, verdicts
        r = subprocess.run([sys.executable,
                            str(HERE / "signal_fingerprint_gate.py"),
                            "check", str(p)], capture_output=True, text=True)
        assert r.returncode == 2


def test_genuinely_different_signal_passes_and_near_only_warns():
    base = {"symbol": "EURUSD", "rule": "session_cont_x", "direction": 1,
            "entry_hour": 12, "hold_hours": 8, "stop_mult": 1.0,
            "max_per_day": 1, "di_kind": "session_cont",
            "di_params": {"ref_h": 10, "move_k": 0.4}}
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        empty = td / "empty"
        empty.mkdir()
        # Same symbol+rule+direction, different params: near warning only.
        near = dict(base, di_params={"ref_h": 10, "move_k": 0.55})
        p = td / "near.json"
        p.write_text(json.dumps({"cards": [
            {"card_id": "T1", "canonical": base},
            {"card_id": "T2", "canonical": near}]}))
        # near warning is computed against prior; seed prior with T1 sealed
        prior = td / "prior"
        prior.mkdir()
        (prior / "batch-x-sealed-cards.json").write_text(json.dumps(
            {"cards": [{"card_id": "T1", "canonical": base}]}))
        p.write_text(json.dumps({"cards": [
            {"card_id": "T2", "canonical": near}]}))
        report = check_candidate(p, prior)
        assert report["rejected"] is False, report
        assert any(r["kind"] == "near_proximity_warning"
                   for r in report["results"]), report
        # Different symbol/kind/params entirely: clean pass, no warning.
        novel = dict(base, symbol="GBPJPY", rule="other_y",
                     di_kind="vol_regime", di_params={"lb": 24, "thr": 2.0})
        p.write_text(json.dumps({"cards": [
            {"card_id": "T3", "canonical": novel}]}))
        report = check_candidate(p, prior)
        assert report["rejected"] is False, report
        assert not any(r["kind"] == "near_proximity_warning"
                       for r in report["results"]), report


def test_legacy_rule_name_is_computation_id():
    # No explicit kind/params: the rule name is the dispatch key, so two
    # different legacy computations sharing an execution shape are not
    # duplicates; the same rule with the same shape is.
    shape = {"symbol": "XAUUSD", "timeframe": "H1", "entry_hours": [7, 8],
             "hold_hours": 8, "stop_mult": 1.0, "max_per_day": 1,
             "direction_mode": "varying_with_trigger_state"}
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        empty = td / "empty"
        empty.mkdir()
        p = td / "legacy.json"
        p.write_text(json.dumps({"cards": [
            {"card_id": "L1", "canonical": dict(shape, rule="vidya_cross")},
            {"card_id": "L2", "canonical": dict(shape, rule="lehmer_cross")}]}))
        assert check_candidate(p, empty)["rejected"] is False
        p.write_text(json.dumps({"cards": [
            {"card_id": "L1", "canonical": dict(shape, rule="vidya_cross")},
            {"card_id": "L3", "canonical": dict(shape, rule="vidya_cross")}]}))
        assert check_candidate(p, empty)["rejected"] is True


if __name__ == "__main__":
    test_normalization()
    test_audit_groups_reproduced()
    test_duplicate_candidate_rejected_novel_passes()
    test_run174_pair_same_signal_under_different_names_rejected()
    test_genuinely_different_signal_passes_and_near_only_warns()
    test_legacy_rule_name_is_computation_id()
    print("6/6 passed")
