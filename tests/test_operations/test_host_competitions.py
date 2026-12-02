"""The Host supervises a managed account list (Option B).

One worker per listed account, each on its own terminal; the
backend; then the engine, but only for the configured account.
A Forex-only account is supervised for monitoring and never gets a
live engine start from the Host.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from operations.host import HostSupervisor  # noqa: E402

CONFIGURED = {"account_id": "aaaa1111-aaaa-1111-aaaa-111111111111",
              "login": "1394844", "server": "FTTrading-Server",
              "status": "active"}
FOREX = {"account_id": "bbbb2222-bbbb-2222-bbbb-222222222222",
         "login": "1705779", "server": "FTTrading-Server",
         "status": "active"}
MANAGED = {"account_id": "cccc3333-cccc-3333-cccc-333333333333",
           "login": "1556265", "server": "FTTrading-Server",
           "status": "active"}
NOSCOPE = {"account_id": "dddd4444-dddd-4444-dddd-444444444444",
           "login": "1848210", "server": "FTTrading-Server",
           "status": "active"}
HEALTHY_PROBE = {"connected": True, "account_matches": True,
                 "trade_allowed": True,
                 "identity": {"venue_login": "1394844",
                              "venue_server": "FTTrading-Server",
                              "trade_mode": 0},
                 "detail": "worker terminal is attached"}


def _managed_entry(account, *, terminal_path="", enabled=True,
                   competition_type="monthly", program="November Clash",
                   symbols=None):
    return {"account_id": account["account_id"],
            "login": account["login"], "server": account["server"],
            "program": program, "competition_type": competition_type,
            "terminal_path": terminal_path, "enabled": enabled,
            "symbols": list(symbols or [])}


class _Accounts:
    def get_by_identity(self, venue, login, server):
        assert (venue, login, server) == ("mt5", "1394844",
                                          "FTTrading-Server")
        return dict(CONFIGURED)


class _Ensure:
    def __init__(self, healthy=True):
        self._healthy = healthy
        self.calls = []

    def backend_healthy(self):
        self.calls.append("healthy?")
        return self._healthy

    def start_backend(self):
        self.calls.append("start_backend")
        self._healthy = True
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
    def __init__(self, log, fail_ids=()):
        self._log = log
        self._fail_ids = set(fail_ids)

    def start(self, account_id):
        self._log.append(f"start:{account_id}")
        if account_id in self._fail_ids:
            raise RuntimeError("boom")
        return {"pid": 777, "account_id": account_id}

    def stop(self, account_id, reason=""):
        self._log.append(f"stop:{account_id}")
        return {"stopped": True}


def _settings():
    return SimpleNamespace(mt5=SimpleNamespace(login=1394844,
                                               server="FTTrading-Server"))


def _write_managed(tmp_path, entries):
    path = tmp_path / "competitions.json"
    path.write_text(json.dumps({"version": 1, "accounts": entries}),
                    encoding="utf-8")
    return path


def _host(tmp_path, *, probe, ensure, sup_log, competitions_file=None,
          clock=None, sup_fail_ids=(), engine_probe=None,
          engine_start=None, disconnect=None, lock_owner=None):
    return HostSupervisor(
        settings=_settings(), accounts=_Accounts(), probe=probe,
        ensure=ensure, state_dir=tmp_path,
        competitions_file=competitions_file,
        supervisor_factory=lambda: _Supervisor(sup_log,
                                               fail_ids=sup_fail_ids),
        disconnect=disconnect, lock_owner=lock_owner,
        port_owner=lambda port: None,
        engine_probe=engine_probe, engine_start=engine_start,
        sleep=lambda s: None,
        clock=clock or (lambda: 1000.0))


def _probe_for(healthy_ids):
    def _probe(account_id, login=None, server=None):
        if account_id in healthy_ids:
            probe = dict(HEALTHY_PROBE)
            probe["identity"] = {"venue_login": login,
                                 "venue_server": server, "trade_mode": 0}
            return probe
        return None

    return _probe


# -- the managed list ------------------------------------------------------


def test_two_workers_are_supervised_independently(tmp_path):
    """Both listed accounts get a worker start, before the backend."""
    order = []
    competitions = _write_managed(
        tmp_path, [_managed_entry(CONFIGURED),
                   _managed_entry(FOREX, competition_type="wednesday",
                                  program="Wednesday Clash")])
    host = _host(tmp_path, probe=lambda *a, **k: None,
                 ensure=_Ensure(), sup_log=order,
                 competitions_file=competitions)

    snapshot = host.run_once()

    assert order == [f"start:{CONFIGURED['account_id']}",
                     f"start:{FOREX['account_id']}"], (
        "each listed account gets its own worker start")
    services = snapshot["services"]
    workers = [s for s in services if s["kind"] == "account_worker"]
    assert [w["account_id"] for w in workers] == [
        CONFIGURED["account_id"], FOREX["account_id"]]
    assert services[-1]["kind"] == "backend", (
        "workers first, then the backend")


def test_a_disabled_account_is_held_down_never_started(tmp_path):
    sup_log = []
    competitions = _write_managed(
        tmp_path, [_managed_entry(CONFIGURED),
                   _managed_entry(FOREX, enabled=False,
                                  competition_type="wednesday",
                                  program="Wednesday Clash")])
    host = _host(tmp_path, probe=lambda *a, **k: None,
                 ensure=_Ensure(), sup_log=sup_log,
                 competitions_file=competitions)

    snapshot = host.run_once()

    assert sup_log == [f"start:{CONFIGURED['account_id']}"]
    workers = {s["account_id"]: s for s in snapshot["services"]
               if s["kind"] == "account_worker"}
    forex = workers[FOREX["account_id"]]
    assert forex["held"] is True
    assert forex["healthy"] is False
    assert "managed list" in forex["detail"]


def test_a_missing_managed_list_falls_back_to_the_configured_account(
        tmp_path):
    """No competitions.json: the single-account deployment is unchanged."""
    sup_log = []
    host = _host(tmp_path, probe=lambda *a, **k: None,
                 ensure=_Ensure(), sup_log=sup_log,
                 competitions_file=tmp_path / "no-such-file.json")

    snapshot = host.run_once()

    assert sup_log == [f"start:{CONFIGURED['account_id']}"]
    workers = [s for s in snapshot["services"]
               if s["kind"] == "account_worker"]
    assert len(workers) == 1
    assert workers[0]["account_id"] == CONFIGURED["account_id"]


def test_a_malformed_managed_list_falls_back_and_says_so(tmp_path):
    path = tmp_path / "competitions.json"
    path.write_text("{not json", encoding="utf-8")
    sup_log = []
    host = _host(tmp_path, probe=lambda *a, **k: None,
                 ensure=_Ensure(), sup_log=sup_log,
                 competitions_file=path)

    snapshot = host.run_once()

    assert sup_log == [f"start:{CONFIGURED['account_id']}"]
    assert "managed_accounts_error" in snapshot
    assert "not valid JSON" in snapshot["managed_accounts_error"]


def test_the_configured_account_is_not_duplicated_when_listed(tmp_path):
    sup_log = []
    competitions = _write_managed(
        tmp_path, [_managed_entry(CONFIGURED)])
    host = _host(tmp_path, probe=lambda *a, **k: None,
                 ensure=_Ensure(), sup_log=sup_log,
                 competitions_file=competitions)

    snapshot = host.run_once()

    assert sup_log == [f"start:{CONFIGURED['account_id']}"]
    workers = [s for s in snapshot["services"]
               if s["kind"] == "account_worker"]
    assert len(workers) == 1


# -- per-account recovery --------------------------------------------------


def test_recovery_budget_is_per_account(tmp_path):
    """One account exhausting its budget does not stop the other."""
    now = [1000.0]
    competitions = _write_managed(
        tmp_path, [_managed_entry(CONFIGURED),
                   _managed_entry(FOREX, competition_type="wednesday",
                                  program="Wednesday Clash")])
    host = _host(tmp_path,
                 probe=_probe_for({FOREX["account_id"]}),
                 ensure=_Ensure(), sup_log=[],
                 competitions_file=competitions,
                 sup_fail_ids={CONFIGURED["account_id"]},
                 clock=lambda: now[0])

    for _ in range(3):
        host.run_once()
        now[0] += 200.0
    snapshot = host.run_once()

    workers = {s["account_id"]: s for s in snapshot["services"]
               if s["kind"] == "account_worker"}
    assert workers[CONFIGURED["account_id"]]["escalated"] is True
    assert workers[CONFIGURED["account_id"]].get("action") is None
    assert workers[FOREX["account_id"]]["healthy"] is True, (
        "the healthy account keeps its worker while the other "
        "exhausts its budget")


# -- the engine: configured account only -----------------------------------


def test_a_forex_only_account_never_gets_a_live_engine_start(tmp_path):
    """The engine is the backend's singleton, bound to settings.mt5.

    The Forex-only account has no promotion-cleared strategy, so its
    launch gate is never green -- and the Host never even asks for
    it: the engine auto-restart is called only with the configured
    account's id.
    """
    engine_starts = []
    competitions = _write_managed(
        tmp_path, [_managed_entry(CONFIGURED),
                   _managed_entry(FOREX, competition_type="wednesday",
                                  program="Wednesday Clash")])
    host = _host(
        tmp_path,
        probe=_probe_for({CONFIGURED["account_id"],
                          FOREX["account_id"]}),
        ensure=_Ensure(), sup_log=[],
        competitions_file=competitions,
        engine_probe=lambda: {"running": False, "would_start": True,
                              "last_stop": {"caller": "host:crash"}},
        engine_start=lambda account_id: engine_starts.append(account_id)
        or True)

    snapshot = host.run_once()

    assert engine_starts == [CONFIGURED["account_id"]], (
        "the engine restarts only for the configured account, never "
        "for the Forex-only one")
    engines = [s for s in snapshot["services"]
               if s["kind"] == "live_engine"]
    assert len(engines) == 1
    assert engines[0]["detail"] == "live engine auto-restarted"


def test_no_engine_supervision_when_the_configured_account_is_held(
        tmp_path):
    """A held-down configured account gets no engine auto-restart."""
    engine_starts = []
    competitions = _write_managed(
        tmp_path, [_managed_entry(CONFIGURED, enabled=False),
                   _managed_entry(FOREX, competition_type="wednesday",
                                  program="Wednesday Clash")])
    host = _host(
        tmp_path,
        probe=_probe_for({FOREX["account_id"]}),
        ensure=_Ensure(), sup_log=[],
        competitions_file=competitions,
        engine_probe=lambda: {"running": False, "would_start": True,
                              "last_stop": {}},
        engine_start=lambda account_id: engine_starts.append(account_id)
        or True)

    snapshot = host.run_once()

    assert engine_starts == []
    assert [s for s in snapshot["services"]
            if s["kind"] == "live_engine"] == []


def test_a_managed_account_with_an_engine_scope_gets_a_live_engine_start(
        tmp_path):
    """A December-style account (monthly, explicit symbols) is supervised.

    The scope is the criterion, not the program: with ``symbols``
    set, the managed engine joins the auto-restart loop alongside
    the configured account's engine.
    """
    engine_starts = []
    competitions = _write_managed(
        tmp_path, [_managed_entry(CONFIGURED),
                   _managed_entry(MANAGED, competition_type="monthly",
                                  program="December Clash",
                                  symbols=["BTCUSD"])])
    host = _host(
        tmp_path,
        probe=_probe_for({CONFIGURED["account_id"],
                          MANAGED["account_id"]}),
        ensure=_Ensure(), sup_log=[],
        competitions_file=competitions,
        engine_probe=lambda: {"running": False, "would_start": True,
                              "last_stop": {"caller": "host:crash"}},
        engine_start=lambda account_id: engine_starts.append(account_id)
        or True)

    snapshot = host.run_once()

    assert engine_starts == [CONFIGURED["account_id"],
                             MANAGED["account_id"]]
    engines = [s for s in snapshot["services"]
               if s["kind"] == "live_engine"]
    assert len(engines) == 2
    assert {e["service"] for e in engines} == {
        "engine", f"engine:{MANAGED['account_id']}"}


def test_a_managed_account_without_an_engine_scope_gets_no_engine_start(
        tmp_path):
    """Scope, not program, decides: a monthly account without symbols
    is monitored by its worker and never gets an engine auto-restart.

    Regression pin for CI #278: the Forex-only Wednesday account
    failed the same way, but the rule is the missing scope, so a
    monthly account without one must be held back too.
    """
    engine_starts = []
    competitions = _write_managed(
        tmp_path, [_managed_entry(CONFIGURED),
                   _managed_entry(NOSCOPE, competition_type="monthly",
                                  program="December Clash")])
    host = _host(
        tmp_path,
        probe=_probe_for({CONFIGURED["account_id"],
                          NOSCOPE["account_id"]}),
        ensure=_Ensure(), sup_log=[],
        competitions_file=competitions,
        engine_probe=lambda: {"running": False, "would_start": True,
                              "last_stop": {"caller": "host:crash"}},
        engine_start=lambda account_id: engine_starts.append(account_id)
        or True)

    snapshot = host.run_once()

    assert engine_starts == [CONFIGURED["account_id"]], (
        "only the configured account's engine restarts; a managed "
        "account without an engine scope is monitoring-only")
    engines = [s for s in snapshot["services"]
               if s["kind"] == "live_engine"]
    assert len(engines) == 1
    assert engines[0]["service"] == "engine"


# -- per-account terminals -------------------------------------------------


def test_each_account_gets_its_own_terminal_path(tmp_path, monkeypatch):
    """A per-account terminal path reaches the supervisor for it."""
    captured = {}
    import accounts.supervisor as supervisor_module

    def _fake_with_launcher(**kwargs):
        path = kwargs.get("worker_terminal_path", "")
        captured[path] = captured.get(path, 0) + 1
        return _Supervisor([])

    monkeypatch.setattr(
        supervisor_module.AccountSupervisor, "with_launcher",
        classmethod(lambda cls, **kw: _fake_with_launcher(**kw)))
    competitions = _write_managed(
        tmp_path, [_managed_entry(CONFIGURED, terminal_path=""),
                   _managed_entry(FOREX, terminal_path=r"C:\terms\wed\terminal64.exe",
                                  competition_type="wednesday",
                                  program="Wednesday Clash")])
    host = HostSupervisor(
        settings=_settings(), accounts=_Accounts(),
        probe=lambda *a, **k: None, ensure=_Ensure(),
        state_dir=tmp_path, competitions_file=competitions,
        port_owner=lambda port: None, sleep=lambda s: None,
        clock=lambda: 1000.0)
    monkeypatch.delenv("TRADERAIG_WORKER_MT5_TERMINAL_PATH", raising=False)

    host.run_once()

    assert captured.get(r"C:\terms\wed\terminal64.exe") == 1, (
        "the Forex account's supervisor carries its own terminal")
    assert captured.get("") == 1, (
        "the configured account's supervisor uses the env default")


# -- the command channel ---------------------------------------------------


def test_a_named_worker_command_targets_only_that_account(tmp_path):
    """tradraig services stop worker:<id> holds down one worker."""
    import time

    stopped = set()

    class _StoppingSupervisor(_Supervisor):
        def stop(self, account_id, reason=""):
            stopped.add(account_id)
            return super().stop(account_id, reason=reason)

    def _probe(account_id, login=None, server=None):
        if account_id in stopped:
            return None
        return _probe_for({CONFIGURED["account_id"],
                           FOREX["account_id"]})(account_id, login, server)

    competitions = _write_managed(
        tmp_path, [_managed_entry(CONFIGURED),
                   _managed_entry(FOREX, competition_type="wednesday",
                                  program="Wednesday Clash")])
    host = HostSupervisor(
        settings=_settings(), accounts=_Accounts(), probe=_probe,
        ensure=_Ensure(), state_dir=tmp_path,
        competitions_file=competitions,
        supervisor_factory=lambda: _StoppingSupervisor([]),
        port_owner=lambda port: None, sleep=lambda s: None,
        clock=lambda: 1000.0)
    host.run_once()
    commands = tmp_path / "host_commands.jsonl"
    commands.write_text(json.dumps({
        "id": "cmd-1", "ts": time.time(), "action": "stop",
        "service": f"worker:{FOREX['account_id'][:8]}",
        "actor": "test", "reason": "hold the forex worker"}) + "\n",
        encoding="utf-8")

    snapshot = host.run_once()

    workers = {s["account_id"]: s for s in snapshot["services"]
               if s["kind"] == "account_worker"}
    assert workers[FOREX["account_id"]]["held"] is True
    assert workers[CONFIGURED["account_id"]]["healthy"] is True
    outcomes = [e.get("outcome") for e in snapshot["events"]
                if e.get("kind") == "command"]
    assert outcomes == ["ok"]
