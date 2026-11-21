"""Owner-scoped strategy binding and decision-desk API routes."""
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
from persistence.models_trades import AccountStrategyBindingRecord  # noqa: E402
from persistence.repositories_accounts import (  # noqa: E402
    AccountRegistryRepository,
)

OWNER = "desk-route-owner"
OTHER = "desk-route-other"


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def account_registry(monkeypatch):
    session = bind_test_session()
    for model in (AccountConnectionRecord, AccountIdentityRecord,
                  AccountRecord, AccountStrategyBindingRecord):
        session.execute(delete(model))
    session.commit()
    monkeypatch.setattr("persistence.repositories_accounts.make_live_session",
                        lambda: session)
    monkeypatch.setattr("persistence.repositories_trades.make_live_session",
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
        display_name="Desk owner",
        plan=SubscriptionPlan.INSTITUTIONAL,
        subscription_status=SubscriptionStatus.ACTIVE,
    )
    user.grant_plan_entitlements()
    identity._users[OWNER] = user
    monkeypatch.setattr("operations.api.identity.principal_user_id",
                        lambda: OWNER)
    monkeypatch.setattr("accounts.isolation.enforced", lambda: False)
    yield user
    identity._users, identity._subscriptions, identity._audit = saved


@pytest.fixture
def account(account_registry):
    return account_registry.register(
        venue="mt5", venue_login="71001", venue_server="DeskServer",
        owner_user_id=OWNER)


def test_account_desk_auto_status_is_opt_in(client, monkeypatch):
    class _Recovery:
        def status(self):
            return {
                "enabled": False,
                "running": False,
                "cycles": 0,
                "accounts": [],
                "read_only": True,
                "is_authorisation": False,
                "trade_authority": "risk/governor.py",
            }

        def cycle(self):
            return self.status() | {"cycles": 1}

    monkeypatch.setattr("accounts.auto.account_desk_auto_recovery", _Recovery())
    status = client.get("/accounts/desk-auto/status")
    cycle = client.post("/accounts/desk-auto/cycle")
    assert status.status_code == 200
    assert status.json()["recovery"]["enabled"] is False
    assert status.json()["recovery"]["is_authorisation"] is False
    assert cycle.status_code == 200
    assert cycle.json()["recovery"]["cycles"] == 1


def test_binding_write_records_only_the_current_registry_version(
        client, account, account_registry, acting_as_owner, monkeypatch):
    from accounts import strategy_bindings

    strategy_id = "btc:validated:v1"
    monkeypatch.setattr(
        strategy_bindings, "registry_variant",
        lambda value: ({"strategy_id": strategy_id, "stage": "paper",
                        "instrument_type": "fx",
                        "variant_hash": "current-v1"}
                       if value == strategy_id else None))
    url = f"/accounts/{account['account_id']}/bindings/{strategy_id}"

    response = client.put(url, json={"variant_hash": "current-v1"})

    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 1
    assert body["bindings"][0]["status"] == "enabled"
    assert body["bindings"][0]["variant_hash"] == "current-v1"
    assert body["is_authorisation"] is False
    assert identity._audit[-1].action == "account.strategy_binding.enable"
    assert identity._audit[-1].account_id == account["account_id"]

    deleted = client.delete(f"{url}?variant_hash=current-v1")
    assert deleted.status_code == 200
    assert deleted.json()["count"] == 0
    assert identity._audit[-1].action == "account.strategy_binding.remove"


def test_binding_write_refuses_stale_variant(client, account,
                                             acting_as_owner, monkeypatch):
    from accounts import strategy_bindings

    strategy_id = "btc:validated:v1"
    monkeypatch.setattr(
        strategy_bindings, "registry_variant",
        lambda _: {"strategy_id": strategy_id, "stage": "paper",
                   "instrument_type": "fx",
                   "variant_hash": "current-v1"})

    response = client.put(
        f"/accounts/{account['account_id']}/bindings/{strategy_id}",
        json={"variant_hash": "stale-v0"},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "strategy_binding_refused"


def test_binding_write_is_owner_scoped(client, account_registry,
                                       acting_as_owner, monkeypatch):
    theirs = account_registry.register(
        venue="mt5", venue_login="71002", venue_server="DeskServer",
        owner_user_id=OTHER)
    response = client.put(
        f"/accounts/{theirs['account_id']}/bindings/strategy",
        json={"variant_hash": "v1"},
    )
    assert response.status_code == 403


def test_decision_desk_start_and_reads_are_owner_scoped(
        client, account, acting_as_owner, monkeypatch):
    calls = []

    class Manager:
        def status(self, account_id):
            return {"ok": True, "account_id": account_id, "status": "stopped",
                    "is_authorisation": False,
                    "trade_authority": "risk/governor.py"}

        def start(self, account_id, **kwargs):
            calls.append(("start", account_id, kwargs))
            return {"ok": True, "account_id": account_id, "running": True,
                    "symbols": kwargs["symbols"],
                    "timeframe": kwargs["timeframe"]}

        def stop(self, account_id):
            calls.append(("stop", account_id))
            return {"ok": True, "account_id": account_id, "status": "stopped"}

        def positions(self, account_id):
            return [{"account_id": account_id, "position_id": "p1"}]

        def opportunities(self, account_id, *, statuses=None):
            calls.append(("opportunities", account_id, statuses))
            return []

    manager = Manager()
    monkeypatch.setattr("operations.api._account_decision_desk_manager",
                        lambda: manager)
    base = f"/accounts/{account['account_id']}/decision-desk"

    status = client.get(base)
    assert status.status_code == 200
    assert status.json()["isolation"]["ownership_verified"] is True

    started = client.post(f"{base}/start",
                          json={"symbols": ["EURUSD"], "timeframe": "M15"})
    assert started.status_code == 200
    assert calls[0] == ("start", account["account_id"], {
        "symbols": ["EURUSD"], "timeframe": "M15", "interval": 30.0,
        "paper": False})

    positions = client.get(f"/accounts/{account['account_id']}/positions")
    assert positions.status_code == 200
    assert positions.json()["positions"][0]["account_id"] == account["account_id"]
    assert positions.json()["is_authorisation"] is False

    opportunities = client.get(
        f"/accounts/{account['account_id']}/opportunities?status=qualified")
    assert opportunities.status_code == 200
    assert calls[-1] == ("opportunities", account["account_id"], ["qualified"])

    stopped = client.post(f"{base}/stop")
    assert stopped.status_code == 200
    assert calls[-1] == ("stop", account["account_id"])


def test_decision_desk_start_rejects_unknown_fields(client, account,
                                                    acting_as_owner):
    response = client.post(
        f"/accounts/{account['account_id']}/decision-desk/start",
        json={"symbols": ["EURUSD"], "live": True},
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == \
        "unknown_decision_desk_fields"


def test_decision_desk_accepts_explicit_paper_mode(
        client, account, acting_as_owner, monkeypatch):
    calls = []

    class Manager:
        def start(self, account_id, **kwargs):
            calls.append((account_id, kwargs))
            return {"ok": True, "account_id": account_id,
                    "running": True, "paper": kwargs["paper"]}

    monkeypatch.setattr(
        "operations.api._account_decision_desk_manager",
        lambda: Manager(),
    )

    response = client.post(
        f"/accounts/{account['account_id']}/decision-desk/start",
        json={"symbols": ["EURUSD"], "paper": True},
    )

    assert response.status_code == 200
    assert calls[0][1]["paper"] is True
    assert response.json()["paper"] is True


def test_account_learning_is_owner_scoped_and_exposes_sync_status(
        client, account, acting_as_owner, monkeypatch):
    class Manager:
        def learning(self, account_id, *, owner_user_id, limit):
            assert account_id == account["account_id"]
            assert owner_user_id == OWNER
            assert limit == 25
            return {
                "account_id": account_id,
                "count": 1,
                "records": [{
                    "record_id": f"account:{account_id}:deal-1",
                    "metadata": {"account_id": account_id},
                }],
                "history_sync_error": None,
                "storage_enabled": True,
                "is_authorisation": False,
            }

    monkeypatch.setattr(
        "operations.api._account_decision_desk_manager", lambda: Manager())
    response = client.get(
        f"/accounts/{account['account_id']}/learning?limit=25")

    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 1
    assert body["records"][0]["metadata"]["account_id"] == account["account_id"]
    assert body["storage_enabled"] is True
    assert body["isolation"]["ownership_verified"] is True


def test_account_learning_refuses_another_owners_account(
        client, account_registry, acting_as_owner, monkeypatch):
    theirs = account_registry.register(
        venue="mt5", venue_login="71003", venue_server="DeskServer",
        owner_user_id=OTHER)
    called = []
    monkeypatch.setattr(
        "operations.api._account_decision_desk_manager",
        lambda: called.append(True))

    response = client.get(f"/accounts/{theirs['account_id']}/learning")

    assert response.status_code == 403
    assert called == []


@pytest.mark.parametrize("entitlement", ["can_trade", "multi_account"])
def test_decision_desk_start_requires_both_entitlements(
        client, account, acting_as_owner, monkeypatch, entitlement):
    from governance.identity import Entitlement

    acting_as_owner.entitlements.remove(Entitlement(entitlement))
    called = []
    monkeypatch.setattr(
        "operations.api._account_decision_desk_manager",
        lambda: called.append(True))

    response = client.post(
        f"/accounts/{account['account_id']}/decision-desk/start",
        json={"symbols": ["EURUSD"]},
    )

    assert response.status_code == 403
    assert called == []


def test_account_opportunity_approval_is_account_scoped_and_audited(
        client, account, acting_as_owner, monkeypatch, tmp_path):
    from decision.opportunity import (
        Opportunity,
        OpportunityBoard,
        OpportunityStatus,
    )

    board = OpportunityBoard(path=tmp_path / "opportunities.json")
    opportunity = Opportunity(
        opportunity_id="opp-account-a",
        symbol="EURUSD",
        direction="long",
        source="test",
        session_key="test-session",
        thesis_id=None,
        candidate_id=None,
        strategy_id="strategy-v1",
        strategy_stage="paper",
        entry=1.1,
        stop_loss=1.0,
        take_profit=1.3,
        size=0.1,
        risk_reward=2.0,
        confidence=0.8,
        priority=1,
        score=1.0,
        status=OpportunityStatus.QUALIFIED,
    )
    board.add(opportunity)
    monkeypatch.setenv("TRADERAIG_OPPORTUNITY_GATE", "1")

    class Manager:
        def opportunity_board(self, account_id):
            assert account_id == account["account_id"]
            return board

    monkeypatch.setattr("operations.api._account_decision_desk_manager",
                        lambda: Manager())
    response = client.post(
        f"/accounts/{account['account_id']}/opportunities/"
        "opp-account-a/approve")

    assert response.status_code == 200
    assert response.json()["status"] == "approved"
    assert response.json()["execute_pending"] is True
    assert response.json()["is_authorisation"] is False
    assert identity._audit[-1].action == "account.opportunity.approve"
    assert identity._audit[-1].account_id == account["account_id"]


def test_account_opportunity_rejection_requires_a_reason_and_closes_it(
        client, account, acting_as_owner, monkeypatch, tmp_path):
    from decision.opportunity import (
        Opportunity,
        OpportunityBoard,
        OpportunityStatus,
    )

    board = OpportunityBoard(path=tmp_path / "opportunities.json")
    opportunity = Opportunity(
        opportunity_id="opp-account-b",
        symbol="EURUSD",
        direction="long",
        source="test",
        session_key="test-session",
        thesis_id=None,
        candidate_id=None,
        strategy_id="strategy-v1",
        strategy_stage="paper",
        entry=1.1,
        stop_loss=1.0,
        take_profit=1.3,
        size=0.1,
        risk_reward=2.0,
        confidence=0.8,
        priority=1,
        score=1.0,
        status=OpportunityStatus.QUALIFIED,
    )
    board.add(opportunity)

    class Manager:
        def opportunity_board(self, account_id):
            assert account_id == account["account_id"]
            return board

    monkeypatch.setattr("operations.api._account_decision_desk_manager",
                        lambda: Manager())
    url = (f"/accounts/{account['account_id']}/opportunities/"
           "opp-account-b/reject")
    missing_reason = client.post(url, json={"reason": "  "})
    assert missing_reason.status_code == 400
    assert opportunity.status == OpportunityStatus.QUALIFIED

    response = client.post(url, json={"reason": "risk context changed"})

    assert response.status_code == 200
    assert response.json()["status"] == "rejected"
    assert response.json()["execute_pending"] is False
    assert response.json()["history"][-1]["note"] == "risk context changed"
    assert identity._audit[-1].action == "account.opportunity.reject"


def test_decision_desk_routes_appear_in_isolation_report(
        client, acting_as_owner):
    report = client.get("/accounts/isolation").json()
    routes = report["ownership_checked_on"]
    assert "GET /accounts/{account_id}/decision-desk" in routes
    assert "PUT /accounts/{account_id}/bindings/{strategy_id}" in routes
    assert ("POST /accounts/{account_id}/opportunities/"
            "{opportunity_id}/approve") in routes
