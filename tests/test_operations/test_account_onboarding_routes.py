"""The account onboarding write routes (Phase F, F3).

`POST /accounts`, `PUT/GET /accounts/{id}/credentials`, `DELETE /accounts/{id}`,
asserted over the real app: registration records an owned account and declares
its connection, credentials go to the vault and never to a database row, a
partial submission is refused whole, and delete clears the vault before the row.

The failure these guard is the one the whole slice exists to prevent: a
credential reaching a `database` column, or a caller writing credentials to an
account it does not own.
"""

import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import core.secrets_vault as sv  # noqa: E402
from operations.api import app  # noqa: E402
from accounts.live_authorization import (  # noqa: E402
    verify_mt5_credentials as _verify_mt5_credentials,
)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models_accounts import (  # noqa: E402
    AccountConnectionRecord,
    AccountIdentityRecord,
    AccountRecord,
)

OPERATOR = "onboard-op-1"


@pytest.fixture()
def client():
    return TestClient(app)


@pytest.fixture()
def temp_vault(tmp_path, monkeypatch):
    test_vault = sv.SecretsVault(data_dir=tmp_path / "secrets")
    monkeypatch.setattr(sv, "vault", test_vault)
    monkeypatch.setattr("accounts.registry.vault", test_vault)
    monkeypatch.setattr(
        "accounts.live_authorization.verify_mt5_credentials",
        lambda account, credentials, **kwargs: {
            "venue_login": str(credentials["login"]),
            "venue_server": str(credentials["server"]),
            "account_environment": "contest",
            "terminal_identity": "verified-test-terminal",
        },
    )
    return test_vault


@pytest.fixture
def registry(monkeypatch):
    session = bind_test_session()
    for model in (AccountConnectionRecord, AccountIdentityRecord, AccountRecord):
        session.execute(delete(model))
    session.commit()
    monkeypatch.setattr("persistence.repositories_accounts.make_live_session",
                        lambda: session)
    return session


@pytest.fixture
def acting_as_operator(monkeypatch):
    """A named principal and an institutional operator, so writes are gated-pass.

    `_guard(API_ACCESS)` calls `identity.can(actor, ...)`, which reads the real
    in-memory user map -- so the operator is inserted into the identity service
    itself (a `User` with an ACTIVE institutional subscription), not monkeypatched
    behind it. `principal_user_id` is patched so `owner_scope()` resolves to it
    with no session, matching the enforcement-off posture the rest of the suite
    uses. Identity state is saved and restored so a sibling suite keeps clean.
    """
    import governance.identity as gov
    from governance.identity import (
        Subscription,
        SubscriptionPlan,
        SubscriptionStatus,
        User,
    )

    idents = gov.identity
    saved = (idents._users, idents._subscriptions, idents._audit)
    idents._users = {}
    idents._subscriptions = {}
    idents._audit = []

    user = User(user_id=OPERATOR, email=f"{OPERATOR}@x.co",
                display_name="Onboarding operator",
                plan=SubscriptionPlan.INSTITUTIONAL,
                subscription_status=SubscriptionStatus.ACTIVE)
    user.grant_plan_entitlements()
    idents._users[OPERATOR] = user
    # The registration gate reads the subscription record, not just the user's
    # status flag: a non-owner needs a live subscription to add an account.
    idents._subscriptions[OPERATOR] = Subscription(
        subscription_id=f"test-sub-{OPERATOR}",
        user_id=OPERATOR,
        plan=SubscriptionPlan.INSTITUTIONAL,
        status=SubscriptionStatus.ACTIVE,
        started_at=time.time(),
        expires_at=time.time() + 3600,
    )

    monkeypatch.setattr("operations.api.identity.principal_user_id",
                        lambda: OPERATOR)
    yield OPERATOR
    idents._users, idents._subscriptions, idents._audit = saved


def _register_mt5(client, login="TEST-ACCT-1", server="FTTrading-Server"):
    return client.post("/accounts", json={
        "venue": "mt5", "venue_login": login, "venue_server": server,
        "display_name": "Live challenge"})


def test_register_mt5_records_an_owned_account_and_its_connection(
        client, registry, acting_as_operator):
    r = _register_mt5(client)
    assert r.status_code == 200
    body = r.json()
    acct = body["account"]
    assert acct["owner_user_id"] == OPERATOR
    assert acct["venue"] == "mt5"
    assert body["credential_fields"] == ["login", "password", "server"]
    # The declared connection slot is a slot the vault accepts.
    conn = registry.execute(
        __import__("sqlalchemy").select(AccountConnectionRecord)).scalars().all()
    assert len(conn) == 1
    from core.secrets_vault import is_known_slot
    assert is_known_slot(conn[0].credential_slot) is True


def test_register_mt5_without_server_is_refused(client, registry,
                                                 acting_as_operator):
    r = client.post("/accounts", json={
        "venue": "mt5", "venue_login": "TEST-ACCT-1"})
    assert r.status_code == 400
    assert "venue_server" in r.json()["detail"]


def test_register_unknown_venue_is_refused(client, registry, acting_as_operator):
    r = client.post("/accounts", json={"venue": "nasdaq", "venue_login": "x"})
    assert r.status_code == 400


@pytest.mark.skipif(__import__("os").name != "nt",
                    reason="DPAPI backend requires Windows")
def test_credentials_go_to_the_vault_not_a_row(client, registry, temp_vault,
                                               acting_as_operator):
    acct = _register_mt5(client).json()["account"]
    r = client.put(f"/accounts/{acct['account_id']}/credentials", json={
        "login": "TEST-ACCT-1", "password": "s3cret-pw", "server": "FTTrading-Server"})
    assert r.status_code == 200
    assert r.json()["status"]["complete"] is True

    # Never echoed.
    assert "s3cret-pw" not in client.get(
        f"/accounts/{acct['account_id']}/credentials").text
    # And never in the account row.
    from sqlalchemy import select
    row = registry.execute(
        select(AccountRecord).where(
            AccountRecord.account_id == acct["account_id"])).scalars().first()
    assert "s3cret-pw" not in str(row.__dict__)
    # It IS decryptable from the vault for the executor.
    from accounts.registry import CredentialService
    values = CredentialService().resolve_for_account("mt5", acct["account_id"])
    assert values["password"] == "s3cret-pw"


def test_live_authorization_requires_explicit_consent(
        client, registry, acting_as_operator):
    account = _register_mt5(client).json()["account"]

    response = client.put(
        f"/accounts/{account['account_id']}/live-authorization",
        json={"consent": False},
    )

    assert response.status_code == 400
    assert "consent=true" in response.json()["detail"]
    from persistence.repositories_accounts import AccountRegistryRepository
    assert AccountRegistryRepository().get_live_authorization(
        account["account_id"]) == {}


def test_live_authorization_is_persisted_only_for_explicit_consent(
        client, registry, temp_vault, acting_as_operator):
    account = _register_mt5(client).json()["account"]
    credentials = {
        "login": "TEST-ACCT-1", "password": "pw",
        "server": "FTTrading-Server",
    }
    assert client.put(
        f"/accounts/{account['account_id']}/credentials",
        json=credentials,
    ).status_code == 200

    response = client.put(
        f"/accounts/{account['account_id']}/live-authorization",
        json={"consent": True},
    )

    assert response.status_code == 200
    assert response.json()["authorized"] is True
    assert response.json()["account_environment"] == "contest"
    assert "password" not in response.text


def test_partial_credentials_are_refused_whole(client, registry, temp_vault,
                                               acting_as_operator):
    acct = _register_mt5(client).json()["account"]
    r = client.put(f"/accounts/{acct['account_id']}/credentials",
                   json={"login": "TEST-ACCT-1", "password": "pw"})
    assert r.status_code == 400
    assert "server" in r.json()["detail"]
    # Nothing was written.
    assert temp_vault.exists(f"mt5.{acct['account_id']}.password") is False


def test_credentials_on_an_unowned_account_are_refused(client, registry,
                                                       temp_vault,
                                                       acting_as_operator):
    other = client.post("/accounts", json={
        "venue": "mt5", "venue_login": "THEIRS", "venue_server": "S"}).json()["account"]
    # Flip ownership by rewriting the row (simulating a second tenant's account).
    from sqlalchemy import update
    registry.execute(update(AccountRecord).where(
        AccountRecord.account_id == other["account_id"]
    ).values(owner_user_id="someone-else"))
    registry.commit()
    r = client.put(f"/accounts/{other['account_id']}/credentials",
                   json={"login": "x", "password": "y", "server": "z"})
    assert r.status_code == 403


@pytest.mark.skipif(__import__("os").name != "nt",
                    reason="DPAPI backend requires Windows")
def test_mt5_credentials_are_stored_unverified_when_probe_disabled(
        client, registry, temp_vault, acting_as_operator, monkeypatch):
    """Probe off by configuration: enrolment stores the credentials and
    says they are unverified, instead of deadlocking account setup with
    a 503. Verification is deferred, not waived: the grant (below) and
    the engine start still verify independently."""
    monkeypatch.delenv("TRADERAIG_MT5_PROBE", raising=False)
    account = _register_mt5(client).json()["account"]
    monkeypatch.setattr(
        "accounts.live_authorization.verify_mt5_credentials",
        _verify_mt5_credentials,
    )

    response = client.put(
        f"/accounts/{account['account_id']}/credentials",
        json={"login": "TEST-ACCT-1", "password": "pw",
              "server": "FTTrading-Server"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["verified"] is False
    assert body["verification"] == "stored_unverified_probe_disabled"
    assert body["status"]["complete"] is True
    assert temp_vault.exists(
        f"mt5.{account['account_id']}.password") is True


@pytest.mark.skipif(__import__("os").name != "nt",
                    reason="DPAPI backend requires Windows")
def test_mt5_credentials_are_not_stored_when_identity_probe_is_missing(
        client, registry, temp_vault, acting_as_operator, monkeypatch):
    """A configured-but-broken probe is a real fault, not a degraded
    mode: the store is still refused with 503 and nothing is written."""
    account = _register_mt5(client).json()["account"]
    monkeypatch.setattr(
        "accounts.live_authorization.verify_mt5_credentials",
        _verify_mt5_credentials,
    )

    class _MissingProbe:
        def verify(self, **kwargs):
            return SimpleNamespace(
                ok=False, probe_available=False, login="", server="",
                trade_mode=None, reason="mt5_probe_missing")

    monkeypatch.setattr("accounts.onboarding.MT5Probe", _MissingProbe)
    response = client.put(
        f"/accounts/{account['account_id']}/credentials",
        json={"login": "TEST-ACCT-1", "password": "pw",
              "server": "FTTrading-Server"},
    )

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == \
        "mt5_identity_probe_unavailable"
    assert temp_vault.exists(
        f"mt5.{account['account_id']}.password") is False


@pytest.mark.skipif(__import__("os").name != "nt",
                    reason="DPAPI backend requires Windows")
def test_live_authorization_grant_still_requires_the_probe(
        client, registry, temp_vault, acting_as_operator, monkeypatch):
    """The enrolment degraded mode must not leak into the grant: with
    the probe disabled, stored-unverified credentials cannot be granted
    live authorization."""
    account = _register_mt5(client).json()["account"]
    assert client.put(
        f"/accounts/{account['account_id']}/credentials",
        json={"login": "TEST-ACCT-1", "password": "pw",
              "server": "FTTrading-Server"},
    ).status_code == 200

    monkeypatch.delenv("TRADERAIG_MT5_PROBE", raising=False)
    monkeypatch.setattr(
        "accounts.live_authorization.verify_mt5_credentials",
        _verify_mt5_credentials,
    )
    response = client.put(
        f"/accounts/{account['account_id']}/live-authorization",
        json={"consent": True},
    )

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == \
        "mt5_identity_probe_disabled"
    from persistence.repositories_accounts import AccountRegistryRepository
    assert AccountRegistryRepository().get_live_authorization(
        account["account_id"]) == {}


@pytest.mark.skipif(__import__("os").name != "nt",
                    reason="DPAPI backend requires Windows")
def test_mt5_credentials_for_another_login_are_not_stored(
        client, registry, temp_vault, acting_as_operator, monkeypatch):
    account = _register_mt5(client).json()["account"]
    monkeypatch.setattr(
        "accounts.live_authorization.verify_mt5_credentials",
        _verify_mt5_credentials,
    )

    class _Probe:
        def verify(self, **kwargs):
            return SimpleNamespace(
                ok=True, probe_available=True, login="OTHER-LOGIN",
                server="FTTrading-Server", trade_mode=1, reason="",
            )

    monkeypatch.setattr("accounts.onboarding.MT5Probe", _Probe)
    response = client.put(
        f"/accounts/{account['account_id']}/credentials",
        json={"login": "TEST-ACCT-1", "password": "pw",
              "server": "FTTrading-Server"},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "mt5_identity_mismatch"
    assert temp_vault.exists(
        f"mt5.{account['account_id']}.password") is False


@pytest.mark.skipif(__import__("os").name != "nt",
                    reason="DPAPI backend requires Windows")
def test_delete_clears_credentials_then_the_row(client, registry, temp_vault,
                                                acting_as_operator):
    acct = _register_mt5(client).json()["account"]
    client.put(f"/accounts/{acct['account_id']}/credentials", json={
        "login": "TEST-ACCT-1", "password": "pw", "server": "FTTrading-Server"})
    r = client.delete(f"/accounts/{acct['account_id']}")
    assert r.status_code == 200
    assert r.json()["credentials_cleared"] == 3
    assert temp_vault.exists(f"mt5.{acct['account_id']}.password") is False
    # The row is gone.
    assert client.get(f"/accounts/{acct['account_id']}").status_code == 404
