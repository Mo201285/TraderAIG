"""Orchestrated MT5 registration: POST /accounts/mt5/register.

Pins the properties that make the website form's single entry point
safe rather than merely convenient:

- the browser supplies login, password, competition type and window
  only; server, provider, program, policy version and size are
  derived server-side, and caller-supplied overrides are refused;
- monthly and Wednesday registrations resolve size and symbols from
  the server-side templates, never from browser numbers;
- a failing or mismatching MT5 identity probe fails closed (no
  credential store); a disabled probe stores unverified and says so;
- a re-POST is an update, not a duplicate: policy skipped when the
  version exists, binding replaced, ACTIVE skipped when already
  ACTIVE, one managed-list entry;
- the password never appears in a response or an audit row.

Service tests run against fakes (no database, no vault, no terminal).
Route tests run the real gates over a TestClient with the service
stubbed, proving the route enforces subscription + CAN_TRADE +
CAN_MANAGE_RISK + challenge_management before the service runs.
"""
from __future__ import annotations

import json
import time
import uuid

import pytest
from fastapi.testclient import TestClient

import operations.api as api_module
from accounts.live_authorization import LiveAuthorizationError
from accounts.mt5_registration import (
    policy_version_for,
    register_mt5_account,
)
from challenge.competition_policies import (
    build_wednesday_clash_policy,
    wednesday_size_for_event,
)
from challenge.policy import ChallengePolicy
from challenge.state_machine import ChallengeState
from persistence.db import bind_test_session

OPERATOR = "mt5-form-operator"
PASSWORD = "s3cret-pw-NEVER-LOG"
MONTHLY_FROM = "2026-12-01T12:00+00:00"
MONTHLY_UNTIL = "2026-12-31T21:00+00:00"
WEDNESDAY_FROM = "2026-12-02T14:00"
WEDNESDAY_UNTIL = "2026-12-03T14:00"


# -- fakes ---------------------------------------------------------------

class FakeMachine:
    def __init__(self, state: ChallengeState) -> None:
        self.state = state


class FakeChallenge:
    """In-memory stand-in for the challenge service."""

    def __init__(self, template: ChallengePolicy | None = None) -> None:
        self.policies: dict = {}
        self.bindings: list = []
        self.states: dict = {}
        self.template = template

    def resolve_ex(self, provider, program, *, server=None,
                   ignore_window=False, **_kwargs):
        from types import SimpleNamespace

        return SimpleNamespace(policy=self.template)

    def register_policy(self, policy: ChallengePolicy):
        key = (policy.provider, policy.program, policy.policy_version,
               policy.server)
        if key in self.policies:
            raise ValueError(
                f"version {policy.policy_version} of "
                f"{policy.provider}:{policy.program} is already registered; "
                "register a new version rather than replacing one")
        self.policies[key] = policy
        return {"registered": True, "key": policy.key,
                "policy_version": policy.policy_version,
                "is_fully_specified": policy.is_fully_specified,
                "is_fully_resolved": policy.is_fully_resolved,
                "missing_rules": policy.missing_rules()}

    def bind_program(self, login, *, provider, program, server="",
                     source=""):
        record = {"account_login": str(login), "server": str(server or ""),
                  "provider": provider, "program": program,
                  "source": source}
        self.bindings = [
            row for row in self.bindings
            if not (row["account_login"] == record["account_login"]
                    and row["server"].casefold()
                    == record["server"].casefold())]
        self.bindings.append(record)
        return {"bound": True, **record, "in_force": True}

    def unbind_program(self, login, server="") -> bool:
        before = len(self.bindings)
        self.bindings = [
            row for row in self.bindings
            if not (row["account_login"] == str(login)
                    and row["server"].casefold()
                    == str(server or "").casefold())]
        return len(self.bindings) < before

    def machine(self, account_id: str) -> FakeMachine:
        return FakeMachine(self.states.get(account_id,
                                           ChallengeState.ONBOARDING))

    def transition(self, account_id, target, *, reason, actor="system"):
        self.states[account_id] = target
        return {"applied": True, "state": target.value}


class FakeRepo:
    """In-memory stand-in for the account registry repository."""

    def __init__(self) -> None:
        self.rows: dict = {}
        self.risk: dict = {}

    def register(self, *, venue, venue_login, venue_server="",
                 owner_user_id, display_name="", venue_currency="USD",
                 provider="", program="", binding_source="",
                 provider_product_type="", tournament_template_id=""):
        key = (venue, venue_login, venue_server)
        row = self.rows.get(key)
        if row is None:
            row = {"account_id": uuid.uuid4().hex, "venue": venue,
                   "venue_login": venue_login,
                   "venue_server": venue_server,
                   "owner_user_id": owner_user_id,
                   "display_name": display_name,
                   "venue_currency": venue_currency,
                   "provider": provider, "program": program,
                   "binding_source": binding_source,
                   "provider_product_type": provider_product_type,
                   "tournament_template_id": tournament_template_id,
                   "status": "active"}
            self.rows[key] = row
            self.risk[row["account_id"]] = {}
        elif row["owner_user_id"] != owner_user_id:
            raise PermissionError(
                f"account {venue_login}@{venue_server or venue} is already "
                "owned by another user")
        else:
            row.update({"display_name": display_name,
                        "provider": provider, "program": program,
                        "binding_source": binding_source})
        return dict(row)

    def get_by_identity(self, venue, venue_login, venue_server=""):
        row = self.rows.get(
            (venue, venue_login, str(venue_server or "")))
        return dict(row) if row is not None else None

    def get(self, account_id):
        for row in self.rows.values():
            if row["account_id"] == account_id:
                return dict(row)
        return None

    def update_pending_server(self, account_id, server) -> bool:
        server = str(server or "").strip()
        if not server:
            return False
        for row in self.rows.values():
            if row["account_id"] == account_id:
                if str(row["venue_server"] or "").strip():
                    return False
                row["venue_server"] = server
                # The identity key moves with the server.
                old = (row["venue"], row["venue_login"], "")
                self.rows.pop(old, None)
                self.rows[(row["venue"], row["venue_login"], server)] = row
                return True
        return False

    def get_risk_policy(self, account_id):
        for row in self.rows.values():
            if row["account_id"] == account_id:
                return dict(self.risk.get(account_id, {}))
        return None

    def set_risk_policy(self, account_id, policy) -> bool:
        if self.get(account_id) is None:
            return False
        self.risk[account_id] = dict(policy)
        return True

    def set_verification(self, account_id, record) -> bool:
        for row in self.rows.values():
            if row["account_id"] == account_id:
                row["verification"] = dict(record)
                return True
        return False

    def get_verification(self, account_id):
        row = self.get(account_id)
        return dict(row.get("verification") or {}) if row else None


class FakeCreds:
    def __init__(self) -> None:
        self.stored: dict = {}

    def set_credentials(self, venue, account_id, values):
        missing = [field for field in ("login", "password", "server")
                   if not str((values or {}).get(field, "")).strip()]
        if missing:
            raise ValueError(
                f"{venue} credentials are missing required field(s): "
                f"{', '.join(missing)}")
        self.stored[account_id] = dict(values)
        return {"venue": venue, "account_id": account_id,
                "fields": ["login", "password", "server"], "complete": True}


class FakeRegistry:
    """The AccountRegistry wrapper over FakeRepo (connection declare)."""

    def __init__(self, repo: FakeRepo) -> None:
        self._repo = repo

    def register(self, **kwargs):
        return self._repo.register(**kwargs)


# -- fixtures ------------------------------------------------------------

@pytest.fixture()
def fakes(monkeypatch, tmp_path):
    template = ChallengePolicy(
        provider="For Traders", program="November Clash",
        account_type="tournament", account_size=100000.0,
        policy_version="2026-11-v4", server="FTTrading-Server",
        effective_from="2026-11-02T10:00",
        effective_until="2026-11-30T21:00")
    challenge = FakeChallenge(template=template)
    repo = FakeRepo()
    creds = FakeCreds()
    audit: list = []

    # The service resolves AccountRegistry at call time from
    # accounts.registry, so the fake class is patched there.
    monkeypatch.setattr("accounts.registry.AccountRegistry", FakeRegistry)
    return {"challenge": challenge, "repo": repo, "creds": creds,
            "audit": audit,
            "competitions": tmp_path / "competitions.json",
            "profiles": tmp_path / "config" / "account_profiles.json"}


def _register(fakes, monkeypatch, **overrides):
    kwargs = {"login": "7770001", "password": PASSWORD,
              "competition_type": "monthly",
              "effective_from": MONTHLY_FROM,
              "effective_until": MONTHLY_UNTIL,
              "owner_user_id": OPERATOR,
              "challenge": fakes["challenge"],
              "registry": fakes["repo"],
              "creds": fakes["creds"],
              "competitions_file": fakes["competitions"],
              "profiles_path": fakes["profiles"],
              "audit": lambda *a: fakes["audit"].append(a)}
    kwargs.update(overrides)
    return register_mt5_account(**kwargs)


def _probe_ok(monkeypatch):
    def _verify(account, credentials, **_kwargs):
        assert credentials["login"] == account["venue_login"]
        assert credentials["server"] == account["venue_server"]
        return {"venue_login": credentials["login"],
                "venue_server": credentials["server"],
                "account_environment": "contest"}
    monkeypatch.setattr(
        "accounts.live_authorization.verify_mt5_credentials", _verify)


def _probe_raises(monkeypatch, code, status_code):
    def _verify(account, credentials, **_kwargs):
        raise LiveAuthorizationError(code, "probe refused", status_code)
    monkeypatch.setattr(
        "accounts.live_authorization.verify_mt5_credentials", _verify)


def _assert_password_absent(report, audit):
    # The password VALUE must never appear. Field names ("password" in
    # a fields list, "server_status", ...) are allowed and expected.
    blob = json.dumps(report, default=str)
    assert PASSWORD not in blob
    for entry in audit:
        assert PASSWORD not in json.dumps(entry, default=str)


# -- service: monthly / wednesday ----------------------------------------

def test_monthly_happy_path(fakes, monkeypatch):
    _probe_ok(monkeypatch)
    report = _register(fakes, monkeypatch)
    assert report["ok"] is True
    assert report["program"] == "December Clash"
    assert report["policy_version"] == "2026-12-v1"
    assert report["account_size"] == 100000.0
    assert len(report["symbols"]) == 31
    assert report["server"] == {"resolved": True,
                                "server": "FTTrading-Server",
                                "status": "resolved"}
    assert report["account"]["venue_server"] == "FTTrading-Server"
    assert report["account"]["provider"] == "For Traders"
    assert report["credentials"]["complete"] is True
    assert report["verification"] == "verified"
    assert report["binding"]["bound"] is True
    assert report["binding"]["program"] == "December Clash"
    assert report["challenge_state"]["state"] == "active"
    assert report["managed_list"]["action"] == "added"
    assert report["managed_list"]["enabled"] is True
    assert report["baseline"] == {"status": "pending_terminal_capture"}
    assert report["monitoring_only"] is True
    assert "risk_policy_override" not in report
    assert "ea_question" not in report
    assert fakes["creds"].stored[report["account_id"]]["login"] == "7770001"
    _assert_password_absent(report, fakes["audit"])
    actions = [row[0] for row in fakes["audit"]]
    assert "account.mt5.register.policy" in actions
    assert "account.register" in actions
    assert "account.credentials.set" in actions
    assert "account.challenge_binding.bind" in actions
    assert "challenge.state.changed" in actions
    assert "account.mt5.register.managed_list" in actions


def test_registration_audit_reaches_singleton_without_injected_audit(
        fakes, monkeypatch):
    """C1: with no injected audit sink the service must write its
    steps to the identity singleton -- the production path. The old
    code called record_audit on the governance.identity MODULE, which
    has no such attribute, so the swallowed AttributeError left zero
    rows for every step while the injected-audit tests stayed green.
    """
    import governance.identity as gov

    _probe_ok(monkeypatch)
    idents = gov.identity
    saved = idents._audit
    idents._audit = []
    # Service tests run against fakes: no database. The singleton's
    # _persist_audit is stubbed so no row can touch a real DB; the
    # in-memory list is what this test proves is written.
    monkeypatch.setattr(idents, "_persist_audit", lambda entry: None)
    try:
        report = _register(fakes, monkeypatch, audit=None)
    finally:
        captured = list(idents._audit)
        idents._audit = saved
    assert report["ok"] is True
    actions = [entry.action for entry in captured]
    assert "account.mt5.register.policy" in actions
    assert "account.register" in actions
    assert "account.credentials.set" in actions
    assert "account.challenge_binding.bind" in actions
    assert "challenge.state.changed" in actions
    assert "account.mt5.register.managed_list" in actions
    assert all(entry.actor == OPERATOR for entry in captured)
    _assert_password_absent(
        report, [entry.details for entry in captured])


def test_wednesday_happy_path_december_size(fakes, monkeypatch):
    _probe_ok(monkeypatch)
    report = _register(
        fakes, monkeypatch, competition_type="wednesday",
        effective_from=WEDNESDAY_FROM, effective_until=WEDNESDAY_UNTIL)
    assert report["program"] == "Wednesday Clash"
    assert report["account_size"] == 100000.0
    assert report["symbols"] == []
    assert report["policy"]["is_fully_specified"] is False
    assert report["binding"]["program"] == "Wednesday Clash"
    _assert_password_absent(report, fakes["audit"])


def test_wednesday_unlisted_event_refuses(fakes, monkeypatch):
    with pytest.raises(ValueError, match="never defaulted"):
        _register(fakes, monkeypatch, competition_type="wednesday",
                  effective_from="2026-12-16T14:00",
                  effective_until="2026-12-17T14:00")
    assert fakes["repo"].rows == {}
    assert fakes["creds"].stored == {}


def test_wednesday_event_size_table():
    assert wednesday_size_for_event("2026-11-25T12:00") == 10000.0
    assert wednesday_size_for_event("2026-12-02T14:00") == 100000.0
    assert wednesday_size_for_event("2026-12-09T14:00") == 100000.0
    assert wednesday_size_for_event("2026-12-16T14:00") is None


def test_wednesday_policy_version_is_per_event_date():
    # Dec 9 gets its own date-based version: Dec 2 and Dec 9 must
    # never share the policy key.
    # The two already-registered events keep their stored month
    # version, so a re-run of either stays idempotent.
    assert policy_version_for("2026-11-25T12:00", "wednesday") == "2026-11-v1"
    assert policy_version_for("2026-12-02T14:00", "wednesday") == "2026-12-v1"
    assert policy_version_for("2026-12-09T14:00", "wednesday") == "2026-12-09-v1"
    assert policy_version_for("2026-12-16T14:00", "wednesday") == "2026-12-16-v1"
    # Monthly still uses the month version.
    assert policy_version_for("2026-12-09T14:00") == "2026-12-v1"


def test_wednesday_dec2_and_dec9_do_not_collide_on_the_policy_key():
    # Registering Dec 2 then Dec 9 must register two distinct
    # policies: the per-event version keeps their keys apart, so the
    # Dec 9 account is never bound to the Dec 2 policy window.
    service = FakeChallenge(template=None)
    keys = []
    for start, until in (("2026-12-02T14:00", "2026-12-03T14:00"),
                         ("2026-12-09T14:00", "2026-12-10T14:00")):
        policy = build_wednesday_clash_policy(
            policy_version=policy_version_for(start, "wednesday"),
            effective_from=start, effective_until=until)
        keys.append(policy.key)
        service.register_policy(policy)
    assert len(set(keys)) == 2
    assert keys[0] != keys[1]
    assert "2026-12-v1" in keys[0]
    assert "2026-12-09-v1" in keys[1]


def test_wednesday_dec9_dry_run(fakes, monkeypatch):
    # A Dec 9 dry-run reports its own version and size -- and writes
    # nothing.
    report = _register(
        fakes, monkeypatch, competition_type="wednesday",
        effective_from="2026-12-09T14:00",
        effective_until="2026-12-10T14:00", dry_run=True)
    assert report["dry_run"] is True
    assert report["program"] == "Wednesday Clash"
    assert report["policy_version"] == "2026-12-09-v1"
    assert report["account_size"] == 100000.0
    assert report["symbols"] == []
    assert report["monitoring_only"] is True
    assert report["would"]["register_policy"].endswith(
        ":2026-12-09-v1:FTTrading-Server")
    _assert_password_absent(report, fakes["audit"])
    assert fakes["repo"].rows == {}
    assert fakes["creds"].stored == {}
    assert not fakes["competitions"].exists()


# -- service: idempotency, probe behaviour, validation -------------------

def test_idempotent_repost(fakes, monkeypatch):
    _probe_ok(monkeypatch)
    first = _register(fakes, monkeypatch)
    second = _register(fakes, monkeypatch)
    assert second["account_id"] == first["account_id"]
    assert second["policy"]["already_registered"] is True
    assert second["challenge_state"]["already_active"] is True
    assert len(fakes["challenge"].bindings) == 1
    managed = json.loads(fakes["competitions"].read_text())
    assert len(managed["accounts"]) == 1
    assert len(fakes["repo"].rows) == 1


def test_probe_failure_fails_closed(fakes, monkeypatch):
    _probe_raises(monkeypatch, "mt5_identity_probe_unavailable", 503)
    with pytest.raises(LiveAuthorizationError) as excinfo:
        _register(fakes, monkeypatch)
    assert excinfo.value.status_code == 503
    # Nothing stored; the account row exists so a re-POST can retry.
    assert fakes["creds"].stored == {}
    assert len(fakes["repo"].rows) == 1


def test_probe_mismatch_fails_closed(fakes, monkeypatch):
    _probe_raises(monkeypatch, "mt5_identity_mismatch", 409)
    with pytest.raises(LiveAuthorizationError) as excinfo:
        _register(fakes, monkeypatch)
    assert excinfo.value.status_code == 409
    assert fakes["creds"].stored == {}


def test_probe_disabled_stores_unverified(fakes, monkeypatch):
    _probe_raises(monkeypatch, "mt5_identity_probe_disabled", 503)
    report = _register(fakes, monkeypatch)
    assert report["verification"] == "stored_unverified_probe_disabled"
    assert report["credentials"]["complete"] is True
    assert fakes["creds"].stored[report["account_id"]]["login"] == "7770001"
    # Declared state persisted on the row and the managed entry is
    # held down: no worker starts until re-verified (step 2).
    assert report["verification_state"]["status"] == "stored_unverified"
    assert report["verification_state"]["persisted"] is True
    row = fakes["repo"].get(report["account_id"])
    assert row["verification"]["status"] == "stored_unverified"
    assert report["managed_list"]["enabled"] is False
    assert report["managed_list"]["verification"] == "stored_unverified"
    managed = json.loads(fakes["competitions"].read_text())
    assert managed["accounts"][0]["enabled"] is False
    assert managed["accounts"][0]["verification"] == "stored_unverified"


def test_dry_run_writes_nothing(fakes, monkeypatch):
    _probe_ok(monkeypatch)
    report = _register(fakes, monkeypatch, dry_run=True)
    assert report["dry_run"] is True
    assert report["would"]["register_policy"].startswith(
        "For Traders:December Clash:100000:2026-12-v1:")
    assert report["would"]["create_account"] == "7770001@FTTrading-Server"
    assert fakes["repo"].rows == {}
    assert fakes["creds"].stored == {}
    assert fakes["challenge"].policies == {}
    assert not fakes["competitions"].exists()


def test_unknown_competition_type_refused(fakes, monkeypatch):
    with pytest.raises(ValueError, match="unknown account type"):
        _register(fakes, monkeypatch, competition_type="the6ers")


def test_missing_window_refused(fakes, monkeypatch):
    with pytest.raises(ValueError, match="effective_until is required"):
        _register(fakes, monkeypatch, effective_until=None)
    with pytest.raises(ValueError, match="effective_from is required"):
        _register(fakes, monkeypatch, effective_from=None)


# -- route ---------------------------------------------------------------

@pytest.fixture()
def route_client(monkeypatch):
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
                display_name="MT5 form route operator",
                plan=SubscriptionPlan.INSTITUTIONAL,
                subscription_status=SubscriptionStatus.ACTIVE)
    user.grant_plan_entitlements()
    idents._users[OPERATOR] = user
    idents._subscriptions[OPERATOR] = Subscription(
        subscription_id=f"test-sub-{OPERATOR}", user_id=OPERATOR,
        plan=SubscriptionPlan.INSTITUTIONAL, status=SubscriptionStatus.ACTIVE,
        started_at=time.time(), expires_at=time.time() + 3600)

    session = bind_test_session()
    monkeypatch.setattr("persistence.repositories_accounts.make_live_session",
                        lambda: session)
    monkeypatch.setattr("operations.api.identity.principal_user_id",
                        lambda: OPERATOR)
    yield TestClient(api_module.app), session
    session.close()
    idents._users, idents._subscriptions, idents._audit = saved


def _challenge_product(monkeypatch, active: bool):
    """Drive the real `_guard_challenge` through the product-store seam.

    Only the store read is stubbed: the gate code itself
    (`_guard_challenge` -> `challenge_gate` ->
    `owns_challenge_management`) runs for real in every route test.
    """
    monkeypatch.setattr(
        "governance.products.products.has",
        lambda *args, **kwargs: active)


def _canned_report():
    return {"ok": True, "account_id": "test-account-id",
            "account": {"account_id": "test-account-id",
                        "venue_login": "7770001"},
            "program": "December Clash", "verification": "verified",
            "credentials": {"complete": True}, "binding": {"bound": True},
            "challenge_state": {"state": "active"},
            "managed_list": {"action": "added"},
            "monitoring_only": True, "is_authorisation": False}


def test_route_happy_path(monkeypatch, route_client):
    _challenge_product(monkeypatch, True)
    client, _session = route_client
    seen = {}

    def _fake(**kwargs):
        seen.update(kwargs)
        return _canned_report()

    monkeypatch.setattr(
        "accounts.mt5_registration.register_mt5_account", _fake)
    res = client.post("/accounts/mt5/register", json={
        "login": "7770001", "password": PASSWORD,
        "competition_type": "monthly",
        "effective_from": MONTHLY_FROM, "effective_until": MONTHLY_UNTIL})
    assert res.status_code == 200, res.text
    assert res.json()["ok"] is True
    assert PASSWORD not in res.text
    assert seen["login"] == "7770001"
    assert seen["owner_user_id"] == OPERATOR
    assert seen["account_type"] == "monthly"


def test_route_rejects_caller_supplied_overrides(monkeypatch, route_client):
    _challenge_product(monkeypatch, True)
    client, _session = route_client
    monkeypatch.setattr(
        "accounts.mt5_registration.register_mt5_account",
        lambda **kwargs: _canned_report())
    res = client.post("/accounts/mt5/register", json={
        "login": "7770001", "password": PASSWORD,
        "competition_type": "monthly",
        "effective_from": MONTHLY_FROM, "effective_until": MONTHLY_UNTIL,
        "server": "Evil-Server", "account_size": 1000000})
    assert res.status_code == 400
    assert res.json()["detail"]["code"] == \
        "mt5_registration_overrides_rejected"
    assert "server" in res.json()["detail"]["fields"]


def test_route_rejects_unknown_competition_type(monkeypatch, route_client):
    _challenge_product(monkeypatch, True)
    client, _session = route_client

    def _fake(**kwargs):
        raise ValueError("unknown competition type 'the6ers'")

    monkeypatch.setattr(
        "accounts.mt5_registration.register_mt5_account", _fake)
    res = client.post("/accounts/mt5/register", json={
        "login": "7770001", "password": PASSWORD,
        "competition_type": "the6ers",
        "effective_from": MONTHLY_FROM, "effective_until": MONTHLY_UNTIL})
    assert res.status_code == 400
    assert PASSWORD not in res.text


def test_route_maps_probe_failure(monkeypatch, route_client):
    _challenge_product(monkeypatch, True)
    client, _session = route_client

    def _fake(**kwargs):
        raise LiveAuthorizationError(
            "mt5_identity_probe_unavailable",
            "MT5 credentials were not stored", 503)

    monkeypatch.setattr(
        "accounts.mt5_registration.register_mt5_account", _fake)
    res = client.post("/accounts/mt5/register", json={
        "login": "7770001", "password": PASSWORD,
        "competition_type": "monthly",
        "effective_from": MONTHLY_FROM, "effective_until": MONTHLY_UNTIL})
    assert res.status_code == 503
    assert res.json()["detail"]["code"] == "mt5_identity_probe_unavailable"
    assert PASSWORD not in res.text


def test_route_requires_can_trade(monkeypatch, route_client):
    _challenge_product(monkeypatch, True)
    client, _session = route_client
    import governance.identity as gov
    from governance.identity import SubscriptionPlan, SubscriptionStatus

    # Mirror the repo's own downgrade helper (test_market_data): the plan
    # change alone does not recompute entitlements.
    user = gov.identity._users[OPERATOR]
    user.plan = SubscriptionPlan.FREE
    user.subscription_status = SubscriptionStatus.ACTIVE
    user.grant_plan_entitlements()
    gov.identity._subscriptions[OPERATOR].plan = SubscriptionPlan.FREE
    monkeypatch.setattr(
        "accounts.mt5_registration.register_mt5_account",
        lambda **kwargs: _canned_report())
    res = client.post("/accounts/mt5/register", json={
        "login": "7770001", "password": PASSWORD,
        "competition_type": "monthly",
        "effective_from": MONTHLY_FROM, "effective_until": MONTHLY_UNTIL})
    assert res.status_code == 403
    assert PASSWORD not in res.text


def test_route_requires_challenge_gate(monkeypatch, route_client):
    # The real gate runs; the operator holds no challenge product.
    _challenge_product(monkeypatch, False)
    client, _session = route_client
    monkeypatch.setattr(
        "accounts.mt5_registration.register_mt5_account",
        lambda **kwargs: _canned_report())
    res = client.post("/accounts/mt5/register", json={
        "login": "7770001", "password": PASSWORD,
        "competition_type": "monthly",
        "effective_from": MONTHLY_FROM, "effective_until": MONTHLY_UNTIL})
    assert res.status_code == 403
    assert "challenge_management" in res.text
    assert PASSWORD not in res.text


def test_monthly_registration_stores_the_utc_window(fakes, monkeypatch):
    """The December registration stores 12:00 UTC with the zone pinned.

    The form now submits "2026-12-01T12:00+00:00"; the monthly builder
    records window_utc_offset_hours=0.0, so the registry reads the
    window on the UTC clock.
    """
    _probe_ok(monkeypatch)
    report = _register(fakes, monkeypatch)
    assert report["ok"] is True
    assert report["policy_version"] == "2026-12-v1"
    stored = next(iter(fakes["challenge"].policies.values()))
    assert stored.effective_from == "2026-12-01T12:00+00:00"
    assert stored.effective_until == "2026-12-31T21:00+00:00"
    assert stored.window_utc_offset_hours == 0.0


def test_monthly_registration_tolerates_a_mixed_zone_window(fakes, monkeypatch):
    """An aware start with a naive end no longer raises TypeError.

    Before the _parse_iso normalization, the until>from comparison
    mixed aware and naive datetimes and raised instead of registering.
    """
    _probe_ok(monkeypatch)
    report = _register(fakes, monkeypatch,
                       effective_from="2026-12-01T12:00+00:00",
                       effective_until="2026-12-31T21:00")
    assert report["ok"] is True
    assert report["policy_version"] == "2026-12-v1"



# -- service: ordinary (general MT5) accounts -----------------------------
#
# Step 1 of the MT5 entry unification: one form, account types
# monthly / wednesday / ordinary. An ordinary account chooses its
# server (known-servers list or free text verified server-side) and
# stays monitoring-only: no policy, no binding, no challenge state,
# no Host managed-list entry, no live consent.

def _register_ordinary(fakes, monkeypatch, **overrides):
    kwargs = {"login": "8800011", "password": PASSWORD,
              "account_type": "ordinary",
              "server": "FTTrading-Server",
              "owner_user_id": OPERATOR,
              "challenge": fakes["challenge"],
              "registry": fakes["repo"],
              "creds": fakes["creds"],
              "competitions_file": fakes["competitions"],
              "profiles_path": fakes["profiles"],
              "audit": lambda *a: fakes["audit"].append(a)}
    kwargs.update(overrides)
    return register_mt5_account(**kwargs)


def test_ordinary_known_server_happy_path(fakes, monkeypatch):
    _probe_ok(monkeypatch)
    report = _register_ordinary(fakes, monkeypatch)
    assert report["ok"] is True
    assert report["account_type"] == "ordinary"
    assert report["server"] == {"resolved": True,
                                "server": "FTTrading-Server",
                                "status": "known", "known": True,
                                "provider": "For Traders"}
    assert report["provider"] == "For Traders"
    assert report["program"] == ""
    assert report["policy"] is None
    assert report["policy_version"] is None
    assert report["account_size"] is None
    assert report["binding"]["bound"] is False
    assert report["challenge_state"]["state"] == "not_applicable"
    assert report["managed_list"] == {"action": "not_added",
                                      "enabled": False}
    assert report["monitoring_only"] is True
    assert report["is_authorisation"] is False
    assert report["verification"] == "verified"
    assert report["account"]["venue_server"] == "FTTrading-Server"
    assert report["account"]["program"] == ""
    # No competition machinery was touched.
    assert fakes["challenge"].policies == {}
    assert fakes["challenge"].bindings == []
    assert fakes["challenge"].states == {}
    assert not fakes["competitions"].exists()
    _assert_password_absent(report, fakes["audit"])
    actions = [row[0] for row in fakes["audit"]]
    assert actions == ["account.register", "account.credentials.set",
                       "account.profile.provisioned"]


def test_ordinary_known_server_canonicalises_case(fakes, monkeypatch):
    _probe_ok(monkeypatch)
    report = _register_ordinary(fakes, monkeypatch,
                                server="fttrading-server")
    assert report["server"]["server"] == "FTTrading-Server"
    assert report["server"]["status"] == "known"
    assert report["account"]["venue_server"] == "FTTrading-Server"


def test_ordinary_free_text_server_probe_verified(fakes, monkeypatch):
    _probe_ok(monkeypatch)
    report = _register_ordinary(fakes, monkeypatch,
                                server="SomeBroker-Live01")
    assert report["server"]["status"] == "free_text"
    assert report["server"]["known"] is False
    # Provider is honestly unknown for a free-text server, never
    # invented and never browser-supplied.
    assert report["provider"] == ""
    assert report["verification"] == "verified"
    assert report["account"]["venue_server"] == "SomeBroker-Live01"
    _assert_password_absent(report, fakes["audit"])


def test_ordinary_free_text_server_probe_disabled_is_explicit(
        fakes, monkeypatch):
    _probe_raises(monkeypatch, "mt5_identity_probe_disabled", 503)
    report = _register_ordinary(fakes, monkeypatch,
                                server="SomeBroker-Live01")
    # The unknown server is accepted only under the explicit
    # unverified state, never as verified.
    assert report["verification"] == "stored_unverified_probe_disabled"
    assert report["server"]["status"] == "free_text"
    assert report["credentials"]["complete"] is True
    assert report["verification_state"]["status"] == "stored_unverified"
    row = fakes["repo"].get(report["account_id"])
    assert row["verification"]["status"] == "stored_unverified"
    _assert_password_absent(report, fakes["audit"])


def test_ordinary_free_text_server_probe_failure_fails_closed(
        fakes, monkeypatch):
    _probe_raises(monkeypatch, "mt5_identity_verification_failed", 409)
    with pytest.raises(LiveAuthorizationError) as excinfo:
        _register_ordinary(fakes, monkeypatch,
                           server="SomeBroker-Live01")
    assert excinfo.value.status_code == 409
    assert fakes["creds"].stored == {}


def test_ordinary_requires_a_server(fakes, monkeypatch):
    _probe_ok(monkeypatch)
    with pytest.raises(ValueError, match="needs a server"):
        _register_ordinary(fakes, monkeypatch, server="")
    with pytest.raises(ValueError, match="needs a server"):
        _register_ordinary(fakes, monkeypatch, server=None)
    assert fakes["repo"].rows == {}
    assert fakes["creds"].stored == {}


def test_ordinary_rejects_a_malformed_server(fakes, monkeypatch):
    _probe_ok(monkeypatch)
    for bad in ("Evil/Server", 'x";drop', "a" * 129, "-leading"):
        with pytest.raises(ValueError, match="not a usable server name"):
            _register_ordinary(fakes, monkeypatch, server=bad)
    assert fakes["repo"].rows == {}


def test_ordinary_rejects_a_competition_window(fakes, monkeypatch):
    _probe_ok(monkeypatch)
    with pytest.raises(ValueError, match="no competition window"):
        _register_ordinary(fakes, monkeypatch,
                           effective_from=MONTHLY_FROM,
                           effective_until=MONTHLY_UNTIL)
    assert fakes["repo"].rows == {}


def test_competition_rejects_a_caller_supplied_server(fakes, monkeypatch):
    _probe_ok(monkeypatch)
    with pytest.raises(ValueError, match="derived server-side"):
        _register(fakes, monkeypatch, server="SomeBroker-Live01")
    assert fakes["repo"].rows == {}


def test_account_type_and_competition_type_must_agree(fakes, monkeypatch):
    _probe_ok(monkeypatch)
    with pytest.raises(ValueError, match="disagree"):
        _register(fakes, monkeypatch, account_type="ordinary",
                  server="FTTrading-Server")
    # The older spelling alone still selects the ordinary type.
    report = _register(fakes, monkeypatch, competition_type="ordinary",
                       server="FTTrading-Server",
                       effective_from=None, effective_until=None)
    assert report["account_type"] == "ordinary"


def test_ordinary_dry_run_writes_nothing(fakes, monkeypatch):
    report = _register_ordinary(fakes, monkeypatch, dry_run=True,
                                server="SomeBroker-Live01")
    assert report["dry_run"] is True
    assert report["would"]["create_account"] == \
        "8800011@SomeBroker-Live01"
    assert report["would"]["verify_server"] == "free_text"
    assert report["would"]["bind_program"] is None
    assert report["would"]["managed_list"] is None
    _assert_password_absent(report, fakes["audit"])
    assert fakes["repo"].rows == {}
    assert fakes["creds"].stored == {}
    assert not fakes["competitions"].exists()


def test_known_mt5_servers_list_is_server_side():
    from accounts.mt5_registration import known_mt5_servers

    servers = known_mt5_servers()
    assert {"server": "FTTrading-Server",
            "provider": "For Traders"} in servers
    assert all(set(row) == {"server", "provider"} for row in servers)


# -- route: ordinary accounts ----------------------------------------------

def test_route_ordinary_needs_no_challenge_gate(monkeypatch, route_client):
    # No challenge_management product: a competition would 403, an
    # ordinary account registers (active subscription + CAN_TRADE +
    # CAN_MANAGE_RISK still apply).
    _challenge_product(monkeypatch, False)
    client, _session = route_client
    seen = {}

    def _fake(**kwargs):
        seen.update(kwargs)
        return {**_canned_report(), "account_type": "ordinary",
                "program": "",
                "server": {"resolved": True,
                           "server": "SomeBroker-Live01",
                           "status": "free_text"}}

    monkeypatch.setattr(
        "accounts.mt5_registration.register_mt5_account", _fake)
    res = client.post("/accounts/mt5/register", json={
        "login": "8800011", "password": PASSWORD,
        "account_type": "ordinary", "server": "SomeBroker-Live01"})
    assert res.status_code == 200, res.text
    assert seen["account_type"] == "ordinary"
    assert seen["server"] == "SomeBroker-Live01"
    assert seen["owner_user_id"] == OPERATOR
    assert PASSWORD not in res.text


def test_route_ordinary_rejects_forced_provider_policy_size(
        monkeypatch, route_client):
    _challenge_product(monkeypatch, False)
    client, _session = route_client
    monkeypatch.setattr(
        "accounts.mt5_registration.register_mt5_account",
        lambda **kwargs: _canned_report())
    res = client.post("/accounts/mt5/register", json={
        "login": "8800011", "password": PASSWORD,
        "account_type": "ordinary", "server": "SomeBroker-Live01",
        "provider": "Evil Broker", "program": "December Clash",
        "policy_version": "2026-12-v1", "account_size": 1000000})
    assert res.status_code == 400
    detail = res.json()["detail"]
    assert detail["code"] == "mt5_registration_overrides_rejected"
    assert set(detail["fields"]) == {"provider", "program",
                                     "policy_version", "account_size"}
    assert PASSWORD not in res.text


def test_route_type_conflict_refused(monkeypatch, route_client):
    _challenge_product(monkeypatch, True)
    client, _session = route_client
    monkeypatch.setattr(
        "accounts.mt5_registration.register_mt5_account",
        lambda **kwargs: _canned_report())
    res = client.post("/accounts/mt5/register", json={
        "login": "8800011", "password": PASSWORD,
        "account_type": "ordinary", "competition_type": "monthly",
        "server": "SomeBroker-Live01"})
    assert res.status_code == 400
    assert res.json()["detail"]["code"] == \
        "mt5_registration_type_conflict"
    assert PASSWORD not in res.text


def test_route_inactive_subscription_refused(monkeypatch, route_client):
    # The free/inactive plan gate holds server-side for every type,
    # ordinary included; the form says so before submit.
    _challenge_product(monkeypatch, True)
    client, _session = route_client
    import governance.identity as gov
    from governance.identity import SubscriptionStatus

    user = gov.identity._users[OPERATOR]
    user.subscription_status = SubscriptionStatus.PENDING
    gov.identity._subscriptions[OPERATOR].status = \
        SubscriptionStatus.PENDING
    monkeypatch.setattr(
        "accounts.mt5_registration.register_mt5_account",
        lambda **kwargs: _canned_report())
    res = client.post("/accounts/mt5/register", json={
        "login": "8800011", "password": PASSWORD,
        "account_type": "ordinary", "server": "SomeBroker-Live01"})
    assert res.status_code == 403
    assert PASSWORD not in res.text


def test_route_known_servers_list(monkeypatch, route_client):
    client, _session = route_client
    res = client.get("/accounts/mt5/servers")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["account_types"] == ["monthly", "wednesday", "ordinary"]
    assert {"server": "FTTrading-Server",
            "provider": "For Traders"} in body["servers"]
    assert body["free_text_server"] == "verified_server_side"
    assert body["is_authorisation"] is False
