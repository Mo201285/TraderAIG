"""End-to-end strategy lab run script tests (RESEARCH pipeline)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import json

import scripts.strategy_lab_run as slr
from research.strategy_lab.contracts import (
    ExitReason,
    OosSplit,
    PromotionStage,
    SpreadBucket,
    StrategyFamily,
    TradeObservation,
    VolatilityBucket,
)
from research.strategy_lab.registry import StrategyRegistry
from research.strategy_lab.validation import ValidationLab as _Lab


def test_synthetic_run_writes_all_artifacts(tmp_path):
    summary = slr.run_all(source="synthetic", count=150, output_dir=tmp_path)
    assert summary["source"] == "synthetic"
    assert "xauusd" in summary["assets"]
    assert "btcusd" in summary["assets"]
    for k in ("run_id", "ranking", "validation_reports", "registry",
              "drawdown_policy", "cost_r"):
        assert k in summary
    assert summary["drawdown_policy"]["mode"] == "governed"  # default w/ governance

    results = json.loads((tmp_path / "results.json").read_text(encoding="utf-8"))
    assert results["run_id"] == summary["run_id"]
    for asset in ("xauusd", "btcusd"):
        assert "/" in summary["assets"][asset]["regime"]  # trend/volatility label
    assert (tmp_path / "registry.json").exists()
    assert (tmp_path / "observations_xauusd.jsonl").exists()
    assert (tmp_path / "observations_btcusd.jsonl").exists()


def test_unknown_source_is_rejected_instead_of_using_synthetic_candles():
    import pytest

    with pytest.raises(ValueError, match="unsupported candle source 'okx'"):
        slr.load_candles("okx", "XAAPL-USDT", 60)


def test_csv_source_requires_a_path_instead_of_using_synthetic_candles():
    import pytest

    with pytest.raises(ValueError, match="csv_path is required"):
        slr.load_candles("csv", "XAUUSD", 60)


def test_load_candles_forwards_mt5_start_position(monkeypatch):
    seen = {}

    def fake_load_mt5(symbol, timeframe, count, start_pos=0):
        seen.update(symbol=symbol, timeframe=timeframe, count=count,
                    start_pos=start_pos)
        return []

    monkeypatch.setattr(slr, "load_mt5", fake_load_mt5)
    slr.load_candles("mt5", "XAUUSD", 100, start_pos=250)

    assert seen == {
        "symbol": "XAUUSD",
        "timeframe": "M1",
        "count": 100,
        "start_pos": 250,
    }


def test_run_all_rejects_negative_start_position_before_writing(tmp_path):
    import pytest

    with pytest.raises(ValueError, match="start_pos must be non-negative"):
        slr.run_all(source="synthetic", count=150, output_dir=tmp_path,
                    start_pos=-1)

    assert not list(tmp_path.iterdir())


def test_synthetic_run_deterministic_registry(tmp_path):
    a = slr.run_all(source="synthetic", count=150, output_dir=tmp_path)
    b = slr.run_all(source="synthetic", count=150, output_dir=tmp_path)
    assert a["assets"]["xauusd"]["total_trades"] == \
        b["assets"]["xauusd"]["total_trades"]
    assert a["assets"]["btcusd"]["total_trades"] == \
        b["assets"]["btcusd"]["total_trades"]


def test_synthetic_run_respects_persisted_interactive_policy(tmp_path):
    """A policy chosen in the lab (persisted in results.json) stays stable
    across sweeps; absent it, the governance default (governed) applies."""
    prev = tmp_path / "results.json"
    prev.write_text(json.dumps({
        "drawdown_policy": {
            "mode": "lab_veto", "lab_cap_r": 2.0,
            "gov_cap_r": 12.0, "gov_override": False,
        }}), encoding="utf-8")
    summary = slr.run_all(source="synthetic", count=150, output_dir=tmp_path)
    assert summary["drawdown_policy"]["mode"] == "lab_veto"
    assert summary["drawdown_policy"]["lab_cap_r"] == 2.0

    # a fresh dir with no persisted policy falls back to governance default
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    summary = slr.run_all(source="synthetic", count=150, output_dir=fresh)
    assert summary["drawdown_policy"]["mode"] == "governed"


def test_observations_carry_direction_and_fold(tmp_path):
    slr.run_all(source="synthetic", count=150, output_dir=tmp_path)
    lines = (tmp_path / "observations_xauusd.jsonl").read_text(
        encoding="utf-8").splitlines()
    if not lines:
        return  # zero-trade synthetic run is acceptable on such tiny series
    row = json.loads(lines[0])
    assert row["direction"] in ("long", "short")
    assert isinstance(row["walkforward_window"], int)
    assert row["oos_split"] in ("is", "oos")


def test_validation_reports_have_buckets(tmp_path):
    summary = slr.run_all(source="synthetic", count=150, output_dir=tmp_path)
    for r in summary["validation_reports"]:
        assert "session_buckets" in r
        assert "regime_buckets" in r
        assert "gates" in r


# ---------------------------------------------------------------------------
# _sync_registry_entry — the registry must always reflect the current run
# ---------------------------------------------------------------------------

def _report(sid, win):
    def _r(i):
        if win:
            return -0.5 if i % 5 == 4 else 0.7   # proven all-gates-pass layout
        return -0.5                               # losing run -> failed report
    obs = [
        TradeObservation(
            experiment_id="e", strategy_id=sid,
            family=StrategyFamily.OB_MITIGATION, variant_hash="h",
            asset="XAUUSD", htf_tf="H1", setup_tf="M15", trigger_tf="M15",
            session="london", weekday=2, regime="bullish/normal",
            volatility_bucket=VolatilityBucket.MEDIUM,
            spread_bucket=SpreadBucket.NORMAL,
            entry_type="matrix_pool", sl_model="lt", tp_model="zt",
            pattern_geometry="", macro_state="",
            mfe_r=1.0, mae_r=-0.5,
            exit_reason=ExitReason.TARGET if _r(i) > 0 else ExitReason.STOP,
            oos_split=OosSplit.OUT_OF_SAMPLE if i >= 30 else OosSplit.IN_SAMPLE,
            walkforward_window=i % 2,
            pnl=_r(i), r_multiple=_r(i))
        for i in range(40)
    ]
    return _Lab().evaluate(sid, "XAUUSD", obs)


def test_sync_refreshes_existing_entry_validation(tmp_path):
    sid = "xauusd:ict_liquidity_sweep_reversal:v0"
    reg = StrategyRegistry(str(tmp_path / "registry.json"))
    stale_pass = _report(sid, win=True)      # old run: everything passes
    reg.register(sid, "h", StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL,
                 "XAUUSD", initial=PromotionStage.CANDIDATE,
                 validation=stale_pass)
    assert reg.get(sid).validation.passed is True

    fresh_fail = _report(sid, win=False)     # current run: the edge broke
    slr._sync_registry_entry(
        reg, sid, "h", StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL,
        "XAUUSD", fresh_fail)

    entry = reg.get(sid)
    assert entry.validation.passed is False  # never carried stale evidence
    assert entry.stage is PromotionStage.CANDIDATE  # no promote on fail


def test_sync_promotes_new_entry_on_passing_report(tmp_path):
    sid = "btcusd:ob_mitigation:v2:m15"
    reg = StrategyRegistry(str(tmp_path / "registry.json"))
    report = _report(sid, win=True)
    slr._sync_registry_entry(reg, sid, "h", StrategyFamily.OB_MITIGATION,
                             "BTCUSD", report)
    entry = reg.get(sid)
    assert entry.stage is PromotionStage.CANDIDATE
    assert entry.validation.passed is True


def test_sync_does_not_auto_advance_validated_or_live_stage_entries(tmp_path):
    sid = "btcusd:ob_mitigation:v2:m15"
    report = _report(sid, win=True)
    for stage in (
            PromotionStage.VALIDATED,
            PromotionStage.PAPER,
            PromotionStage.PRODUCTION):
        reg = StrategyRegistry(str(tmp_path / f"{stage.value}.json"))
        reg.register(sid, "h", StrategyFamily.OB_MITIGATION, "BTCUSD",
                     initial=stage, validation=report,
                     instrument_type="crypto")

        slr._sync_registry_entry(reg, sid, "h",
                                 StrategyFamily.OB_MITIGATION, "BTCUSD",
                                 report)

        entry = reg.get(sid)
        assert entry.stage is stage
        assert entry.validation.passed is True


# -- forex expansion --------------------------------------------------------


def test_assets_include_the_seven_forex_majors():
    for sym in ("eurusd", "gbpusd", "usdjpy", "audusd", "usdcad", "usdchf",
                "nzdusd"):
        assert sym in slr.ASSETS
    assert slr.ASSETS[:2] == ("xauusd", "btcusd")  # original universe kept
    # The provider adds the two remaining majors the old hardcoded list
    # never had.
    assert "usdcnh" in slr.ASSETS
    assert "usdsek" in slr.ASSETS


def test_assets_include_the_terminal_verified_indices_and_cryptos():
    """Indices joined the provider 2026-12-01 (standing owner rule):
    the lab researches them, after the historical universe, plus the
    terminal-verified cryptos beyond BTCUSD."""
    for sym in ("us30", "us100", "us500", "ger30", "uk100", "aus200",
                "eu50", "fra40"):
        assert sym in slr.ASSETS
    for sym in ("ethusd", "xrpusd", "solusd", "bnbusd"):
        assert sym in slr.ASSETS
    # Indices run last, after metal, crypto and forex.
    assert slr.ASSETS[-8:] == ("us30", "us100", "us500", "ger30", "uk100",
                               "aus200", "eu50", "fra40")


def test_assets_equal_the_provider_universe():
    """The lab researches exactly the provider's pairs -- no hardcoded
    stragglers, no missing provider pair."""
    from operations.pairs_provider import provider_symbols
    expected = {s.lower() for s in provider_symbols()}
    assert set(slr.ASSETS) == expected
    assert len(slr.ASSETS) == len(expected)  # no duplicates


def test_default_assets_follows_the_provider(monkeypatch):
    """A versioned change to pairs.yaml reaches the lab with no code
    change: _default_assets() re-reads the provider per call."""
    def fake_pairs_by_class(cls):
        return {"metal": ["XAUUSD"], "crypto": ["BTCUSD"],
                "forex": ["EURUSD", "EURUSD", " GBPUSD "]}.get(cls, [])
    monkeypatch.setattr(slr, "pairs_by_class", fake_pairs_by_class)
    assert slr._default_assets() == ("xauusd", "btcusd", "eurusd", "gbpusd")


def test_default_assets_fail_closed_on_unreadable_provider(monkeypatch):
    """An unreadable provider yields no assets; run_all then refuses
    instead of running on a guessed universe."""
    monkeypatch.setattr(slr, "pairs_by_class", lambda cls: [])
    assert slr._default_assets() == ()


def test_run_all_accepts_an_asset_subset(tmp_path):
    summary = slr.run_all(source="synthetic", count=150, output_dir=tmp_path,
                          assets=["eurusd"])
    assert list(summary["assets"]) == ["eurusd"]
    assert all(e["asset"] == "EURUSD" for e in summary["registry"])


def test_run_all_rejects_an_empty_asset_subset(tmp_path):
    import pytest
    with pytest.raises(ValueError, match="no assets selected"):
        slr.run_all(source="synthetic", count=150, output_dir=tmp_path,
                    assets=["  ", ""])


def test_sync_classifies_forex_and_metal_entries(tmp_path):
    reg = StrategyRegistry(str(tmp_path / "registry.json"))
    report = _report("eurusd:ict_liquidity_sweep_reversal:v0", win=True)
    slr._sync_registry_entry(
        reg, "eurusd:ict_liquidity_sweep_reversal:v0", "h",
        StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL, "EURUSD", report)
    entry = reg.get("eurusd:ict_liquidity_sweep_reversal:v0")
    assert entry.instrument_type == "forex"

    report_xau = _report("xauusd:ict_liquidity_sweep_reversal:v0", win=True)
    slr._sync_registry_entry(
        reg, "xauusd:ict_liquidity_sweep_reversal:v0", "h",
        StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL, "XAUUSD", report_xau)
    entry_xau = reg.get("xauusd:ict_liquidity_sweep_reversal:v0")
    assert entry_xau.instrument_type == "metal"


def test_sync_reclassifies_an_existing_unknown_row(tmp_path):
    """The 2026-11-29 regression: a run re-evaluated the 24 pre-classifier
    XAUUSD rows but never re-derived their type, because _sync only called
    register() for *new* entries. An existing unknown row must come back
    typed after a sync, with its stage untouched."""
    sid = "xauusd:ob_mitigation:v2"
    reg = StrategyRegistry(str(tmp_path / "registry.json"))
    reg.register(sid, "h", StrategyFamily.OB_MITIGATION, "XAUUSD",
                 initial=PromotionStage.CANDIDATE)
    reg.get(sid).instrument_type = "unknown"  # as the live registry stores it
    report = _report(sid, win=False)          # failing: no promotion either way
    slr._sync_registry_entry(reg, sid, "h", StrategyFamily.OB_MITIGATION,
                             "XAUUSD", report)
    entry = reg.get(sid)
    assert entry.instrument_type == "metal"
    assert entry.stage is PromotionStage.CANDIDATE
    assert entry.validation.passed is False
