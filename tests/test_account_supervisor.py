"""Tests for the AccountSupervisor: port planning and runtime bookkeeping.

The subject is the pure planning half of per-account engine processes (F5a) --
which account may start, on which port, and what runtime is recorded -- tested
without spawning anything. The assertions are about facts that would be silently
wrong: an account started with half its credentials, two accounts handed the same
port, a stopped account still advertising a worker, an orphaned pid never
reconciled.
"""
from __future__ import annotations

import os
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from accounts.registry import (  # noqa: E402
    MT5_TERMINAL,
    AccountRegistry,
    CredentialService,
)
from accounts.supervisor import (  # noqa: E402
    AccountSupervisor,
    LaunchPlan,
    SupervisorError,
    default_spawn,
    port_range,
)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models_accounts import (  # noqa: E402
    AccountConnectionRecord,
    AccountIdentityRecord,
    AccountRecord,
)
from persistence.repositories_accounts import (  # noqa: E402
    AccountConnectionRepository,
    AccountRegistryRepository,
)


class _FakeVault:
    """A dict-backed stand-in for SecretsVault.

    The real vault is DPAPI-backed and Windows-only; the supervisor's job is to
    *ask* for a complete credential set, not to encrypt, so the test injects a
    store that answers `exists`/`resolve` without touching the platform. It still
    enforces the one rule that matters here: only known slot names are accepted,
    mirroring what the vault would reject.
    """

    def __init__(self) -> None:
        self._store: dict[str, str] = {}

    def set(self, slot: str, value: str) -> None:
        from core.secrets_vault import is_known_slot

        if not is_known_slot(slot):
            raise KeyError(f"unknown slot {slot!r}")
        self._store[slot] = value

    def resolve(self, slot: str) -> str:
        return self._store.get(slot, "")

    def exists(self, slot: str) -> bool:
        return slot in self._store

    def delete_account_slots(self, kind: str, account_id: str,
                             venue: str = "") -> int:
        from core.secrets_vault import account_slots

        slots = account_slots(kind, account_id, venue) if kind == "cex" \
            else account_slots(kind, account_id)
        n = 0
        for slot in slots.values():
            if slot in self._store:
                del self._store[slot]
                n += 1
        return n


@pytest.fixture
def session():
    s = bind_test_session()
    from sqlalchemy import delete

    for model in (AccountConnectionRecord, AccountIdentityRecord,
                  AccountRecord):
        s.execute(delete(model))
    s.commit()
    return s


@pytest.fixture
def vault():
    return _FakeVault()


@pytest.fixture
def stack(session, vault, monkeypatch):
    """(registry, connections, credentials) sharing one session and vault."""
    registry = AccountRegistry(AccountRegistryRepository(session))
    connections = AccountConnectionRepository(session)
    # AccountRegistry builds its own connections repo off the injected session;
    # point both at the same one so the supervisor's writes are visible to the
    # test's reads.
    registry._connections = connections
    credentials = CredentialService(vault_obj=vault)
    return registry, connections, credentials


def _mt5_account(registry, vault, credentials, *, login="TEST-ACCT-1",
                 complete=True):
    account = registry.register(venue="mt5", venue_login=login,
                                venue_server="FTTrading-Server",
                                owner_user_id="op-1")
    if complete:
        credentials.set_credentials("mt5", account["account_id"], {
            "login": login, "password": "pw", "server": "FTTrading-Server"})
    return account


# -- planning -------------------------------------------------------------


def test_plan_refuses_an_account_it_does_not_know(stack):
    registry, _, credentials = stack
    sup = AccountSupervisor(registry=registry,
                            connections=stack[1], credentials=credentials)
    with pytest.raises(SupervisorError) as exc:
        sup.plan("no-such-account")
    assert "no account" in str(exc.value)


def test_plan_refuses_a_non_mt5_account(stack):
    registry, connections, credentials = stack
    cex = registry.register_cex(venue="binance", venue_login="binance-main",
                                owner_user_id="op-1")
    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials)
    with pytest.raises(SupervisorError) as exc:
        sup.plan(cex["account_id"])
    assert "only 'mt5'" in str(exc.value)


def test_plan_refuses_a_half_credentialled_account(stack):
    """A half-set MT5 account attaches to whatever terminal is running.

    That is the worse failure: it connects by attach and can trade on the wrong
    login. The supervisor must refuse to start it, not start it hopefully.
    """
    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials, complete=False)
    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials)
    with pytest.raises(SupervisorError) as exc:
        sup.plan(account["account_id"])
    assert "missing" in str(exc.value)


def test_plan_carries_the_resolved_credentials_and_a_port(stack):
    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials)
    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials)
    plan = sup.plan(account["account_id"])
    assert isinstance(plan, LaunchPlan)
    assert plan.venue == "mt5"
    assert plan.env["MT5_LOGIN"] == "TEST-ACCT-1"
    assert plan.env["MT5_PASSWORD"] == "pw"
    assert plan.env["MT5_SERVER"] == "FTTrading-Server"
    base, count = port_range()
    assert base <= plan.port < base + count


def test_public_plan_never_leaks_the_password(stack):
    """A plan may be logged or returned; the env holds secrets."""
    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials)
    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials)
    plan = sup.plan(account["account_id"])
    public = plan.as_public()
    assert "env" not in public
    assert "pw" not in str(public)
    assert "MT5_PASSWORD" in public["env_keys"]


def test_plan_inherits_the_parent_terminal_path_by_default(stack):
    """Backward compatibility: no opt-in, no per-worker path in the env."""
    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials)
    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials)
    plan = sup.plan(account["account_id"])
    assert "MT5_TERMINAL_PATH" not in plan.env
    assert "MT5_TERMINAL_PATH" not in plan.as_public()["env_keys"]


def test_plan_can_assign_a_distinct_terminal_path_to_the_worker(stack):
    """The opt-in lives in the child env only; argv and .env stay untouched."""
    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials)
    dev = r"C:\projac\TraderAIG\mt5-dev\terminal64.exe"
    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials, worker_terminal_path=dev)
    plan = sup.plan(account["account_id"])
    assert plan.env["MT5_TERMINAL_PATH"] == dev
    assert "--port" in plan.command
    assert dev not in plan.command  # never expose a path in a process listing
    public = plan.as_public()
    assert "MT5_TERMINAL_PATH" in public["env_keys"]
    assert dev not in str(public)  # env_keys carries names, not values


def test_assigned_path_gives_the_worker_a_separate_ownership_key(stack):
    """A second terminal means a separate lock key, not a contender."""
    from execution.terminal_ownership import key_for, lock_path

    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials)
    portable = r"C:\projac\TraderAIG\mt5-portable\terminal64.exe"
    dev = r"C:\projac\TraderAIG\mt5-dev\terminal64.exe"
    parent = AccountSupervisor(registry=registry, connections=connections,
                               credentials=credentials)
    worker = AccountSupervisor(registry=registry, connections=connections,
                               credentials=credentials, worker_terminal_path=dev)
    inherited = parent.plan(account["account_id"]).env.get(
        "MT5_TERMINAL_PATH", portable)
    assigned = worker.plan(account["account_id"]).env["MT5_TERMINAL_PATH"]
    assert key_for(inherited) != key_for(assigned)
    assert lock_path(inherited) != lock_path(assigned)


# -- port allocation ------------------------------------------------------


def test_two_accounts_never_share_a_port(stack):
    registry, connections, credentials = stack
    a = _mt5_account(registry, None, credentials, login="TEST-ACCT-1")
    b = _mt5_account(registry, None, credentials, login="TEST-ACCT-2")
    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials)
    pa = sup.plan(a["account_id"]).port
    # Record a's runtime so b must avoid a's port.
    connections.set_runtime(a["account_id"], MT5_TERMINAL, pid=1111, port=pa)
    pb = sup.plan(b["account_id"]).port
    assert pa != pb


def test_recorded_port_is_reused_when_free(stack):
    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials)
    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials)
    first = sup.plan(account["account_id"]).port
    connections.set_runtime(account["account_id"], MT5_TERMINAL, pid=2222,
                            port=first)
    again = sup.plan(account["account_id"]).port
    assert again == first


def test_port_allocation_is_bounded_and_fails_loudly(stack, monkeypatch):
    """When every port is taken, refuse -- never reuse and collide."""
    registry, connections, credentials = stack
    monkeypatch.setenv("TRADERAIG_ACCOUNT_PORT_BASE", "8200")
    monkeypatch.setenv("TRADERAIG_ACCOUNT_PORT_COUNT", "1")
    account = _mt5_account(registry, None, credentials)
    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials)
    # A different account holds the one port in range.
    other = _mt5_account(registry, None, credentials, login="TEST-ACCT-3")
    connections.set_runtime(other["account_id"], MT5_TERMINAL, pid=3333,
                            port=8200)
    with pytest.raises(SupervisorError) as exc:
        sup.plan(account["account_id"])
    assert "no free port" in str(exc.value)


# -- runtime --------------------------------------------------------------


def test_start_without_a_launcher_refuses_rather_than_lie(stack):
    """No spawn configured -> refuse. Never record a worker that did not start."""
    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials)
    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials, spawn=None)
    with pytest.raises(SupervisorError) as exc:
        sup.start(account["account_id"])
    assert "no process launcher" in str(exc.value)
    # And nothing was recorded.
    assert sup.runtime(account["account_id"])["pid"] is None


def test_start_records_the_runtime_the_launcher_returned(stack):
    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials)
    seen = {}

    def fake_spawn(plan):
        seen["plan"] = plan
        return 4242

    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials, spawn=fake_spawn)
    result = sup.start(account["account_id"])
    assert result["started"] is True
    assert result["pid"] == 4242
    assert result["port"] == seen["plan"].port
    assert result["status"] == "starting"
    assert result["is_authorisation"] is False


def test_start_refuses_a_second_engine_on_a_live_pid(stack, monkeypatch):
    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials)
    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials, spawn=lambda p: 5555)
    # Pretend the recorded pid is alive.
    monkeypatch.setattr("accounts.supervisor.pid_alive", lambda pid: True)
    connections.set_runtime(account["account_id"], MT5_TERMINAL, pid=5555,
                            port=8150)
    with pytest.raises(SupervisorError) as exc:
        sup.start(account["account_id"])
    assert "already has a running engine" in str(exc.value)


def test_stop_forgets_the_pid_and_reports_it(stack):
    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials)
    connections.set_runtime(account["account_id"], MT5_TERMINAL, pid=6001,
                            port=8160, status="connected")
    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials)
    result = sup.stop(account["account_id"], reason="operator stop")
    assert result["stopped"] is True
    assert result["forgot_pid"] == 6001
    after = sup.runtime(account["account_id"])
    assert after["pid"] is None
    assert after["port"] is None
    assert after["status"] == "disconnected"


def test_stop_retains_runtime_when_live_worker_identity_cannot_be_verified(
        stack, monkeypatch):
    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials)
    connections.set_runtime(account["account_id"], MT5_TERMINAL, pid=6101,
                            port=8161, status="connected")
    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials, worker_stop_timeout=0)
    monkeypatch.setattr("accounts.supervisor.pid_alive", lambda pid: True)
    monkeypatch.setattr("accounts.supervisor.port_in_use", lambda port: False)

    def reject_shutdown(*args, **kwargs):
        raise SupervisorError("worker identity did not match")

    monkeypatch.setattr(sup, "_request_worker_shutdown", reject_shutdown)
    with pytest.raises(SupervisorError, match="identity did not match"):
        sup.stop(account["account_id"])
    assert sup.runtime(account["account_id"])["pid"] == 6101


def test_stop_waits_for_both_process_and_worker_port_to_exit(
        stack, monkeypatch):
    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials)
    connections.set_runtime(account["account_id"], MT5_TERMINAL, pid=6202,
                            port=8162, status="connected")
    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials, worker_stop_timeout=0)
    alive_checks = {"count": 0}

    def pid_is_alive(pid):
        alive_checks["count"] += 1
        return alive_checks["count"] <= 3

    shutdown_requests = []
    monkeypatch.setattr("accounts.supervisor.pid_alive", pid_is_alive)
    monkeypatch.setattr("accounts.supervisor.port_in_use", lambda port: False)
    monkeypatch.setattr(
        sup,
        "_request_worker_shutdown",
        lambda account_id, port, reason="": shutdown_requests.append(
            (account_id, port, reason)),
    )

    result = sup.stop(account["account_id"], reason="operator stop")

    assert shutdown_requests == [(account["account_id"], 8162, "operator stop")]
    assert result["shutdown_requested"] is True
    assert result["process_alive_after"] is False
    assert sup.runtime(account["account_id"])["pid"] is None


def test_stop_refuses_to_clear_an_occupied_port_without_a_live_pid(
        stack, monkeypatch):
    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials)
    connections.set_runtime(account["account_id"], MT5_TERMINAL, pid=None,
                            port=8163, status="connected")
    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials)
    monkeypatch.setattr("accounts.supervisor.port_in_use", lambda port: True)

    with pytest.raises(SupervisorError, match="port is still occupied"):
        sup.stop(account["account_id"])
    assert sup.runtime(account["account_id"])["port"] == 8163


def test_account_delete_clears_operational_references(stack):
    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials)
    from persistence.models_trades import AccountStrategyBindingRecord

    session = registry._repo._session
    binding = AccountStrategyBindingRecord(
        binding_id="binding-before-delete",
        account_id=account["account_id"],
        strategy_id="strategy-v1",
        variant_hash="variant-hash",
    )
    session.add(binding)
    session.commit()

    assert connections.get(account["account_id"], MT5_TERMINAL) is not None
    assert registry._repo.delete(account["account_id"]) is True
    assert connections.get(account["account_id"], MT5_TERMINAL) is None
    assert session.get(AccountStrategyBindingRecord, "binding-before-delete") is None


def test_runtime_reports_no_connection_honestly(stack):
    registry, connections, credentials = stack
    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials)
    status = sup.runtime("never-registered")
    assert status["known_connection"] is False
    assert status["is_authorisation"] is False


# -- reconcile ------------------------------------------------------------


def test_reconcile_clears_an_orphaned_pid(stack, monkeypatch):
    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials)
    connections.set_runtime(account["account_id"], MT5_TERMINAL, pid=7007,
                            port=8170, status="connected")
    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials)
    monkeypatch.setattr("accounts.supervisor.pid_alive", lambda pid: False)
    report = sup.reconcile()
    assert report["orphan_count"] == 1
    assert report["orphans"][0]["pid"] == 7007
    assert sup.runtime(account["account_id"])["pid"] is None


def test_reconcile_keeps_a_live_pid(stack, monkeypatch):
    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials)
    connections.set_runtime(account["account_id"], MT5_TERMINAL, pid=8008,
                            port=8180, status="connected")
    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials)
    monkeypatch.setattr("accounts.supervisor.pid_alive", lambda pid: True)
    report = sup.reconcile()
    assert report["live_count"] == 1
    assert report["orphan_count"] == 0
    assert sup.runtime(account["account_id"])["pid"] == 8008


# -- schema ---------------------------------------------------------------


def test_connection_row_carries_the_runtime_columns(session):
    """The runtime columns exist and are additive/nullable."""
    cols = {c.name for c in AccountConnectionRecord.__table__.columns}
    assert {"pid", "port", "instance"} <= cols
    for name in ("pid", "port", "instance"):
        assert AccountConnectionRecord.__table__.columns[name].nullable is True


# -- launcher wiring ------------------------------------------------------


def test_with_launcher_wires_the_project_launcher(stack):
    registry, connections, credentials = stack
    sup = AccountSupervisor.with_launcher(
        registry=registry, connections=connections, credentials=credentials)
    assert sup._spawn is default_spawn


def test_default_spawn_uses_the_project_detached_launcher(monkeypatch, tmp_path):
    """`default_spawn` must delegate to `_start_detached`, not re-implement it.

    A second process model is the drift this wiring exists to avoid, so the test
    asserts the delegation and the shape of the arguments: argv carries only the
    port, the credential env is passed as an overlay, and the log name is
    account-derived.
    """
    captured = {}

    def fake_start_detached(cmd, cwd, log_name, extra_env=None):
        captured["cmd"] = cmd
        captured["log_name"] = log_name
        captured["env"] = extra_env or {}
        return 9090

    import tools.tradraig as tradraig
    monkeypatch.setattr(tradraig, "_start_detached", fake_start_detached)

    plan = LaunchPlan(account_id="acct-abcdef123456", venue="mt5", port=8150,
                      instance="mt5-acct-abc",
                      command=["python", "-m", "scripts.account_worker",
                               "--port", "8150"],
                      env={"MT5_LOGIN": "TEST-ACCT-1", "MT5_PASSWORD": "pw",
                           "MT5_SERVER": "S"})
    pid = default_spawn(plan)
    assert pid == 9090
    assert captured["cmd"][-1] == "8150"
    assert "pw" not in captured["log_name"]
    assert captured["env"]["MT5_PASSWORD"] == "pw"
    assert captured["env"]["TRADERAIG_ACCOUNT_PORT"] == "8150"
    # Unbuffered stderr is an observability fix: a detached worker's shutdown
    # prints must land in the .err.log immediately, not sit in a buffer that is
    # lost when the process dies natively. It is a Python runtime var only.
    assert captured["env"]["PYTHONUNBUFFERED"] == "1"
    assert captured["log_name"] == "account-acct-abcdef1"


# -- worker adoption (Host orphan recovery) --------------------------------
# A live worker the supervisor did not spawn -- the Host died and restarted
# while the worker survived -- is adopted on its recorded port instead of
# spawning a replacement that would die at attach on the terminal the
# orphan already owns. The probe is mocked (no real port is bound).

LIVE_PID = 4636
DEAD_PID = 5555
ADOPT_PORT = 8150


def _record_dead_runtime(connections, account_id, *, port=ADOPT_PORT):
    connections.set_runtime(account_id, MT5_TERMINAL, pid=DEAD_PID,
                            port=port, status="starting")


def _live_worker_request(account_id, *, login="TEST-ACCT-1",
                         server="FTTrading-Server", attached=True):
    """A fake `_worker_request` answering as the live orphan worker."""

    def fake(acc_id, port, path, *, method, payload=None):
        if port != ADOPT_PORT:
            # Widened adoption scan probing a neighbouring listener:
            # nothing adoptable answers there in these tests.
            raise SupervisorError("unreachable")
        if path == "/worker/health":
            return {"ok": True, "role": "mt5_account_worker",
                    "account_id": acc_id, "attached": attached,
                    "uptime_s": 76075.0, "cycles": 14885}
        if path == "/worker/account":
            return {"ok": True, "account_id": acc_id,
                    "account": {"login": login, "server": server},
                    "trade_allowed": True,
                    "identity": {"venue_login": login,
                                 "venue_server": server}}
        raise AssertionError(f"unexpected worker path {path!r}")

    return fake


def _adopt_stack(stack, monkeypatch, *, login="TEST-ACCT-1",
                 server="FTTrading-Server", attached=True, live_pid=LIVE_PID):
    """Supervisor + fakes for one adoption attempt; returns (sup, account, calls)."""
    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials)
    _record_dead_runtime(connections, account["account_id"])
    calls = {"spawn": 0, "pid_on_port": 0}

    def spawn(plan):
        calls["spawn"] += 1
        return 7777

    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials, spawn=spawn)
    monkeypatch.setattr(AccountSupervisor, "_worker_request",
                        staticmethod(_live_worker_request(
                            account["account_id"], login=login,
                            server=server, attached=attached)))
    import tools.tradraig as tradraig

    def pid_on_port(port):
        calls["pid_on_port"] += 1
        return live_pid

    monkeypatch.setattr(tradraig, "pid_on_port", pid_on_port)
    monkeypatch.setattr("accounts.supervisor.pid_alive",
                        lambda pid: int(pid) == live_pid)
    return sup, account, calls


def test_start_adopts_a_live_worker_on_the_recorded_port(stack, monkeypatch):
    sup, account, calls = _adopt_stack(stack, monkeypatch)

    result = sup.start(account["account_id"])

    assert calls["spawn"] == 0, "adoption must not spawn a replacement"
    assert calls["pid_on_port"] == 1
    assert result["adopted"] is True
    assert result["pid"] == LIVE_PID
    assert result["port"] == ADOPT_PORT
    assert result["status"] == "connected"
    assert result["identity"] == {"venue_login": "TEST-ACCT-1",
                                  "venue_server": "FTTrading-Server"}
    after = sup.runtime(account["account_id"])
    assert after["pid"] == LIVE_PID
    assert after["port"] == ADOPT_PORT
    assert after["status"] == "connected"
    assert after["process_alive"] is True


def test_start_refuses_a_worker_on_a_foreign_login(stack, monkeypatch):
    sup, account, calls = _adopt_stack(stack, monkeypatch, login="OTHER-9")

    with pytest.raises(SupervisorError) as exc:
        sup.start(account["account_id"])
    assert "different login/server" in str(exc.value)
    assert "left running" in str(exc.value)
    assert calls["spawn"] == 0, "a foreign session must never be replaced"
    after = sup.runtime(account["account_id"])
    assert after["pid"] == DEAD_PID, "the stale record is untouched"


def test_start_spawns_when_the_port_worker_is_not_attached(stack, monkeypatch):
    sup, account, calls = _adopt_stack(stack, monkeypatch, attached=False)

    result = sup.start(account["account_id"])

    assert result["started"] is True
    assert result["pid"] == 7777
    assert calls["spawn"] == 1
    assert calls["pid_on_port"] == 0, "no pid is needed without an attach"


def test_start_spawns_when_nothing_answers_on_the_recorded_port(
        stack, monkeypatch):
    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials)
    _record_dead_runtime(connections, account["account_id"])
    calls = {"spawn": 0}

    def spawn(plan):
        calls["spawn"] += 1
        return 7777

    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials, spawn=spawn)

    def unreachable(acc_id, port, path, *, method, payload=None):
        raise SupervisorError("unreachable")

    monkeypatch.setattr(AccountSupervisor, "_worker_request",
                        staticmethod(unreachable))
    monkeypatch.setattr("accounts.supervisor.pid_alive",
                        lambda pid: False)

    result = sup.start(account["account_id"])

    assert result["started"] is True
    assert result["pid"] == 7777
    assert calls["spawn"] == 1


def test_start_spawns_when_no_port_is_recorded(stack, monkeypatch):
    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials)
    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials,
                            spawn=lambda plan: 7777)

    def boom(*args, **kwargs):
        raise AssertionError("adoption must not probe without a recorded port")

    monkeypatch.setattr(AccountSupervisor, "_worker_request",
                        staticmethod(boom))
    import tools.tradraig as tradraig

    monkeypatch.setattr(tradraig, "pid_on_port", boom)

    result = sup.start(account["account_id"])

    assert result["started"] is True
    assert result["pid"] == 7777


def test_start_refuses_a_live_recorded_pid_without_probing(
        stack, monkeypatch):
    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials)
    connections.set_runtime(account["account_id"], MT5_TERMINAL, pid=6001,
                            port=ADOPT_PORT)
    calls = {"probe": 0, "pid_on_port": 0, "spawn": 0}

    def boom_request(*args, **kwargs):
        calls["probe"] += 1
        raise AssertionError(
            "adoption must not probe when the recorded pid is alive")

    def boom_pid(port):
        calls["pid_on_port"] += 1
        raise AssertionError(
            "adoption must not look up a pid when the recorded pid is alive")

    def spawn(plan):
        calls["spawn"] += 1
        return 7777

    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials, spawn=spawn)
    monkeypatch.setattr(AccountSupervisor, "_worker_request",
                        staticmethod(boom_request))
    import tools.tradraig as tradraig

    monkeypatch.setattr(tradraig, "pid_on_port", boom_pid)
    monkeypatch.setattr("accounts.supervisor.pid_alive", lambda pid: True)

    with pytest.raises(SupervisorError) as exc:
        sup.start(account["account_id"])
    assert "already has a running engine" in str(exc.value)
    assert calls == {"probe": 0, "pid_on_port": 0, "spawn": 0}


def test_adopt_records_a_live_pid_and_refuses_a_dead_one(stack, monkeypatch):
    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials)
    _record_dead_runtime(connections, account["account_id"])
    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials)
    monkeypatch.setattr("accounts.supervisor.pid_alive",
                        lambda pid: int(pid) == LIVE_PID)

    with pytest.raises(SupervisorError) as exc:
        sup.adopt(account["account_id"], pid=DEAD_PID, port=ADOPT_PORT)
    assert "not alive" in str(exc.value)

    result = sup.adopt(account["account_id"], pid=LIVE_PID, port=ADOPT_PORT)
    assert result["adopted"] is True
    assert result["pid"] == LIVE_PID
    assert result["status"] == "connected"


def test_adopt_refuses_to_clobber_a_live_recorded_pid(stack, monkeypatch):
    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials)
    connections.set_runtime(account["account_id"], MT5_TERMINAL, pid=6001,
                            port=ADOPT_PORT, status="connected")
    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials)
    monkeypatch.setattr("accounts.supervisor.pid_alive",
                        lambda pid: int(pid) in (6001, LIVE_PID))

    with pytest.raises(SupervisorError) as exc:
        sup.adopt(account["account_id"], pid=LIVE_PID, port=ADOPT_PORT)
    assert "already has a running engine" in str(exc.value)
    assert sup.runtime(account["account_id"])["pid"] == 6001

def _drop_connection_row(session, account_id):
    """Remove the account's connection row, as the December enrolment
    wrappers did by writing accounts + bindings directly to the DB
    instead of going through the registry (which declares the row)."""
    from sqlalchemy import delete

    session.execute(delete(AccountConnectionRecord).where(
        AccountConnectionRecord.account_id == account_id))
    session.commit()


def test_start_declares_the_connection_row_when_none_exists(stack, session):
    """2026-12-02: the December accounts had no `account_connections`
    row, so `start` spawned a real worker whose pid/port were silently
    dropped by the update-only `set_runtime` -- the Host then recorded
    pid=None, saw no ports in use, and handed both workers :8100. A
    start must declare the route before recording its runtime."""
    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials)
    _drop_connection_row(session, account["account_id"])
    assert connections.get(account["account_id"], MT5_TERMINAL) is None

    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials, spawn=lambda p: 4242)
    result = sup.start(account["account_id"])
    assert result["started"] is True
    assert result["pid"] == 4242
    assert result["port"] is not None
    row = connections.get(account["account_id"], MT5_TERMINAL)
    assert row is not None
    assert row["pid"] == 4242
    assert row["port"] == result["port"]


def test_adopt_declares_the_connection_row_when_none_exists(stack, session):
    """Same gap on the adoption path: a live worker the Host never
    recorded (the December workers, pid 1312/572 on :8100) must be
    adoptable, not refused for a missing row the identity probe
    already closed."""
    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials)
    _drop_connection_row(session, account["account_id"])
    assert connections.get(account["account_id"], MT5_TERMINAL) is None

    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials)
    result = sup.adopt(account["account_id"], pid=os.getpid(), port=8199)
    assert result["adopted"] is True
    assert result["pid"] == os.getpid()
    row = connections.get(account["account_id"], MT5_TERMINAL)
    assert row is not None
    assert row["pid"] == os.getpid()
    assert row["port"] == 8199


def test_port_in_use_detects_a_listener_and_a_bound_socket():
    """2026-12-02: a bind-only probe with SO_REUSEADDR succeeds against
    a live listener on Windows, so both December workers were allocated
    :8100. A listener must answer the probe, and so must a socket that
    is bound but not listening; a port that was bound and released is
    free."""
    from accounts.supervisor import port_in_use

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    listener_port = listener.getsockname()[1]
    try:
        assert port_in_use(listener_port) is True
    finally:
        listener.close()

    bound = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    bound.bind(("127.0.0.1", 0))
    bound_port = bound.getsockname()[1]
    try:
        assert port_in_use(bound_port) is True
    finally:
        bound.close()

    assert port_in_use(bound_port) is False


# -- widened adoption scan (2026-12-13/14 stale-record incident) -----------
# The durable record named a dead pid on :8100 while the live worker
# served on :8102; a recorded-port-only probe could never find it, so
# every recovery cycle spawned another twin. Adoption now scans
# neighbouring candidate ports with a listener, identity-verified.

def _neighbour_stack(stack, monkeypatch, *, neighbour_login="TEST-ACCT-1",
                     neighbour_account_id=None):
    registry, connections, credentials = stack
    account = _mt5_account(registry, None, credentials)
    _record_dead_runtime(connections, account["account_id"], port=8100)
    calls = {"spawn": 0, "pid_on_port": []}

    def spawn(plan):
        calls["spawn"] += 1
        return 7777

    sup = AccountSupervisor(registry=registry, connections=connections,
                            credentials=credentials, spawn=spawn)
    owner_id = neighbour_account_id or account["account_id"]

    def fake(acc_id, port, path, *, method, payload=None):
        if port == 8100:
            raise SupervisorError("unreachable")
        assert port == 8102, f"unexpected adoption probe port {port}"
        if path == "/worker/health":
            return {"ok": True, "role": "mt5_account_worker",
                    "account_id": owner_id, "attached": True}
        if path == "/worker/account":
            return {"ok": True, "account_id": owner_id,
                    "account": {"login": neighbour_login,
                                "server": "FTTrading-Server"},
                    "identity": {"venue_login": neighbour_login,
                                 "venue_server": "FTTrading-Server"}}
        raise AssertionError(f"unexpected worker path {path!r}")

    monkeypatch.setattr(AccountSupervisor, "_worker_request",
                        staticmethod(fake))
    monkeypatch.setattr("accounts.supervisor.port_in_use",
                        lambda port: port == 8102)
    import tools.tradraig as tradraig

    def pid_on_port(port):
        calls["pid_on_port"].append(port)
        return LIVE_PID

    monkeypatch.setattr(tradraig, "pid_on_port", pid_on_port)
    monkeypatch.setattr("accounts.supervisor.pid_alive",
                        lambda pid: int(pid) == LIVE_PID)
    return sup, account, calls


def test_start_adopts_live_worker_on_neighbouring_port(stack, monkeypatch):
    sup, account, calls = _neighbour_stack(stack, monkeypatch)

    result = sup.start(account["account_id"])

    assert calls["spawn"] == 0, "the orphan must be adopted, not duplicated"
    assert result["adopted"] is True
    assert result["pid"] == LIVE_PID
    assert result["port"] == 8102
    after = sup.runtime(account["account_id"])
    assert after["pid"] == LIVE_PID
    assert after["port"] == 8102


def test_neighbour_worker_of_another_account_is_skipped(stack, monkeypatch):
    sup, account, calls = _neighbour_stack(
        stack, monkeypatch, neighbour_account_id="someone-else")

    result = sup.start(account["account_id"])

    assert result["started"] is True
    assert calls["spawn"] == 1, (
        "another account's worker is skipped, never adopted")
    assert calls["pid_on_port"] == []


def test_neighbour_foreign_login_is_refused(stack, monkeypatch):
    sup, account, calls = _neighbour_stack(
        stack, monkeypatch, neighbour_login="OTHER-9")

    with pytest.raises(SupervisorError) as exc:
        sup.start(account["account_id"])
    assert "different login/server" in str(exc.value)
    assert calls["spawn"] == 0
