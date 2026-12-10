"""The unified read-only clearance index: one reader, four files, the
December file read (gap only when it cannot be read), and the venue
intersection deciding USDCNH.
"""
import json
from pathlib import Path

from operations import clearance_index as ci


def _repo_root():
    return Path(__file__).resolve().parents[2]


def _write_doc(path, entries, **top):
    doc = {"account": "99999999", "venue": "mt5",
           "updated_at": "2026-12-10T00:00:00Z", "cleared": entries}
    doc.update(top)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return doc


def _entry(strategy_id, asset, status="active"):
    return {
        "strategy_id": strategy_id,
        "asset": asset,
        "family": "ict_liquidity_sweep_reversal",
        "decision": "cleared",
        "status": status,
        "cleared_at": "2026-12-10T00:00:00Z",
        "cleared_by": "governance (user decision)",
        "condition": None,
        "revocation_reason": ("live costs above snapshot"
                              if status == "revoked" else None),
        "revoked_at": ("2026-12-10T01:00:00Z"
                       if status == "revoked" else None),
        "venue": "mt5",
        "evidence": {
            "bars_m1": 6000,
            "trades": 37,
            "win_rate": 0.6,
            "ev_r": 0.489,
            "pf": 2.39,
            "max_drawdown_r": 1.0,
            "oos_ev": 1.14,
            "walkforward": "4/4",
            "survival": 0.977,
            "gates_passed": "7/7",
            "sensitivity": {"core_ok": True, "cost_r": 0.1, "ev_r": 0.03,
                            "pf": 1.06},
            "variant_hash_match": True,
            "verdicts_file": "hidden_files/x.json",
            "verdicts_sha256": "a" * 64,
            "window_utc": "2026-12-01 00:00 -> 2026-12-07 04:41",
        },
    }


# -- the four real files ------------------------------------------------------

EXPECTED_ACTIVE_IDS = {
    # FundingPips (8)
    "audusd:ict_liquidity_sweep_reversal:v1",
    "audusd:ict_liquidity_sweep_reversal:v6",
    "eurusd:ob_mitigation:v3",
    "xauusd:ict_liquidity_sweep_reversal:v0",
    "xauusd:ict_liquidity_sweep_reversal:v2",
    "xauusd:ict_liquidity_sweep_reversal:v3",
    "xauusd:ict_liquidity_sweep_reversal:v6",
    "xauusd:ict_liquidity_sweep_reversal:v7",
    # FundedNext (1) -- audusd ict v1 again, on a different account
    # CEX (5)
    "btcusdt:ict_fvg_continuation:v2",
    "btcusdt:ob_mitigation:v3",
    "ethusdt:ob_mitigation:v2",
    "btcusdt:ob_mitigation:v2",
    "btcusdt:ob_mitigation:v1",
    # December (2 active; usdcad v7 is revoked, not active)
    "btcusd:ict_liquidity_sweep_reversal:v1",
    "btcusd:ict_liquidity_sweep_reversal:v3",
}


def test_index_reads_the_four_real_files():
    index = ci.load_clearance_index()
    assert index.problems == []
    assert all(f.ok for f in index.files)
    assert len(index.files) == 4
    assert index.active_count == 16
    assert index.revoked_count == 1
    assert set(index.active_strategy_ids()) == EXPECTED_ACTIVE_IDS
    assert index.revoked_entries[0]["strategy_id"] == (
        "usdcad:ict_liquidity_sweep_reversal:v7")


def test_index_counts_per_account():
    index = ci.load_clearance_index()
    assert len(index.entries_for_account("101377873")) == 8
    assert len(index.entries_for_account("35609990")) == 1
    assert len(index.entries_for_account("okx-demo")) == 5
    assert [e["strategy_id"]
            for e in index.entries_for_account("1556265")] == [
        "btcusd:ict_liquidity_sweep_reversal:v1",
        "btcusd:ict_liquidity_sweep_reversal:v3"]
    assert [e["strategy_id"]
            for e in index.entries_for_account("1848210")] == [
        "btcusd:ict_liquidity_sweep_reversal:v1",
        "btcusd:ict_liquidity_sweep_reversal:v3"]


def test_index_counts_per_venue():
    index = ci.load_clearance_index()
    assert len(index.entries_for_venue("match-trader")) == 8
    assert len(index.entries_for_venue("mt5")) == 3
    assert len(index.entries_for_venue("cex")) == 5


def test_index_entries_carry_provenance():
    index = ci.load_clearance_index()
    entry = index.entries_for_account("35609990")[0]
    assert entry["strategy_id"] == "audusd:ict_liquidity_sweep_reversal:v1"
    assert entry["_source_file"] == (
        "files/fundednext-december-competition/cleared_strategies.json")
    assert entry["_account"] == "35609990"
    assert entry["_venue"] == "mt5"
    assert entry["_broker"] == "FundedNext"
    assert entry["_server"] == "FundedNext-Server3"


def test_index_records_each_file_sha256():
    index = ci.load_clearance_index()
    for result in index.files:
        assert result.sha256 is not None
        assert len(result.sha256) == 64
        assert result.sha256 == ci.sha256_file(
            _repo_root() / result.source_path)


def test_index_has_no_december_gap_when_the_file_reads():
    # Step 6: the December file exists and reads, so the gap is gone.
    index = ci.load_clearance_index()
    assert index.gaps == []
    assert index.problems == []


def test_december_gap_returns_when_the_file_is_not_read(tmp_path):
    # Fail-closed: an index that never reads the December file
    # reports the gap again, exactly as step 1 did.
    path = tmp_path / "cleared.json"
    _write_doc(path, [
        _entry("audusd:ict_liquidity_sweep_reversal:v1", "AUDUSD")])
    index = ci.load_clearance_index(paths=["cleared.json"],
                                    root=tmp_path)
    assert len(index.gaps) == 1
    gap = index.gaps[0]
    assert gap["program"] == "december"
    assert gap["accounts"] == ["1556265", "1848210"]
    assert gap["status"] == "missing"
    assert gap["registry_cleared"] == [
        "btcusd:ict_liquidity_sweep_reversal:v1",
        "btcusd:ict_liquidity_sweep_reversal:v3",
        "usdcad:ict_liquidity_sweep_reversal:v7",
    ]
    assert gap["governor_blocked"] == [
        "usdcad:ict_liquidity_sweep_reversal:v7"]
    # The gap is reported, never counted: no December entry is active.
    assert index.entries_for_account("1556265") == []
    assert index.entries_for_account("1848210") == []


def test_december_entries_carry_both_accounts():
    # One entry, two accounts: the entry is counted once (16 active)
    # and resolves for both December accounts.
    index = ci.load_clearance_index()
    for account in ("1556265", "1848210"):
        for entry in index.entries_for_account(account):
            assert entry["_accounts"] == ["1556265", "1848210"]
            assert entry["_account"] == "1556265"
            assert entry["_source_file"] == (
                "files/december-competition/cleared_strategies.json")
            assert entry["_venue"] == "mt5"
            assert entry["_broker"] == "FTTrading"
            assert entry["_server"] == "FTTrading-Server"


# -- revocation, corruption, missing files ------------------------------------

def test_revoked_entry_leaves_the_active_index(tmp_path):
    path = tmp_path / "cleared.json"
    _write_doc(path, [
        _entry("audusd:ict_liquidity_sweep_reversal:v1", "AUDUSD"),
        _entry("audusd:ict_liquidity_sweep_reversal:v6", "AUDUSD",
               status="revoked"),
    ])
    index = ci.load_clearance_index(paths=["cleared.json"], root=tmp_path)
    assert index.problems == []
    assert index.active_count == 1
    assert index.revoked_count == 1
    assert index.active_strategy_ids() == [
        "audusd:ict_liquidity_sweep_reversal:v1"]
    assert index.revoked_entries[0]["strategy_id"] == (
        "audusd:ict_liquidity_sweep_reversal:v6")


def test_corrupt_file_contributes_nothing_but_is_reported(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    good = tmp_path / "good.json"
    _write_doc(good, [
        _entry("audusd:ict_liquidity_sweep_reversal:v1", "AUDUSD")])
    index = ci.load_clearance_index(paths=["bad.json", "good.json"],
                                    root=tmp_path)
    assert index.active_count == 1
    assert len(index.problems) == 1
    assert "bad.json" in index.problems[0]
    assert index.files[0].ok is False
    assert index.files[1].ok is True


def test_schema_invalid_file_contributes_nothing(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text(json.dumps({"account": "1"}), encoding="utf-8")
    index = ci.load_clearance_index(paths=["bad.json"], root=tmp_path)
    assert index.active_count == 0
    assert len(index.problems) == 1
    assert "invalid" in index.problems[0]


def test_missing_file_is_a_problem_not_a_crash(tmp_path):
    index = ci.load_clearance_index(paths=["no-such-file.json"],
                                    root=tmp_path)
    assert index.active_count == 0
    assert len(index.problems) == 1
    assert "missing" in index.problems[0]


# -- the universe and the venue intersection ----------------------------------

def test_universe_is_33_symbols():
    universe = ci.load_universe()
    assert len(universe) == 33
    assert universe[:31] == [
        "EURUSD", "GBPUSD", "USDJPY", "USDCAD", "AUDUSD", "NZDUSD",
        "USDCHF", "USDCNH", "USDSEK", "EURGBP", "EURJPY", "GBPJPY",
        "AUDJPY", "CADJPY", "CHFJPY", "EURAUD", "GBPAUD", "BTCUSD",
        "ETHUSD", "XRPUSD", "SOLUSD", "BNBUSD", "XAUUSD", "US30",
        "US100", "US500", "GER30", "UK100", "AUS200", "EU50", "FRA40"]
    assert universe[31:] == ["BTCUSDT", "ETHUSDT"]
    assert "USDCNH" in universe


def test_usdcnh_excluded_by_the_venue_intersection():
    universe = ci.load_universe()
    offered_without_cnh = [s for s in universe if s != "USDCNH"]
    assert "USDCNH" not in ci.recommendable_symbols(
        universe, offered_without_cnh)
    assert "USDCNH" in ci.recommendable_symbols(universe, universe)


def test_recommendable_symbols_is_a_pure_intersection():
    universe = ci.load_universe()
    assert ci.recommendable_symbols(universe, ["EURUSD", "AUDUSD",
                                               "BTCUSD"]) == [
        "EURUSD", "AUDUSD", "BTCUSD"]
    assert ci.recommendable_symbols(universe, []) == []
    assert ci.recommendable_symbols(universe, None) == []
    assert ci.recommendable_symbols([], universe) == []
    # Unknown symbols in the offered set never widen the universe.
    assert ci.recommendable_symbols(universe, ["EURUSD", "DOGEUSD"]) == [
        "EURUSD"]
