"""Admin-only users/accounts + ban/unban (owner directive 2026-12-20).

Only the allowlisted admin (proven session) may see users and their
accounts, ban a user from using the platform, or lift the ban. A ban
blocks sign-in, existing sessions and entitlements; it deletes nothing
and moves no account, clearance, consent or worker.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest
from starlette.testclient import TestClient

from governance.auth import auth as auth_svc
from governance.identity import IdentityService, SubscriptionPlan
import operations.api as api


@pytest.fixture()
def client(monkeypatch):
    orig = api.identity
    api.identity = IdentityService()
    monkeypatch.setenv("TRADERAIG_OPERATOR_EMAILS", "admin@test.local")
    with TestClient(api.app) as c:
        yield c
    api.identity = orig


def _user(email, plan=SubscriptionPlan.PRO, activate=True):
    user = api.identity.create_user(email, email.split("@")[0], plan)
    if activate:
        api.identity.activate_subscription(user.user_id, plan)
    return user


def _headers(user):
    return {"Authorization": f"Bearer {auth_svc.issue(user.user_id)[0]}"}


def test_only_admin_sees_users(client):
    admin = _user("admin@test.local")
    other = _user("other@test.local")
    assert client.get("/users").status_code in (401, 403)
    assert client.get("/users", headers=_headers(other)).status_code == 403
    assert client.get("/admin/users", headers=_headers(other)).status_code == 403
    rows = client.get("/users", headers=_headers(admin))
    assert rows.status_code == 200
    assert {r["email"] for r in rows.json()} == {
        "admin@test.local", "other@test.local"}
    admin_view = client.get("/admin/users", headers=_headers(admin))
    assert admin_view.status_code == 200
    assert admin_view.json()["admin_only"] is True
    assert all("accounts" in u for u in admin_view.json()["users"])


def test_admin_ban_blocks_login_session_and_entitlements(client):
    admin = _user("admin@test.local")
    other = _user("other@test.local")
    api.identity.set_password(other.user_id, "correct horse battery")
    assert api.identity.can(other.user_id, api.Entitlement.CAN_TRADE)

    # Non-admin cannot ban.
    assert client.post(f"/admin/users/{other.user_id}/ban",
                       headers=_headers(other),
                       json={"reason": "x"}).status_code == 403

    res = client.post(f"/admin/users/{other.user_id}/ban",
                      headers=_headers(admin), json={"reason": "abuse"})
    assert res.status_code == 200 and res.json()["banned"] is True
    assert res.json()["status"] == "suspended"
    assert not api.identity.can(other.user_id, api.Entitlement.CAN_TRADE)

    login = client.post("/auth/login", json={
        "email": "other@test.local", "password": "correct horse battery"})
    assert login.status_code == 403
    assert login.json()["detail"]["code"] == "account_banned"

    # A session issued before the ban no longer identifies the caller.
    assert client.get("/users/current/plan",
                      headers=_headers(other)).status_code in (403, 404)


def test_unban_restores_pre_ban_status(client):
    admin = _user("admin@test.local")
    other = _user("other@test.local")
    api.identity.set_password(other.user_id, "correct horse battery")
    client.post(f"/admin/users/{other.user_id}/ban",
                headers=_headers(admin), json={"reason": "abuse"})
    res = client.post(f"/admin/users/{other.user_id}/unban",
                      headers=_headers(admin))
    assert res.status_code == 200 and res.json()["banned"] is False
    assert res.json()["status"] == "active"
    assert api.identity.can(other.user_id, api.Entitlement.CAN_TRADE)
    login = client.post("/auth/login", json={
        "email": "other@test.local", "password": "correct horse battery"})
    assert login.status_code == 200


def test_admin_cannot_ban_self_or_another_admin(client, monkeypatch):
    admin = _user("admin@test.local")
    second = _user("second@test.local")
    monkeypatch.setenv("TRADERAIG_OPERATOR_EMAILS",
                       "admin@test.local,second@test.local")
    assert client.post(f"/admin/users/{admin.user_id}/ban",
                       headers=_headers(admin), json={}).status_code == 409
    assert client.post(f"/admin/users/{second.user_id}/ban",
                       headers=_headers(admin), json={}).status_code == 409
    assert client.post("/admin/users/nope/ban",
                       headers=_headers(admin), json={}).status_code == 404


def test_ban_unban_idempotent_and_audited(client):
    admin = _user("admin@test.local")
    other = _user("other@test.local", activate=False)
    for _ in range(2):
        assert client.post(f"/admin/users/{other.user_id}/ban",
                           headers=_headers(admin),
                           json={"reason": "r"}).status_code == 200
    for _ in range(2):
        res = client.post(f"/admin/users/{other.user_id}/unban",
                          headers=_headers(admin))
        assert res.status_code == 200
    # Pre-ban status was pending; unban must not invent an active plan.
    assert res.json()["status"] == "pending"
    actions = [e.action for e in api.identity._audit]
    assert "user.ban" in actions and "user.unban" in actions


def test_ban_requires_written_reason(client):
    admin = _user("admin@test.local")
    other = _user("other@test.local")
    res = client.post(f"/admin/users/{other.user_id}/ban",
                      headers=_headers(admin), json={})
    assert res.status_code == 400
    assert res.json()["detail"]["code"] == \
        "missing_requirement:ban_reason_required"
    assert not api.identity.get_user(other.user_id).banned


def test_governance_alerts_missing_requirements_and_violations(client):
    from operations import governance_alerts

    governance_alerts.reset_throttle_for_tests()
    admin = _user("admin@test.local")
    other = _user("other@test.local", activate=False)
    # Non-admin reaching for the user list is a recorded violation.
    assert client.get("/users", headers=_headers(other)).status_code == 403
    assert client.get("/admin/governance-alerts",
                      headers=_headers(other)).status_code == 403
    res = client.get("/admin/governance-alerts", headers=_headers(admin))
    assert res.status_code == 200
    body = res.json()
    assert body["live_effect"] == "none" and body["admin_only"] is True
    codes = {a["code"] for a in body["missing_requirements"]}
    assert "user_subscription_pending" in codes
    assert "admin_allowlist_empty" not in codes
    violation_codes = {v["code"] for v in body["recent_violations"]}
    assert "non_admin_list_users" in violation_codes
    # No email or login leaks into alerts.
    assert "other@test.local" not in str(body)


def test_missing_requirements_names_empty_admin_allowlist():
    from operations.governance_alerts import missing_requirements

    alerts = missing_requirements([], [{"owner_user_id": ""}], set())
    codes = {a["code"] for a in alerts}
    assert codes == {"admin_allowlist_empty", "account_without_owner"}
    assert all(a["live_effect"] == "none" for a in alerts)
    assert all(a["is_authorisation"] is False for a in alerts)


def test_violation_alerts_are_throttled():
    from operations import governance_alerts

    governance_alerts.reset_throttle_for_tests()
    sent = []
    kwargs = dict(actor_id="actor123", target_id="target123",
                  sender=lambda *a: sent.append(a), now=1000.0)
    assert governance_alerts.record_violation("x", **kwargs) is True
    assert governance_alerts.record_violation("x", **kwargs) is False
    assert len(sent) == 1
