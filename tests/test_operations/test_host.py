"""The Host owns lifecycles: sequence, identity health, bounded recovery."""
from __future__ import annotations

import sys
from types import SimpleNamespace

sys.path.insert(0, ".")

from operations.host import HostSupervisor  # noqa: E402

ACCOUNT = {"account_id": "account-id", "login": "1234",
           "server": "Broker-Challenge", "status": "active"}
HEALTHY_PROBE = {"connected": True, "account_matches": True,
                 "trade_allowed": True,
                 "identity": {"venue_login": "1234",
                              "venue_server": "Broker-Challenge",
                              "trade_mode": 0},
                 "detail": "worker terminal is attached"}


class _Accounts:
    def get_by_identity(self, venue, login, server):
        assert (venue, login, server) == ("mt5", "1234", "Broker-Challenge")
        return dict(ACCOUNT)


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
    def __init__(self, log, fail=False):
        self._log = log
        self._fail = fail

    def start(self, account_id):
        self._log.append(f"start:{account_id}")
        if self._fail:
            raise RuntimeError("boom")
        return {"pid": 777, "account_id": account_id}


def _settings():
    return SimpleNamespace(mt5=SimpleNamespace(login=1234,
                                               server="Broker-Challenge"))


def _host(tmp_path, *, probe, ensure, sup_log, clock=None, sup_fail=False,
          disconnect=None, lock_owner=None, port_owner=None):
    # No managed list in these tests: the Host must fall back to the
    # configured account even when the repo root carries a live
    # competitions.json (December entries, device-specific paths).
    return HostSupervisor(
        settings=_settings(), accounts=_Accounts(), probe=probe,
        ensure=ensure, state_dir=tmp_path,
        competitions_file=tmp_path / "competitions.json",
        supervisor_factory=lambda: _Supervisor(sup_log, fail=sup_fail),
        disconnect=disconnect, lock_owner=lock_owner,
        port_owner=port_owner if port_owner is not None
        else (lambda port: None),
        sleep=lambda s: None,
        clock=clock or (lambda: 1000.0))


def test_healthy_services_need_no_action(tmp_path):
    ensure = _Ensure(healthy=True)
    sup_log = []
    host = _host(tmp_path, probe=lambda *a, **k: dict(HEALTHY_PROBE),
                 ensure=ensure, sup_log=sup_log)

    snapshot = host.run_once()

    assert sup_log == []
    assert ensure.calls == ["healthy?"]
    assert all(s["healthy"] for s in snapshot["services"])
    assert snapshot["events"] == []


def test_a_missing_worker_is_started_before_the_backend_is_touched(tmp_path):
    order = []

    class _OrderedEnsure(_Ensure):
        def backend_healthy(self):
            order.append("backend")
            return True

    host = _host(tmp_path, probe=lambda *a, **k: None,
                 ensure=_OrderedEnsure(), sup_log=order)

    snapshot = host.run_once()

    assert order == ["start:account-id", "backend"], (
        "the worker must be ensured before the backend is even probed")
    worker = snapshot["services"][0]
    assert worker["action"] == "started pid=777; not attached yet"
    assert [e["kind"] for e in snapshot["events"]] == ["start"]


def test_a_foreign_session_is_escalated_never_killed(tmp_path):
    sup_log = []
    foreign = {"connected": True, "account_matches": False,
               "trade_allowed": True,
               "identity": {"venue_login": "9999"},
               "detail": "attached to a different login/server"}
    host = _host(tmp_path, probe=lambda *a, **k: foreign,
                 ensure=_Ensure(), sup_log=sup_log)

    snapshot = host.run_once()

    assert sup_log == [], "a live foreign session must never be replaced"
    worker = snapshot["services"][0]
    assert worker["escalated"] is True
    assert snapshot["events"][0]["kind"] == "escalated"


def test_recovery_budget_bounds_restarts_and_escalates(tmp_path):
    now = [1000.0]
    host = _host(tmp_path, probe=lambda *a, **k: None, ensure=_Ensure(),
                 sup_log=[], sup_fail=True, clock=lambda: now[0])

    for _ in range(3):
        host.run_once()
        now[0] += 200.0  # past every backoff step, inside the window
    snapshot = host.run_once()

    worker = snapshot["services"][0]
    assert worker["recovery_attempts"] == 3
    assert worker["escalated"] is True
    assert worker.get("action") is None, (
        "a fourth attempt inside the window must not happen")


def test_an_unhealthy_backend_is_started_with_its_rails(tmp_path):
    ensure = _Ensure(healthy=False)
    host = _host(tmp_path, probe=lambda *a, **k: dict(HEALTHY_PROBE),
                 ensure=ensure, sup_log=[])

    snapshot = host.run_once()

    # No "paper" rail: the paper watch is manual-only since Dec 9, when
    # its auto-start let simulated fills leak into a live account's
    # positions (1556265). Start it explicitly via POST /paper/engine/start.
    assert ensure.calls == ["healthy?", "healthy?", "start_backend",
                            "wait_healthy", "rail", "cex"]
    backend = snapshot["services"][-1]
    assert backend["healthy"] is True
    assert backend["action"] == "started pid=4321; healthy=True"


def test_start_waits_for_the_attach_grace(tmp_path):
    calls = []

    def _probe(*a, **k):
        calls.append(1)
        return [None, None, dict(HEALTHY_PROBE)][min(len(calls) - 1, 2)]

    sup_log = []
    host = _host(tmp_path, probe=_probe, ensure=_Ensure(), sup_log=sup_log)

    snapshot = host.run_once()

    assert sup_log == ["start:account-id"], (
        "one start, then the grace wait -- never a twin")
    worker = snapshot["services"][0]
    assert worker["healthy"] is True
    assert worker["action"] == "started pid=777; attached"


def test_handover_releases_the_backend_lock(tmp_path, monkeypatch):
    monkeypatch.delenv("TRADERAIG_WORKER_MT5_TERMINAL_PATH", raising=False)
    held = [True]
    dis_log = []

    def _lock_owner():
        return {"owner": {"kind": "backend", "pid": 123} if held[0] else None,
                "owner_alive": held[0]}

    def _disconnect():
        dis_log.append(1)
        held[0] = False
        return True

    sup_log = []
    host = _host(tmp_path,
                 probe=lambda *a, **k: dict(HEALTHY_PROBE) if sup_log else None,
                 ensure=_Ensure(), sup_log=sup_log,
                 disconnect=_disconnect, lock_owner=_lock_owner)

    snapshot = host.run_once()

    assert dis_log == [1]
    assert sup_log == ["start:account-id"]
    kinds = [e["kind"] for e in snapshot["events"]]
    assert "handover" in kinds
    worker = snapshot["services"][0]
    assert worker["healthy"] is True
    assert "attached" in worker["action"]


def test_handover_escalates_when_the_backend_keeps_the_lock(
        tmp_path, monkeypatch):
    monkeypatch.delenv("TRADERAIG_WORKER_MT5_TERMINAL_PATH", raising=False)
    sup_log = []
    host = _host(tmp_path, probe=lambda *a, **k: None, ensure=_Ensure(),
                 sup_log=sup_log, disconnect=lambda: True,
                 lock_owner=lambda: {"owner": {"kind": "backend"},
                                     "owner_alive": True})

    snapshot = host.run_once()

    assert sup_log == [], "no worker start into a lock that never freed"
    worker = snapshot["services"][0]
    assert worker["escalated"] is True
    assert worker["action"] == "handover failed: backend kept the lock"


def test_state_is_published_for_operator_surfaces(tmp_path):
    host = _host(tmp_path, probe=lambda *a, **k: None, ensure=_Ensure(),
                 sup_log=[])
    host.run_once()

    from operations.host import read_published_state

    published = read_published_state(tmp_path)
    assert published["cycle"] == 1
    assert (tmp_path / "host_events.jsonl").exists()


def test_host_lock_admits_one_owner_and_reclaims_stale(tmp_path):
    import os

    from operations.host import acquire_host_lock

    assert acquire_host_lock(tmp_path) is True
    assert acquire_host_lock(tmp_path) is True, "the owner re-acquiring is fine"

    # A different live pid holding the lock is NOT the Host: its command
    # line has no traderaig_host marker, so this is pid reuse and the
    # lock is reclaimed (the old behaviour -- refuse on any live pid --
    # is what let a Chrome crashpad-handler block the Host for ~5 h).
    import subprocess
    import sys as _sys

    sleeper = subprocess.Popen([_sys.executable, "-c",
                                "import time; time.sleep(30)"])
    try:
        (tmp_path / ".traderaig_host.lock").write_text(str(sleeper.pid))
        assert acquire_host_lock(tmp_path) is True
        assert (tmp_path / ".traderaig_host.lock").read_text() == str(os.getpid())
    finally:
        sleeper.terminate()

    # A dead pid's lock is reclaimed.
    (tmp_path / ".traderaig_host.lock").write_text("99999999")
    assert acquire_host_lock(tmp_path) is True
    assert (tmp_path / ".traderaig_host.lock").read_text() == str(os.getpid())


def test_host_lock_refuses_a_live_host_holder(tmp_path):
    import subprocess
    import sys as _sys

    from operations.host import acquire_host_lock

    # A live process whose command line carries the Host marker IS the
    # Host: a second Host must refuse. The marker is passed as an argv
    # entry, which is exactly how it appears in a real Host command line.
    holder = subprocess.Popen([_sys.executable, "-c",
                               "import time; time.sleep(30)",
                               "traderaig_host.py"])
    try:
        (tmp_path / ".traderaig_host.lock").write_text(str(holder.pid))
        assert acquire_host_lock(tmp_path) is False
        assert (tmp_path / ".traderaig_host.lock").read_text() == str(holder.pid)
    finally:
        holder.terminate()


def test_host_lock_reclaims_when_command_line_unreadable(tmp_path, monkeypatch):
    import os
    import subprocess
    import sys as _sys

    import operations.host as _host_mod
    from operations.host import acquire_host_lock

    monkeypatch.setattr(_host_mod, "_process_command_line",
                        lambda pid: None)

    sleeper = subprocess.Popen([_sys.executable, "-c",
                                "import time; time.sleep(30)"])
    try:
        (tmp_path / ".traderaig_host.lock").write_text(str(sleeper.pid))
        assert acquire_host_lock(tmp_path) is True
        assert (tmp_path / ".traderaig_host.lock").read_text() == str(os.getpid())
    finally:
        sleeper.terminate()


def test_host_command_line_markers():
    from operations.host import _is_host_command_line

    assert _is_host_command_line(
        r'"C:\Program Files\Python311\python.exe" '
        r"C:\projac\TraderAIG\scripts\traderaig_host.py run")
    assert _is_host_command_line(
        r'"C:\Program Files\Python311\python.exe" -m scripts.traderaig_host run')
    assert not _is_host_command_line(
        r'"C:\Program Files\Python311\python.exe" -m scripts.account_worker --port 8100')
    assert not _is_host_command_line(
        r'"C:\Program Files\Python311\python.exe" main.py')
    assert not _is_host_command_line(
        r"C:\Program Files\Google\Chrome\Application\chrome.exe "
        r"--type=crashpad-handler --no-upload")
    assert not _is_host_command_line("")


def test_no_handover_when_the_worker_has_its_own_terminal(
        tmp_path, monkeypatch):
    monkeypatch.setenv("TRADERAIG_WORKER_MT5_TERMINAL_PATH",
                       r"C:\terms\worker\terminal64.exe")
    dis_log = []
    sup_log = []
    host = _host(tmp_path,
                 probe=lambda *a, **k: dict(HEALTHY_PROBE) if sup_log else None,
                 ensure=_Ensure(), sup_log=sup_log,
                 disconnect=lambda: dis_log.append(1) or True,
                 lock_owner=lambda: {"owner": {"kind": "backend", "pid": 123},
                                     "owner_alive": True})

    snapshot = host.run_once()

    assert dis_log == [], (
        "the backend owning its own terminal is the designed steady "
        "state when the worker has a dedicated one; nothing to hand over")
    assert sup_log == ["start:account-id"]
    kinds = [e["kind"] for e in snapshot["events"]]
    assert "handover" not in kinds
    assert snapshot["services"][0]["healthy"] is True


def test_supervisor_wiring_passes_the_worker_terminal_path(
        tmp_path, monkeypatch):
    monkeypatch.setenv("TRADERAIG_WORKER_MT5_TERMINAL_PATH",
                       r"C:\terms\worker\terminal64.exe")
    captured = {}

    import accounts.supervisor as supervisor_module

    def _fake_with_launcher(**kwargs):
        captured.update(kwargs)
        return "supervisor-double"

    monkeypatch.setattr(supervisor_module.AccountSupervisor,
                        "with_launcher",
                        classmethod(lambda cls, **kw: _fake_with_launcher(**kw)))
    host = HostSupervisor(state_dir=tmp_path)

    assert host._supervisor() == "supervisor-double"
    assert captured["worker_terminal_path"] == \
        r"C:\terms\worker\terminal64.exe"


# --- Console-control handler (scripts/traderaig_host.py) ---


def test_console_ctrl_handler_swallows_close_logoff_shutdown():
    import scripts.traderaig_host as host_entry

    assert host_entry._console_ctrl_handler(host_entry.CTRL_CLOSE_EVENT) == 1
    assert host_entry._console_ctrl_handler(host_entry.CTRL_LOGOFF_EVENT) == 1
    assert host_entry._console_ctrl_handler(
        host_entry.CTRL_SHUTDOWN_EVENT) == 1


def test_console_ctrl_handler_refuses_ctrl_c_and_ctrl_break():
    import scripts.traderaig_host as host_entry

    assert host_entry._console_ctrl_handler(host_entry.CTRL_C_EVENT) == 0
    assert host_entry._console_ctrl_handler(host_entry.CTRL_BREAK_EVENT) == 0


def test_install_console_ctrl_handler_is_a_noop_off_windows(monkeypatch):
    import scripts.traderaig_host as host_entry

    monkeypatch.setattr(sys, "platform", "linux")
    assert host_entry.install_console_ctrl_handler() is False


def test_install_console_ctrl_handler_registers_on_windows(monkeypatch):
    import ctypes

    import scripts.traderaig_host as host_entry

    monkeypatch.setattr(sys, "platform", "win32")
    calls = {}

    class _FakeKernel32:
        def SetConsoleCtrlHandler(self, routine, add):
            calls["routine"] = routine
            calls["add"] = add
            return 1

    class _FakeWindll:
        kernel32 = _FakeKernel32()

    monkeypatch.setattr(ctypes, "windll", _FakeWindll(), raising=False)
    monkeypatch.setattr(
        ctypes, "WINFUNCTYPE", lambda restype, *argtypes: (lambda f: f),
        raising=False)
    assert host_entry.install_console_ctrl_handler() is True
    assert calls["add"] is True
    routine = calls["routine"]
    assert routine(host_entry.CTRL_CLOSE_EVENT) == 1
    assert routine(host_entry.CTRL_C_EVENT) == 0


def test_install_console_ctrl_handler_returns_false_when_registration_fails(
        monkeypatch):
    import ctypes

    import scripts.traderaig_host as host_entry

    monkeypatch.setattr(sys, "platform", "win32")

    class _FailingKernel32:
        def SetConsoleCtrlHandler(self, routine, add):
            return 0

    class _FakeWindll:
        kernel32 = _FailingKernel32()

    monkeypatch.setattr(ctypes, "windll", _FakeWindll(), raising=False)
    monkeypatch.setattr(
        ctypes, "WINFUNCTYPE", lambda restype, *argtypes: (lambda f: f),
        raising=False)
    assert host_entry.install_console_ctrl_handler() is False


# -- memory-pressure guard (2026-12-13/14 duplicate-spawn incident) --------
# 50-88 MB free of 2 GB: probes timed out, live workers read as dead, and
# every recovery cycle spawned a duplicate beside the orphan. The guard
# defers replacement spawns below the threshold, attempts adoption first
# (free), never blocks a first-ever start, and treats a silent probe on a
# held pid/port as "unknown", never as death.

class _RecordedSupervisor(_Supervisor):
    """Supervisor fake with a recorded (dead) runtime and adoption seam."""

    def __init__(self, log, adopted=None):
        super().__init__(log)
        self._adopted = adopted

    def runtime(self, account_id):
        return {"known_connection": True, "account_id": account_id,
                "pid": 3216, "port": 8100}

    def adopt_existing(self, account_id):
        self._log.append(f"adopt:{account_id}")
        return self._adopted


def _guard_host(tmp_path, *, free_mb, sup_log, adopted=None,
                probe=None, ensure=None, port_owner=None, clock=None):
    return HostSupervisor(
        settings=_settings(), accounts=_Accounts(),
        probe=probe or (lambda *a, **k: None),
        ensure=ensure or _Ensure(healthy=True), state_dir=tmp_path,
        competitions_file=tmp_path / "competitions.json",
        supervisor_factory=lambda: _RecordedSupervisor(
            sup_log, adopted=adopted),
        port_owner=port_owner or (lambda port: None),
        free_memory=lambda: free_mb,
        sleep=lambda s: None,
        clock=clock or (lambda: 1000.0))


def test_replacement_spawn_deferred_under_memory_pressure(tmp_path):
    sup_log = []
    host = _guard_host(tmp_path, free_mb=88.0, sup_log=sup_log)

    snapshot = host.run_once()

    worker = snapshot["services"][0]
    assert worker["action"] == "memory_pressure_spawn_deferred"
    assert worker["escalated"] is True
    assert worker["recovery_attempts"] == 0, (
        "a deferral is a refusal, not a failed attempt")
    assert "start:account-id" not in sup_log, (
        "no duplicate may spawn beside a possibly-live orphan")
    assert "adopt:account-id" in sup_log, (
        "adoption is free and must be attempted before deferring")
    kinds = [e["kind"] for e in snapshot["events"]]
    assert "memory_pressure_spawn_deferred" in kinds


def test_replacement_spawn_proceeds_above_memory_threshold(tmp_path):
    sup_log = []
    host = _guard_host(tmp_path, free_mb=500.0, sup_log=sup_log)

    snapshot = host.run_once()

    assert "start:account-id" in sup_log
    worker = snapshot["services"][0]
    assert worker["action"].startswith("started pid=777")


def test_adoption_under_memory_pressure_needs_no_spawn(tmp_path):
    sup_log = []
    adopted = {"pid": 8668, "port": 8102,
               "identity": {"venue_login": "1234",
                            "venue_server": "Broker-Challenge"}}
    host = _guard_host(tmp_path, free_mb=88.0, sup_log=sup_log,
                       adopted=adopted)

    snapshot = host.run_once()

    worker = snapshot["services"][0]
    assert worker["healthy"] is True
    assert "adopted live worker pid=8668 on port 8102" in worker["detail"]
    assert "start:account-id" not in sup_log


def test_silent_probe_on_held_port_is_not_death(tmp_path):
    sup_log = []
    host = _guard_host(tmp_path, free_mb=88.0, sup_log=sup_log,
                       port_owner=lambda port: 8668)

    for _ in range(3):
        snapshot = host.run_once()

    worker = snapshot["services"][0]
    assert sup_log == [], "timeout is not death: never spawn a twin"
    assert worker["silent_probe_cycles"] == 3
    assert worker["escalated"] is True
    assert "memory pressure" in worker["detail"]


def test_backend_replacement_deferred_under_memory_pressure(tmp_path):
    now = [1000.0]

    class _DeadBackend(_Ensure):
        def __init__(self):
            super().__init__(healthy=False)
            self.starts = 0

        def start_backend(self):
            self.starts += 1
            self.calls.append("start_backend")
            return 4321

        def wait_healthy(self):
            self.calls.append("wait_healthy")
            return False

    ensure = _DeadBackend()
    host = _guard_host(
        tmp_path, free_mb=88.0, sup_log=[],
        probe=lambda *a, **k: dict(HEALTHY_PROBE), ensure=ensure,
        clock=lambda: now[0])

    host.run_once()
    assert ensure.starts == 1, "the first attempt is never blocked"
    now[0] += 200.0  # past the backoff step
    snapshot = host.run_once()

    backend = snapshot["services"][-1]
    assert ensure.starts == 1, (
        "a replacement backend must not spawn into a starved box")
    assert backend["action"] == "memory_pressure_spawn_deferred"
    assert backend["escalated"] is True
