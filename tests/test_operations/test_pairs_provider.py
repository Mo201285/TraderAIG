"""Fixed pairs provider: one account-independent universe, fail-closed.

Covers the provider's classification and fail-closed reads, and the new
derive equation (provider ∩ configured ∩ cleared ∩ policy-allowed).
"""
import json

import pytest

from challenge.live import TournamentStatus
from operations import live_engine as le
from operations import pairs_provider as pp


@pytest.fixture
def registry(tmp_path, monkeypatch):
    """Point the cleared-strategy reader at a throwaway registry file."""
    path = tmp_path / "registry.json"
    monkeypatch.setattr("research.strategy_lab.priors.registry_path_for",
                        lambda *a, **k: str(path))
    return path


def _write(path, entries):
    path.write_text(json.dumps(entries), encoding="utf-8")


def _entry(strategy_id, stage, asset, instrument_type="crypto"):
    return {"strategy_id": strategy_id, "stage": stage, "asset": asset,
            "instrument_type": instrument_type}


def _no_policy(monkeypatch):
    """The account is not governed by any challenge policy."""
    monkeypatch.setattr(
        "challenge.live.tournament_status",
        lambda state_ref=None: TournamentStatus(applies=False))


# -- the committed file -----------------------------------------------------

def test_committed_file_classifies_the_live_pairs():
    pairs = pp.load_pairs()
    assert pairs["forex"] == ["EURUSD", "GBPUSD", "USDJPY", "USDCAD",
                              "AUDUSD", "NZDUSD", "USDCHF", "USDCNH",
                              "USDSEK", "EURGBP", "EURJPY", "GBPJPY",
                              "AUDJPY", "CADJPY", "CHFJPY", "EURAUD",
                              "GBPAUD"]
    assert pairs["crypto"] == ["BTCUSD", "ETHUSD", "XRPUSD", "SOLUSD",
                              "BNBUSD"]
    assert pairs["metal"] == ["XAUUSD"]
    # Indices joined 2026-12-01: every one terminal-verified by a live
    # worker /quotes probe (US30, US100, US500, GER30, UK100, AUS200,
    # EU50, FRA40).
    assert pairs["indices"] == ["US30", "US100", "US500", "GER30",
                                "UK100", "AUS200", "EU50", "FRA40"]


def test_provider_symbols_is_the_flat_universe_in_file_order():
    assert pp.provider_symbols() == [
        "EURUSD", "GBPUSD", "USDJPY", "USDCAD", "AUDUSD", "NZDUSD",
        "USDCHF", "USDCNH", "USDSEK", "EURGBP", "EURJPY", "GBPJPY",
        "AUDJPY", "CADJPY", "CHFJPY", "EURAUD", "GBPAUD", "BTCUSD",
        "ETHUSD", "XRPUSD", "SOLUSD", "BNBUSD", "XAUUSD", "US30",
        "US100", "US500", "GER30", "UK100", "AUS200", "EU50", "FRA40"]


def test_pairs_by_class():
    assert pp.pairs_by_class("forex")[0] == "EURUSD"
    assert pp.pairs_by_class("crypto") == ["BTCUSD", "ETHUSD", "XRPUSD",
                                          "SOLUSD", "BNBUSD"]
    assert pp.pairs_by_class("metal") == ["XAUUSD"]
    assert pp.pairs_by_class("indices") == ["US30", "US100", "US500",
                                           "GER30", "UK100", "AUS200",
                                           "EU50", "FRA40"]
    assert pp.pairs_by_class("equities") == []
    assert pp.pairs_by_class("") == []


# -- fail-closed reads ------------------------------------------------------

def test_missing_file_is_fail_closed(monkeypatch, tmp_path):
    monkeypatch.setattr(pp, "pairs_config_path",
                        lambda: tmp_path / "no-such-pairs.yaml")
    assert pp.load_pairs() == {"forex": [], "crypto": [], "metal": [],
                               "indices": []}
    assert pp.provider_symbols() == []
    assert pp.pairs_by_class("forex") == []


def test_malformed_file_is_fail_closed(monkeypatch, tmp_path):
    path = tmp_path / "pairs.yaml"
    path.write_text("{not yaml", encoding="utf-8")
    monkeypatch.setattr(pp, "pairs_config_path", lambda: path)
    assert pp.provider_symbols() == []
    path.write_text("- just\n- a\n- list\n", encoding="utf-8")
    assert pp.provider_symbols() == []


def test_bad_symbols_and_unknown_classes_are_dropped(monkeypatch, tmp_path):
    path = tmp_path / "pairs.yaml"
    path.write_text(
        "version: 1\n"
        "forex:\n"
        "  - EURUSD\n"
        "  - 'BAD SYM!'\n"
        "  - eurusd\n"
        "indices:\n"
        "  - SP500m\n"
        "crypto: not-a-list\n"
        "metal:\n"
        "  - XAUUSD\n"
        "equities:\n"
        "  - AAPL\n",
        encoding="utf-8")
    monkeypatch.setattr(pp, "pairs_config_path", lambda: path)
    pairs = pp.load_pairs()
    assert pairs["forex"] == ["EURUSD"]
    assert pairs["crypto"] == []
    assert pairs["metal"] == ["XAUUSD"]
    # Indices is a known class now: a well-formed symbol is kept.
    assert pairs["indices"] == ["SP500M"]
    # The unknown "equities" class is dropped with its symbol.
    assert pp.provider_symbols() == ["EURUSD", "XAUUSD", "SP500M"]


# -- the new derive equation ------------------------------------------------

def test_a_cleared_symbol_outside_the_provider_stays_inactive(
        registry, monkeypatch):
    _no_policy(monkeypatch)
    _write(registry, [
        _entry("usdtry:strategy:v1", "paper", "USDTRY", "fx"),
        _entry("btcusd:strategy:v1", "paper", "BTCUSD"),
    ])
    # USDTRY is cleared but not in the provider: only BTCUSD activates.
    assert le.derive_active_symbols(["BTCUSD", "USDTRY"]) == ["BTCUSD"]


def test_configured_can_only_narrow_the_provider(registry, monkeypatch):
    _no_policy(monkeypatch)
    _write(registry, [
        _entry("eurusd:strategy:v1", "paper", "EURUSD", "fx"),
    ])
    # EURUSD is in the provider and cleared, but outside configured.
    assert le.derive_active_symbols(["BTCUSD"]) == []


def test_unreadable_provider_means_no_active_symbols(
        registry, monkeypatch, tmp_path):
    _no_policy(monkeypatch)
    _write(registry, [
        _entry("btcusd:strategy:v1", "paper", "BTCUSD"),
    ])
    monkeypatch.setattr(pp, "pairs_config_path",
                        lambda: tmp_path / "no-such-pairs.yaml")
    assert le.derive_active_symbols(["BTCUSD", "XAUUSD"]) == []
