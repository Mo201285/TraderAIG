"""Worker-rail evidence: the launch gate and reconciliation measure the
session that actually trades.

The MT5 terminal session is owned by the per-account worker, not by the
backend process. These tests pin the contract that replaced backend-local
measurement:

* ``probe_worker_session`` reports the worker's session truth, returns
  ``None`` only when no worker is recorded, and fails closed (never
  silently "no worker") when a recorded worker cannot prove itself;
* ``reconcile_once`` records a verdict in the reconciliation engine only
  when the venue was actually read, comparing the worker's positions
  against the canonical snapshot scoped to the account;
* the launch gate's operational checks grade the worker rail when a
  worker is recorded, and the saved-consent check verifies the *worker's*
  session identity;
* the worker's account payload carries the live session identity the
  consent check needs (including the terminal environment).
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from execution.worker_client import WorkerError  # noqa: E402
from operations.launch import collect_mt5_runtime_checks  # noqa: E402
from operations.worker_reconciliation import (  # noqa: E402
    WorkerReconciliationLoop,
    probe_worker_session,
    reconcile_once,
)

IDENTITY = {"venue_login": "1234", "venue_server": "Broker-Challenge",
            "trade_mode": 1, "terminal_company": "Broker"}


def _account_payload(login="1234", server="Broker-Challenge", **overrides):
    payload = {
        "ok": True,
        "account_id": "account-id",
        "account": {"login": login, "server": server, "balance": 100.0},
        "trade_allowed": True,
        "identity": dict(IDENTITY),
    }
    payload.update(overrides)
    return payload


class _Client:
    def __init__(self, account=None, positions=None, error=None):
        self._account = _account_payload() if account is None else account
        self._positions = (
            {"ok": True, "account_id": "account-id", "positions": []}
            if positions is None else positions)
        self._error = error

    def account(self):
        if self._error is not None:
            raise self._error
        return self._account

    def positions(self):
        if self._error is not None:
            raise self._error
        return self._positions


# -- probe -------------------------------------------------------------------


def test_probe_returns_none_when_no_worker_is_recorded():
    assert probe_worker_session(
        "account-id", login="1234", server="Broker-Challenge",
        client_factory=lambda account_id: None) is None


def test_probe_reports_the_worker_session_truth():
    result = probe_worker_session(
        "account-id", login="1234", server="Broker-Challenge",
        client_factory=lambda account_id: _Client())
    assert result["connected"] is True
    assert result["account_matches"] is True
    assert result["trade_allowed"] is True
    assert result["identity"] == IDENTITY


def test_probe_names_a_terminal_on_a_different_account():
    client = _Client(account=_account_payload(login="9999"))
    result = probe_worker_session(
        "account-id", login="1234", server="Broker-Challenge",
        client_factory=lambda account_id: client)
    assert result["connected"] is True
    assert result["account_matches"] is False
    assert "different login/server" in result["detail"]


def test_probe_fails_closed_when_the_worker_is_unusable():
    def factory(account_id):
        raise WorkerError("worker for account-id is not routable")

    result = probe_worker_session(
        "account-id", login="1234", server="Broker-Challenge",
        client_factory=factory)
    assert result is not None, "a recorded worker must never read as no worker"
    assert result["connected"] is False
    assert "unusable" in result["detail"]


def test_probe_fails_closed_when_the_worker_reports_no_terminal():
    client = _Client(account={"ok": False, "error": "no terminal attached"})
    result = probe_worker_session(
        "account-id", login="1234", server="Broker-Challenge",
        client_factory=lambda account_id: client)
    assert result["connected"] is False
    assert "no terminal attached" in result["detail"]


# -- reconcile_once ------------------------------------------------------------


class _Engine:
    def __init__(self):
        self.calls = []

    def verify(self, remote, baseline=None):
        self.calls.append((remote, baseline))
        return True


class _Position:
    def __init__(self, position_id, account_id="", venue="mt5"):
        self.position_id = position_id
        self.account_id = account_id
        self.venue = venue

    def as_dict(self):
        return {"position_id": self.position_id, "volume": 0.1,
                "entry_price": 100.0}


def _state(positions):
    return SimpleNamespace(open_positions=lambda: list(positions))


def test_reconcile_once_records_a_real_comparison():
    engine = _Engine()
    mine = _Position("t-1", account_id="account-id")
    other = _Position("t-2", account_id="another-account")
    unscoped = _Position("t-3")
    remote = [{"position_id": "t-1", "volume": 0.1, "entry_price": 100.0}]
    client = _Client(positions={
        "ok": True, "account_id": "account-id", "positions": remote})

    result = reconcile_once(
        "account-id", login="1234", server="Broker-Challenge",
        client=client, engine=engine,
        state=_state([mine, other, unscoped]))

    assert result["ok"] is True and result["recorded"] is True
    assert len(engine.calls) == 1
    seen_remote, baseline = engine.calls[0]
    assert seen_remote == remote
    # The other account's position is not this terminal's to reconcile.
    assert set(baseline) == {"t-1", "t-3"}


def test_reconcile_once_ignores_simulated_positions():
    """Simulated desks sharing the canonical state (paper desk, market
    exercise) tag their positions venue="paper"/"" -- they can never exist
    at the venue, so counting them would record phantom missing_remote
    mismatches and poison the live-start freshness gate."""
    engine = _Engine()
    venue_pos = _Position("t-1", account_id="account-id")
    paper_pos = _Position("sim-1", account_id="account-id", venue="paper")
    untagged = _Position("sim-2", account_id="account-id", venue="")
    remote = [{"position_id": "t-1", "volume": 0.1, "entry_price": 100.0}]
    client = _Client(positions={
        "ok": True, "account_id": "account-id", "positions": remote})

    result = reconcile_once(
        "account-id", login="1234", server="Broker-Challenge",
        client=client, engine=engine,
        state=_state([venue_pos, paper_pos, untagged]))

    assert result["ok"] is True and result["recorded"] is True
    assert result["local_positions"] == 1
    _, baseline = engine.calls[0]
    assert set(baseline) == {"t-1"}


def test_reconcile_once_records_nothing_when_the_venue_cannot_be_read():
    engine = _Engine()
    client = _Client(error=WorkerError("worker unreachable"))
    result = reconcile_once(
        "account-id", client=client, engine=engine, state=_state([]))
    assert result["recorded"] is False
    assert engine.calls == [], "an unread venue is not a failed comparison"


def test_reconcile_once_refuses_a_worker_on_a_different_account():
    engine = _Engine()
    client = _Client(account=_account_payload(login="9999"))
    result = reconcile_once(
        "account-id", login="1234", server="Broker-Challenge",
        client=client, engine=engine, state=_state([]))
    assert result["recorded"] is False
    assert "different" in result["error"]
    assert engine.calls == []


def test_loop_cycle_resolves_the_configured_account_and_records():
    engine = _Engine()
    loop = WorkerReconciliationLoop(
        settings=SimpleNamespace(mt5=SimpleNamespace(
            login=1234, server="Broker-Challenge")),
        accounts=SimpleNamespace(get_by_identity=lambda *args: {
            "account_id": "account-id", "status": "active"}),
        client_factory=lambda account_id: _Client())
    import operations.worker_reconciliation as wr

    original = wr.reconcile_once
    try:
        wr.reconcile_once = lambda *a, **kw: original(*a, engine=engine,
                                                      state=_state([]), **kw)
        result = loop.cycle()
    finally:
        wr.reconcile_once = original
    assert result["recorded"] is True
    assert result["account_id"] == "account-id"
    assert loop.status()["cycles"] == 1


# -- the launch gate measures the worker rail ---------------------------------


@pytest.fixture(autouse=True)
def _consent_off(monkeypatch):
    monkeypatch.delenv("MT5_LIVE_TRADING", raising=False)


def _gate_checks(worker_probe, monkeypatch, *, session_authorized=True):
    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    from accounts.live_authorization import account_live_authorizations

    seen = {}

    def _session_status(identity):
        seen["identity"] = identity
        return {"authorized": session_authorized,
                "reason": "" if session_authorized else "no saved consent"}

    monkeypatch.setattr(
        account_live_authorizations, "configured_status",
        lambda **kwargs: {"authorized": True, "reason": ""})
    monkeypatch.setattr(
        account_live_authorizations, "session_status", _session_status)

    account = {"account_id": "account-id", "owner_user_id": "owner-id",
               "status": "active", "provider": "", "program": "",
               "binding_source": ""}
    settings = SimpleNamespace(mt5=SimpleNamespace(
        terminal_path="C:/MT5/terminal64.exe", login=1234,
        server="Broker-Challenge"))
    checks = collect_mt5_runtime_checks(
        settings=settings,
        engine=SimpleNamespace(_adapter=SimpleNamespace(
            status=lambda: {"connected": False, "trade_allowed": False})),
        accounts=SimpleNamespace(get_by_identity=lambda *args: account),
        identity_service=SimpleNamespace(
            get_user=lambda _: SimpleNamespace(risk_policy=SimpleNamespace(
                max_risk_per_trade=0.01, max_daily_loss=0.03,
                max_drawdown=0.1, max_open_positions=5,
                max_leverage=10, require_stop_loss=True)),
            can=lambda *_: True),
        challenge=SimpleNamespace(
            program_bindings=lambda: [], baseline_status=lambda _: {},
            policy_for=lambda *a, **kw: None),
        reconciliation=SimpleNamespace(summary=lambda recent: {
            "attempted": 1, "last_ok": True, "last_at": 950}),
        canonical_state=SimpleNamespace(get_account=lambda: SimpleNamespace(
            login=0, server="")),
        worker_probe=worker_probe,
        enforcement=True, eligible_strategies=["strategy-1"], now=1000)
    return {c["id"]: c for c in checks}, seen


def test_gate_grades_the_worker_rail_not_the_local_adapter(monkeypatch):
    def probe(account_id, *, login, server):
        assert (account_id, login, server) == (
            "account-id", "1234", "Broker-Challenge")
        return {"connected": True, "account_matches": True,
                "trade_allowed": True, "identity": dict(IDENTITY),
                "detail": "worker terminal is attached"}

    checks, seen = _gate_checks(probe, monkeypatch)
    # The local adapter is dead; the worker rail is what trades.
    assert checks["mt5_account_connected"]["ok"] is True
    assert "worker terminal" in checks["mt5_account_connected"]["detail"]
    assert checks["mt5_session_live_authorized"]["ok"] is True
    assert seen["identity"] == IDENTITY, (
        "the consent check must verify the worker's session identity")


def test_gate_fails_closed_when_the_recorded_worker_cannot_prove_itself(
        monkeypatch):
    def probe(account_id, *, login, server):
        return {"connected": False, "account_matches": False,
                "trade_allowed": False, "identity": None,
                "detail": "recorded worker is unusable: not routable"}

    checks, _ = _gate_checks(probe, monkeypatch)
    assert checks["mt5_account_connected"]["ok"] is False
    assert "unusable" in checks["mt5_account_connected"]["detail"]
    assert checks["mt5_session_live_authorized"]["ok"] is False


# -- the worker reports its session identity -----------------------------------


def test_worker_account_payload_carries_the_session_identity():
    from scripts import account_worker as aw

    class _Account:
        def as_dict(self):
            return {"login": 1234, "server": "Broker-Challenge"}

    class _Adapter:
        connected = True

        def sync_account(self):
            return _Account()

        def status(self):
            return {"trade_allowed": True}

        def live_identity(self):
            return dict(IDENTITY)

    worker = aw.WorkerState("account-id")
    worker._adapter = _Adapter()
    payload = worker.account()
    assert payload["ok"] is True
    assert payload["identity"] == IDENTITY
    assert payload["trade_allowed"] is True
