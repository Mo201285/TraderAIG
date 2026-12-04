"""Phase 4 tenant isolation: audit filtering, challenge scoping, veto partition.

Each test reproduces a confirmed gap on the live code and passes on the
patched code:
  * GET /audit returned the full unfiltered trail to any tenant (api.py:7680).
  * GET /challenge/programs returned every tenant's bindings
    (challenge/service.py:805-808, no owner filter).
  * /challenge/status, /headroom, /programs, /window answered about THE
    connected account with no owner check -- and /status with observe=True
    ADVANCES that account's baseline marks.
  * risk_vetoes had no owner column (persistence/models.py:69-81), so a
    tenant's state could only refuse to hydrate rather than filter.
The health flag stays False (engine surfaces are still process-wide); only
the prose and the lists change.
"""
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import operations.api as api  # noqa: E402
from governance.identity import (  # noqa: E402
    AuditEntry, IdentityService, SubscriptionPlan,
    identity as _global_identity)


@pytest.fixture()
def two_tenants(monkeypatch):
    """Two identities; the server names the first as principal.

    Same shape as test_owner_scope.two_tenants: fresh users in the global
    identity, IDENTITY_PRIMARY_EMAIL naming the principal, real session
    tokens for both tenants.
    """
    from governance.auth import auth as auth_svc

    svc = IdentityService()
    svc.rehydrate()
    principal = svc.create_user(email="iso-owner@institution.com",
                                display_name="Iso Owner",
                                plan=SubscriptionPlan.INSTITUTIONAL)
    svc.activate_subscription(principal.user_id, SubscriptionPlan.INSTITUTIONAL)
    other = svc.create_user(email="iso-peer@elsewhere.test",
                            display_name="Iso Peer",
                            plan=SubscriptionPlan.INSTITUTIONAL)
    svc.activate_subscription(other.user_id, SubscriptionPlan.INSTITUTIONAL)
    monkeypatch.setattr(_global_identity, "_users", svc._users)
    monkeypatch.setattr(_global_identity, "_subscriptions", svc._subscriptions)
    monkeypatch.setattr(_global_identity, "_audit", svc._audit)
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", "iso-owner@institution.com")

    def _token(user_id):
        issued = auth_svc.issue(user_id)
        return issued[0] if isinstance(issued, tuple) else issued

    owner_client = TestClient(
        api.app, headers={"Authorization": f"Bearer {_token(principal.user_id)}"})
    peer_client = TestClient(
        api.app, headers={"Authorization": f"Bearer {_token(other.user_id)}"})
    yield owner_client, peer_client, principal.user_id, other.user_id


class _FakeRegistry:
    """Stand-in for AccountRegistryRepository with canned rows."""

    def __init__(self, rows):
        self._rows = list(rows)

    def list_all(self):
        return [dict(r) for r in self._rows]

    def get(self, account_id):
        for row in self._rows:
            if str(row.get("account_id")) == str(account_id):
                return dict(row)
        return None


def _patch_registry(monkeypatch, rows):
    """Point every registry seam at the canned rows.

    Two seams exist: helpers import AccountRegistryRepository lazily from
    persistence.repositories_accounts at call time, while
    accounts.isolation bound the same name at ITS import time -- patching
    only the module attribute leaves the ownership check reading the real
    (order-dependent) test store. Patch both.

    Import both seam modules BEFORE patching either one: monkeypatch
    resolves a string target by importing the module, so patching
    accounts.isolation by string would import it for the first time
    while the repo module is already faked -- the isolation module
    would then bind the FAKE as its module-global, monkeypatch would
    record the fake as the seam's "original", and teardown would
    restore the fake to the isolation seam, leaking it into every
    later test (resolve_account() 404s "unknown account"). Patching
    via the module objects keeps both originals real.
    """
    import accounts.isolation as isolation_mod
    import persistence.repositories_accounts as repo_mod

    fake = lambda: _FakeRegistry(rows)  # noqa: E731
    monkeypatch.setattr(repo_mod, "AccountRegistryRepository", fake)
    monkeypatch.setattr(isolation_mod, "AccountRegistryRepository", fake)


def _seed_audit(principal, peer):
    _global_identity._audit[:] = [
        AuditEntry(entry_id="e1", timestamp=1.0, actor=principal,
                   action="user.did-own-thing", object_type="User",
                   object_id=principal, account_id=""),
        AuditEntry(entry_id="e2", timestamp=2.0, actor=peer,
                   action="user.did-peer-thing", object_type="User",
                   object_id=peer, account_id=""),
        AuditEntry(entry_id="e3", timestamp=3.0, actor=principal,
                   action="account.did-thing", object_type="Account",
                   object_id="peer-acct", account_id="peer-acct"),
        AuditEntry(entry_id="e4", timestamp=4.0, actor="api",
                   action="challenge.policy.registered",
                   object_type="ChallengePolicy", object_id="p1",
                   account_id=""),
    ]


def test_audit_is_filtered_to_the_callers_scope(two_tenants, monkeypatch):
    """A peer sees only its own rows; the principal still sees the trail."""
    owner_client, peer_client, principal, peer = two_tenants
    _seed_audit(principal, peer)
    rows = [{"account_id": "peer-acct", "owner_user_id": peer,
             "venue_login": "1705779", "venue_server": "FTTrading-Server"},
            {"account_id": "own-acct", "owner_user_id": principal,
             "venue_login": "1394844", "venue_server": "FTTrading-Server"}]
    _patch_registry(monkeypatch, rows)

    peer_rows = peer_client.get("/audit?limit=100").json()
    assert {r["entry_id"] for r in peer_rows} == {"e2", "e3"}, (
        "a peer must see only rows it acted on or rows about its own accounts")

    owner_rows = owner_client.get("/audit?limit=100").json()
    assert {r["entry_id"] for r in owner_rows} == {"e1", "e2", "e3", "e4"}, (
        "the deployment principal keeps the full governance trail")


def test_program_bindings_are_filtered_to_owned_accounts(two_tenants,
                                                         monkeypatch):
    """Bindings keyed by another tenant's login must not be listed."""
    _owner_client, _peer_client, principal, peer = two_tenants
    rows = [{"account_id": "peer-acct", "owner_user_id": peer,
             "venue_login": "1705779", "venue_server": "FTTrading-Server"},
            {"account_id": "own-acct", "owner_user_id": principal,
             "venue_login": "1394844", "venue_server": "FTTrading-Server"}]
    _patch_registry(monkeypatch, rows)
    bindings = [
        {"account_login": "1394844", "server": "FTTrading-Server",
         "provider": "For Traders", "program": "November Clash"},
        {"account_login": "1705779", "server": "FTTrading-Server",
         "provider": "For Traders", "program": "November Clash"},
        {"account_login": "9999999", "server": "FTTrading-Server",
         "provider": "For Traders", "program": "December Clash"},
    ]
    monkeypatch.setattr(api, "current_caller", lambda: peer)
    visible = api._visible_program_bindings(bindings)
    assert [b["account_login"] for b in visible] == ["1705779"], (
        "a peer sees only its own binding; unmapped logins are dropped, "
        "not leaked")
    monkeypatch.setattr(api, "current_caller", lambda: principal)
    assert len(api._visible_program_bindings(bindings)) == 3


def test_challenge_programs_route_filters_bindings(two_tenants, monkeypatch):
    """End to end: the route returns only the caller's bindings."""
    owner_client, peer_client, principal, peer = two_tenants
    rows = [{"account_id": "peer-acct", "owner_user_id": peer,
             "venue_login": "1705779", "venue_server": "FTTrading-Server"},
            {"account_id": "own-acct", "owner_user_id": principal,
             "venue_login": "1394844", "venue_server": "FTTrading-Server"}]
    _patch_registry(monkeypatch, rows)
    bindings = [
        {"account_login": "1394844", "server": "FTTrading-Server",
         "provider": "For Traders", "program": "November Clash"},
        {"account_login": "1705779", "server": "FTTrading-Server",
         "provider": "For Traders", "program": "November Clash"},
    ]
    from challenge.service import challenge_service as svc
    monkeypatch.setattr(svc, "program_bindings", lambda: [dict(b) for b in bindings])

    body = peer_client.get("/challenge/programs").json()
    assert [b["account_login"] for b in body["bindings"]] == ["1705779"]
    body = owner_client.get("/challenge/programs").json()
    assert len(body["bindings"]) == 2


def test_connected_account_guard(two_tenants, monkeypatch):
    """Unconnected passes; owned passes; another tenant's 403s; unknown 404s."""
    _owner_client, _peer_client, principal, peer = two_tenants
    rows = [{"account_id": "peer-acct", "owner_user_id": peer,
             "venue_login": "1705779", "venue_server": "FTTrading-Server"},
            {"account_id": "own-acct", "owner_user_id": principal,
             "venue_login": "1394844", "venue_server": "FTTrading-Server"}]
    _patch_registry(monkeypatch, rows)
    import challenge.live as live

    monkeypatch.setattr(live, "connected_account_id", lambda: "unconnected")
    monkeypatch.setattr(api, "current_caller", lambda: peer)
    api._guard_connected_account_owner()  # no terminal: no tenant data

    monkeypatch.setattr(live, "connected_account_id", lambda: "1705779")
    api._guard_connected_account_owner()  # the peer owns the connected account

    monkeypatch.setattr(live, "connected_account_id", lambda: "1394844")
    with pytest.raises(HTTPException) as exc:
        api._guard_connected_account_owner()
    assert exc.value.status_code == 403

    monkeypatch.setattr(live, "connected_account_id", lambda: "0000000")
    with pytest.raises(HTTPException) as exc:
        api._guard_connected_account_owner()
    assert exc.value.status_code == 404

    rows.append({"account_id": "peer-acct-2", "owner_user_id": peer,
                 "venue_login": "1705779", "venue_server": "Other-Server"})
    monkeypatch.setattr(live, "connected_account_id", lambda: "1705779")
    with pytest.raises(HTTPException) as exc:
        api._guard_connected_account_owner()
    assert exc.value.status_code == 403, (
        "a login registered on two accounts with different owners is "
        "ambiguous and must be refused, not guessed")


def _veto_engine():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from persistence.db import Base

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


def test_veto_repository_partitions_by_owner():
    """Save stamps the owner; list filters by it; unfiltered stays whole."""
    from persistence.repositories import RiskVetoRepository

    factory = _veto_engine()
    repo = RiskVetoRepository(factory())
    repo.save({"decision_id": "d1", "candidate_id": "c1", "kind": "vetoed",
               "reason": "operator veto", "checks": [],
               "recorded_at": 1.0, "owner_user_id": ""})
    repo.save({"decision_id": "d2", "candidate_id": "c2", "kind": "vetoed",
               "reason": "peer veto", "checks": [],
               "recorded_at": 2.0, "owner_user_id": "peer-id"})
    repo.save({"decision_id": "d3", "candidate_id": "c3", "kind": "vetoed",
               "reason": "peer veto 2", "checks": [],
               "recorded_at": 3.0, "owner_user_id": "peer-id"})

    assert [v["decision_id"] for v in repo.list()] == ["d1", "d2", "d3"]
    peer_rows = repo.list(owner_user_id="peer-id")
    assert [v["decision_id"] for v in peer_rows] == ["d2", "d3"]
    assert all(v["owner_user_id"] == "peer-id" for v in peer_rows)
    assert [v["decision_id"] for v in repo.list(owner_user_id="")] == ["d1"]


def test_hydrate_loads_only_own_vetoes(monkeypatch):
    """Each state hydrates its own rows; the default state keeps "" history."""
    import persistence.db as db
    from core.state import CanonicalState
    from persistence.repositories import RiskVetoRepository

    factory = _veto_engine()
    repo = RiskVetoRepository(factory())
    repo.save({"decision_id": "d1", "candidate_id": "c1", "kind": "vetoed",
               "reason": "operator veto", "checks": [],
               "recorded_at": 1.0, "owner_user_id": ""})
    repo.save({"decision_id": "d2", "candidate_id": "c2", "kind": "vetoed",
               "reason": "peer veto", "checks": [],
               "recorded_at": 2.0, "owner_user_id": "peer-id"})
    monkeypatch.setattr(db, "make_live_session", lambda: factory())
    monkeypatch.setattr(db, "persistence_enabled", lambda: True)

    peer_state = CanonicalState(owner_id="peer-id")
    assert peer_state.hydrate_risk_vetoes() == 1
    assert [v["decision_id"] for v in peer_state.risk.vetoes] == ["d2"]

    default_state = CanonicalState()
    assert default_state.hydrate_risk_vetoes() == 1
    assert [v["decision_id"] for v in default_state.risk.vetoes] == ["d1"]


def test_record_veto_stamps_the_recording_state_owner(monkeypatch):
    """A veto recorded by a tenant state carries that tenant's id."""
    import persistence.db as db
    from core.state import CanonicalState

    factory = _veto_engine()
    monkeypatch.setattr(db, "make_live_session", lambda: factory())
    monkeypatch.setattr(db, "persistence_enabled", lambda: True)

    peer_state = CanonicalState(owner_id="peer-id")
    peer_state.record_veto({"decision_id": "d9", "candidate_id": "c9",
                            "kind": "vetoed", "reason": "x", "checks": []})
    from persistence.repositories import RiskVetoRepository

    rows = RiskVetoRepository(factory()).list()
    assert len(rows) == 1
    assert rows[0]["owner_user_id"] == "peer-id"


def test_health_report_states_the_new_truth(two_tenants):
    """Flag stays False honestly; the lists now name what is enforced."""
    owner_client, _peer_client, _principal, _peer = two_tenants
    tenancy = owner_client.get("/system/health").json()["tenancy"]
    assert tenancy["data_isolated_per_user"] is False
    assert "risk_vetoes" in str(tenancy.get("canonical_state")), (
        "the report must still name the table while the flag is False")
    assert "`data_isolated_per_user` stays False" in tenancy.get("note", ""), (
        "the note must name the flag and its reason, backticks included")
    assert tenancy["account_scoped_surfaces_not_owner_checked"] == []
    enforced = "\n".join(tenancy["ownership_enforced_on"])
    assert "GET /audit" in enforced
    assert "GET /challenge/status" in enforced
    assert "/challenge/accounts/{account_id}/baseline" in enforced
    assert "POST /challenge/programs/bind" in enforced
    assert "GET /risk/vetoes" in enforced
