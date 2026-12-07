"""Dynamic engine symbols: the engine polls what is cleared, not what is configured.

The engine's active symbol set is derived (configured ∩ cleared ∩
policy-allowed) and re-derived every cycle, so a promotion (or quarantine)
lands without a restart. These tests drive `derive_active_symbols` and the
engine's `_refresh_symbols` with a throwaway registry and a stubbed policy.
"""
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from challenge.live import TournamentStatus
from challenge.policy import InstrumentPolicy, Restriction
from operations import live_engine as le
from operations.live_engine import LiveEngine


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


def _policy(monkeypatch, allowed, default=Restriction.DENIED):
    """A governing policy with the given allow-list."""
    policy = SimpleNamespace(
        instruments=InstrumentPolicy(allowed_symbols=list(allowed),
                                     default=default))
    monkeypatch.setattr(
        "challenge.live.tournament_status",
        lambda state_ref=None: TournamentStatus(applies=True, policy=policy))


def _unresolvable_policy(monkeypatch):
    """A tournament governs but its terms are unknown."""
    monkeypatch.setattr(
        "challenge.live.tournament_status",
        lambda state_ref=None: TournamentStatus(applies=True, policy=None))


class _StubAdapter:
    """A minimal adapter double: identity without a terminal."""

    def __init__(self, *, login=1234, server="Broker-Challenge",
                 account_id="stub-account"):
        self._login = login
        self._server = server
        self._account_id = account_id
        self.fetch_candles = MagicMock(return_value=[])
        self.connected = False

    @property
    def login(self):
        return self._login

    @property
    def server(self):
        return self._server

    def account_id(self):
        return self._account_id

    def status(self):
        return {"connected": False, "login": self._login,
                "server": self._server, "account_id": self._account_id}

    def connect(self):
        self.connected = True
        return True

    def disconnect(self):
        self.connected = False

    def sync_account(self):
        return None

    def sync_positions(self):
        return []

    def sync_market(self, symbol):
        return None


def _engine(symbols, ledger_name, account_id="acct-dyn"):
    # Derivation (configured, cleared, and policy-allowed) applies only
    # to the LIVE engine: a paper engine keeps its configured symbols
    # and loops, so these re-derivation tests drive a live engine.
    return LiveEngine(symbols=list(symbols), adapter=_StubAdapter(),
                      account_id=account_id, paper=False,
                      ledger_name=ledger_name)


# -- derivation from cleared strategies ------------------------------------

def test_only_cleared_symbols_are_active(registry, monkeypatch):
    _no_policy(monkeypatch)
    _write(registry, [
        _entry("btcusd:ict_liquidity_sweep_reversal:v1", "paper", "BTCUSD"),
        _entry("btcusd:ict_liquidity_sweep_reversal:v3", "paper", "BTCUSD"),
        _entry("xauusd:ict_liquidity_sweep_reversal:v1", "candidate",
               "XAUUSD", "commodity"),
    ])
    assert le.promotion_cleared_symbols() == ["BTCUSD"]
    assert le.derive_active_symbols(["BTCUSD", "XAUUSD"]) == ["BTCUSD"]


def test_a_promoted_strategy_adds_its_symbol(registry, monkeypatch):
    _no_policy(monkeypatch)
    _write(registry, [
        _entry("btcusd:ict_liquidity_sweep_reversal:v1", "paper", "BTCUSD"),
    ])
    assert le.derive_active_symbols(["BTCUSD", "XAUUSD"]) == ["BTCUSD"]
    _write(registry, [
        _entry("btcusd:ict_liquidity_sweep_reversal:v1", "paper", "BTCUSD"),
        _entry("xauusd:ict_liquidity_sweep_reversal:v1", "paper", "XAUUSD",
               "commodity"),
    ])
    assert le.derive_active_symbols(["BTCUSD", "XAUUSD"]) == [
        "BTCUSD", "XAUUSD"]


def test_a_quarantined_strategy_drops_its_symbol(registry, monkeypatch):
    _no_policy(monkeypatch)
    _write(registry, [
        _entry("btcusd:ict_liquidity_sweep_reversal:v1", "paper", "BTCUSD"),
        _entry("xauusd:ict_liquidity_sweep_reversal:v1", "paper", "XAUUSD",
               "commodity"),
    ])
    assert le.derive_active_symbols(["BTCUSD", "XAUUSD"]) == [
        "BTCUSD", "XAUUSD"]
    _write(registry, [
        _entry("btcusd:ict_liquidity_sweep_reversal:v1", "paper", "BTCUSD"),
        _entry("xauusd:ict_liquidity_sweep_reversal:v1", "quarantined",
               "XAUUSD", "commodity"),
    ])
    assert le.derive_active_symbols(["BTCUSD", "XAUUSD"]) == ["BTCUSD"]


def test_symbol_survives_when_another_cleared_strategy_covers_it(
        registry, monkeypatch):
    _no_policy(monkeypatch)
    _write(registry, [
        _entry("btcusd:ict_liquidity_sweep_reversal:v1", "paper", "BTCUSD"),
        _entry("btcusd:ict_liquidity_sweep_reversal:v3", "paper", "BTCUSD"),
    ])
    assert le.derive_active_symbols(["BTCUSD", "XAUUSD"]) == ["BTCUSD"]
    _write(registry, [
        _entry("btcusd:ict_liquidity_sweep_reversal:v1", "quarantined",
               "BTCUSD"),
        _entry("btcusd:ict_liquidity_sweep_reversal:v3", "paper", "BTCUSD"),
    ])
    assert le.derive_active_symbols(["BTCUSD", "XAUUSD"]) == ["BTCUSD"]


def test_symbol_comes_from_the_asset_field_not_the_id_prefix(
        registry, monkeypatch):
    _no_policy(monkeypatch)
    # A strategy whose id prefix disagrees with its asset: the asset wins.
    _write(registry, [
        _entry("weird:strategy:v1", "paper", "XAUUSD", "commodity"),
    ])
    assert le.promotion_cleared_symbols() == ["XAUUSD"]
    assert le.derive_active_symbols(["BTCUSD", "XAUUSD"]) == ["XAUUSD"]
    # And an entry with no asset contributes nothing.
    _write(registry, [
        {"strategy_id": "btcusd:strategy:v1", "stage": "paper",
         "instrument_type": "crypto"},
    ])
    assert le.promotion_cleared_symbols() == []
    assert le.derive_active_symbols(["BTCUSD", "XAUUSD"]) == []


def test_a_cleared_symbol_outside_the_configured_universe_stays_inactive(
        registry, monkeypatch):
    _no_policy(monkeypatch)
    _write(registry, [
        _entry("btcusd:ict_liquidity_sweep_reversal:v1", "paper", "BTCUSD"),
        _entry("eurusd:strategy:v1", "paper", "EURUSD", "fx"),
    ])
    assert le.derive_active_symbols(["BTCUSD"]) == ["BTCUSD"]


# -- intersection with the policy allow-list --------------------------------

def test_a_cleared_symbol_outside_the_allow_list_stays_inactive(
        registry, monkeypatch):
    _policy(monkeypatch, allowed=["BTCUSD"])
    _write(registry, [
        _entry("btcusd:ict_liquidity_sweep_reversal:v1", "paper", "BTCUSD"),
        _entry("xauusd:ict_liquidity_sweep_reversal:v1", "paper", "XAUUSD",
               "commodity"),
    ])
    assert le.derive_active_symbols(["BTCUSD", "XAUUSD"]) == ["BTCUSD"]


def test_an_empty_allow_list_activates_nothing(registry, monkeypatch):
    _policy(monkeypatch, allowed=[])
    _write(registry, [
        _entry("btcusd:ict_liquidity_sweep_reversal:v1", "paper", "BTCUSD"),
    ])
    assert le.derive_active_symbols(["BTCUSD", "XAUUSD"]) == []


def test_a_policy_with_no_list_falls_back_to_its_default(
        registry, monkeypatch):
    _policy(monkeypatch, allowed=[], default=Restriction.ALLOWED)
    _write(registry, [
        _entry("btcusd:ict_liquidity_sweep_reversal:v1", "paper", "BTCUSD"),
    ])
    assert le.derive_active_symbols(["BTCUSD", "XAUUSD"]) == ["BTCUSD"]


# -- fail-closed -------------------------------------------------------------

def test_no_cleared_strategy_means_no_active_symbols(registry, monkeypatch):
    _no_policy(monkeypatch)
    _write(registry, [
        _entry("btcusd:ict_liquidity_sweep_reversal:v1", "candidate",
               "BTCUSD"),
        _entry("xauusd:ict_liquidity_sweep_reversal:v1", "candidate",
               "XAUUSD", "commodity"),
    ])
    assert le.promotion_cleared_symbols() == []
    assert le.derive_active_symbols(["BTCUSD", "XAUUSD"]) == []


def test_an_unreadable_registry_means_no_active_symbols(
        registry, monkeypatch):
    _no_policy(monkeypatch)
    # The fixture points at a file that does not exist yet.
    assert le.promotion_cleared_symbols() == []
    assert le.derive_active_symbols(["BTCUSD", "XAUUSD"]) == []
    # And a malformed file reads the same way.
    registry.write_text("{not json", encoding="utf-8")
    assert le.derive_active_symbols(["BTCUSD", "XAUUSD"]) == []


def test_an_unresolvable_governing_policy_means_no_active_symbols(
        registry, monkeypatch):
    _unresolvable_policy(monkeypatch)
    _write(registry, [
        _entry("btcusd:ict_liquidity_sweep_reversal:v1", "paper", "BTCUSD"),
    ])
    assert le.derive_active_symbols(["BTCUSD", "XAUUSD"]) == []


# -- re-derivation without restart -------------------------------------------

def test_refresh_picks_up_a_newly_promoted_strategy_without_restart(
        registry, monkeypatch):
    _no_policy(monkeypatch)
    _write(registry, [
        _entry("btcusd:ict_liquidity_sweep_reversal:v1", "paper", "BTCUSD"),
    ])
    engine = _engine(["BTCUSD", "XAUUSD"], "position_manager_dyn_a.json")
    # Construction keeps the configured set.
    assert engine.status()["symbols"] == ["BTCUSD", "XAUUSD"]
    assert engine.status()["configured_symbols"] == ["BTCUSD", "XAUUSD"]
    engine._refresh_symbols()
    assert engine.status()["symbols"] == ["BTCUSD"]
    assert "XAUUSD" not in engine._loops
    # Promote XAUUSD: the next refresh picks it up, no restart.
    _write(registry, [
        _entry("btcusd:ict_liquidity_sweep_reversal:v1", "paper", "BTCUSD"),
        _entry("xauusd:ict_liquidity_sweep_reversal:v1", "paper", "XAUUSD",
               "commodity"),
    ])
    engine._refresh_symbols()
    assert engine.status()["symbols"] == ["BTCUSD", "XAUUSD"]
    assert "XAUUSD" in engine._loops
    # Quarantine XAUUSD: the next refresh drops it, and the BTCUSD loop
    # survives untouched (its in-memory state is not rebuilt).
    btc_loop = engine._loops["BTCUSD"]
    _write(registry, [
        _entry("btcusd:ict_liquidity_sweep_reversal:v1", "paper", "BTCUSD"),
        _entry("xauusd:ict_liquidity_sweep_reversal:v1", "quarantined",
               "XAUUSD", "commodity"),
    ])
    engine._refresh_symbols()
    assert engine.status()["symbols"] == ["BTCUSD"]
    assert "XAUUSD" not in engine._loops
    assert engine._loops["BTCUSD"] is btc_loop


def test_refresh_to_no_symbols_idles_without_error(registry, monkeypatch):
    _no_policy(monkeypatch)
    _write(registry, [
        _entry("btcusd:ict_liquidity_sweep_reversal:v1", "paper", "BTCUSD"),
    ])
    engine = _engine(["BTCUSD", "XAUUSD"], "position_manager_dyn_b.json")
    engine._refresh_symbols()
    assert engine.status()["symbols"] == ["BTCUSD"]
    _write(registry, [])
    engine._refresh_symbols()
    assert engine.status()["symbols"] == []
    assert engine._loops == {}


# -- configure_symbols + singleton path --------------------------------------

def test_configure_symbols_sets_the_universe_and_derives_on_refresh(
        registry, monkeypatch):
    """configure_symbols records the universe; the active set is derived on refresh."""
    _no_policy(monkeypatch)
    _write(registry, [
        _entry("btcusd:ict_liquidity_sweep_reversal:v1", "paper", "BTCUSD"),
    ])
    engine = _engine(["BTCUSD", "XAUUSD"], "position_manager_dyn_c.json")
    # While stopped, configure_symbols returns the configured universe verbatim.
    assert engine.configure_symbols(["BTCUSD", "XAUUSD", "EURUSD"]) == [
        "BTCUSD", "XAUUSD", "EURUSD"]
    assert engine.status()["configured_symbols"] == [
        "BTCUSD", "XAUUSD", "EURUSD"]
    assert engine.status()["symbols"] == ["BTCUSD", "XAUUSD", "EURUSD"]
    # The active set is derived when the engine runs (refresh).
    engine._refresh_symbols()
    assert engine.status()["symbols"] == ["BTCUSD"]
    assert engine.status()["configured_symbols"] == [
        "BTCUSD", "XAUUSD", "EURUSD"]
    assert "EURUSD" not in engine._loops
    with pytest.raises(ValueError):
        engine.configure_symbols([])


def test_singleton_default_path_still_trades_btcusd(registry, monkeypatch):
    """The singleton (no explicit symbols) derives BTCUSD from MT5_SYMBOLS."""
    _no_policy(monkeypatch)
    _write(registry, [
        _entry("btcusd:ict_liquidity_sweep_reversal:v1", "paper", "BTCUSD"),
        _entry("btcusd:ict_liquidity_sweep_reversal:v3", "paper", "BTCUSD"),
    ])
    monkeypatch.setattr(LiveEngine, "_default_symbols",
                        staticmethod(lambda: ["BTCUSD", "XAUUSD"]))
    engine = LiveEngine(adapter=_StubAdapter(), paper=False,
                        ledger_name="position_manager_dyn_single.json")
    assert engine.status()["configured_symbols"] == ["BTCUSD", "XAUUSD"]
    engine._refresh_symbols()
    assert engine.status()["symbols"] == ["BTCUSD"]
    assert "BTCUSD" in engine._loops
    assert "XAUUSD" not in engine._loops


# -- paper engine keeps its wiring when the registry is missing ------------

def test_paper_engine_keeps_configured_loops_when_registry_missing(
        monkeypatch):
    """A paper engine keeps its configured loops when the registry is gone.

    The promotion registry is gitignored runtime data: it exists on the
    device but is absent in CI, so `promotion_cleared_symbols()` returns []
    there. `_refresh_symbols()` must not wipe the paper desk's per-symbol
    PaperExecutor loops in that case -- the loops are structural (they are
    what guarantees an approved candidate is filled on paper and no venue
    order path is ever constructed). Derivation applies only to the live
    engine; the governor still vetoes paper candidates without cleared
    strategies, so keeping the wiring cannot produce a paper trade for an
    uncleared symbol.
    """
    engine = LiveEngine(symbols=["BTCUSD", "XAUUSD"],
                        adapter=_StubAdapter(), account_id="acct-paper",
                        paper=True,
                        ledger_name="position_manager_dyn_paper.json")
    assert engine.status()["symbols"] == ["BTCUSD", "XAUUSD"]
    assert set(engine._loops) == {"BTCUSD", "XAUUSD"}
    assert set(engine._paper_desks) == {"BTCUSD", "XAUUSD"}
    # Simulate CI: the registry file is absent, so nothing is cleared.
    monkeypatch.setattr(le, "promotion_cleared_symbols", lambda venue="mt5": [])
    engine._refresh_symbols()
    assert engine.status()["symbols"] == ["BTCUSD", "XAUUSD"]
    assert set(engine._loops) == {"BTCUSD", "XAUUSD"}
    assert set(engine._paper_desks) == {"BTCUSD", "XAUUSD"}
    # The desks are real PaperExecutors, not a live executor.
    from operations.backtest import PaperExecutor
    assert all(isinstance(d, PaperExecutor)
               for d in engine._paper_desks.values())


# ------------------------------------------------------------ venue (CEX leg)

def test_promotion_cleared_symbols_venue_isolation(registry, monkeypatch):
    _no_policy(monkeypatch)
    _write(registry, [
        {**_entry("btcusd:ict_liquidity_sweep_reversal:v1", "paper", "BTCUSD"),
         "venue": "mt5"},
        {**_entry("btcusdt:ict_liquidity_sweep_reversal:v1", "paper", "BTCUSDT"),
         "venue": "cex"},
    ])
    assert le.promotion_cleared_symbols(venue="mt5") == ["BTCUSD"]
    assert le.promotion_cleared_symbols(venue="cex") == ["BTCUSDT"]
    assert le.promotion_cleared_strategies(venue="mt5") == [
        "btcusd:ict_liquidity_sweep_reversal:v1"]
    assert le.promotion_cleared_strategies(venue="cex") == [
        "btcusdt:ict_liquidity_sweep_reversal:v1"]


def test_derive_excludes_wrong_venue_entries(registry, monkeypatch):
    _no_policy(monkeypatch)
    _write(registry, [
        {**_entry("btcusd:ict_liquidity_sweep_reversal:v1", "paper", "BTCUSD"),
         "venue": "cex"},
    ])
    assert le.derive_active_symbols(["BTCUSD"], venue="mt5") == []
    assert le.derive_active_symbols(["BTCUSD"], venue="cex") == ["BTCUSD"]


def test_unknown_venue_never_eligible(registry, monkeypatch):
    _no_policy(monkeypatch)
    _write(registry, [
        {**_entry("btcusd:ict_liquidity_sweep_reversal:v1", "paper", "BTCUSD"),
         "venue": "bogus"},
    ])
    assert le.promotion_cleared_symbols(venue="mt5") == []
    assert le.promotion_cleared_symbols(venue="cex") == []
    assert le._is_order_eligible(
        {"stage": "paper", "asset": "BTCUSD", "instrument_type": "crypto",
         "venue": "bogus"}, venue="mt5") is False


def test_missing_venue_derives_from_asset(registry, monkeypatch):
    _no_policy(monkeypatch)
    _write(registry, [
        _entry("btcusd:ict_liquidity_sweep_reversal:v1", "paper", "BTCUSD"),
        _entry("btcusdt:ict_liquidity_sweep_reversal:v1", "paper", "BTCUSDT"),
    ])
    assert le.promotion_cleared_symbols(venue="mt5") == ["BTCUSD"]
    assert le.promotion_cleared_symbols(venue="cex") == ["BTCUSDT"]
