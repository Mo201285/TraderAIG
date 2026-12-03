"""Owner-scoped account risk policy routes."""
from pathlib import Path
import sys

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from governance.identity import (  # noqa: E402
    SubscriptionPlan,
    SubscriptionStatus,
    User,
    identity,
)
from operations.api import app  # noqa: E402
from persistence.db import bind_test_session  # noqa: E402
from persistence.models_accounts import (  # noqa: E402
    AccountConnectionRecord,
    AccountIdentityRecord,
    AccountRecord,
)
from persistence.repositories_accounts import (  # noqa: E402
    AccountRegistryRepository,
)

OWNER = "risk-route-owner"
OTHER = "risk-route-other"


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def registry(monkeypatch):
    session = bind_test_session()
    for model in (AccountConnectionRecord, AccountIdentityRecord, AccountRecord):
        session.execute(delete(model))
    session.commit()
    monkeypatch.setattr("persistence.repositories_accounts.make_live_session",
                        lambda: session)
    return AccountRegistryRepository(session)


@pytest.fixture
def acting_as_owner(monkeypatch):
    saved = (identity._users, identity._subscriptions, identity._audit)
    identity._users = {}
    identity._subscriptions = {}
    identity._audit = []
    monkeypatch.setattr(identity, "_persist_audit", lambda _: None)
    user = User(
        user_id=OWNER,
        email=f"{OWNER}@test.local",
        display_name="Risk owner",
        plan=SubscriptionPlan.INSTITUTIONAL,
        subscription_status=SubscriptionStatus.ACTIVE,
    )
    user.grant_plan_entitlements()
    identity._users[OWNER] = user
    monkeypatch.setattr("operations.api.identity.principal_user_id",
                        lambda: OWNER)
    monkeypatch.setattr("accounts.isolation.enforced", lambda: False)
    yield
    identity._users, identity._subscriptions, identity._audit = saved


@pytest.fixture
def account(registry):
    return registry.register(venue="mt5", venue_login="RISK-ROUTE",
                             venue_server="S", owner_user_id=OWNER)


def test_owner_reads_and_updates_account_limits(client, account,
                                               acting_as_owner):
    account_id = account["account_id"]

    initial = client.get(f"/accounts/{account_id}/risk-policy")
    assert initial.status_code == 200
    assert initial.json()["source"] == "owner"

    updated = client.put(
        f"/accounts/{account_id}/risk-policy",
        json={"max_risk_per_trade": 0.004},
    )
    assert updated.status_code == 200
    assert updated.json()["policy"]["max_risk_per_trade"] == 0.004
    assert updated.json()["is_authorisation"] is False
    assert updated.json()["isolation"]["ownership_verified"] is True
    assert identity._audit[-1].action == "account.risk_policy.update"
    assert identity._audit[-1].account_id == account_id

    reset = client.delete(f"/accounts/{account_id}/risk-policy")
    assert reset.status_code == 200
    assert reset.json()["source"] == "owner"


def test_non_owner_cannot_read_or_change_account_limits(client, registry,
                                                        acting_as_owner):
    theirs = registry.register(venue="mt5", venue_login="RISK-OTHER",
                               venue_server="S", owner_user_id=OTHER)

    read = client.get(f"/accounts/{theirs['account_id']}/risk-policy")
    write = client.put(
        f"/accounts/{theirs['account_id']}/risk-policy",
        json={"max_risk_per_trade": 0.004},
    )

    assert read.status_code == 403
    assert write.status_code == 403


def test_account_policy_cannot_exceed_institutional_cap(client, account,
                                                        acting_as_owner):
    response = client.put(
        f"/accounts/{account['account_id']}/risk-policy",
        json={"max_risk_per_trade": 0.03},
    )

    assert response.status_code == 400
    assert response.json()["detail"]["code"] == \
        "risk_limit_cannot_be_loosened"


def test_risk_policy_mutation_requires_manage_risk_entitlement(
        client, account, acting_as_owner):
    identity._users[OWNER].entitlements.clear()

    response = client.put(
        f"/accounts/{account['account_id']}/risk-policy",
        json={"max_risk_per_trade": 0.004},
    )

    assert response.status_code == 403


def test_public_account_summary_does_not_expose_policy_storage(
        client, account, acting_as_owner):
    client.put(
        f"/accounts/{account['account_id']}/risk-policy",
        json={"max_risk_per_trade": 0.004},
    )

    response = client.get(f"/accounts/{account['account_id']}")

    assert response.status_code == 200
    assert "risk_policy_json" not in response.json()["account"]


def test_reset_preserves_one_position_guard_without_confirmation(
        client, account, acting_as_owner):
    account_id = account["account_id"]
    updated = client.put(
        f"/accounts/{account_id}/risk-policy",
        json={"one_position_only": True},
    )
    assert updated.status_code == 200
    assert updated.json()["policy"]["one_position_only"] is True

    reset = client.delete(f"/accounts/{account_id}/risk-policy")
    assert reset.status_code == 200
    assert reset.json()["policy"]["one_position_only"] is True
    assert reset.json()["override"] == {"one_position_only": True}
    assert reset.json()["one_position_only_dropped"] is False
    assert reset.json()["one_position_only_preserved"] is True
    assert not [e for e in identity._audit
               if e.action == "account.risk_policy.one_position_dropped"]


def test_reset_with_confirmation_drops_guard_and_audits(
        client, account, acting_as_owner):
    account_id = account["account_id"]
    client.put(
        f"/accounts/{account_id}/risk-policy",
        json={"one_position_only": True},
    )

    reset = client.delete(
        f"/accounts/{account_id}/risk-policy"
        "?confirm_drop_one_position_only=true")
    assert reset.status_code == 200
    assert reset.json()["policy"]["one_position_only"] is False
    assert reset.json()["override"] == {}
    assert reset.json()["one_position_only_dropped"] is True
    dropped = [e for e in identity._audit
               if e.action == "account.risk_policy.one_position_dropped"]
    assert len(dropped) == 1
    assert dropped[0].actor == OWNER
    assert dropped[0].account_id == account_id
    assert dropped[0].details == {"via": "risk-policy reset",
                                  "confirmed": True}
