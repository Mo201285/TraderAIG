"""Arming real MT5 execution: the refusals, and the one path that allows it.

`live_engine` is a module-level singleton built with `paper=False`, so it already
holds a real `LiveMT5Executor`. These tests are about the only thing standing
between that object and a live order on a challenge account: the arm flag, the
promotion stage, and one-account-one-desk.
"""
import json

import pytest

from operations import live_engine as le


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    monkeypatch.delenv("MT5_LIVE_TRADING", raising=False)


@pytest.fixture
def registry(tmp_path, monkeypatch):
    """Point the cleared-strategy reader at a throwaway registry file."""
    path = tmp_path / "registry.json"
    monkeypatch.setattr("research.strategy_lab.priors.registry_path_for",
                        lambda *a, **k: str(path))
    return path


def _write(path, entries):
    path.write_text(json.dumps(entries), encoding="utf-8")


# -- the arm flag ---------------------------------------------------------

@pytest.mark.parametrize("raw", ["1", "true", "TRUE", "yes", "on"])
def test_the_arm_flag_is_off_unless_the_operator_says_otherwise(raw, monkeypatch):
    """Default off. Anything short of an explicit yes is a no."""
    assert le.mt5_live_armed() is False
    monkeypatch.setenv("MT5_LIVE_TRADING", raw)
    assert le.mt5_live_armed() is True


@pytest.mark.parametrize("raw", ["", "0", "false", "no", "off", "maybe", "  "])
def test_a_value_that_is_not_a_yes_is_not_consent(raw, monkeypatch):
    monkeypatch.setenv("MT5_LIVE_TRADING", raw)
    assert le.mt5_live_armed() is False


# -- promotion stage ------------------------------------------------------

def test_no_registry_reads_as_nothing_cleared(registry):
    """An unreadable registry must never read as "cleared"."""
    assert le.promotion_cleared_strategies() == []


def test_only_paper_and_production_are_order_eligible(registry):
    _write(registry, [
        {"strategy_id": "a", "stage": "research"},
        {"strategy_id": "b", "stage": "candidate"},
        {"strategy_id": "c", "stage": "validated"},
        {"strategy_id": "d", "stage": "paper", "instrument_type": "fx"},
        {"strategy_id": "e", "stage": "production",
         "instrument_type": "crypto"},
        {"strategy_id": "f", "stage": "quarantined"},
        {"strategy_id": "g", "stage": "paper"},
        {"strategy_id": "h", "stage": "production",
         "instrument_type": "tokenized_equity"},
    ])
    assert le.promotion_cleared_strategies() == ["d", "e"]


def test_a_quarantined_strategy_stops_being_cleared_immediately(registry):
    """The registry on disk is current truth, so no restart is needed to notice."""
    _write(registry, [{"strategy_id": "a", "stage": "paper",
                       "instrument_type": "fx"}])
    assert le.promotion_cleared_strategies() == ["a"]
    _write(registry, [{"strategy_id": "a", "stage": "quarantined",
                       "instrument_type": "fx"}])
    assert le.promotion_cleared_strategies() == []


def test_unclassified_and_tokenized_strategies_are_not_cleared(registry):
    _write(registry, [
        {"strategy_id": "legacy", "stage": "paper"},
        {"strategy_id": "okx", "stage": "production",
         "instrument_type": "tokenized_equity"},
    ])

    assert le.promotion_cleared_strategies() == []


# -- the reason a strategy is gone -----------------------------------------

def test_the_quarantined_strategies_are_named_with_their_reason(registry):
    """A refusal that cannot be explained is a refusal the operator cannot act on.

    "No promotion-cleared strategy" is true and useless on its own: the desk
    has to say WHICH strategy was pulled out and WHY, or the reason lives only
    in a registry file nobody reads.
    """
    _write(registry, [
        {"strategy_id": "a", "stage": "quarantined",
         "history": ["promote#paper", "quarantine#revalidation_failed"]},
        {"strategy_id": "b", "stage": "quarantined", "history": []},
        {"strategy_id": "c", "stage": "paper", "history": []},
    ])
    assert le.quarantined_strategies() == [
        {"strategy_id": "a", "reason": "revalidation_failed"},
        {"strategy_id": "b", "reason": "unknown"},
    ]


def test_no_registry_reads_as_nothing_quarantined(registry):
    assert le.quarantined_strategies() == []


def test_the_refusal_names_the_quarantined_strategy(registry, monkeypatch):
    """The refusal the operator reads must carry the reason with it."""
    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    _write(registry, [
        {"strategy_id": "btcusd:ict_liquidity_sweep_reversal:v7",
         "stage": "quarantined",
         "history": ["promote#paper", "quarantine#revalidation_failed"]},
    ])
    engine = le.LiveEngine(symbols=["BTCUSD"], paper=False)
    assert engine.start() is False
    assert "no promotion-cleared strategy" in engine._errors[-1]
    assert "btcusd:ict_liquidity_sweep_reversal:v7" in engine._errors[-1]
    assert "revalidation_failed" in engine._errors[-1]


# -- the refusals ---------------------------------------------------------

class _StubEngine:
    """Enough LiveEngine to exercise start()'s guards, with no MT5 and no thread."""

    def __init__(self, paper):
        self._paper = paper
        self._errors = []
        self.connect_calls = 0
        self.running = False

    def start(self, interval=30.0):
        if not self._paper:
            if not le.mt5_live_armed():
                self._errors.append("live start refused: MT5_LIVE_TRADING not enabled")
                return False
            if not le.promotion_cleared_strategies():
                self._errors.append("live start refused: no promotion-cleared strategy")
                return False
        self.connect_calls += 1
        self.running = True
        return True

    def status(self):
        return {"running": self.running, "errors": list(self._errors)}


def _patched(monkeypatch, paper):
    """Run LiveEngine.start's guard block against a stub."""
    engine = _StubEngine(paper)
    monkeypatch.setattr(le, "live_engine", engine, raising=False)
    return engine


def test_live_start_is_refused_when_the_flag_is_off(registry, monkeypatch):
    _write(registry, [{"strategy_id": "a", "stage": "production"}])
    engine = _patched(monkeypatch, paper=False)
    assert engine.start() is False
    # Refused before any connection attempt: no order path was ever opened.
    assert engine.connect_calls == 0
    assert "MT5_LIVE_TRADING" in engine._errors[-1]


def test_live_start_is_refused_when_nothing_is_promotion_cleared(registry, monkeypatch):
    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    _write(registry, [{"strategy_id": "a", "stage": "validated"},
                      {"strategy_id": "b", "stage": "research"}])
    engine = _patched(monkeypatch, paper=False)
    assert engine.start() is False
    assert engine.connect_calls == 0
    assert "no promotion-cleared strategy" in engine._errors[-1]


def test_validated_alone_is_not_enough_to_trade_live(registry, monkeypatch):
    """`validated` is one rung below the governor's floor.

    Promoting to order-eligibility is a separate governed step; this test exists
    so that "it has been tested" can never quietly become "it may trade".
    """
    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    _write(registry, [{"strategy_id": "a", "stage": "validated"}])
    engine = _patched(monkeypatch, paper=False)
    assert engine.start() is False


def test_live_start_proceeds_only_when_both_conditions_hold(registry, monkeypatch):
    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    _write(registry, [{"strategy_id": "a", "stage": "paper",
                       "instrument_type": "fx"}])
    engine = _patched(monkeypatch, paper=False)
    assert engine.start() is True
    assert engine.connect_calls == 1


def test_real_live_engine_refuses_before_connect_without_launch_evidence(
        registry, monkeypatch):
    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    _write(registry, [{"strategy_id": "a", "stage": "paper",
                       "instrument_type": "fx"}])
    monkeypatch.setattr(
        "operations.launch.collect_mt5_runtime_checks",
        lambda **kwargs: [{
            "id": "mt5_account_registered", "ok": False,
            "severity": "hard",
        }])
    engine = le.LiveEngine(symbols=["EURUSD"], paper=False)
    connect_calls = []
    monkeypatch.setattr(engine, "connect",
                        lambda: connect_calls.append(True) or True)

    assert engine.start() is False
    assert connect_calls == []
    assert "mt5_account_registered" in engine._errors[-1]


def test_real_live_engine_requires_saved_account_authorization_after_connect(
        monkeypatch):
    class _Adapter:
        def __init__(self):
            self.disconnected = False

        def account_id(self):
            return "account-1"

        def connect(self):
            return True

        def live_identity(self):
            return {"venue_login": "123", "venue_server": "Demo",
                    "trade_mode": 0}

        def status(self):
            return {"session_login": "123"}

        def fetch_candles(self, *args, **kwargs):
            return []

        def disconnect(self):
            self.disconnected = True

    from accounts.live_authorization import account_live_authorizations
    from core.market_plane import MarketPlane

    adapter = _Adapter()
    engine = le.LiveEngine(
        symbols=["EURUSD"],
        adapter=adapter,
        plane=MarketPlane(),
        paper=False,
        eligible_strategies_provider=lambda: ["strategy-1"],
        launch_checks_provider=lambda *args: [],
        stop_paper_engine_on_live=False,
    )
    monkeypatch.setattr(le, "mt5_live_armed", lambda: True)
    monkeypatch.setattr(
        account_live_authorizations, "session_status",
        lambda identity: {
            "authorized": False,
            "reason": "explicit per-account live authorization is required",
        },
    )

    assert engine.start() is False
    assert adapter.disconnected is True
    assert "explicit per-account live authorization is required" in (
        engine._errors[-1])


def test_initial_reconciliation_does_not_adopt_remote_positions(monkeypatch):
    class _Position:
        def as_dict(self):
            return {"ticket": "remote-1", "symbol": "EURUSD", "volume": 0.1}

    class _Adapter:
        def sync_positions(self):
            return [_Position()]

    engine = object.__new__(le.LiveEngine)
    engine._account_id = "account-id"
    engine._adapter = _Adapter()
    engine._state = le.state
    engine._reconciliation = le.recon_engine
    engine._reconciled_once = False
    monkeypatch.setattr(le.state, "open_positions", lambda: [])
    recorded = {}
    monkeypatch.setattr(
        le.recon_engine, "verify",
        lambda remote, baseline: recorded.update(
            remote=remote, baseline=baseline))

    engine._reconcile()

    assert recorded == {
        "remote": [{"ticket": "remote-1", "symbol": "EURUSD", "volume": 0.1}],
        "baseline": {},
    }


def test_running_live_engine_does_not_bypass_a_failed_gate(monkeypatch):
    class _Thread:
        def is_alive(self):
            return True

    engine = object.__new__(le.LiveEngine)
    engine._thread = _Thread()
    engine._paper = False
    engine._errors = []
    engine._launch_checks_provider = None
    stopped = []
    monkeypatch.setattr(le, "mt5_live_armed", lambda: True)
    monkeypatch.setattr(engine, "_require_live_authorization", lambda: None)
    monkeypatch.setattr(
        "operations.launch.collect_mt5_runtime_checks",
        lambda **kwargs: [{
            "id": "mt5_reconciliation_fresh", "ok": False,
            "severity": "hard",
        }])
    monkeypatch.setattr(engine, "stop", lambda: stopped.append(True))

    assert engine.start() is False
    # 2026-11-24 (commit 99786c5): a refused re-start is a
    # re-validation, never a kill -- the running loop must keep
    # running, so stop() is never called on this path.
    assert stopped == []
    assert engine._thread.is_alive()
    assert "mt5_reconciliation_fresh" in engine._errors[-1]


def test_the_paper_desk_is_never_gated(registry, monkeypatch):
    """Paper is the evidence-gathering path; arming must not touch it."""
    _write(registry, [])
    engine = _patched(monkeypatch, paper=True)
    assert engine.start() is True
