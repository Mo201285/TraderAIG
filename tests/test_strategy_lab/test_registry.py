"""Strategy Registry promotion state machine tests (spec 7.6)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import tempfile
import json
import os
from dataclasses import replace

import pytest

from research.strategy_lab.contracts import (
    ExitReason,
    OosSplit,
    PromotionStage,
    SpreadBucket,
    StrategyFamily,
    TradeObservation,
    VENUE_MATCH_TRADER,
    VolatilityBucket,
    classify_instrument_type,
    classify_venue,
)
from research.strategy_lab.registry import StrategyRegistry
from research.strategy_lab.validation import ValidationLab


def _passing_report(strategy_id="s1"):
    def _r(i):
        return -0.5 if i % 5 == 4 else 0.7
    obs = [
        TradeObservation(
            experiment_id="e", strategy_id=strategy_id,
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
    return ValidationLab().evaluate(strategy_id, "XAUUSD", obs)


def test_registry_register_and_validate_stage():
    reg = StrategyRegistry()
    reg.register("s1", "h", StrategyFamily.OB_MITIGATION, "XAUUSD",
                 timeframe="M15")
    assert reg.get("s1").stage is PromotionStage.RESEARCH


def test_promote_requires_passing_report_at_validated():
    reg = StrategyRegistry()
    reg.register("s1", "h", StrategyFamily.OB_MITIGATION, "XAUUSD",
                 timeframe="M15")
    assert reg.promote("s1")                       # -> CANDIDATE
    assert reg.get("s1").stage is PromotionStage.CANDIDATE
    assert not reg.promote("s1", validation=None)  # no report -> blocked
    assert reg.get("s1").stage is PromotionStage.CANDIDATE
    assert reg.promote("s1", validation=_passing_report())  # -> VALIDATED
    assert reg.get("s1").stage is PromotionStage.VALIDATED


def test_full_promotion_ladder():
    reg = StrategyRegistry()
    reg.register("s1", "h", StrategyFamily.OB_MITIGATION, "XAUUSD",
                 instrument_type="commodity", timeframe="M15")
    report = _passing_report("s1")
    assert reg.promote("s1")                          # CANDIDATE
    assert reg.promote("s1", validation=report)      # VALIDATED
    assert reg.promote("s1")                          # PAPER
    assert reg.promote("s1")                          # PRODUCTION
    assert reg.get("s1").stage is PromotionStage.PRODUCTION
    assert not reg.promote("s1")                      # terminal


def test_tokenized_equity_registry_entry_cannot_reach_validated_stage():
    reg = StrategyRegistry()
    report = _passing_report("okx:aapl")
    reg.register(
        "okx:aapl", "h", StrategyFamily.OB_MITIGATION, "AAPL",
        initial=PromotionStage.CANDIDATE, validation=report,
        instrument_type="tokenized_equity")

    assert reg.promotion_block_reason("okx:aapl") == (
        "tokenized_equity_research_only")
    assert not reg.promote("okx:aapl", validation=report)
    assert reg.get("okx:aapl").stage is PromotionStage.CANDIDATE


def test_instrument_type_is_normalized_before_promotion_gate():
    reg = StrategyRegistry()
    reg.register(
        "okx:aapl", "h", StrategyFamily.OB_MITIGATION, "AAPL",
        initial=PromotionStage.CANDIDATE,
        instrument_type=" Tokenized_Equity ")

    assert reg.promotion_block_reason("okx:aapl") == (
        "tokenized_equity_research_only")


def test_tokenized_equity_cannot_register_at_a_live_eligible_stage():
    reg = StrategyRegistry()
    with pytest.raises(ValueError, match="tokenized_equity"):
        reg.register(
            "okx:aapl", "h", StrategyFamily.OB_MITIGATION, "AAPL",
            initial=PromotionStage.PAPER, instrument_type="tokenized_equity")


def test_existing_tokenized_entry_cannot_bypass_initial_stage_guard():
    reg = StrategyRegistry()
    reg.register(
        "okx:aapl", "h", StrategyFamily.OB_MITIGATION, "AAPL",
        instrument_type="tokenized_equity")

    with pytest.raises(ValueError, match="tokenized_equity"):
        reg.register(
            "okx:aapl", "h", StrategyFamily.OB_MITIGATION, "AAPL",
            initial=PromotionStage.PAPER)


def test_unknown_instrument_cannot_register_at_a_live_eligible_stage():
    reg = StrategyRegistry()

    # "FOO" is not classifiable: register() derives the type from the
    # asset, so the unknown guard is exercised on an asset the classifier
    # cannot read (a classifiable asset such as XAUUSD now types itself).
    with pytest.raises(ValueError, match="unknown instrument_type"):
        reg.register(
            "legacy:unknown", "h", StrategyFamily.OB_MITIGATION, "FOO",
            initial=PromotionStage.PAPER)


def test_unknown_instrument_can_be_validated_but_not_promoted_to_paper():
    reg = StrategyRegistry()
    report = _passing_report("legacy:unknown")
    # "FOO" is not classifiable (see the test above): the entry stays
    # "unknown" so the research-only guard can be exercised.
    reg.register("legacy:unknown", "h", StrategyFamily.OB_MITIGATION, "FOO",
                 timeframe="M15")
    assert reg.promote("legacy:unknown")
    assert reg.promote("legacy:unknown", validation=report)
    assert reg.get("legacy:unknown").stage is PromotionStage.VALIDATED
    assert reg.promotion_block_reason("legacy:unknown") == (
        "instrument_type_unknown_research_only")
    assert not reg.promote("legacy:unknown")


def test_demote_to_quarantine_sink_and_terminal():
    reg = StrategyRegistry()
    reg.register("s1", "h", StrategyFamily.OB_MITIGATION, "XAUUSD",
                 timeframe="M15")
    reg.promote("s1")
    assert reg.demote("s1", "oos_ev_negative")
    assert reg.get("s1").stage is PromotionStage.QUARANTINED
    assert not reg.promote("s1")
    assert not reg.demote("s1", "again")


def test_registry_persistence_roundtrip():
    tmp = os.path.join(tempfile.mkdtemp(), "registry.json")
    reg = StrategyRegistry(tmp)
    reg.register("s1", "h", StrategyFamily.OB_MITIGATION, "XAUUSD",
                 instrument_type="tokenized_equity", timeframe="M15")
    reg.promote("s1")
    reg.promote("s1", validation=_passing_report("s1"))

    reg2 = StrategyRegistry()
    loaded = reg2.load(tmp)
    assert loaded == 1
    assert reg2.get("s1").stage is PromotionStage.CANDIDATE
    assert reg2.get("s1").validation is None
    assert reg2.get("s1").instrument_type == "tokenized_equity"


def test_registry_knows_its_entries():
    reg = StrategyRegistry()
    reg.register("a", "h1", StrategyFamily.OB_MITIGATION, "XAUUSD",
                 timeframe="M15")
    reg.register("b", "h2", StrategyFamily.ICT_FVG_CONTINUATION, "BTCUSD")
    assert len(reg.list()) == 2
    assert len(reg.list(stage=PromotionStage.RESEARCH)) == 2
    reg.promote("a")
    assert len(reg.list(stage=PromotionStage.RESEARCH)) == 1


def test_attach_validation():
    reg = StrategyRegistry()
    reg.register("s1", "h", StrategyFamily.OB_MITIGATION, "XAUUSD",
                 timeframe="M15")
    assert reg.attach_validation("s1", _passing_report("s1"))
    assert reg.get("s1").validation.samples == 40


def test_a_failing_report_quarantines_an_already_promoted_strategy():
    """The registry must not advertise a live stage with failing evidence.

    The start gate reads the stage only, while the order path exposes a prior
    only when the report passed. Leaving `paper` + failing report in place makes
    the engine promise trades it can never link. A revalidation that fails must
    reconcile the stage in the same write.
    """
    reg = StrategyRegistry()
    passing = _passing_report("s1")
    reg.register("s1", "h", StrategyFamily.OB_MITIGATION, "XAUUSD",
                 instrument_type="commodity", timeframe="M15")
    reg.attach_validation("s1", passing)
    reg.promote("s1")                              # -> CANDIDATE
    reg.promote("s1", validation=passing)          # -> VALIDATED
    reg.promote("s1")                              # -> PAPER
    assert reg.get("s1").stage is PromotionStage.PAPER

    reg.attach_validation("s1", replace(passing, passed=False))

    entry = reg.get("s1")
    assert entry.stage is PromotionStage.QUARANTINED
    assert "quarantine#revalidation_failed" in entry.history


def test_a_failing_report_does_not_quarantine_a_non_live_stage():
    reg = StrategyRegistry()
    reg.register("r1", "h", StrategyFamily.OB_MITIGATION, "XAUUSD",
                 timeframe="M15")
    reg.promote("r1")                              # -> CANDIDATE
    reg.attach_validation("r1", replace(_passing_report("r1"), passed=False))
    assert reg.get("r1").stage is PromotionStage.CANDIDATE


# -- reinstatement ----------------------------------------------------------

def _promoted_to_paper(reg, strategy_id="s1"):
    """A strategy that reached the stage a live order needs."""
    passing = _passing_report(strategy_id)
    reg.register(strategy_id, "h", StrategyFamily.OB_MITIGATION, "XAUUSD",
                 instrument_type="commodity", timeframe="M15")
    reg.attach_validation(strategy_id, passing)
    reg.promote(strategy_id)                       # -> CANDIDATE
    reg.promote(strategy_id, validation=passing)   # -> VALIDATED
    reg.promote(strategy_id)                       # -> PAPER
    return passing


def test_quarantine_is_not_a_one_way_door():
    """A failed revalidation must not strand a live strategy forever.

    Quarantine is a sink with no automatic exit, so without an explicit
    reinstatement a stricter revalidation would pull a strategy out of the
    market and the desk would never come back.
    """
    reg = StrategyRegistry()
    passing = _promoted_to_paper(reg)
    reg.attach_validation("s1", replace(passing, passed=False))
    assert reg.get("s1").stage is PromotionStage.QUARANTINED

    assert reg.reinstate("s1", validation=passing) is True
    entry = reg.get("s1")
    assert entry.stage is PromotionStage.PAPER
    assert entry.history[-1] == "reinstate#paper"


def test_reinstatement_needs_a_passing_report():
    reg = StrategyRegistry()
    passing = _promoted_to_paper(reg)
    reg.attach_validation("s1", replace(passing, passed=False))
    assert reg.reinstate("s1", validation=replace(passing, passed=False)) is False
    assert reg.reinstate("s1", validation=None) is False
    assert reg.get("s1").stage is PromotionStage.QUARANTINED


def test_only_a_quarantined_strategy_can_be_reinstated():
    reg = StrategyRegistry()
    passing = _promoted_to_paper(reg)
    assert reg.reinstate("s1", validation=passing) is False
    assert reg.get("s1").stage is PromotionStage.PAPER


def test_reinstatement_restores_the_stage_the_strategy_actually_held():
    """The stage comes from the strategy's own history, never from the caller."""
    reg = StrategyRegistry()
    passing = _passing_report("s1")
    reg.register("s1", "h", StrategyFamily.OB_MITIGATION, "XAUUSD",
                 timeframe="M15")
    reg.attach_validation("s1", passing)
    reg.promote("s1")                              # -> CANDIDATE
    reg.promote("s1", validation=passing)          # -> VALIDATED
    reg.demote("s1", reason="manual_review")
    assert reg.get("s1").stage is PromotionStage.QUARANTINED

    assert reg.reinstate("s1", validation=passing) is True
    assert reg.get("s1").stage is PromotionStage.VALIDATED


def test_tokenized_equity_cannot_be_reinstated_to_a_live_eligible_stage():
    reg = StrategyRegistry()
    passing = _promoted_to_paper(reg, "okx:aapl")
    entry = reg.get("okx:aapl")
    entry.instrument_type = "tokenized_equity"
    reg.demote("okx:aapl", reason="revalidation_failed")

    assert reg.promotion_block_reason("okx:aapl") == (
        "tokenized_equity_research_only")
    assert reg.reinstate("okx:aapl", validation=passing) is False
    assert reg.get("okx:aapl").stage is PromotionStage.QUARANTINED

# -- refresh_instrument_type (one-time reclassification) ----------------------

def _legacy_unknown_row(reg, strategy_id, asset,
                        stage=PromotionStage.CANDIDATE):
    """A row as the pre-classifier registry stored it: type "unknown".

    register() derives the type for new rows today, so the legacy state
    is simulated by writing the stored type back, exactly as the live
    registry.json still holds it for the 24 XAUUSD / 25 BTCUSD rows.
    """
    reg.register(strategy_id, "h", StrategyFamily.OB_MITIGATION, asset,
                 initial=stage)
    entry = reg.get(strategy_id)
    entry.instrument_type = "unknown"
    return entry


def test_refresh_reclassifies_an_unknown_metal_row():
    reg = StrategyRegistry()
    _legacy_unknown_row(reg, "xauusd:ob_mitigation:v2", "XAUUSD")
    assert reg.refresh_instrument_type("xauusd:ob_mitigation:v2") == "metal"
    entry = reg.get("xauusd:ob_mitigation:v2")
    assert entry.instrument_type == "metal"
    assert entry.stage is PromotionStage.CANDIDATE  # label only, no promotion
    assert "reclassify#metal" in entry.history


def test_refresh_reclassifies_an_unknown_crypto_row():
    reg = StrategyRegistry()
    _legacy_unknown_row(reg, "btcusd:ob_mitigation:v0", "BTCUSD")
    assert reg.refresh_instrument_type("btcusd:ob_mitigation:v0") == "crypto"
    assert reg.get("btcusd:ob_mitigation:v0").instrument_type == "crypto"


def test_refresh_leaves_an_unclassifiable_row_unknown():
    reg = StrategyRegistry()
    _legacy_unknown_row(reg, "legacy:unknown", "FOO")
    assert reg.refresh_instrument_type("legacy:unknown") is None
    assert reg.get("legacy:unknown").instrument_type == "unknown"


def test_refresh_never_overwrites_an_explicit_type():
    reg = StrategyRegistry()
    reg.register("btcusd:ob_mitigation:v0", "h", StrategyFamily.OB_MITIGATION,
                 "BTCUSD", instrument_type="crypto")
    assert reg.refresh_instrument_type("btcusd:ob_mitigation:v0") is None
    assert reg.get("btcusd:ob_mitigation:v0").instrument_type == "crypto"

    reg.register("okx:aapl", "h", StrategyFamily.OB_MITIGATION, "AAPL",
                 instrument_type="tokenized_equity")
    assert reg.refresh_instrument_type("okx:aapl") is None
    assert reg.get("okx:aapl").instrument_type == "tokenized_equity"


def test_refresh_of_a_missing_row_is_a_noop():
    assert StrategyRegistry().refresh_instrument_type("nope") is None


def test_refresh_persists_through_reload(tmp_path):
    path = tmp_path / "registry.json"
    reg = StrategyRegistry(str(path))
    _legacy_unknown_row(reg, "xauusd:ob_mitigation:v2", "XAUUSD")
    reg._save()
    reg2 = StrategyRegistry(str(path))
    assert reg2.load() == 1
    assert reg2.refresh_instrument_type("xauusd:ob_mitigation:v2") == "metal"
    reg3 = StrategyRegistry(str(path))
    assert reg3.load() == 1
    assert reg3.get("xauusd:ob_mitigation:v2").instrument_type == "metal"


# ---------------------------------------------------------------------------
# step_down: one stage down, never into the quarantine sink
# ---------------------------------------------------------------------------

def test_step_down_moves_exactly_one_stage():
    reg = StrategyRegistry()
    reg.register("s1", "h", StrategyFamily.OB_MITIGATION, "XAUUSD",
                 initial=PromotionStage.PAPER, validation=_passing_report("s1"),
                 instrument_type="commodity", timeframe="M15")
    assert reg.step_down("s1", "retest_failed")
    assert reg.get("s1").stage is PromotionStage.VALIDATED
    assert reg.get("s1").history[-1] == "demote#validated"
    assert reg.step_down("s1", "retest_failed")
    assert reg.get("s1").stage is PromotionStage.CANDIDATE
    assert reg.get("s1").history[-1] == "demote#candidate"


def test_step_down_full_ladder_then_bottom_refuses():
    reg = StrategyRegistry()
    reg.register("s1", "h", StrategyFamily.OB_MITIGATION, "XAUUSD",
                 initial=PromotionStage.PRODUCTION,
                 validation=_passing_report("s1"),
                 instrument_type="commodity", timeframe="M15")
    assert reg.step_down("s1", "r")  # production -> paper
    assert reg.get("s1").stage is PromotionStage.PAPER
    assert reg.step_down("s1", "r")  # paper -> validated
    assert reg.step_down("s1", "r")  # validated -> candidate
    assert reg.step_down("s1", "r")  # candidate -> research
    assert reg.get("s1").stage is PromotionStage.RESEARCH
    assert not reg.step_down("s1", "r")  # research is the bottom
    assert reg.get("s1").stage is PromotionStage.RESEARCH


def test_step_down_refuses_quarantined_and_unknown():
    reg = StrategyRegistry()
    reg.register("s1", "h", StrategyFamily.OB_MITIGATION, "XAUUSD",
                 timeframe="M15")
    reg.promote("s1")
    assert reg.demote("s1", "oos_ev_negative")
    assert reg.get("s1").stage is PromotionStage.QUARANTINED
    assert not reg.step_down("s1", "r")  # the sink has no step down
    assert reg.get("s1").stage is PromotionStage.QUARANTINED
    assert not reg.step_down("ghost", "r")


# ------------------------------------------------------------ venue (CEX leg)

def test_classify_venue_usdt_suffix_is_cex():
    assert classify_venue("BTCUSDT") == "cex"
    assert classify_venue("ethusdt") == "cex"
    assert classify_venue("BTCUSD") == "mt5"
    assert classify_venue("EURUSD") == "mt5"
    assert classify_venue("") == "mt5"  # rule is suffix -> cex, else mt5


def test_classify_instrument_type_usdt_seven_letters_is_crypto():
    for asset in ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT"):
        assert classify_instrument_type(asset) == "crypto"


def test_classify_instrument_type_dogeusdt_stays_unknown():
    # DOGEUSDT is 8 letters: the 7-letter USDT rule does not fire.
    assert classify_instrument_type("DOGEUSDT") == "unknown"


def test_classify_instrument_type_mt5_assets_unchanged():
    assert classify_instrument_type("BTCUSD") == "crypto"
    assert classify_instrument_type("EURUSD") == "forex"
    assert classify_instrument_type("XAUUSD") == "metal"


def test_register_rejects_invalid_venue():
    reg = StrategyRegistry()
    with pytest.raises(ValueError, match="venue must be"):
        reg.register("s1", "h", StrategyFamily.OB_MITIGATION, "BTCUSD",
                     venue="bogus")
    assert reg.get("s1") is None


def test_register_refuses_venue_change():
    reg = StrategyRegistry()
    reg.register("s1", "h", StrategyFamily.OB_MITIGATION, "BTCUSD",
                 venue="mt5")
    with pytest.raises(ValueError, match="already has venue"):
        reg.register("s1", "h", StrategyFamily.OB_MITIGATION, "BTCUSD",
                     venue="cex")


def test_register_stores_cex_venue_and_round_trips(tmp_path):
    path = str(tmp_path / "registry.json")
    reg = StrategyRegistry(path)
    reg.register("btcusdt:ob_mitigation:v0", "h",
                 StrategyFamily.OB_MITIGATION, "BTCUSDT", venue="cex")
    entry = reg.get("btcusdt:ob_mitigation:v0")
    assert entry.venue == "cex"
    assert entry.as_dict()["venue"] == "cex"
    reg2 = StrategyRegistry()
    assert reg2.load(path) == 1
    assert reg2.get("btcusdt:ob_mitigation:v0").venue == "cex"


def _venue_rows():
    base = {"variant_hash": "h",
            "family": StrategyFamily.OB_MITIGATION.value,
            "history": [], "timeframe": "M15"}
    return [
        {**base, "strategy_id": "btcusd:ob_mitigation:v0",
         "asset": "BTCUSD", "stage": "research",
         "instrument_type": "crypto"},
        {**base, "strategy_id": "btcusdt:ob_mitigation:v0",
         "asset": "BTCUSDT", "stage": "research",
         "instrument_type": "crypto"},
    ]


def test_load_missing_venue_derives_from_asset(tmp_path):
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(_venue_rows()), encoding="utf-8")
    reg = StrategyRegistry(str(path))
    assert reg.load() == 2
    assert reg.get("btcusd:ob_mitigation:v0").venue == "mt5"
    assert reg.get("btcusdt:ob_mitigation:v0").venue == "cex"


def test_load_stored_invalid_venue_becomes_unknown(tmp_path):
    rows = _venue_rows()
    rows[0]["venue"] = "bogus"
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(rows), encoding="utf-8")
    reg = StrategyRegistry(str(path))
    assert reg.load() == 2
    assert reg.get("btcusd:ob_mitigation:v0").venue == "unknown"


def test_promotion_block_reason_venue_unknown(tmp_path):
    rows = _venue_rows()
    rows[0].update({"venue": "bogus", "stage": "paper"})
    rows[1].update({"venue": "cex", "stage": "paper"})
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(rows), encoding="utf-8")
    reg = StrategyRegistry(str(path))
    assert reg.load() == 2
    assert reg.promotion_block_reason(
        "btcusd:ob_mitigation:v0") == "venue_unknown_research_only"
    assert reg.promotion_block_reason("btcusdt:ob_mitigation:v0") is None


def test_refresh_venue_fills_unknown_and_leaves_explicit(tmp_path):
    reg = StrategyRegistry(str(tmp_path / "registry.json"))
    reg.register("s1", "h", StrategyFamily.OB_MITIGATION, "BTCUSD")
    reg.get("s1").venue = "unknown"
    assert reg.refresh_venue("s1") == "mt5"
    assert reg.get("s1").venue == "mt5"
    reg.register("btcusdt:ob_mitigation:v0", "h",
                 StrategyFamily.OB_MITIGATION, "BTCUSDT", venue="cex")
    assert reg.refresh_venue("btcusdt:ob_mitigation:v0") is None
    assert reg.refresh_venue("missing") is None

# ------------------------------------------------------------ venue: match-trader (FundingPips)

def test_venue_match_trader_constant():
    assert VENUE_MATCH_TRADER == "match-trader"
    assert classify_venue("BTCUSD") == "mt5"  # never derived from an asset


def test_load_stored_match_trader_venue_is_kept(tmp_path):
    rows = _venue_rows()
    rows[0]["venue"] = "match-trader"
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(rows), encoding="utf-8")
    reg = StrategyRegistry(str(path))
    assert reg.load() == 2
    entry = reg.get("btcusd:ob_mitigation:v0")
    assert entry.venue == "match-trader"
    assert entry.as_dict()["venue"] == "match-trader"


def test_register_rejects_match_trader_venue():
    reg = StrategyRegistry()
    with pytest.raises(ValueError, match="venue must be"):
        reg.register("s1", "h", StrategyFamily.OB_MITIGATION, "BTCUSD",
                     venue="match-trader")
    assert reg.get("s1") is None


def test_promotion_block_reason_match_trader(tmp_path):
    rows = _venue_rows()
    rows[0].update({"venue": "match-trader", "stage": "validated"})
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(rows), encoding="utf-8")
    reg = StrategyRegistry(str(path))
    assert reg.load() == 2
    assert reg.promotion_block_reason(
        "btcusd:ob_mitigation:v0") == "venue_unknown_research_only"
    assert not reg.promote("btcusd:ob_mitigation:v0")


def test_refresh_venue_leaves_match_trader(tmp_path):
    rows = _venue_rows()
    rows[0]["venue"] = "match-trader"
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(rows), encoding="utf-8")
    reg = StrategyRegistry(str(path))
    assert reg.load() == 2
    assert reg.refresh_venue("btcusd:ob_mitigation:v0") is None
    assert reg.get("btcusd:ob_mitigation:v0").venue == "match-trader"
