"""H3: the Host executes operator commands from its local channel.

The surface (``tradraig services``) only writes command records; the
Host -- the single lifecycle owner -- executes them, holds services
down on a persisted desired state, refuses stale or unsafe commands,
and publishes every outcome against the command's id.
"""
from __future__ import annotations

import json
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, ".")

from operations.host import (ATTACH_GRACE_SECONDS,  # noqa: E402
                             ATTACH_POLL_SECONDS, HostSupervisor)

ACCOUNT = {"account_id": "account-id", "login": "1234",
           "server": "Broker-Challenge", "status": "active"}
HEALTHY_PROBE = {"connected": True, "account_matches": True,
                 "trade_allowed": True,
                 "identity": {"venue_login": "1234",
                              "venue_server": "Broker-Challenge",
                              "trade_mode": 0},
                 "detail": "worker terminal is attached"}
NOW = 1000.0


class _Accounts:
    def get_by_identity(self, venue, login, server):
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

    def http_get(self, url, timeout=5.0):
        return getattr(self, "engine_body", None)


class _World:
    """A worker that attaches/detaches as the supervisor commands."""

    def __init__(self):
        self.attached = True
        self.calls = []

    def probe(self, *args, **kwargs):
        return dict(HEALTHY_PROBE) if self.attached else None

    def supervisor(self):
        world = self

        class _Supervisor:
            def start(self, account_id):
                world.calls.append("worker_start")
                world.attached = True
                return {"pid": 777, "account_id": account_id}

            def stop(self, account_id, reason=""):
                world.calls.append("worker_stop")
                world.attached = False
                return {"stopped": True}

        return _Supervisor()


def _settings():
    return SimpleNamespace(mt5=SimpleNamespace(login=1234,
                                               server="Broker-Challenge"))


def _host(tmp_path, world, **seams):
    seams.setdefault("port_owner", lambda port: None)
    # No managed list in these tests: see test_host.py.
    return HostSupervisor(
        settings=_settings(), accounts=_Accounts(), probe=world.probe,
        ensure=seams.pop("ensure", _Ensure()), state_dir=tmp_path,
        competitions_file=tmp_path / "competitions.json",
        supervisor_factory=world.supervisor,
        sleep=lambda s: None, clock=lambda: NOW, **seams)


def _write_command(tmp_path, **overrides):
    cmd = {"id": "cmd-1", "ts": NOW, "actor": "tester",
           "action": "stop", "service": "worker", "force": False,
           "reason": "drill"}
    cmd.update(overrides)
    with open(tmp_path / "host_commands.jsonl", "a",
              encoding="utf-8") as handle:
        handle.write(json.dumps(cmd) + "\n")
    return cmd


def _results(tmp_path, command_id):
    from operations.host_commands import find_command_result

    return find_command_result(tmp_path, command_id)


def _events(tmp_path):
    path = tmp_path / "host_events.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_commands_written_before_the_host_starts_are_never_executed(
        tmp_path):
    world = _World()
    _write_command(tmp_path)  # a stop waiting before the Host exists
    host = _host(tmp_path, world)

    host.run_once()
    host.run_once()

    assert world.calls == [], "a pre-existing command must not execute"
    assert any(e.get("outcome") == "skipped_stale" for e in _events(tmp_path))


def test_stop_worker_command_holds_it_down_across_cycles(tmp_path):
    world = _World()
    host = _host(tmp_path, world)
    host.run_once()  # baseline: intake offset established, all healthy

    _write_command(tmp_path)
    snapshot = host.run_once()

    assert world.calls == ["worker_stop"]
    result = _results(tmp_path, "cmd-1")
    assert result["outcome"] == "ok"
    assert result["actor"] == "tester"
    worker = snapshot["services"][0]
    assert worker["held"] is True and worker["desired"] is False

    host.run_once()
    assert world.calls == ["worker_stop"], "a held worker is never restarted"
    desired = json.loads(
        (tmp_path / "host_desired.json").read_text(encoding="utf-8"))
    assert desired == {"worker:account-id": False}


def test_start_worker_command_releases_the_hold(tmp_path):
    world = _World()
    host = _host(tmp_path, world)
    host.run_once()
    _write_command(tmp_path)
    host.run_once()
    assert world.attached is False

    _write_command(tmp_path, id="cmd-2", action="start")
    snapshot = host.run_once()

    assert world.calls == ["worker_stop", "worker_start"]
    assert _results(tmp_path, "cmd-2")["outcome"] == "ok"
    assert snapshot["services"][0]["healthy"] is True


def test_a_stale_command_is_refused_not_executed(tmp_path):
    world = _World()
    host = _host(tmp_path, world)
    host.run_once()

    _write_command(tmp_path, ts=NOW - 10_000.0)
    host.run_once()

    assert world.calls == []
    assert _results(tmp_path, "cmd-1")["outcome"] == "refused_stale"


def test_a_duplicate_command_executes_exactly_once(tmp_path):
    world = _World()
    host = _host(tmp_path, world)
    host.run_once()

    _write_command(tmp_path)
    _write_command(tmp_path)  # same id, appended twice
    host.run_once()

    assert world.calls == ["worker_stop"]


def test_restart_worker_command_stops_then_starts(tmp_path):
    world = _World()
    host = _host(tmp_path, world)
    host.run_once()

    _write_command(tmp_path, action="restart")
    snapshot = host.run_once()

    assert world.calls == ["worker_stop", "worker_start"]
    assert _results(tmp_path, "cmd-1")["outcome"] == "ok"
    assert snapshot["services"][0]["healthy"] is True


def test_stop_backend_is_refused_while_the_engine_runs(tmp_path):
    world = _World()
    kills = []
    host = _host(tmp_path, world,
                 engine_probe=lambda: {"running": True},
                 engine_stop=lambda: True,
                 backend_kill=lambda: kills.append(1) or True)
    host.run_once()

    _write_command(tmp_path, service="backend")
    host.run_once()

    assert kills == [], "an unforced backend stop must not kill anything"
    assert _results(tmp_path, "cmd-1")["outcome"] == "refused"


def test_forced_stop_backend_stops_the_engine_first(tmp_path):
    world = _World()
    order = []
    host = _host(tmp_path, world,
                 engine_probe=lambda: {"running": True},
                 engine_stop=lambda: order.append("engine_stop") or True,
                 backend_kill=lambda: order.append("backend_kill") or True)
    host.run_once()

    _write_command(tmp_path, id="cmd-9", service="backend", force=True)
    snapshot = host.run_once()

    assert order == ["engine_stop", "backend_kill"]
    result = _results(tmp_path, "cmd-9")
    assert result["outcome"] == "ok"
    assert "not restarted" in result["detail"]
    backend = snapshot["services"][-1]
    assert backend["held"] is True


def test_stop_all_stops_the_backend_before_the_worker(tmp_path):
    world = _World()
    host = _host(tmp_path, world,
                 engine_probe=lambda: None,
                 backend_kill=lambda: world.calls.append("backend_kill")
                 or True)
    host.run_once()

    _write_command(tmp_path, service="all")
    host.run_once()

    assert world.calls == ["backend_kill", "worker_stop"]
    assert _results(tmp_path, "cmd-1")["outcome"] == "ok"


def test_engine_guard_reads_the_nested_status_running(tmp_path):
    """GET /mt5/engine nests the engine fields under "status"."""
    world = _World()
    ensure = _Ensure()
    ensure.engine_body = {"would_start": False,
                          "status": {"running": True}}
    kills = []
    host = _host(tmp_path, world, ensure=ensure,
                 backend_kill=lambda: kills.append(1) or True)
    host.run_once()

    _write_command(tmp_path, service="backend")
    host.run_once()

    assert kills == [], "the nested running flag must trigger the guard"
    assert _results(tmp_path, "cmd-1")["outcome"] == "refused"


def test_a_commanded_start_bypasses_an_exhausted_recovery_budget(tmp_path):
    world = _World()
    world.attached = False
    failing = {"on": True}

    class _FlakySupervisor:
        def start(self, account_id):
            world.calls.append("worker_start")
            if failing["on"]:
                raise RuntimeError("boom")
            world.attached = True
            return {"pid": 777}

        def stop(self, account_id, reason=""):
            world.calls.append("worker_stop")
            return {"stopped": True}

    now = [NOW]
    host = HostSupervisor(
        settings=_settings(), accounts=_Accounts(), probe=world.probe,
        ensure=_Ensure(), state_dir=tmp_path,
        supervisor_factory=lambda: _FlakySupervisor(),
        sleep=lambda s: None, clock=lambda: now[0])
    for _ in range(4):
        host.run_once()
        now[0] += 200.0  # past every backoff step, inside the window
    assert host.status()["last"]["services"][0]["escalated"] is True

    failing["on"] = False
    _write_command(tmp_path, id="cmd-7", action="start", ts=now[0])
    snapshot = host.run_once()

    assert _results(tmp_path, "cmd-7")["outcome"] == "ok"
    assert snapshot["services"][0]["healthy"] is True


def test_pid_alive_helper():
    import os

    from operations.host import _pid_alive

    assert _pid_alive(os.getpid()) is True
    assert _pid_alive(99999999) is False
    assert _pid_alive(0) is False


def test_the_lock_owner_is_published_with_the_worker_state(tmp_path):
    world = _World()
    host = _host(tmp_path, world,
                 lock_owner=lambda: {"owner": {"kind": "backend",
                                               "pid": 4242},
                                     "owner_alive": True})

    snapshot = host.run_once()

    assert snapshot["services"][0]["lock_owner"] == {
        "kind": "backend", "pid": 4242, "alive": True}


# -- the surface's file-format half ---------------------------------------


def test_command_round_trip_through_the_files(tmp_path):
    from operations import host_commands

    cmd = host_commands.build_command("restart", "backend", actor="op",
                                      force=True, reason="deploy",
                                      now=NOW)
    host_commands.append_command(tmp_path, cmd)
    lines = (tmp_path / "host_commands.jsonl").read_text(
        encoding="utf-8").splitlines()
    assert json.loads(lines[0])["id"] == cmd["id"]

    with open(tmp_path / "host_events.jsonl", "a",
              encoding="utf-8") as handle:
        handle.write(json.dumps({
            "at": NOW, "kind": "command", "service": "backend",
            "detail": "backend restarted", "command_id": cmd["id"],
            "outcome": "ok"}) + "\n")
    found = host_commands.find_command_result(tmp_path, cmd["id"])
    assert found["outcome"] == "ok"
    assert host_commands.find_command_result(tmp_path, "nope") is None


def test_render_status_shows_state_identity_and_lock(tmp_path):
    from operations import host_commands

    state = {"generated_at": NOW, "cycle": 7, "services": [
        {"service": "worker:2d66b964", "kind": "account_worker",
         "healthy": False, "held": True, "desired": False,
         "identity": None, "detail": "held down by operator command",
         "recovery_attempts": 0,
         "lock_owner": {"kind": "worker", "pid": 777, "alive": True}},
        {"service": "backend", "kind": "backend", "healthy": True,
         "identity": None, "detail": "healthy on :8000",
         "recovery_attempts": 0},
    ]}
    text = host_commands.render_status(state, [], now=NOW)

    assert "HELD (operator)" in text
    assert "HEALTHY" in text
    assert "worker pid=777" in text
    assert "cycle 7" in text


def _patch_kill_rail(monkeypatch, alive, taskkill_rc=0,
                     taskkill_out="SUCCESS: terminated"):
    """Drive the real _kill_backend against a scripted pid/taskkill."""
    import subprocess

    import operations.host as host_module
    import tools.tradraig as tradraig_module

    monkeypatch.setattr(host_module, "_pid_alive", alive)
    monkeypatch.setattr(tradraig_module, "pid_on_port", lambda port: 4321)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=taskkill_rc, stdout=taskkill_out, stderr=""))


def test_kill_backend_waits_beyond_the_old_five_second_window(
        tmp_path, monkeypatch):
    host = _host(tmp_path, _World())
    calls = {"n": 0}

    def alive(pid):
        calls["n"] += 1
        return calls["n"] <= 12  # dies on the 13th probe: past 10 polls

    _patch_kill_rail(monkeypatch, alive)
    assert host._kill_backend() is True
    assert calls["n"] > 11, "the old window would have given up by now"


def test_kill_backend_failure_keeps_the_taskkill_output(
        tmp_path, monkeypatch):
    host = _host(tmp_path, _World())
    _patch_kill_rail(monkeypatch, lambda pid: True, taskkill_rc=1,
                     taskkill_out="ERROR: could not be terminated")

    assert host._kill_backend() is False
    assert "could not be terminated" in host._last_kill_detail
    assert "still alive" in host._last_kill_detail


def test_restart_backend_failure_reports_the_kill_diagnostics(
        tmp_path, monkeypatch):
    world = _World()
    host = _host(tmp_path, world)
    host.run_once()  # baseline: intake offset established

    _patch_kill_rail(monkeypatch, lambda pid: True)
    _write_command(tmp_path, action="restart", service="backend")
    host.run_once()

    result = _results(tmp_path, "cmd-1")
    assert result["outcome"] == "failed"
    assert "taskkill pid=4321" in result["detail"]

# -- a failed worker stop must never report "ok" -------------------------


class _StuckWorld(_World):
    """A worker whose shutdown never takes effect: stop() leaves it
    attached, so the Host's stop probe loop times out with the session
    still up (the 2026-12-04 shape: pid 5888 kept running after an
    "ok" restart)."""

    def supervisor(self):
        world = self

        class _Supervisor:
            def start(self, account_id):
                world.calls.append("worker_start")
                world.attached = True
                return {"pid": 777, "account_id": account_id}

            def stop(self, account_id, reason=""):
                world.calls.append("worker_stop")
                # Deliberately no detach: the shutdown never lands.
                return {"stopped": True}

        return _Supervisor()


class _SlowShutdownWorld(_World):
    """A worker that dies just after the stop probe loop gives up:
    attached through the loop's 15 probes, gone on the next one."""

    def __init__(self):
        super().__init__()
        self._stop_probe_count = None

    def probe(self, *args, **kwargs):
        if self._stop_probe_count is not None:
            self._stop_probe_count += 1
            if self._stop_probe_count > 15:
                self.attached = False
                self._stop_probe_count = None
                return None
        return dict(HEALTHY_PROBE) if self.attached else None

    def supervisor(self):
        world = self

        class _Supervisor:
            def start(self, account_id):
                world.calls.append("worker_start")
                world.attached = True
                return {"pid": 777, "account_id": account_id}

            def stop(self, account_id, reason=""):
                world.calls.append("worker_stop")
                world._stop_probe_count = 0
                # Deliberately no detach here: the shutdown lands late.
                return {"stopped": True}

        return _Supervisor()


def test_restart_worker_reports_failure_when_the_stop_does_not_take_effect(
        tmp_path):
    world = _StuckWorld()
    host = _host(tmp_path, world)
    host.run_once()  # baseline: intake offset established, all healthy

    _write_command(tmp_path, action="restart")
    host.run_once()

    assert world.calls == ["worker_stop"], "no new worker was started"
    result = _results(tmp_path, "cmd-1")
    assert result["outcome"] == "failed"
    assert "still attached" in result["detail"]
    assert "identity" in result["detail"]
    assert world.attached is True, "the old worker is still running"

    host.run_once()
    assert world.calls == ["worker_stop"], (
        "a failed restart must not spin up a twin next cycle")


def test_stop_worker_reports_failure_when_the_stop_does_not_take_effect(
        tmp_path):
    world = _StuckWorld()
    host = _host(tmp_path, world)
    host.run_once()

    _write_command(tmp_path)
    host.run_once()

    assert world.calls == ["worker_stop"]
    result = _results(tmp_path, "cmd-1")
    assert result["outcome"] == "failed"
    assert "still attached" in result["detail"]


def test_restart_worker_recovers_when_the_worker_dies_after_the_stop_window(
        tmp_path):
    world = _SlowShutdownWorld()
    host = _host(tmp_path, world)
    host.run_once()

    _write_command(tmp_path, action="restart")
    snapshot = host.run_once()

    assert world.calls == ["worker_stop", "worker_start"]
    assert _results(tmp_path, "cmd-1")["outcome"] == "ok"
    worker = next(s for s in snapshot["services"]
                  if s["account_id"] == "account-id")
    assert worker["healthy"] is True


def test_restart_all_reports_failure_when_a_worker_stop_fails(tmp_path):
    world = _StuckWorld()
    host = _host(tmp_path, world,
                 engine_probe=lambda: None,
                 backend_kill=lambda: world.calls.append("backend_kill")
                 or True)
    host.run_once()

    _write_command(tmp_path, service="all", action="restart")
    host.run_once()

    assert world.calls == ["backend_kill", "worker_stop"]
    result = _results(tmp_path, "cmd-1")
    assert result["outcome"] == "failed"
    assert "still attached" in result["detail"]


def test_stop_all_reports_failure_when_a_worker_stop_fails(tmp_path):
    world = _StuckWorld()
    host = _host(tmp_path, world,
                 engine_probe=lambda: None,
                 backend_kill=lambda: world.calls.append("backend_kill")
                 or True)
    host.run_once()

    _write_command(tmp_path, service="all")
    host.run_once()

    assert world.calls == ["backend_kill", "worker_stop"]
    result = _results(tmp_path, "cmd-1")
    assert result["outcome"] == "failed"
    assert "still attached" in result["detail"]


class _SlowProbeWorld(_World):
    """A worker that stays alive but stops answering the probe: stop()
    never lands, and every probe after it times out -- the 2026-12-11
    shape (pid 5536 kept running old code while the Host spawned twins
    on its held port)."""

    def __init__(self):
        super().__init__()
        self._deaf = False

    def probe(self, *args, **kwargs):
        if self._deaf:
            return None  # a timeout reads exactly like a dead worker
        return dict(HEALTHY_PROBE) if self.attached else None

    def supervisor(self):
        world = self

        class _Supervisor:
            def start(self, account_id):
                world.calls.append("worker_start")
                world.attached = True
                world._deaf = False
                return {"pid": 777, "account_id": account_id}

            def stop(self, account_id, reason=""):
                world.calls.append("worker_stop")
                world._deaf = True
                # Deliberately no detach: the worker stays alive.
                return {"stopped": True}

            def runtime(self, account_id):
                # The recorded pid is this test process: alive.
                return {"pid": os.getpid(), "port": 8100,
                        "account_id": account_id}

        return _Supervisor()


def test_restart_does_not_spawn_a_twin_when_the_probe_times_out_on_a_live_worker(
        tmp_path):
    """2026-12-11: a probe read timed out on a worker that answers in
    3-11 s; the Host declared it stopped and spawned a twin on the
    still-held port. A silent probe is not a death: the pid/port signal
    must confirm the worker is gone before a replacement is spawned."""
    world = _SlowProbeWorld()
    host = _host(tmp_path, world,
                 port_owner=lambda port: os.getpid() if port == 8100
                 else None)
    host.run_once()  # baseline: healthy

    _write_command(tmp_path, action="restart")
    host.run_once()

    assert world.calls == ["worker_stop"], "no replacement was spawned"
    result = _results(tmp_path, "cmd-1")
    assert result["outcome"] == "failed"
    assert "could not be confirmed stopped" in result["detail"]
    assert world.attached is True, "the old worker is still running"


def test_stop_reports_failure_when_the_probe_times_out_on_a_live_worker(
        tmp_path):
    """The stop command returns the stop outcome directly: an unconfirmed
    stop is a failure, never a false "ok"."""
    world = _SlowProbeWorld()
    host = _host(tmp_path, world,
                 port_owner=lambda port: os.getpid() if port == 8100
                 else None)
    host.run_once()

    _write_command(tmp_path)
    host.run_once()

    assert world.calls == ["worker_stop"]
    result = _results(tmp_path, "cmd-1")
    assert result["outcome"] == "failed"
    assert "could not be confirmed" in result["detail"]
    assert world.attached is True, "the old worker is still running"


class _SlowAttachWorld(_World):
    """A worker that answers only after its attach grace expires: the
    first probes after start time out, then it comes up. A restart must
    be re-checked before it is judged failed (2026-12-11 04:36: a
    restart reported "failed" on a health-check timeout although it had
    succeeded)."""

    def __init__(self):
        super().__init__()
        self._deaf_polls = 0

    def probe(self, *args, **kwargs):
        if self._deaf_polls > 0:
            self._deaf_polls -= 1
            return None
        return dict(HEALTHY_PROBE) if self.attached else None

    def supervisor(self):
        world = self

        class _Supervisor:
            def start(self, account_id):
                world.calls.append("worker_start")
                world.attached = True
                # Deaf for exactly the attach grace's polls.
                world._deaf_polls = max(
                    1, int(ATTACH_GRACE_SECONDS // ATTACH_POLL_SECONDS))
                return {"pid": 777, "account_id": account_id}

            def stop(self, account_id, reason=""):
                world.calls.append("worker_stop")
                world.attached = False
                return {"stopped": True}

        return _Supervisor()


def test_restart_recovers_when_the_new_worker_attaches_late(tmp_path):
    world = _SlowAttachWorld()
    host = _host(tmp_path, world)
    host.run_once()  # baseline: healthy

    _write_command(tmp_path, action="restart")
    host.run_once()

    assert world.calls == ["worker_stop", "worker_start"]
    result = _results(tmp_path, "cmd-1")
    assert result["outcome"] == "ok"
    assert "slow attach confirmed on re-probe" in result["detail"]
