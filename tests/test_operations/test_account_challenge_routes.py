"""Owner-scoped challenge management for registered MT5 accounts."""
from pathlib import Path
import sys

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from challenge.registry import PolicyRegistry  # noqa: E402
from challenge.service import ChallengeService  # noqa: E402
from governance.identity import (  # noqa: E402
    SubscriptionPlan,
    SubscriptionStatus,
    User,
    identity,
)
from governance.products import products  # noqa: E402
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

OWNER = "challenge-account-owner"
OTHER = "challenge-account-other"


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def registry(monkeypatch):
    session = bind_test_session()
    models = (AccountConnectionRecord, AccountIdentityRecord, AccountRecord)
    for model in models:
        session.execute(delete(model))
    session.commit()
    monkeypatch.setattr("persistence.repositories_accounts.make_live_session",
                        lambda: session)
    repo = AccountRegistryRepository(session)
    yield repo
    for model in models:
        session.execute(delete(model))
    session.commit()


@pytest.fixture
def acting_as_owner(monkeypatch):
    saved_users = identity._users
    saved_subscriptions = identity._subscriptions
    saved_audit = identity._audit
    saved_entitlements = products._entitlements
    identity._users = {}
    identity._subscriptions = {}
    identity._audit = []
    products._entitlements = {}
    user = User(
        user_id=OWNER,
        email=f"{OWNER}@test.local",
        display_name="Challenge owner",
        plan=SubscriptionPlan.INSTITUTIONAL,
        subscription_status=SubscriptionStatus.ACTIVE,
    )
    user.grant_plan_entitlements()
    identity._users[OWNER] = user
    products.grant(OWNER, "challenge_basic", charge_id="test", actor="test")
    monkeypatch.setattr("operations.api.identity.principal_user_id",
                        lambda: OWNER)
    monkeypatch.setattr("accounts.isolation.enforced", lambda: False)
    monkeypatch.setattr(
        "challenge.service.challenge_service",
        ChallengeService(PolicyRegistry(), store=None),
    )
    monkeypatch.setattr(identity, "_persist_audit", lambda _: None)
    yield
    identity._users = saved_users
    identity._subscriptions = saved_subscriptions
    identity._audit = saved_audit
    products._entitlements = saved_entitlements


@pytest.fixture
def account(registry):
    return registry.register(
        venue="mt5",
        venue_login="71001",
        venue_server="ChallengeServer",
        owner_user_id=OWNER,
    )


def test_account_challenge_read_is_owner_scoped(client, registry, account,
                                                acting_as_owner):
    response = client.get(f"/accounts/{account['account_id']}/challenge")

    assert response.status_code == 200
    body = response.json()
    assert body["account_login"] == "71001"
    assert body["binding"] is None
    assert body["baseline"]["origin"] == "none"
    assert body["execution_readiness"]["ready"] is False
    assert body["execution_readiness"]["status"] == "BLOCKED"
    blocker_codes = {
        blocker["code"]
        for blocker in body["execution_readiness"]["blockers"]
    }
    assert "challenge_binding_missing" in blocker_codes
    assert "challenge_baseline_not_gradeable" in blocker_codes
    assert "production_strategy_missing" in blocker_codes
    production_blocker = next(
        blocker for blocker in body["execution_readiness"]["blockers"]
        if blocker["code"] == "production_strategy_missing"
    )
    assert "enabled_binding_count" in production_blocker
    assert "paper_stage_count" in production_blocker
    assert body["isolation"]["ownership_verified"] is True

    theirs = registry.register(
        venue="mt5",
        venue_login="71002",
        venue_server="ChallengeServer",
        owner_user_id=OTHER,
    )
    assert client.get(
        f"/accounts/{theirs['account_id']}/challenge").status_code == 403


def test_binding_replacement_requires_explicit_reason_and_is_audited(
        client, account, acting_as_owner):
    account_id = account["account_id"]
    url = f"/accounts/{account_id}/challenge-binding"
    initial = {
        "provider": "For Traders",
        "program": "November Clash",
        "source": "Operator-confirmed enrollment",
    }

    bound = client.post(url, json=initial)
    assert bound.status_code == 200
    assert bound.json()["bound"] is True
    assert identity._audit[-1].action == "account.challenge_binding.bind"

    changed_source = client.post(url, json={
        **initial, "source": "Different enrollment evidence",
    })
    assert changed_source.status_code == 409
    assert changed_source.json()["detail"]["code"] == \
        "challenge_binding_confirmation_required"

    refused = client.post(url, json={
        **initial, "program": "Weekend Crypto Clash",
    })
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == \
        "challenge_binding_confirmation_required"

    replaced = client.post(url, json={
        **initial,
        "program": "Weekend Crypto Clash",
        "replace": True,
        "reason": "Enrollment record confirms the different event.",
    })
    assert replaced.status_code == 200
    assert replaced.json()["program"] == "Weekend Crypto Clash"
    assert identity._audit[-1].action == "account.challenge_binding.replace"


def test_binding_write_refuses_ambiguous_legacy_rows(client, account,
                                                     acting_as_owner):
    from challenge.service import challenge_service

    challenge_service._program_bindings = [
        {
            "account_login": account["venue_login"],
            "server": account["venue_server"],
            "provider": "For Traders",
            "program": "November Clash",
            "source": "legacy row one",
        },
        {
            "account_login": account["venue_login"],
            "server": account["venue_server"].lower(),
            "provider": "For Traders",
            "program": "November Clash",
            "source": "legacy row two",
        },
    ]

    response = client.post(
        f"/accounts/{account['account_id']}/challenge-binding",
        json={
            "provider": "For Traders",
            "program": "November Clash",
            "source": "Operator-confirmed enrollment",
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "challenge_binding_conflict"
    cleared = client.post(
        f"/accounts/{account['account_id']}/challenge-binding/unbind",
        json={"reason": "Remove duplicate legacy claims before rebinding."},
    )
    assert cleared.status_code == 200


def test_baseline_requires_unique_login_and_explicit_replacement(
        client, registry, account, acting_as_owner):
    account_id = account["account_id"]
    url = f"/accounts/{account_id}/challenge-baseline"
    declaration = {
        "start_equity": 100_000,
        "source": "Provider enrollment confirmation",
        "verified": True,
    }
    created = client.post(url, json=declaration)
    assert created.status_code == 200
    assert created.json()["gradeable"] is True
    assert identity._audit[-1].action == "account.challenge_baseline.declare"

    replacement = client.post(url, json={
        **declaration,
        "start_equity": 90_000,
    })
    assert replacement.status_code == 409
    assert replacement.json()["detail"]["code"] == \
        "challenge_baseline_confirmation_required"

    explicit = client.post(url, json={
        **declaration,
        "start_equity": 90_000,
        "replace_existing": True,
        "reason": "Corrected from the provider's account receipt.",
    })
    assert explicit.status_code == 200
    assert explicit.json()["start_equity"] == 90_000
    assert identity._audit[-1].action == "account.challenge_baseline.replace"

    registry.register(
        venue="mt5",
        venue_login=account["venue_login"],
        venue_server="AnotherServer",
        owner_user_id=OWNER,
    )
    ambiguous = client.post(url, json=declaration)
    assert ambiguous.status_code == 409
    assert ambiguous.json()["detail"]["code"] == \
        "challenge_baseline_login_ambiguous"


@pytest.mark.parametrize("amount", [True, False])
def test_baseline_rejects_boolean_amounts(client, account, acting_as_owner,
                                          amount):
    response = client.post(
        f"/accounts/{account['account_id']}/challenge-baseline",
        json={
            "start_equity": amount,
            "source": "Provider enrollment confirmation",
            "verified": True,
        },
    )

    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_challenge_baseline"


def test_binding_source_cannot_be_an_operator_unverified_choice(
        client, account, acting_as_owner):
    """A self-declared unverified source cannot become a governing binding.

    The binding is the per-account claim that decides which policy governs the
    account. A source carrying the dashboard's manual-choice marker says in so
    many words that it is not enrollment evidence, so it must not create a
    binding — the same invariant the policy-registration route enforces.
    """
    from challenge.service import challenge_service

    before = list(challenge_service._program_bindings)
    audit_len = len(identity._audit)  # the fixture's product grant is audited
    response = client.post(
        f"/accounts/{account['account_id']}/challenge-binding",
        json={
            "provider": "For Traders",
            "program": "November Clash",
            "source": "Operator manual choice [operator:unverified]",
        },
    )

    assert response.status_code == 400
    assert response.json()["detail"]["code"] == \
        "operator_unverified_binding_source"
    assert challenge_service._program_bindings == before
    assert len(identity._audit) == audit_len
