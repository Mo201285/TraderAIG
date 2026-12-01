"""Bundle §5.7: revoking authorization stops the engine first.

The account/credential fakes mirror tests/test_live_authorization.py.
The engine is a fake registered in the per-account registry, so the
tests prove the exact-match rule: revoking one account never stops
another account's engine (``get_engine``, never the singleton
fallback ``resolve_live_engine``).
"""
from copy import deepcopy

import pytest

from accounts.live_authorization import (
    AccountLiveAuthorizationService,
    LiveAuthorizationError,
)


class _Accounts:
    def __init__(self):
        self.account = {
            "account_id": "acct-1",
            "owner_user_id": "owner-1",
            "venue": "mt5",
            "venue_login": "123456",
            "venue_server": "Broker-Demo",
            "status": "active",
        }
        self.authorization = {}

    def get(self, account_id):
        return deepcopy(self.account) if account_id == "acct-1" else None

    def get_by_identity(self, venue, login, server):
        if (venue == "mt5" and login == self.account["venue_login"]
                and server.casefold() == self.account["venue_server"].casefold()):
            return deepcopy(self.account)
        return None

    def get_live_authorization(self, account_id):
        if account_id != "acct-1":
            return None
        return deepcopy(self.authorization)

    def set_live_authorization(self, account_id, authorization):
        if account_id != "acct-1":
            return False
        self.authorization = deepcopy(authorization)
        return True


class _Credentials:
    def resolve_for_account(self, venue, account_id):
        assert venue == "mt5"
        assert account_id == "acct-1"
        return {"login": "123456", "password": "not-returned",
                "server": "Broker-Demo"}


def _service(monkeypatch):
    from accounts import live_authorization

    accounts = _Accounts()
    fingerprint = live_authorization._terminal_fingerprint(
        "123456", "Broker-Demo", "demo")
    monkeypatch.setattr(
        live_authorization,
        "verify_mt5_credentials",
        lambda *args, **kwargs: {
            "venue_login": "123456",
            "venue_server": "Broker-Demo",
            "account_environment": "demo",
            "terminal_identity": fingerprint,
        },
    )
    return accounts, AccountLiveAuthorizationService(
        accounts=accounts, credentials=_Credentials())


class _FakeEngine:
    """A registered live engine whose running state the test controls."""

    def __init__(self, account_id, running=True, stop_raises=False):
        self.account_id = account_id
        self._running = running
        self.stop_raises = stop_raises
        self.stops = []

    def status(self):
        return {"running": self._running}

    def stop(self, reason="", caller=""):
        self.stops.append({"reason": reason, "caller": caller})
        if self.stop_raises:
            raise RuntimeError("stop failed")
        self._running = False


@pytest.fixture()
def engines():
    """Register fake engines; restore the registry to import state after."""
    from operations.live_engine import (
        clear_engine_registry, live_engine, register_engine)

    def _register(account_id, running=True, stop_raises=False):
        engine = _FakeEngine(account_id, running=running,
                             stop_raises=stop_raises)
        register_engine(engine)
        return engine

    yield _register
    clear_engine_registry()
    register_engine(live_engine)


def test_revoke_stops_a_running_engine_first(monkeypatch, engines):
    """§4.5 proof: the engine is stopped before the record is cleared."""
    _, service = _service(monkeypatch)
    service.grant("acct-1", "owner-1")
    engine = engines("acct-1", running=True)

    revoked = service.revoke("acct-1", "owner-1")

    assert len(engine.stops) == 1
    assert engine.stops[0]["reason"] == "live authorization revoked"
    assert engine.status()["running"] is False
    assert revoked["authorized"] is False
    assert revoked["engine_stopped"] is True
    with pytest.raises(LiveAuthorizationError) as excinfo:
        service.require_for_account("acct-1", "owner-1")
    assert excinfo.value.code == "account_live_authorization_required"


def test_revoke_of_a_stopped_engine_does_not_stop_it(monkeypatch, engines):
    _, service = _service(monkeypatch)
    service.grant("acct-1", "owner-1")
    engine = engines("acct-1", running=False)

    revoked = service.revoke("acct-1", "owner-1")

    assert engine.stops == []
    assert revoked["authorized"] is False
    assert revoked["engine_stopped"] is False


def test_revoke_refuses_when_the_engine_cannot_be_stopped(
        monkeypatch, engines):
    """A failed stop refuses the revocation and leaves the record intact."""
    _, service = _service(monkeypatch)
    service.grant("acct-1", "owner-1")
    engines("acct-1", running=True, stop_raises=True)

    with pytest.raises(LiveAuthorizationError) as excinfo:
        service.revoke("acct-1", "owner-1")

    assert excinfo.value.code == "engine_stop_failed"
    assert excinfo.value.status_code == 409
    assert service.status("acct-1", owner_user_id="owner-1")["authorized"] is True
    service.require_for_account("acct-1", "owner-1")  # does not raise


def test_revoke_with_no_registered_engine_clears_the_record(monkeypatch):
    _, service = _service(monkeypatch)
    service.grant("acct-1", "owner-1")

    revoked = service.revoke("acct-1", "owner-1")

    assert revoked["authorized"] is False
    assert revoked["engine_stopped"] is False


def test_revoke_never_stops_another_accounts_engine(monkeypatch, engines):
    """Exact-match lookup: the singleton fallback must never be used."""
    _, service = _service(monkeypatch)
    service.grant("acct-1", "owner-1")
    other = engines("acct-2", running=True)

    revoked = service.revoke("acct-1", "owner-1")

    assert other.stops == []
    assert other.status()["running"] is True
    assert revoked["authorized"] is False
    assert revoked["engine_stopped"] is False


def test_configured_status_reports_the_consented_environment(monkeypatch):
    """The additive key the §5.6 launch gate reads."""
    _, service = _service(monkeypatch)
    service.grant("acct-1", "owner-1")

    status = service.configured_status(login="123456", server="Broker-Demo")

    assert status["authorized"] is True
    assert status["account_environment"] == "demo"
