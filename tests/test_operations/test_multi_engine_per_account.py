"""Multi-engine support (Option A, Phase 2): one engine per trading account.

Phase 2 is code-only: the multi-engine registry exists, adapters and
engines are instantiable per account, the API resolves engines by
account_id, and the Host supervises one engine per trading account --
but no second engine is started and the configured account keeps using
the singleton path. These tests pin that, with mocks/stubs throughout:
no real MT5 terminal, no live backend, no live database.
"""
from __future__ import annotations

import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, ".")

from core.config import MT5ManagedAccount, load_settings  # noqa: E402
from execution.mt5_adapter import MT5Adapter  # noqa: E402
from operations.host import HostSupervisor  # noqa: E402
from operations.live_engine import (  # noqa: E402
    LiveEngine,
    clear_engine_registry,
    get_engine,
    register_engine,
    registered_engines,
    resolve_live_engine,
)

CONFIGURED_ACCOUNT = {"account_id": "account-id", "login": "1234",
                      "server": "Broker-Challenge", "status": "active"}
SECOND_ACCOUNT = {"account_id": "second-account-id", "login": "5678",
                  "server": "Broker-Challenge", "status": "active"}
HEALTHY_PROBE = {"connected": True, "account_matches": True,
                 "trade_allowed": True,
                 "identity": {"venue_login": "1234",
                              "venue_server": "Broker-Challenge",
                              "trade_mode": 0},
                 "detail": "worker terminal is attached"}


@pytest.fixture(autouse=True)
def _clean_engine_registry():
    """Each test starts from an empty engine registry."""
    saved = registered_engines()
    clear_engine_registry()
    yield
    clear_engine_registry()
    for engine in saved.values():
        register_engine(engine)


# ----------------------------------------------------------------------
# Config: the managed account list
# ----------------------------------------------------------------------

def test_managed_accounts_default_to_empty(monkeypatch):
    monkeypatch.delenv("MT5_MANAGED_ACCOUNTS", raising=False)
    settings = load_settings()
    assert settings.mt5.managed_accounts == ()
    assert settings.mt5.managed_account("anything") is None


def test_managed_accounts_parse_from_env(monkeypatch):
    monkeypatch.setenv("MT5_MANAGED_ACCOUNTS",
                       '[{"account_id": "acct-2", "login": 1705779,'
                       ' "server": "FTTrading-Server",'
                       ' "terminal_path": "C:/mt5-2/terminal64.exe",'
                       ' "symbols": "BTCUSD,XAUUSD", "enabled": true},'
                       ' {"account_id": "acct-3", "login": 1163774,'
                       ' "server": "FTTrading-Server"}]')
    settings = load_settings()
    assert len(settings.mt5.managed_accounts) == 2
    second = settings.mt5.managed_account("acct-2")
    assert second is not None
    assert second.login == 1705779
    assert second.server == "FTTrading-Server"
    assert second.terminal_path == "C:/mt5-2/terminal64.exe"
    assert second.symbols == "BTCUSD,XAUUSD"
    assert second.enabled is True
    third = settings.mt5.managed_account("acct-3")
    assert third is not None
    assert third.enabled is False, "enabled defaults to False"
    assert third.terminal_path == ""
    assert settings.mt5.managed_account("missing") is None


def test_managed_accounts_malformed_env_is_empty(monkeypatch):
    monkeypatch.setenv("MT5_MANAGED_ACCOUNTS", "not-json{[")
    assert load_settings().mt5.managed_accounts == ()
    monkeypatch.setenv("MT5_MANAGED_ACCOUNTS",
                       '[{"account_id": "", "login": 1,'
                       ' "server": "S"}, {"login": 2}]')
    assert load_settings().mt5.managed_accounts == ()


# ----------------------------------------------------------------------
# Adapter: per-account isolation
# ----------------------------------------------------------------------

def test_adapter_defaults_to_the_configured_account():
    """No arguments: the adapter is the singleton's identity."""
    adapter = MT5Adapter()
    from core.config import settings

    assert adapter.login == settings.mt5.login
    assert adapter.server == settings.mt5.server
    assert adapter.terminal_path == settings.mt5.terminal_path
    assert adapter.password == settings.mt5.password


def test_adapter_per_account_overrides_are_isolated():
    first = MT5Adapter(login=1394844, server="FTTrading-Server",
                       password="pw-1",
                       terminal_path="C:/mt5-a/terminal64.exe",
                       account_id="acct-a")
    second = MT5Adapter(login=1705779, server="FTTrading-Server",
                        password="pw-2",
                        terminal_path="C:/mt5-b/terminal64.exe",
                        account_id="acct-b")
    assert first.login == 1394844
    assert second.login == 1705779
    assert first.server == "FTTrading-Server"
    assert second.server == "FTTrading-Server"
    assert first.terminal_path == "C:/mt5-a/terminal64.exe"
    assert second.terminal_path == "C:/mt5-b/terminal64.exe"
    assert first.password == "pw-1"
    assert second.password == "pw-2"
    assert first.account_id() == "acct-a"
    assert second.account_id() == "acct-b"
    assert first.available is True
    assert second.available is True
    # Neither adapter touches the other's identity, or the singleton's.
    from execution.mt5_adapter import mt5_adapter

    assert mt5_adapter.login != 1705779
    assert first.account_id() != second.account_id()


def test_adapter_override_account_id_needs_no_registry():
    """An explicit account id is a construction fact, not a lookup."""
    adapter = MT5Adapter(login=999999, server="No-Such-Server",
                         account_id="acct-explicit")
    assert adapter.account_id() == "acct-explicit"
    assert adapter.account_id() == "acct-explicit", "stable across calls"


def test_adapter_available_requires_login_and_password():
    assert MT5Adapter(login=1234, password="").available is False
    assert MT5Adapter(login=0, password="pw").available is False
    assert MT5Adapter(login=1234, password="pw").available is True


def test_adapter_status_reports_its_own_identity():
    adapter = MT5Adapter(login=1705779, server="FTTrading-Server",
                         password="pw",
                         terminal_path="C:/mt5-b/terminal64.exe",
                         account_id="acct-b")
    status = adapter.status()
    assert status["login"] == 1705779
    assert status["server"] == "FTTrading-Server"
    assert status["account_id"] == "acct-b"
    assert status["connected"] is False


# ----------------------------------------------------------------------
# Engine: per-account instantiation
# ----------------------------------------------------------------------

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


def _engine(*, account_id=None, adapter=None, symbols=("BTCUSD",),
            ledger_name="position_manager_multi_test.json"):
    return LiveEngine(symbols=list(symbols), adapter=adapter,
                      account_id=account_id, ledger_name=ledger_name,
                      paper=True)


def test_engine_accepts_an_explicit_account_id():
    adapter = _StubAdapter(account_id="stub-account")
    engine = _engine(account_id="acct-explicit", adapter=adapter)
    assert engine.account_id == "acct-explicit"
    assert engine.adapter is adapter
    assert engine.status()["account_id"] == "acct-explicit"


def test_engine_defaults_to_its_adapter_identity():
    adapter = _StubAdapter(account_id="stub-account")
    engine = _engine(adapter=adapter)
    assert engine.account_id == "stub-account"


def test_two_engines_are_isolated():
    first = _engine(account_id="acct-a",
                    adapter=_StubAdapter(login=1111, account_id="acct-a"),
                    symbols=("BTCUSD",),
                    ledger_name="position_manager_multi_a.json")
    second = _engine(account_id="acct-b",
                     adapter=_StubAdapter(login=2222, account_id="acct-b"),
                     symbols=("XAUUSD",),
                     ledger_name="position_manager_multi_b.json")
    assert first.account_id == "acct-a"
    assert second.account_id == "acct-b"
    assert first.adapter is not second.adapter
    assert first.adapter.login == 1111
    assert second.adapter.login == 2222
    assert first.status()["symbols"] == ["BTCUSD"]
    assert second.status()["symbols"] == ["XAUUSD"]
    assert first.status()["account_id"] != second.status()["account_id"]


def test_engine_reads_login_server_from_its_own_adapter():
    """The launch-check identity comes from the engine's adapter."""
    from core.config import settings as _settings

    adapter = _StubAdapter(login=1705779, server="FTTrading-Server")
    engine = _engine(account_id="acct-b", adapter=adapter)
    login, server = engine._adapter_login_server(_settings)
    assert login == "1705779"
    assert server == "FTTrading-Server"


# ----------------------------------------------------------------------
# Registry: resolution
# ----------------------------------------------------------------------

class _StubEngine:
    """A registry stand-in: identity and lifecycle, no loop."""

    def __init__(self, account_id, *, login=1234,
                 server="Broker-Challenge"):
        self._account_id = account_id
        self.adapter = SimpleNamespace(login=login, server=server)
        self.starts = []
        self.stops = []
        self._running = False
        self._symbols = ["BTCUSD"]

    @property
    def account_id(self):
        return self._account_id

    def start(self, interval=30.0):
        self.starts.append(interval)
        self._running = True
        return True

    def stop(self, reason="", caller=""):
        self.stops.append((reason, caller))
        self._running = False

    def status(self):
        return {"running": self._running, "paper": False,
                "symbols": list(self._symbols),
                "account_id": self._account_id, "errors": []}

    def configure_symbols(self, symbols):
        self._symbols = list(symbols)
        return list(symbols)


def test_registry_registers_and_resolves_by_account():
    first = _StubEngine("acct-a")
    second = _StubEngine("acct-b")
    register_engine(first)
    register_engine(second)
    assert get_engine("acct-a") is first
    assert get_engine("acct-b") is second
    assert get_engine("missing") is None
    assert set(registered_engines()) == {"acct-a", "acct-b"}


def test_registry_ignores_an_engine_without_identity():
    engine = _StubEngine("")
    register_engine(engine)
    assert registered_engines() == {}


def test_resolve_falls_back_to_the_singleton():
    """No registration: the singleton serves, as before."""
    from operations.live_engine import live_engine

    assert resolve_live_engine("test-account") is live_engine
    assert resolve_live_engine("") is live_engine
    assert resolve_live_engine(None) is live_engine


def test_resolve_prefers_a_registered_engine():
    from operations.live_engine import live_engine

    second = _StubEngine("acct-b")
    register_engine(second)
    assert resolve_live_engine("acct-b") is second
    assert resolve_live_engine("other") is live_engine


# ----------------------------------------------------------------------
# API: per-account start/stop/status
# ----------------------------------------------------------------------

@pytest.fixture()
def api_client():
    from fastapi.testclient import TestClient
    from operations.api import app
    return TestClient(app)


@pytest.fixture(autouse=True)
def _api_guards(monkeypatch):
    """Keep route tests independent of auth and the live registry."""
    from accounts.live_authorization import account_live_authorizations

    monkeypatch.setattr(
        "operations.api._account_risk_policy_access",
        lambda account_id: ("test-owner", {
            "caller_authenticated": True, "ownership_verified": True,
        }),
    )
    monkeypatch.setattr("operations.api._guard", lambda *args, **kwargs: {})
    monkeypatch.setattr(
        account_live_authorizations, "configured_status",
        lambda **kwargs: {"authorized": True, "reason": ""},
    )
    monkeypatch.setattr(
        account_live_authorizations, "require_for_start",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr("operations.live_engine.promotion_cleared_strategies",
                        lambda venue="mt5": ["s1"])
    monkeypatch.setattr("operations.live_engine.quarantined_strategies",
                        lambda: [])
    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    from operations import launch
    monkeypatch.setattr(launch, "collect_mt5_runtime_checks",
                        lambda **kwargs: [])


def test_api_start_uses_the_registered_engine_for_the_account(
        api_client, monkeypatch):
    from operations.live_engine import live_engine

    second = _StubEngine("acct-b")
    register_engine(second)
    singleton_starts = []
    monkeypatch.setattr(live_engine, "start",
                        lambda interval=30.0: singleton_starts.append(
                            interval) or True)
    monkeypatch.setattr(live_engine, "status",
                        lambda: {"running": False, "paper": False,
                                 "symbols": ["BTCUSD"]})

    resp = api_client.post("/mt5/engine/start",
                           json={"account_id": "acct-b", "interval": 30})

    assert resp.status_code == 200, resp.text
    assert second.starts == [30.0], "the named engine starts, not the singleton"
    assert singleton_starts == []


def test_api_start_falls_back_to_the_singleton(api_client, monkeypatch):
    """An unregistered id starts the singleton -- the pre-existing path."""
    from operations.live_engine import live_engine

    singleton_starts = []
    monkeypatch.setattr(live_engine, "start",
                        lambda interval=30.0: singleton_starts.append(
                            interval) or True)
    monkeypatch.setattr(live_engine, "status",
                        lambda: {"running": False, "paper": False,
                                 "symbols": ["BTCUSD"]})

    resp = api_client.post("/mt5/engine/start",
                           json={"account_id": "test-account", "interval": 30})

    assert resp.status_code == 200, resp.text
    assert singleton_starts == [30.0]
    assert resp.json()["account_id"] == "test-account"


def test_api_stop_uses_the_named_engine(api_client, monkeypatch):
    from operations.live_engine import live_engine

    second = _StubEngine("acct-b")
    register_engine(second)
    singleton_stops = []
    monkeypatch.setattr(live_engine, "stop",
                        lambda **kwargs: singleton_stops.append(kwargs))
    monkeypatch.setattr(live_engine, "status",
                        lambda: {"running": False, "paper": False,
                                 "symbols": ["BTCUSD"]})

    resp = api_client.post("/mt5/engine/stop",
                           json={"account_id": "acct-b"})

    assert resp.status_code == 200, resp.text
    assert len(second.stops) == 1
    assert second.stops[0][1] == "api:/mt5/engine/stop"
    assert singleton_stops == []
    assert resp.json()["account_id"] == "acct-b"


def test_api_stop_without_account_stops_the_singleton(
        api_client, monkeypatch):
    from operations.live_engine import live_engine

    singleton_stops = []
    monkeypatch.setattr(live_engine, "stop",
                        lambda **kwargs: singleton_stops.append(kwargs))
    monkeypatch.setattr(live_engine, "status",
                        lambda: {"running": False, "paper": False,
                                 "symbols": ["BTCUSD"]})

    resp = api_client.post("/mt5/engine/stop", json={})

    assert resp.status_code == 200, resp.text
    assert len(singleton_stops) == 1


def test_api_status_reports_the_named_engine(api_client):
    second = _StubEngine("acct-b")
    second._running = True
    register_engine(second)

    body = api_client.get("/mt5/engine",
                          params={"account_id": "acct-b"}).json()

    assert body["status"]["running"] is True
    assert body["status"]["account_id"] == "acct-b"


def test_api_status_without_account_reports_the_singleton(api_client):
    body = api_client.get("/mt5/engine").json()
    assert isinstance(body["status"]["account_id"], str)
    assert body["status"]["paper"] is False


# ----------------------------------------------------------------------
# Host: one engine per trading account
# ----------------------------------------------------------------------

class _Accounts:
    def get_by_identity(self, venue, login, server):
        return dict(CONFIGURED_ACCOUNT)


class _Ensure:
    """Backend health that answers from a script; rails that log calls."""

    def __init__(self, healthy=True):
        self._healthy = healthy if isinstance(healthy, list) else [healthy]
        self.calls = []

    def backend_healthy(self):
        self.calls.append("healthy?")
        if len(self._healthy) > 1:
            return self._healthy.pop(0)
        return self._healthy[0]

    def start_backend(self):
        self.calls.append("start_backend")
        self._healthy = [True]
        return 4321

    def wait_healthy(self):
        self.calls.append("wait_healthy")
        return True

    def start_mt5_rail(self):
        self.calls.append("rail")

    def start_paper_watch(self):
        self.calls.append("paper")

    def start_cex_paper(self):
        self.calls.append("cex")


class _Supervisor:
    def start(self, account_id):
        return {"pid": 777, "account_id": account_id}


def _host_settings(*, managed=()):
    return SimpleNamespace(
        mt5=SimpleNamespace(login=1234, server="Broker-Challenge",
                            managed_accounts=list(managed)))


def _host(tmp_path, *, ensure=None, settings=None, engine_probe=None,
          engine_start=None, clock=None):
    return HostSupervisor(
        settings=settings if settings is not None else _host_settings(),
        accounts=_Accounts(),
        probe=lambda *a, **k: dict(HEALTHY_PROBE),
        ensure=ensure if ensure is not None else _Ensure(),
        state_dir=tmp_path,
        # Pin an empty managed list: `_trading_accounts()` now reads
        # `competitions.json`, and the real repo file lists enabled
        # accounts -- without this pin these tests would supervise (and
        # try to restart) those accounts' engines too. The managed-list
        # inclusion is pinned in test_per_account_engine_start.py.
        competitions_file=tmp_path / "competitions.json",
        supervisor_factory=_Supervisor,
        engine_probe=engine_probe,
        engine_start=engine_start,
        port_owner=lambda port: None,
        sleep=lambda s: None,
        clock=clock or (lambda: 1000.0))


def _engine_services(snapshot):
    return [s for s in snapshot["services"]
            if s.get("kind") == "live_engine"]


def test_host_supervises_one_engine_for_the_configured_account(tmp_path):
    """Phase 2 default: exactly one engine, the legacy 'engine' service."""
    host = _host(
        tmp_path,
        engine_probe=lambda account_id: {"running": True,
                                         "would_start": True,
                                         "last_stop": None},
        engine_start=lambda account_id: True)

    snapshot = host.run_once()

    engines = _engine_services(snapshot)
    assert len(engines) == 1
    assert engines[0]["service"] == "engine"
    assert engines[0]["account_id"] == "account-id"
    assert engines[0]["running"] is True


def test_host_supervises_a_second_engine_for_an_enabled_account(tmp_path):
    """An enabled managed account gets its own engine entry."""
    managed = [MT5ManagedAccount(account_id="second-account-id", login=5678,
                                 server="Broker-Challenge", enabled=True)]
    starts = []

    def probe(account_id):
        return {"running": False, "would_start": True, "last_stop": None}

    host = _host(
        tmp_path, settings=_host_settings(managed=managed),
        engine_probe=probe,
        engine_start=lambda account_id: starts.append(account_id) or True)

    snapshot = host.run_once()

    engines = _engine_services(snapshot)
    assert len(engines) == 2
    services = {e["service"] for e in engines}
    assert services == {"engine", "engine:second-account-id"}
    assert sorted(starts) == ["account-id", "second-account-id"]
    by_service = {e["service"]: e for e in engines}
    assert by_service["engine"]["auto_restarts"] == 1
    assert by_service["engine:second-account-id"]["auto_restarts"] == 1


def test_host_disabled_managed_account_gets_no_engine(tmp_path):
    managed = [MT5ManagedAccount(account_id="second-account-id", login=5678,
                                 server="Broker-Challenge", enabled=False)]
    host = _host(
        tmp_path, settings=_host_settings(managed=managed),
        engine_probe=lambda account_id: {"running": True,
                                         "would_start": True,
                                         "last_stop": None},
        engine_start=lambda account_id: True)

    snapshot = host.run_once()

    assert len(_engine_services(snapshot)) == 1
    assert _engine_services(snapshot)[0]["service"] == "engine"


def test_host_engine_budgets_are_per_account(tmp_path):
    """A restart storm on one account never spends another's budget."""
    now = [1000.0]
    managed = [MT5ManagedAccount(account_id="second-account-id", login=5678,
                                 server="Broker-Challenge", enabled=True)]
    starts = []
    states = {
        "account-id": {"running": False, "would_start": True,
                       "last_stop": None},
        "second-account-id": {"running": True, "would_start": True,
                              "last_stop": None},
    }
    host = _host(
        tmp_path, settings=_host_settings(managed=managed),
        engine_probe=lambda account_id: dict(states[account_id]),
        engine_start=lambda account_id: starts.append(account_id) or True,
        clock=lambda: now[0])

    for _ in range(3):
        host.run_once()
        now[0] += 200.0
    # The configured account's budget is spent (3 restarts); the second
    # account was healthy, so its budget is untouched.
    assert starts == ["account-id"] * 3
    # Now the second account stops too: it must still restart, while the
    # first is escalated and left alone.
    states["second-account-id"] = {"running": False, "would_start": True,
                                   "last_stop": None}
    snapshot = host.run_once()

    assert starts == ["account-id"] * 3 + ["second-account-id"]
    engines = {e["service"]: e for e in _engine_services(snapshot)}
    assert engines["engine"]["escalated"] is True
    assert engines["engine"]["auto_restarts"] == 3
    assert engines["engine:second-account-id"]["escalated"] is False
    assert engines["engine:second-account-id"]["auto_restarts"] == 1


def test_host_engine_probe_accepts_a_legacy_no_arg_probe(tmp_path):
    """Pre-existing no-arg probes keep working (backward compatibility)."""
    host = _host(
        tmp_path,
        engine_probe=lambda: {"running": True, "would_start": True,
                              "last_stop": None},
        engine_start=lambda account_id: True)

    snapshot = host.run_once()

    engines = _engine_services(snapshot)
    assert len(engines) == 1
    assert engines[0]["running"] is True
