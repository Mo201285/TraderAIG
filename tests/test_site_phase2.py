import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from operations.site_phase2 import Phase2Store, mask_login

OWNER, OTHER = "owner-sub-1", "owner-sub-2"


def _register(store, owner=OWNER, **kw):
    args = {"alias": "حساب يناير", "platform": "mt5",
            "server": "FTTrading-Server", "login": "1556265",
            "secret": "never-store-this"}
    args.update(kw)
    return store.register(owner, **args)


def test_register_masks_login_and_grants_nothing():
    store = Phase2Store()
    status, payload = _register(store)
    assert status == 201
    account = payload["account"]
    assert account["login_masked"] == "••••6265"
    assert "1556265" not in str(payload)
    assert "never-store-this" not in str(payload)
    assert account["clearance"] == []
    assert account["live_consent"] == "not_granted"
    assert account["monitoring_only"] is True
    assert account["snapshot"] is None  # غير متاح, not zero


def test_owner_sees_only_own_accounts():
    store = Phase2Store()
    _register(store)
    _register(store, owner=OTHER, login="1848210", alias="حساب آخر")
    _, mine = store.list_mine(OWNER)
    _, theirs = store.list_mine(OTHER)
    assert mine["count"] == 1 and theirs["count"] == 1
    assert mine["accounts"][0]["alias"] == "حساب يناير"


def test_non_owner_gets_indistinguishable_404():
    store = Phase2Store()
    _, payload = _register(store)
    ref = payload["account"]["account_ref"]
    assert store.get_mine(OTHER, ref) == (404, {"detail": "not_found"})
    assert store.get_mine(OTHER, "no-such-ref") == (404, {"detail": "not_found"})
    assert store.delete_mine(OTHER, ref)[0] == 404
    assert store.get_mine(OWNER, ref)[0] == 200  # untouched


def test_anonymous_and_duplicate_and_invalid():
    store = Phase2Store()
    assert store.list_mine("")[0] == 404
    assert _register(store, owner="")[0] == 404
    assert _register(store)[0] == 201
    assert _register(store)[0] == 409
    assert _register(store, platform="ea")[0] == 422


def test_operator_counts_only_no_identifiers():
    store = Phase2Store()
    _register(store)
    assert store.operator_counts(is_operator=False)[0] == 404
    status, payload = store.operator_counts(is_operator=True)
    assert status == 200 and payload["total"] == 1
    assert "6265" not in str(payload) and OWNER not in str(payload)


def test_mask_login_short():
    assert mask_login("12") == "••••"


def _db_store():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from operations.site_phase2 import DbPhase2Store
    from persistence import models_site_phase2
    from persistence.db import Base
    # StaticPool: one shared in-memory DB across the TestClient thread.
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    Base.metadata.create_all(
        bind=engine,
        tables=[models_site_phase2.SitePhase2MonitoringAccount.__table__])
    return DbPhase2Store(sessionmaker(bind=engine))


def test_db_store_owner_scope_masking_and_no_grants():
    store = _db_store()
    status, payload = _register(store)
    assert status == 201
    account = payload["account"]
    assert account["login_masked"] == "••••6265"
    assert "1556265" not in str(payload)
    assert "never-store-this" not in str(payload)
    assert account["clearance"] == []
    assert account["live_consent"] == "not_granted"
    assert account["snapshot"] is None
    assert _register(store)[0] == 409  # duplicate fingerprint, same owner
    ref = account["account_ref"]
    assert store.get_mine(OTHER, ref) == (404, {"detail": "not_found"})
    assert store.list_mine(OTHER)[1]["count"] == 0
    assert store.delete_mine(OTHER, ref)[0] == 404
    assert store.get_mine(OWNER, ref)[0] == 200
    assert store.operator_counts(is_operator=False)[0] == 404
    status, counts = store.operator_counts(is_operator=True)
    assert status == 200 and counts["total"] == 1
    assert "6265" not in str(counts) and OWNER not in str(counts)
    assert store.delete_mine(OWNER, ref)[0] == 200
    assert store.list_mine(OWNER)[1]["count"] == 0


def test_my_accounts_routes_owner_only_404(monkeypatch):
    from fastapi.testclient import TestClient

    from governance import cognito_auth
    from operations import api as api_module

    store = _db_store()
    monkeypatch.setattr(api_module, "_SITE_PHASE2_STORE", store)

    class _Identity:
        def __init__(self, sub, operator=False):
            self.sub = sub
            self.operator_claim = operator

    def fake_verify(token):
        if token == "owner-token":
            return _Identity(OWNER)
        if token == "other-token":
            return _Identity(OTHER)
        if token == "operator-token":
            return _Identity(OWNER, operator=True)
        raise cognito_auth.CognitoAuthError("bad")

    monkeypatch.setattr(cognito_auth, "verify_id_token", fake_verify)
    client = TestClient(api_module.app)
    # No token / bad token / service token: indistinguishable 404.
    assert client.get("/my/accounts").status_code == 404
    assert client.get("/my/accounts", headers={
        "X-Cognito-Id-Token": "garbage"}).status_code == 404
    assert client.get("/my/accounts", headers={
        "X-Service-Token": "machine"}).status_code == 404
    created = client.post("/my/accounts", headers={
        "X-Cognito-Id-Token": "owner-token"}, json={
            "alias": "حساب يناير", "platform": "mt5",
            "server": "FTTrading-Server", "login": "1556265",
            "secret": "never-store-this"})
    assert created.status_code == 201
    assert created.headers["cache-control"] == "no-store"
    ref = created.json()["account"]["account_ref"]
    assert "1556265" not in created.text
    assert "never-store-this" not in created.text
    mine = client.get("/my/accounts", headers={
        "X-Cognito-Id-Token": "owner-token"})
    assert mine.json()["count"] == 1
    theirs = client.get("/my/accounts", headers={
        "X-Cognito-Id-Token": "other-token"})
    assert theirs.json()["count"] == 0
    assert client.get(f"/my/accounts/{ref}", headers={
        "X-Cognito-Id-Token": "other-token"}).status_code == 404
    assert client.delete(f"/my/accounts/{ref}", headers={
        "X-Cognito-Id-Token": "other-token"}).status_code == 404
    assert client.get("/my/accounts/operator-counts", headers={
        "X-Cognito-Id-Token": "owner-token"}).status_code == 404
    counts = client.get("/my/accounts/operator-counts", headers={
        "X-Cognito-Id-Token": "operator-token"})
    assert counts.status_code == 200 and counts.json()["total"] == 1
