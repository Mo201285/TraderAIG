"""LiveEngine start verification measures the rail that owns the session.

When a worker is recorded for the engine's account, the worker holds the
MT5 session: start-time consent proof must verify the *worker's* session
identity, and the initial account proof must be the worker's account read
plus a reconciliation recorded through it. The backend adapter is the rail
only when no worker is recorded, and a recorded worker that cannot prove
itself refuses the start -- it never reroutes the proof to the local
adapter.
"""
from __future__ import annotations

import sys
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, ".")

import operations.worker_reconciliation as wr  # noqa: E402
from accounts.live_authorization import LiveAuthorizationError  # noqa: E402
from core.state import AccountState, CanonicalState, state  # noqa: E402
from operations.live_engine import LiveEngine  # noqa: E402

WORKER_IDENTITY = {"venue_login": "1234", "venue_server": "Broker-Challenge",
                   "trade_mode": 1, "terminal_company": "Broker"}
BACKEND_IDENTITY = {"venue_login": "1234", "venue_server": "Broker-Challenge",
                    "trade_mode": 0, "terminal_company": "BackendTerminal"}


@pytest.fixture(autouse=True)
def _reset_canonical_state():
    state.__dict__.clear()
    state.__dict__.update(CanonicalState().__dict__)
    yield
    state.__dict__.clear()
    state.__dict__.update(CanonicalState().__dict__)


class _Adapter:
    """A backend adapter whose own terminal view differs from the worker's."""

    def __init__(self):
        self.connected = False
        self.fetch_candles = MagicMock(return_value=[])
        self.sync_account_calls = 0
        self.live_identity_calls = 0

    @property
    def available(self):
        return True

    def account_id(self):
        return "account-id"

    def live_identity(self):
        self.live_identity_calls += 1
        return dict(BACKEND_IDENTITY)

    def status(self):
        return {"last_error": "", "positions": [], "session_login": "1234"}

    def connect(self):
        self.connected = True
        return True

    def sync_account(self):
        self.sync_account_calls += 1
        account = AccountState(login=1234, server="Broker-Challenge",
                               balance=10000.0, equity=10000.0)
        state.set_account(account)
        return account

    def sync_positions(self):
        return []


def _engine(adapter=None):
    return LiveEngine(symbols=["XAUUSD"], adapter=adapter or _Adapter())


def _healthy_probe(account_id, *, login, server):
    assert account_id == "account-id"
    return {"connected": True, "account_matches": True,
            "trade_allowed": True, "identity": dict(WORKER_IDENTITY),
            "detail": "worker terminal is attached to the configured account"}


def _capture_session_status(monkeypatch, *, authorized=True):
    from accounts.live_authorization import account_live_authorizations

    seen = {}

    def _session_status(identity):
        seen["identity"] = identity
        return {"authorized": authorized,
                "account_id": "account-id" if authorized else "",
                "reason": "" if authorized else "no saved consent"}

    monkeypatch.setattr(
        account_live_authorizations, "session_status", _session_status)
    return seen


# -- consent proof -------------------------------------------------------------


def test_start_authorization_verifies_the_worker_identity(monkeypatch):
    adapter = _Adapter()
    engine = _engine(adapter)
    monkeypatch.setattr(wr, "probe_worker_session", _healthy_probe)
    seen = _capture_session_status(monkeypatch)

    engine._require_live_authorization()

    assert seen["identity"] == WORKER_IDENTITY
    assert adapter.live_identity_calls == 0, (
        "the backend adapter's identity must not grade the worker's session")


def test_start_authorization_refuses_when_the_worker_cannot_report(
        monkeypatch):
    engine = _engine()
    monkeypatch.setattr(
        wr, "probe_worker_session",
        lambda account_id, *, login, server: {
            "connected": False, "account_matches": False,
            "trade_allowed": False, "identity": None,
            "detail": "recorded worker is unusable: not routable"})
    _capture_session_status(monkeypatch)

    with pytest.raises(LiveAuthorizationError):
        engine._require_live_authorization()


def test_start_authorization_uses_the_adapter_when_no_worker_is_recorded(
        monkeypatch):
    adapter = _Adapter()
    engine = _engine(adapter)
    monkeypatch.setattr(
        wr, "probe_worker_session",
        lambda account_id, *, login, server: None)
    seen = _capture_session_status(monkeypatch)

    engine._require_live_authorization()

    assert seen["identity"] == BACKEND_IDENTITY
    assert adapter.live_identity_calls == 1


# -- initial account proof -------------------------------------------------------


def test_verify_account_for_start_records_a_worker_reconciliation(
        monkeypatch):
    adapter = _Adapter()
    engine = _engine(adapter)
    monkeypatch.setattr(wr, "probe_worker_session", _healthy_probe)
    captured = {}

    def _reconcile_once(account_id, **kwargs):
        captured["account_id"] = account_id
        captured.update(kwargs)
        return {"ok": True, "recorded": True,
                "remote_positions": 0, "local_positions": 0}

    monkeypatch.setattr(wr, "reconcile_once", _reconcile_once)

    engine._verify_account_for_start()

    assert captured["account_id"] == "account-id"
    assert captured["engine"] is engine._reconciliation
    assert adapter.sync_account_calls == 0, (
        "the local adapter must not be measured for a worker-owned account")


def test_verify_account_for_start_refuses_an_unproven_worker(monkeypatch):
    adapter = _Adapter()
    engine = _engine(adapter)
    monkeypatch.setattr(
        wr, "probe_worker_session",
        lambda account_id, *, login, server: {
            "connected": True, "account_matches": False,
            "trade_allowed": True, "identity": dict(WORKER_IDENTITY),
            "detail": "worker terminal is attached to a different "
                      "login/server"})

    with pytest.raises(RuntimeError, match="different login/server"):
        engine._verify_account_for_start()
    assert adapter.sync_account_calls == 0


def test_verify_account_for_start_uses_the_adapter_without_a_worker(
        monkeypatch):
    adapter = _Adapter()
    engine = _engine(adapter)
    monkeypatch.setattr(
        wr, "probe_worker_session",
        lambda account_id, *, login, server: None)

    engine._verify_account_for_start()

    assert adapter.sync_account_calls == 1


def test_live_start_refusal_error_says_could_not_be_verified():
    """The start-refusal error must read "could not be verified": the
    relayed text dropped the "not" (2026-12-11: the 1848210 engine's
    409 read "could be verified"). The paper path reaches the same
    policy proof without the live arming gate."""
    def _resolver(account_id):
        raise RuntimeError("MT5 account identity is unavailable")

    engine = LiveEngine(symbols=["XAUUSD"], adapter=_Adapter(), paper=True,
                        risk_policy_resolver=_resolver,
                        disconnect_on_stop=False)
    assert engine.start() is False
    errors = engine.status()["errors"]
    assert errors, "the refusal is recorded on the engine"
    assert "policy could not be verified" in errors[-1]
    assert "policy could be verified" not in errors[-1]
