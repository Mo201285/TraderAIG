"""The Host must never kill the live engine by restarting a live backend.

2026-11-24: two engine stops (#4, #5) were the Host's own phantom backend
restarts — a slow health probe read as "dead", a second backend was spawned
that could never bind :8000, and the rails it then ran stopped the live
engine via the paper start route. These tests pin the guards, plus the
bounded engine supervision that restarts a stopped engine on a green gate.
"""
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
        return dict(ACCOUNT)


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


def _settings():
    return SimpleNamespace(mt5=SimpleNamespace(login=1234,
                                               server="Broker-Challenge"))


def _host(tmp_path, *, ensure, engine_probe=None, engine_start=None,
          port_owner=None, clock=None):
    # Pin an empty managed list: `_trading_accounts()` now reads
    # `competitions.json`, and the real repo file lists enabled
    # accounts -- without this pin these tests would supervise (and
    # try to restart) those accounts' engines too. These tests pin
    # the configured account's supervision only; the managed-list
    # inclusion is pinned in test_per_account_engine_start.py.
    return HostSupervisor(
        settings=_settings(), accounts=_Accounts(),
        probe=lambda *a, **k: dict(HEALTHY_PROBE),
        ensure=ensure, state_dir=tmp_path,
        competitions_file=tmp_path / "competitions.json",
        supervisor_factory=_Supervisor,
        engine_probe=engine_probe,
        engine_start=engine_start,
        port_owner=port_owner if port_owner is not None
        else (lambda port: None),
        sleep=lambda s: None,
        clock=clock or (lambda: 1000.0))


def _engine_service(snapshot):
    for service in snapshot["services"]:
        if service.get("service") == "engine":
            return service
    return None


def _kinds(snapshot):
    return [e["kind"] for e in snapshot["events"]]


# -- the phantom-restart guards -------------------------------------------

def test_a_slow_first_probe_is_rechecked_not_restarted(tmp_path):
    ensure = _Ensure(healthy=[False, True])
    host = _host(tmp_path, ensure=ensure)

    snapshot = host.run_once()

    assert "start_backend" not in ensure.calls
    backend = snapshot["services"][1]
    assert backend["healthy"] is True
    assert "slow first probe" in backend["detail"]


def test_a_listening_but_silent_backend_is_held_not_restarted(tmp_path):
    ensure = _Ensure(healthy=False)
    host = _host(tmp_path, ensure=ensure, port_owner=lambda port: 4321)

    snapshot = host.run_once()

    assert "start_backend" not in ensure.calls
    assert "slow_backend" in _kinds(snapshot)
    backend = snapshot["services"][1]
    assert backend["healthy"] is False
    assert "owned by pid 4321" in backend["detail"]


def test_a_phantom_restart_never_runs_the_rails(tmp_path):
    owners = [None, 4321]

    class _PhantomEnsure(_Ensure):
        def start_backend(self):
            self.calls.append("start_backend")
            self._healthy = [True]
            return 9999

    ensure = _PhantomEnsure(healthy=False)
    host = _host(tmp_path, ensure=ensure,
                 port_owner=lambda port: owners.pop(0))

    snapshot = host.run_once()

    assert ensure.calls == ["healthy?", "healthy?", "start_backend",
                            "wait_healthy"]
    assert "start_phantom" in _kinds(snapshot)
    backend = snapshot["services"][1]
    assert backend["healthy"] is True
    assert "phantom" in backend["detail"]


def test_a_real_restart_still_runs_its_rails(tmp_path):
    owners = [None, 4321]
    ensure = _Ensure(healthy=False)
    host = _host(tmp_path, ensure=ensure,
                 port_owner=lambda port: owners.pop(0))

    snapshot = host.run_once()

    # No "paper" rail: the paper watch is manual-only since Dec 9, when
    # its auto-start let simulated fills leak into a live account's
    # positions (1556265). Start it explicitly via POST /paper/engine/start.
    assert ensure.calls == ["healthy?", "healthy?", "start_backend",
                            "wait_healthy", "rail", "cex"]
    backend = snapshot["services"][1]
    assert backend["healthy"] is True
    assert backend["action"] == "started pid=4321; healthy=True"


# -- engine supervision ----------------------------------------------------

def test_a_stopped_engine_is_restarted_on_a_green_gate(tmp_path):
    starts = []
    host = _host(
        tmp_path, ensure=_Ensure(),
        engine_probe=lambda: {"running": False, "would_start": True,
                              "last_stop": {"caller": "paper-start"}},
        engine_start=lambda account_id: starts.append(account_id) or True)

    snapshot = host.run_once()

    assert starts == ["account-id"]
    assert "engine_restart" in _kinds(snapshot)
    engine = _engine_service(snapshot)
    assert engine is not None
    assert engine["auto_restarts"] == 1


def test_a_stopped_engine_is_not_restarted_on_a_red_gate(tmp_path):
    starts = []
    host = _host(
        tmp_path, ensure=_Ensure(),
        engine_probe=lambda: {"running": False, "would_start": False,
                              "last_stop": None},
        engine_start=lambda account_id: starts.append(account_id) or True)

    snapshot = host.run_once()

    assert starts == []
    engine = _engine_service(snapshot)
    assert "not green" in engine["detail"]


def test_an_operator_stopped_engine_is_never_overridden(tmp_path):
    starts = []
    host = _host(
        tmp_path, ensure=_Ensure(),
        engine_probe=lambda: {"running": False, "would_start": True,
                              "last_stop": {"caller": "api:/mt5/engine/stop"}},
        engine_start=lambda account_id: starts.append(account_id) or True)

    host.run_once()

    assert starts == [], "an explicit operator stop is not the Host's to undo"


def test_engine_auto_restart_is_bounded_then_escalates(tmp_path):
    now = [1000.0]
    starts = []
    host = _host(
        tmp_path, ensure=_Ensure(),
        engine_probe=lambda: {"running": False, "would_start": True,
                              "last_stop": None},
        engine_start=lambda account_id: starts.append(account_id) or True,
        clock=lambda: now[0])

    for _ in range(3):
        host.run_once()
        now[0] += 200.0
    snapshot = host.run_once()

    assert len(starts) == 3, "three restarts per hour, then no more"
    engine = _engine_service(snapshot)
    assert engine["escalated"] is True
    assert engine["auto_restarts"] == 3
    assert "escalated" in _kinds(snapshot)


def test_a_refused_engine_start_names_the_reason_in_the_event(tmp_path):
    """A named backend refusal reaches the Host event.

    The Host used to throw the response body away, so a 403 and a
    timeout looked identical in the Host log ("refused by the backend").
    """

    class _RefusingEnsure(_Ensure):
        def http_post(self, url, payload):
            return 403, {"detail": {
                "reason": "not_owner",
                "detail": "this account is registered to another user",
                "caller_authenticated": False}}

    host = _host(
        tmp_path, ensure=_RefusingEnsure(),
        engine_probe=lambda: {"running": False, "would_start": True,
                              "last_stop": None})

    snapshot = host.run_once()

    failed = [event for event in snapshot["events"]
              if event["kind"] == "engine_restart_failed"]
    assert len(failed) == 1
    assert "refused by the backend" in failed[0]["detail"]
    assert "not_owner" in failed[0]["detail"]
    assert "this account is registered to another user" in failed[0]["detail"]
    assert "not_owner" in host._last_engine_start_refusal
