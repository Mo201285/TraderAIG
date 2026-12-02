"""Per-account engine start (Phase 3): the engine lives in the worker.

The worker builds its engine on its own already-connected adapter
(never a second adapter, never a disconnect on stop), the Host
supervises a managed account from competitions.json, and the managed
list is read through one shared reader. No real MT5 terminal, no live
backend, no live database.
"""
from __future__ import annotations

import json
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, ".")

from core.config import settings  # noqa: E402
from operations.engine_factory import (  # noqa: E402
    build_engine_for_managed_account,
    build_engine_for_worker,
)
from operations.host import HostSupervisor  # noqa: E402
from operations.live_engine import (  # noqa: E402
    LiveEngine,
    clear_engine_registry,
    get_engine,
    register_engine,
    registered_engines,
)
from operations.managed_accounts import (  # noqa: E402
    load_managed_accounts,
    managed_account_entry,
    symbols_from,
)

MANAGED_ID = "c5739f2850b645cf8970d36c670fc360"
MANAGED_ID8 = MANAGED_ID[:8]
SECOND_ID = "59198dfd6c9d46c0b20b506af18bd559"
CONFIGURED_ACCOUNT = {"account_id": "account-id", "login": "1234",
                      "server": "Broker-Challenge", "status": "active"}
HEALTHY_PROBE = {"connected": True, "account_matches": True,
                 "trade_allowed": True,
                 "identity": {"venue_login": "1234",
                              "venue_server": "Broker-Challenge",
                              "trade_mode": 0},
                 "detail": "worker terminal is attached"}


class _StubAdapter:
    """A minimal adapter double: identity without a terminal."""

    def __init__(self, *, login=1556265, server="FTTrading-Server",
                 account_id=MANAGED_ID):
        self._login = login
        self._server = server
        self._account_id = account_id
        self.fetch_candles = MagicMock(return_value=[])
        self.connected = False
        self.disconnects = 0

    @property
    def login(self):
        return self._login

    @property
    def server(self):
        return self._server

    def account_id(self):
        return self._account_id

    def status(self):
        return {"connected": self.connected, "login": self._login,
                "server": self._server, "account_id": self._account_id}

    def connect(self):
        self.connected = True
        return True

    def disconnect(self):
        self.disconnects += 1
        self.connected = False

    def sync_account(self):
        return None

    def sync_positions(self):
        return []

    def sync_market(self, symbol):
        return None


@pytest.fixture(autouse=True)
def _clean_engine_registry():
    """Each test starts from an empty engine registry."""
    saved = registered_engines()
    clear_engine_registry()
    yield
    clear_engine_registry()
    for engine in saved.values():
        register_engine(engine)


@pytest.fixture(autouse=True)
def _tmp_stop_records(tmp_path, monkeypatch):
    """Stop records land in tmp, never in the repo logs dir."""
    monkeypatch.setattr("operations.live_engine._stop_record_path",
                        lambda: tmp_path / "engine_last_stop.json")


@pytest.fixture(autouse=True)
def _clean_ledgers():
    yield
    for name in (f"position_manager_{MANAGED_ID8}.json",
                 "position_manager_worker_stop_test.json"):
        path = settings.logging.directory / name
        try:
            path.unlink()
        except OSError:
            pass


# ----------------------------------------------------------------------
# Factory: build_engine_for_worker
# ----------------------------------------------------------------------

def test_worker_engine_uses_the_shared_adapter():
    adapter = _StubAdapter()
    adapter.connect()
    engine = build_engine_for_worker(
        MANAGED_ID, adapter=adapter, login=1556265,
        server="FTTrading-Server", symbols=["BTCUSD"])

    assert engine.adapter is adapter, "no second adapter is built"
    assert engine.account_id == MANAGED_ID
    assert engine.status()["symbols"] == ["BTCUSD"]
    assert engine.status()["paper"] is False
    assert get_engine(MANAGED_ID) is engine


def test_worker_engine_refuses_an_adapter_identity_mismatch():
    adapter = _StubAdapter(login=1556265, server="FTTrading-Server")
    with pytest.raises(ValueError):
        build_engine_for_worker(
            MANAGED_ID, adapter=adapter, login=1848210,
            server="FTTrading-Server", symbols=["BTCUSD"])
    with pytest.raises(ValueError):
        build_engine_for_worker(
            MANAGED_ID, adapter=adapter, login=1556265,
            server="Other-Server", symbols=["BTCUSD"])


def test_worker_engine_accepts_a_server_case_difference():
    adapter = _StubAdapter(server="FTTrading-Server")
    engine = build_engine_for_worker(
        MANAGED_ID, adapter=adapter, login=1556265,
        server="fttrading-server", symbols=["BTCUSD"])
    assert engine.adapter is adapter


def test_worker_engine_refuses_empty_symbols():
    adapter = _StubAdapter()
    with pytest.raises(ValueError):
        build_engine_for_worker(
            MANAGED_ID, adapter=adapter, login=1556265,
            server="FTTrading-Server", symbols=[])
    with pytest.raises(ValueError):
        build_engine_for_worker(
            MANAGED_ID, adapter=adapter, login=1556265,
            server="FTTrading-Server", symbols=None)


def test_worker_engine_rebuild_returns_the_same_engine():
    adapter = _StubAdapter()
    first = build_engine_for_worker(
        MANAGED_ID, adapter=adapter, login=1556265,
        server="FTTrading-Server", symbols=["BTCUSD"])
    second = build_engine_for_worker(
        MANAGED_ID, adapter=adapter, login=1556265,
        server="FTTrading-Server", symbols=["BTCUSD"])
    assert second is first, "building twice must not fork the registry"


def test_worker_engine_replaces_a_singleton_registered_under_its_id():
    """A worker process imports live_engine before its factory call.

    At import the module singleton registers under whatever account the
    process's adapter reports -- in a worker that is the worker's own
    account -- so the registry already holds an engine for this id that
    is NOT a worker engine: default scope, no sync evidence, shared
    stop record, disconnects on stop. The factory must build the real
    worker engine instead of handing the singleton back.
    """
    adapter = _StubAdapter()
    adapter.connect()
    # The import-time singleton, as a worker process sees it: default
    # scope, no reconciliation evidence, shared stop record.
    singleton = LiveEngine(
        adapter=_StubAdapter(), account_id=MANAGED_ID,
        symbols=["BTCUSD", "XAUUSD"],
        ledger_name="position_manager_singleton_standin.json")
    assert singleton.status()["configured_symbols"] == ["BTCUSD", "XAUUSD"]
    register_engine(singleton)
    assert get_engine(MANAGED_ID) is singleton

    evidence = object()
    engine = build_engine_for_worker(
        MANAGED_ID, adapter=adapter, login=1556265,
        server="FTTrading-Server", symbols=["BTCUSD"],
        reconciliation_evidence=evidence)

    assert engine is not singleton, "the singleton is not a worker engine"
    assert engine.adapter is adapter
    assert engine.status()["symbols"] == ["BTCUSD"]
    assert engine.status()["configured_symbols"] == ["BTCUSD"]
    assert engine._reconciliation_evidence is evidence
    assert engine._stop_record_name == MANAGED_ID8
    assert get_engine(MANAGED_ID) is engine


def test_worker_engine_stop_never_disconnects_the_adapter(tmp_path):
    adapter = _StubAdapter()
    adapter.connect()
    engine = build_engine_for_worker(
        MANAGED_ID, adapter=adapter, login=1556265,
        server="FTTrading-Server", symbols=["BTCUSD"])

    engine.stop(reason="operator stop via API",
                caller="api:/mt5/engine/stop")

    assert adapter.connected is True, "the worker session stays up"
    assert adapter.disconnects == 0
    record = tmp_path / f"engine_last_stop_{MANAGED_ID8}.json"
    assert record.exists(), "the stop is recorded per account"
    assert json.loads(record.read_text(encoding="utf-8"))["caller"] == \
        "api:/mt5/engine/stop"
    assert not (tmp_path / "engine_last_stop.json").exists(), \
        "the singleton's legacy record is untouched"


def test_a_default_engine_still_disconnects_on_stop():
    """The singleton shape is unchanged: stop disconnects."""
    adapter = _StubAdapter()
    adapter.connect()
    engine = LiveEngine(symbols=["BTCUSD"], adapter=adapter,
                        account_id="worker-stop-test",
                        ledger_name="position_manager_worker_stop_test.json",
                        paper=True)

    engine.stop(reason="test", caller="test")

    assert adapter.disconnects == 1


def test_worker_engine_launch_kwargs_grade_its_own_account():
    adapter = _StubAdapter(login=1556265, server="FTTrading-Server")
    engine = build_engine_for_worker(
        MANAGED_ID, adapter=adapter, login=1556265,
        server="FTTrading-Server", symbols=["BTCUSD"])

    kwargs = engine._launch_check_kwargs()

    assert kwargs["login"] == "1556265"
    assert kwargs["server"] == "FTTrading-Server"
    assert kwargs["reconciliation"] is None


def test_managed_account_build_uses_the_entry_symbols():
    entry = {"account_id": MANAGED_ID, "login": "1556265",
             "server": "FTTrading-Server",
             "terminal_path": "C:/mt5-dec1556265/terminal64.exe",
             "symbols": "BTCUSD,XAUUSD"}
    engine = build_engine_for_managed_account(entry, paper=True)

    assert engine.account_id == MANAGED_ID
    assert engine.status()["symbols"] == ["BTCUSD", "XAUUSD"]


# ----------------------------------------------------------------------
# Managed accounts: the shared reader
# ----------------------------------------------------------------------

def _competitions_file(tmp_path, entries):
    path = tmp_path / "competitions.json"
    path.write_text(json.dumps({"accounts": entries}), encoding="utf-8")
    return path


def test_symbols_from_accepts_a_list_or_a_string():
    assert symbols_from(["btcusd", " XAUUSD "]) == ["BTCUSD", "XAUUSD"]
    assert symbols_from("btcusd,xauusd") == ["BTCUSD", "XAUUSD"]
    assert symbols_from(None) == []
    assert symbols_from("") == []
    assert symbols_from(42) == []


def test_load_managed_accounts_reads_symbols(tmp_path):
    path = _competitions_file(tmp_path, [
        {"account_id": MANAGED_ID, "login": "1556265",
         "server": "FTTrading-Server", "enabled": True,
         "symbols": ["BTCUSD"]},
        {"account_id": SECOND_ID, "login": "1848210",
         "server": "FTTrading-Server", "enabled": True,
         "symbols": "BTCUSD,XAUUSD"},
        {"account_id": "", "login": "9999", "server": "S"},
    ])

    accounts = load_managed_accounts(path)

    assert [a["account_id"] for a in accounts] == [MANAGED_ID, SECOND_ID]
    assert accounts[0]["symbols"] == ["BTCUSD"]
    assert accounts[1]["symbols"] == ["BTCUSD", "XAUUSD"]
    assert accounts[0]["enabled"] is True


def test_load_managed_accounts_is_empty_when_absent_or_bad(tmp_path):
    assert load_managed_accounts(tmp_path / "missing.json") == []
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert load_managed_accounts(bad) == []
    wrong = tmp_path / "wrong.json"
    wrong.write_text(json.dumps([1, 2]), encoding="utf-8")
    assert load_managed_accounts(wrong) == []


def test_managed_account_entry_by_full_id_and_prefix(tmp_path):
    path = _competitions_file(tmp_path, [
        {"account_id": MANAGED_ID, "login": "1556265",
         "server": "FTTrading-Server", "symbols": ["BTCUSD"]},
    ])

    assert managed_account_entry(MANAGED_ID, path)["login"] == "1556265"
    assert managed_account_entry(MANAGED_ID8, path)["login"] == "1556265"
    assert managed_account_entry("missing", path) is None
    assert managed_account_entry("", path) is None


# ----------------------------------------------------------------------
# Host: the managed list joins supervision
# ----------------------------------------------------------------------

class _Accounts:
    def get_by_identity(self, venue, login, server):
        return dict(CONFIGURED_ACCOUNT)


class _Ensure:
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


def _host(tmp_path, *, competitions_file=None):
    return HostSupervisor(
        settings=SimpleNamespace(
            mt5=SimpleNamespace(login=1234, server="Broker-Challenge")),
        accounts=_Accounts(),
        probe=lambda *a, **k: dict(HEALTHY_PROBE),
        ensure=_Ensure(), state_dir=tmp_path,
        competitions_file=competitions_file,
        supervisor_factory=_Supervisor,
        port_owner=lambda port: None,
        sleep=lambda s: None,
        clock=lambda: 1000.0)


def test_host_supervises_an_enabled_managed_account(tmp_path):
    path = _competitions_file(tmp_path, [
        {"account_id": MANAGED_ID, "login": "1556265",
         "server": "FTTrading-Server", "enabled": True,
         "symbols": ["BTCUSD"]},
    ])
    host = _host(tmp_path, competitions_file=path)

    accounts = host._trading_accounts()

    assert [a["account_id"] for a in accounts] == [
        "account-id", MANAGED_ID]


def test_host_ignores_a_disabled_managed_account(tmp_path):
    path = _competitions_file(tmp_path, [
        {"account_id": MANAGED_ID, "login": "1556265",
         "server": "FTTrading-Server", "enabled": False},
    ])
    host = _host(tmp_path, competitions_file=path)

    accounts = host._trading_accounts()

    assert [a["account_id"] for a in accounts] == ["account-id"]


def test_host_without_a_managed_list_supervises_only_the_configured(
        tmp_path):
    host = _host(tmp_path, competitions_file=tmp_path / "missing.json")

    accounts = host._trading_accounts()

    assert [a["account_id"] for a in accounts] == ["account-id"]
