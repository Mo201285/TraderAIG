"""Review step 16 (C21/C22): Host restarts are visible; start_failed
keeps the probe's detail.

C21 -- a Host that starts after a dead predecessor announces the
restart on its first cycle (host_restart_detected event + "host" block
in the snapshot) instead of the death passing unrecorded.
C22 -- when a worker start fails after a transiently-unhealthy probe,
the start_failed event carries the probe's detail as well as the
start error, so the probe/start race reads as a race.
"""
from __future__ import annotations

import json
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, ".")

import operations.host as host_module
from accounts.supervisor import SupervisorError
from operations.host import HostSupervisor

ACCOUNT = {"account_id": "account-id", "login": "1234",
           "server": "Broker-Challenge", "status": "active"}
HEALTHY_PROBE = {"connected": True, "account_matches": True,
                 "trade_allowed": True,
                 "identity": {"venue_login": "1234",
                              "venue_server": "Broker-Challenge",
                              "trade_mode": 0},
                 "detail": "worker terminal is attached"}
DEAD_PID = 8248
LAST_CYCLE = 7
LAST_SEEN = 900.0
NOW = 1000.0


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
    def __init__(self, log, fail_exc=None):
        self._log = log
        self._fail_exc = fail_exc

    def start(self, account_id):
        self._log.append(f"start:{account_id}")
        if self._fail_exc is not None:
            raise self._fail_exc
        return {"pid": 777, "account_id": account_id}


def _settings():
    return SimpleNamespace(mt5=SimpleNamespace(login=1234,
                                               server="Broker-Challenge"))


def _host(tmp_path, *, probe, ensure, sup_log, clock=None, fail_exc=None,
          previous_host=None):
    # An empty managed list: the tests must not depend on the repo-root
    # competitions.json (its working-tree content lists live accounts).
    competitions = tmp_path / "competitions.json"
    competitions.write_text(json.dumps({"accounts": []}), encoding="utf-8")
    kwargs = {}
    if previous_host is not None:
        kwargs["previous_host"] = previous_host
    return HostSupervisor(
        settings=_settings(), accounts=_Accounts(), probe=probe,
        ensure=ensure, state_dir=tmp_path,
        competitions_file=competitions,
        supervisor_factory=lambda: _Supervisor(sup_log, fail_exc=fail_exc),
        disconnect=lambda: True, lock_owner=lambda: None,
        port_owner=lambda port: None,
        sleep=lambda s: None,
        clock=clock or (lambda: NOW), **kwargs)


def _write_lock(tmp_path, pid):
    (tmp_path / ".traderaig_host.lock").write_text(str(pid), encoding="utf-8")


def _write_state(tmp_path, cycle, generated_at):
    (tmp_path / "host_state.json").write_text(
        json.dumps({"cycle": cycle, "generated_at": generated_at}),
        encoding="utf-8")


def _kinds(snapshot):
    return [e["kind"] for e in snapshot["events"]]


def _detect(tmp_path, *, now=NOW):
    """Resolve detect_previous_host lazily: on pre-change code the name
    does not exist, so this returns None and the event-presence
    assertions below fail instead of the module failing to import --
    that is the fail-before proof (git stash -u)."""
    detect = getattr(host_module, "detect_previous_host", None)
    if detect is None:
        return None
    return detect(tmp_path, now=now)


# -- C21: the restart is visible ----------------------------------------


def test_first_run_reports_previous_host_death_once(tmp_path, monkeypatch):
    monkeypatch.setattr(host_module, "_pid_alive", lambda pid: False)
    _write_lock(tmp_path, DEAD_PID)
    _write_state(tmp_path, LAST_CYCLE, LAST_SEEN)
    assert _detect(tmp_path) == {
        "pid": DEAD_PID, "last_cycle": LAST_CYCLE,
        "last_seen": LAST_SEEN, "gap_seconds": NOW - LAST_SEEN}

    host = _host(tmp_path, probe=lambda *a, **k: None,
                 ensure=_Ensure(), sup_log=[])
    snapshot = host.run_once()

    assert snapshot["events"][0]["kind"] == "host_restart_detected"
    detail = snapshot["events"][0]["detail"]
    assert str(DEAD_PID) in detail
    assert str(LAST_CYCLE) in detail
    assert str(LAST_SEEN) in detail
    assert str(NOW - LAST_SEEN) in detail
    assert snapshot["host"] == {
        "pid": os.getpid(), "started_at": NOW,
        "previous_pid": DEAD_PID, "previous_last_cycle": LAST_CYCLE,
        "previous_last_seen": LAST_SEEN}
    from operations.host import read_published_state

    assert read_published_state(tmp_path)["host"]["previous_pid"] == DEAD_PID

    second = host.run_once()
    assert "host_restart_detected" not in _kinds(second), (
        "the restart is announced once, on the first cycle")
    assert second["host"]["previous_pid"] == DEAD_PID


def test_explicit_previous_host_record_is_announced(tmp_path, monkeypatch):
    # The entry-point wiring: main() reads the record BEFORE
    # acquire_host_lock() and hands it in.
    monkeypatch.setattr(host_module, "_pid_alive", lambda pid: False)
    record = {"pid": DEAD_PID, "last_cycle": LAST_CYCLE,
              "last_seen": LAST_SEEN, "gap_seconds": NOW - LAST_SEEN}
    host = _host(tmp_path, probe=lambda *a, **k: None,
                 ensure=_Ensure(), sup_log=[], previous_host=record)

    snapshot = host.run_once()

    assert snapshot["events"][0]["kind"] == "host_restart_detected"
    assert str(DEAD_PID) in snapshot["events"][0]["detail"]


def test_no_lock_file_means_no_restart_event(tmp_path, monkeypatch):
    monkeypatch.setattr(host_module, "_pid_alive", lambda pid: False)
    assert _detect(tmp_path) is None

    host = _host(tmp_path, probe=lambda *a, **k: dict(HEALTHY_PROBE),
                 ensure=_Ensure(), sup_log=[])
    snapshot = host.run_once()

    assert "host_restart_detected" not in _kinds(snapshot)
    assert snapshot["host"]["previous_pid"] is None
    assert snapshot["host"]["pid"] == os.getpid()
    assert snapshot["host"]["started_at"] == NOW


def test_live_predecessor_means_no_restart_event(tmp_path, monkeypatch):
    monkeypatch.setattr(host_module, "_pid_alive",
                        lambda pid: pid == 4242)
    _write_lock(tmp_path, 4242)
    _write_state(tmp_path, LAST_CYCLE, LAST_SEEN)
    assert _detect(tmp_path) is None

    host = _host(tmp_path, probe=lambda *a, **k: dict(HEALTHY_PROBE),
                 ensure=_Ensure(), sup_log=[])
    snapshot = host.run_once()

    assert "host_restart_detected" not in _kinds(snapshot)


def test_detect_previous_host_handles_garbage_and_missing_state(
        tmp_path, monkeypatch):
    monkeypatch.setattr(host_module, "_pid_alive", lambda pid: False)

    (tmp_path / ".traderaig_host.lock").write_text("not-a-pid",
                                                   encoding="utf-8")
    assert _detect(tmp_path) is None

    # A dead pid with no published state is still a restart; the
    # unknown fields stay None instead of breaking detection.
    _write_lock(tmp_path, DEAD_PID)
    assert _detect(tmp_path) == {
        "pid": DEAD_PID, "last_cycle": None,
        "last_seen": None, "gap_seconds": None}

    # String-typed cycle / timestamp coerce; the lock naming this
    # process's own pid is not a predecessor.
    _write_state(tmp_path, str(LAST_CYCLE), str(LAST_SEEN))
    assert _detect(tmp_path) == {
        "pid": DEAD_PID, "last_cycle": LAST_CYCLE,
        "last_seen": LAST_SEEN, "gap_seconds": NOW - LAST_SEEN}
    _write_lock(tmp_path, os.getpid())
    assert _detect(tmp_path) is None


# -- C22: start_failed keeps the probe's detail --------------------------


def test_start_failed_carries_probe_detail(tmp_path):
    probe = {"connected": False,
             "detail": "worker account read failed: timed out"}
    sup_log = []
    host = _host(tmp_path, probe=lambda *a, **k: dict(probe),
                 ensure=_Ensure(), sup_log=sup_log,
                 fail_exc=SupervisorError(
                     "already has a running engine (pid 5888, port 8100)"))

    snapshot = host.run_once()

    failed = [e for e in snapshot["events"] if e["kind"] == "start_failed"]
    assert len(failed) == 1
    detail = failed[0]["detail"]
    assert "already has a running engine (pid 5888, port 8100)" in detail
    assert "worker account read failed: timed out" in detail
    assert "(probe: worker account read failed: timed out)" in detail


def test_start_failed_without_probe_detail_has_no_probe_suffix(tmp_path):
    host = _host(tmp_path, probe=lambda *a, **k: None,
                 ensure=_Ensure(), sup_log=[],
                 fail_exc=SupervisorError(
                     "already has a running engine (pid 5888, port 8100)"))

    snapshot = host.run_once()

    failed = [e for e in snapshot["events"] if e["kind"] == "start_failed"]
    assert len(failed) == 1
    assert failed[0]["detail"] == (
        "start failed: already has a running engine (pid 5888, port 8100)")
