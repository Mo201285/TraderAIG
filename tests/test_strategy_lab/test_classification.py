"""Instrument-type classification for lab assets (forex expansion)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from research.strategy_lab.contracts import (
    CRYPTO_INSTRUMENT_TYPE,
    FOREX_INSTRUMENT_TYPE,
    METAL_INSTRUMENT_TYPE,
    UNKNOWN_INSTRUMENT_TYPE,
    classify_instrument_type,
)

MAJORS = ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD"]


def test_seven_majors_classify_as_forex():
    for sym in MAJORS:
        assert classify_instrument_type(sym) == FOREX_INSTRUMENT_TYPE


def test_forex_rule_is_structural_not_per_pair():
    # Pairs outside the seven majors classify by the same rule.
    assert classify_instrument_type("USDZAR") == FOREX_INSTRUMENT_TYPE
    assert classify_instrument_type("EURJPY") == FOREX_INSTRUMENT_TYPE
    assert classify_instrument_type("AUDNZD") == FOREX_INSTRUMENT_TYPE


def test_crypto_classifies_as_crypto():
    assert classify_instrument_type("BTCUSD") == CRYPTO_INSTRUMENT_TYPE
    assert classify_instrument_type("ETHUSD") == CRYPTO_INSTRUMENT_TYPE


def test_metals_classify_as_metal():
    assert classify_instrument_type("XAUUSD") == METAL_INSTRUMENT_TYPE
    assert classify_instrument_type("XAGUSD") == METAL_INSTRUMENT_TYPE


def test_unknown_inputs_stay_unknown():
    for sym in ("", "   ", "US30", "SPX500", "DOGEUSD", "NOTASYMBOL",
                "EURUSDD"):
        assert classify_instrument_type(sym) == UNKNOWN_INSTRUMENT_TYPE


def test_classifier_is_case_and_space_tolerant():
    assert classify_instrument_type("  eurusd ") == FOREX_INSTRUMENT_TYPE
    assert classify_instrument_type("btcusd") == CRYPTO_INSTRUMENT_TYPE


def test_classifier_never_returns_tokenized_equity():
    for sym in MAJORS + ["BTCUSD", "XAUUSD", "US30", ""]:
        assert classify_instrument_type(sym) != "tokenized_equity"
