"""Declared MT5 verification state (entry unification step 2).

Pins: stored_unverified is persisted and badged from the row, blocks
live consent (grant, require, configured/session status) and worker
start (Host hold even with enabled hand-edited True), re-verification
through the probe flips it to verified and releases only the
verification hold, a disabled probe leaves it untouched, and legacy
rows with no declared state are not retroactively blocked.
"""
from __future__ import annotations

import json
from copy import deepcopy

import pytest

from accounts import verification as vs
from accounts.live_authorization import (
    AccountLiveAuthorizationService,
    LiveAuthorizationError,
)


class _Accounts:
    def __init__(self, verification=None):
        self.account = {
            "account_id": "acct-1",
            "owner_user_id": "owner-1",
            "venue": "mt5",
            "venue_login": "123456",
            "venue_server": "Broker-Demo",
            "status": "active",
            "verification": verification or {},
        }
        self.authorization = {}

    def get(self, account_id):
        return deepcopy(self.account) if account_id == "acct-1" else None

    def get_by_identity(self, venue, login, server):
        if (venue == "mt5" and login == self.account["venue_login"]
                and server.casefold()
                == self.account["venue_server"].casefold()):
            return deepcopy(self.account)
        return None

    def get_live_authorization(self, account_id):
        return deepcopy(self.authorization) if account_id == "acct-1" else None

    def set_live_authorization(self, account_id, authorization):
        if account_id != "acct-1":
            return False
        self.authorization = deepcopy(authorization)
        return True

    def set_verification(self, account_id, record):
        if account_id != "acct-1":
            return False
        self.account["verification"] = deepcopy(record)
        return True


class _Credentials:
    def resolve_for_account(self, venue, account_id):
        return {"login": "123456", "password": "not-returned",
                "server": "Broker-Demo"}


def _service(monkeypatch, verification=None, probe_error=None):
    from accounts import live_authorization

    accounts = _Accounts(verification)
    fingerprint = live_authorization._terminal_fingerprint(
        "123456", "Broker-Demo", "demo")

    def _verify(*args, **kwargs):
        if probe_error is not None:
            raise probe_error
        return {"venue_login": "123456", "venue_server": "Broker-Demo",
                "account_environment": "demo",
                "terminal_identity": fingerprint}

    monkeypatch.setattr(
        live_authorization, "verify_mt5_credentials", _verify)
    return accounts, AccountLiveAuthorizationService(
        accounts=accounts, credentials=_Credentials())


UNVERIFIED = {"status": "stored_unverified", "reason": "probe_disabled"}


def test_stored_unverified_blocks_grant_by_name(monkeypatch):
    _, service = _service(monkeypatch, UNVERIFIED)
    with pytest.raises(LiveAuthorizationError) as excinfo:
        service.grant("acct-1", "owner-1")
    assert excinfo.value.code == "account_stored_unverified"
    assert excinfo.value.status_code == 409


def test_stored_unverified_suspends_existing_consent(monkeypatch):
    accounts, service = _service(monkeypatch)
    service.grant("acct-1", "owner-1")
    assert service.status("acct-1")["authorized"] is True
    # Credentials rotated into the unverified state after the grant.
    accounts.account["verification"] = dict(UNVERIFIED)
    status = service.status("acct-1")
    assert status["authorized"] is False
    assert status["stored_unverified"] is True
    with pytest.raises(LiveAuthorizationError) as excinfo:
        service.require_for_account("acct-1", "owner-1")
    assert excinfo.value.code == "account_stored_unverified"
    assert service.configured_status(
        login="123456", server="Broker-Demo")["authorized"] is False
    assert service.session_status({
        "venue_login": "123456", "venue_server": "Broker-Demo",
        "trade_mode": 0})["authorized"] is False


def test_legacy_row_without_declared_state_is_not_blocked(monkeypatch):
    accounts, service = _service(monkeypatch, verification={})
    result = service.grant("acct-1", "owner-1")
    assert result["authorized"] is True
    # The grant's own probe check declares the state going forward.
    assert accounts.account["verification"]["status"] == "verified"


def test_reverify_flips_state_and_releases_managed_hold(
        monkeypatch, tmp_path):
    accounts, service = _service(monkeypatch, UNVERIFIED)
    managed = tmp_path / "competitions.json"
    managed.write_text(json.dumps({"version": 1, "accounts": [{
        "account_id": "acct-1", "login": "123456",
        "server": "Broker-Demo", "enabled": False,
        "verification": "stored_unverified",
        "symbols": ["BTCUSD"]}]}))
    monkeypatch.setattr(
        "accounts.mt5_registration.DEFAULT_COMPETITIONS_FILE", managed)
    result = service.reverify("acct-1", "owner-1")
    assert result["verification"]["status"] == "verified"
    assert result["persisted"] is True
    assert accounts.account["verification"]["status"] == "verified"
    entry = json.loads(managed.read_text())["accounts"][0]
    assert entry["verification"] == "verified"
    assert entry["enabled"] is True
    assert entry["symbols"] == ["BTCUSD"]  # fields preserved
    # Consent is now grantable (still its own separate step).
    assert service.grant("acct-1", "owner-1")["authorized"] is True


def test_reverify_with_probe_disabled_leaves_state(monkeypatch):
    accounts, service = _service(
        monkeypatch, UNVERIFIED,
        probe_error=LiveAuthorizationError(
            "mt5_identity_probe_disabled", "probe off", 503))
    with pytest.raises(LiveAuthorizationError) as excinfo:
        service.reverify("acct-1", "owner-1")
    assert excinfo.value.status_code == 503
    assert accounts.account["verification"]["status"] == "stored_unverified"


def test_operator_disable_survives_reverify(tmp_path):
    managed = tmp_path / "competitions.json"
    managed.write_text(json.dumps({"accounts": [{
        "account_id": "acct-1", "enabled": False,
        "verification": "verified"}]}))
    out = vs.update_managed_entry(
        "acct-1", "verified", competitions_file=managed)
    assert out == {"action": "updated", "enabled": False}


def test_host_holds_stored_unverified_worker_even_if_enabled():
    from operations.host import HostSupervisor as Host

    host = Host.__new__(Host)
    host._probe = lambda account_id, login, server: {
        "connected": False, "identity": None}
    from operations.host import _RecoveryBudget

    host._budget = _RecoveryBudget()
    state = host._ensure_worker(
        {"account_id": "acct-1", "login": "123456",
         "server": "Broker-Demo", "enabled": True,
         "verification": "stored_unverified"},
        now=1000.0, events=[])
    assert state["held"] is True
    assert state["held_by"] == "stored_unverified"
    assert state["desired"] is False


def test_repository_persists_and_exposes_verification(tmp_path):
    from persistence.db import bind_test_session
    from persistence.repositories_accounts import AccountRegistryRepository

    session = bind_test_session()
    repo = AccountRegistryRepository(session=session)
    account = repo.register(
        venue="mt5", venue_login="999001", venue_server="Broker-Demo",
        owner_user_id="owner-1")
    # Legacy default: no declared state, honestly empty.
    assert account["verification"]["status"] == ""
    assert repo.set_verification(
        account["account_id"],
        vs.stored_unverified_record(vs.REASON_PROBE_DISABLED)) is True
    row = repo.get(account["account_id"])
    assert row["verification"]["status"] == "stored_unverified"
    assert row["verification"]["reason"] == "probe_disabled"
    assert repo.get_verification(
        account["account_id"])["status"] == "stored_unverified"
    assert repo.set_verification(
        account["account_id"], vs.verified_record()) is True
    assert repo.get(
        account["account_id"])["verification"]["status"] == "verified"
