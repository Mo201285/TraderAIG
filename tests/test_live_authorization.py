from copy import deepcopy
from types import SimpleNamespace

from accounts.live_authorization import (
    AccountLiveAuthorizationService,
    LiveAuthorizationError,
    verify_mt5_credentials,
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


def test_grant_is_persisted_for_the_owned_identity_and_environment(monkeypatch):
    accounts, service = _service(monkeypatch)

    result = service.grant("acct-1", "owner-1")

    assert result["authorized"] is True
    assert result["account_environment"] == "demo"
    assert accounts.authorization["consent"] is True
    assert accounts.authorization["consented_by"] == "owner-1"
    assert "password" not in accounts.authorization


def test_session_authorization_matches_account_and_environment(monkeypatch):
    _, service = _service(monkeypatch)
    service.grant("acct-1", "owner-1")

    matching = service.session_status({
        "venue_login": "123456", "venue_server": "Broker-Demo",
        "trade_mode": 0,
    })
    wrong_environment = service.session_status({
        "venue_login": "123456", "venue_server": "Broker-Demo",
        "trade_mode": 2,
    })
    wrong_account = service.session_status({
        "venue_login": "654321", "venue_server": "Broker-Demo",
        "trade_mode": 0,
    })

    assert matching["authorized"] is True
    assert matching["account_id"] == "acct-1"
    assert wrong_environment["authorized"] is False
    assert wrong_account["authorized"] is False


def test_missing_consent_cannot_be_used_to_start_live_execution(monkeypatch):
    _, service = _service(monkeypatch)

    try:
        service.require_for_account("acct-1", "owner-1")
    except LiveAuthorizationError as exc:
        assert exc.code == "account_live_authorization_required"
    else:
        raise AssertionError("an unconsented account was allowed to start")


def test_revoking_consent_disables_the_account_immediately(monkeypatch):
    _, service = _service(monkeypatch)
    service.grant("acct-1", "owner-1")

    revoked = service.revoke("acct-1", "owner-1")

    assert revoked["authorized"] is False
    try:
        service.require_for_account("acct-1", "owner-1")
    except LiveAuthorizationError as exc:
        assert exc.code == "account_live_authorization_required"
    else:
        raise AssertionError("a revoked account remained authorized")


def test_live_authorization_cannot_be_granted_by_another_owner(monkeypatch):
    _, service = _service(monkeypatch)

    try:
        service.grant("acct-1", "other-owner")
    except LiveAuthorizationError as exc:
        assert exc.code == "account_owner_mismatch"
    else:
        raise AssertionError("a different owner granted live authorization")


def test_credential_probe_must_observe_login_and_server(monkeypatch):
    from accounts import onboarding

    class _Probe:
        def verify(self, **kwargs):
            return SimpleNamespace(
                ok=True, probe_available=True, login="", server="",
                trade_mode=1, reason="",
            )

    monkeypatch.setattr(onboarding, "MT5Probe", _Probe)

    try:
        verify_mt5_credentials(
            {"venue_login": "123456", "venue_server": "Broker-Demo"},
            {"login": "123456", "password": "secret",
             "server": "Broker-Demo"},
        )
    except LiveAuthorizationError as exc:
        assert exc.code == "mt5_identity_mismatch"
    else:
        raise AssertionError("unobserved MT5 identity was trusted")
