"""Per-account engine factory: one adapter + one engine per account.

The factory is construction only -- no terminal is touched, no engine
is started, no consent is granted. These tests pin that, with the real
December accounts as fixtures: distinct adapters (own login / server /
terminal), distinct engines, registry resolution, an account-scoped
market-plane feed, and a per-account position ledger. No real MT5
terminal, no live backend, no live database.
"""
from __future__ import annotations

import sys

import pytest

sys.path.insert(0, ".")

from core.market_plane import market_plane  # noqa: E402
from execution.mt5_adapter import mt5_adapter  # noqa: E402
from operations.engine_factory import (  # noqa: E402
    build_engine_for_account,
    build_engine_for_managed_account,
)
from operations.live_engine import (  # noqa: E402
    clear_engine_registry,
    get_engine,
    live_engine,
    register_engine,
    registered_engines,
    resolve_live_engine,
)

DEC_1556265 = {
    "account_id": "c5739f2850b645cf8970d36c670fc360",
    "login": "1556265", "server": "FTTrading-Server",
    "terminal_path": r"C:\projac\TraderAIG\mt5-dec1556265\terminal64.exe",
    "program": "December Clash", "competition_type": "monthly",
    "symbols": "BTCUSD",
}
DEC_1848210 = {
    "account_id": "59198dfd6c9d46c0b20b506af18bd559",
    "login": "1848210", "server": "FTTrading-Server",
    "terminal_path": r"C:\projac\TraderAIG\mt5-dec1848210\terminal64.exe",
    "program": "December Clash", "competition_type": "monthly",
    "symbols": "BTCUSD",
}


@pytest.fixture(autouse=True)
def _clean_engine_registry():
    """Each test starts from an empty engine registry."""
    saved = registered_engines()
    clear_engine_registry()
    yield
    clear_engine_registry()
    for engine in saved.values():
        register_engine(engine)


def _build(entry, **kwargs):
    kwargs.setdefault("paper", True)
    kwargs.setdefault("symbols", ("BTCUSD",))
    return build_engine_for_account(
        entry["account_id"], login=entry["login"],
        server=entry["server"], terminal_path=entry["terminal_path"],
        **kwargs)


def test_factory_builds_distinct_adapters_and_engines_for_december():
    """Each December account gets its own adapter and engine."""
    first = _build(DEC_1556265)
    second = _build(DEC_1848210)

    assert first is not second
    assert first.account_id == DEC_1556265["account_id"]
    assert second.account_id == DEC_1848210["account_id"]
    assert first.adapter is not second.adapter
    assert first.adapter.login == 1556265
    assert second.adapter.login == 1848210
    assert first.adapter.server == "FTTrading-Server"
    assert second.adapter.server == "FTTrading-Server"
    assert first.adapter.terminal_path == DEC_1556265["terminal_path"]
    assert second.adapter.terminal_path == DEC_1848210["terminal_path"]
    # Neither adapter is the singleton, and neither inherits the
    # configured account's password: attach-only by construction.
    assert first.adapter is not mt5_adapter
    assert second.adapter is not mt5_adapter
    assert first.adapter.password == ""
    assert second.adapter.password == ""
    assert first.adapter.available is False
    assert second.adapter.available is False


def test_factory_never_connects_or_starts():
    """Building is inert: no terminal session, no running engine."""
    engine = _build(DEC_1556265)

    assert engine.adapter.connected is False
    assert engine.adapter.status()["connected"] is False
    assert engine.status()["running"] is False
    assert engine.status()["account_id"] == DEC_1556265["account_id"]
    assert engine.status()["paper"] is True


def test_factory_registers_and_resolves_through_the_registry():
    first = _build(DEC_1556265)
    second = _build(DEC_1848210)

    assert get_engine(DEC_1556265["account_id"]) is first
    assert get_engine(DEC_1848210["account_id"]) is second
    assert resolve_live_engine(DEC_1556265["account_id"]) is first
    assert resolve_live_engine(DEC_1848210["account_id"]) is second
    # Unknown ids still fall back to the singleton, as before.
    assert resolve_live_engine("no-such-account") is live_engine
    assert resolve_live_engine("") is live_engine


def test_factory_build_is_idempotent():
    first = _build(DEC_1556265)
    again = _build(DEC_1556265)

    assert again is first
    assert list(registered_engines()) == [DEC_1556265["account_id"]]


def test_factory_scopes_the_market_plane_feed_per_account():
    """Each engine's feed is registered under its own account scope."""
    # The suite isolation fixture unregisters the singleton's shared
    # feed before each test, so capture the shared scope first: the
    # factory must not add anything to it.
    shared_before = market_plane.feeds()
    _build(DEC_1556265)
    _build(DEC_1848210)

    # The engine wires its whole live feed set into its own scope -- cloud
    # first, then Twelve Data, then the terminal, then the OKX demo layer --
    # so the scoped plane carries all four sources, not just the terminal.
    # What this pins is the scoping: each account's feeds live under its
    # own scope, and the shared scope gains nothing.
    assert market_plane.feeds(
        account_scope=DEC_1556265["account_id"]) == [
            "cex", "cloud", "mt5", "twelvedata"]
    assert market_plane.feeds(
        account_scope=DEC_1848210["account_id"]) == [
            "cex", "cloud", "mt5", "twelvedata"]
    assert market_plane.feeds() == shared_before


def test_factory_gives_each_engine_its_own_ledger():
    """Position ledgers are per account, never the shared file."""
    first = _build(DEC_1556265)
    second = _build(DEC_1848210)

    # The ledger path is an internal seam; the file name is the
    # contract: one ledger per account id.
    first_ledger = first._pos_manager._ledger_path
    second_ledger = second._pos_manager._ledger_path
    assert first_ledger.endswith("position_manager_c5739f28.json")
    assert second_ledger.endswith("position_manager_59198dfd.json")
    assert first_ledger != second_ledger


def test_factory_builds_from_a_managed_list_entry():
    """A competitions.json entry wires straight into the factory."""
    engine = build_engine_for_managed_account(DEC_1848210, paper=True)

    assert engine.account_id == DEC_1848210["account_id"]
    assert engine.adapter.login == 1848210
    assert engine.adapter.terminal_path == DEC_1848210["terminal_path"]
    assert engine.status()["configured_symbols"] == ["BTCUSD"]
    assert get_engine(DEC_1848210["account_id"]) is engine


def test_factory_builds_from_an_entry_with_a_symbol_list():
    entry = dict(DEC_1556265, symbols=["BTCUSD", "XAUUSD"])
    engine = build_engine_for_managed_account(entry, paper=True)

    assert engine.status()["configured_symbols"] == ["BTCUSD", "XAUUSD"]


def test_factory_refuses_an_engine_without_its_own_terminal():
    """A per-account engine without a terminal is a misconfiguration."""
    with pytest.raises(ValueError, match="terminal_path"):
        _build(dict(DEC_1556265, terminal_path=""))


@pytest.mark.parametrize("field,value", [
    ("account_id", ""),
    ("login", 0),
    ("login", "not-a-number"),
    ("server", ""),
])
def test_factory_refuses_a_bad_identity(field, value):
    entry = dict(DEC_1556265)
    entry[field] = value
    with pytest.raises(ValueError):
        _build(entry)


def test_singleton_engine_is_untouched():
    """The configured account keeps the singleton path, exactly."""
    _build(DEC_1556265)
    _build(DEC_1848210)

    assert live_engine.adapter is mt5_adapter
    assert resolve_live_engine("") is live_engine
    assert get_engine(DEC_1556265["account_id"]) is not live_engine
