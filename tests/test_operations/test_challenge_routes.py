"""Challenge routes over the real MT5 account: wiring, provenance, refusals.

The calculator's correctness is covered in `test_challenge_policy.py`. This file
covers the seams where a correct layer can still be wired up wrongly -- reading
the wrong account, accepting a rule nobody sourced, advancing the baseline from
a read, and reporting an allowance that does not count.

Every test here asserts against the running `app` rather than a stub, because
the failure mode being guarded is exactly the seam: a policy engine that scores
nothing because it is pointed at the wrong account, or a route that lets a
caller move the reference points a decision is measured from.
"""

from pathlib import Path
import sys
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from challenge.registry import PolicyRegistry  # noqa: E402
from challenge.service import ChallengeService  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from operations.api import app, state  # noqa: E402

SOURCE = "provider-terms-2026-09.pdf"


def test_operator_mt5_defaults_routes_are_dynamic(client, tmp_path, monkeypatch):
    from challenge.operator_defaults import OperatorDefaultsStore

    store = OperatorDefaultsStore(tmp_path / "operator-defaults.json")
    monkeypatch.setattr(
        "challenge.operator_defaults.operator_mt5_defaults",
        store,
    )

    read = client.get("/challenge/operator-defaults")
    assert read.status_code == 200
    assert read.json()["defaults"]["origin"] == "operator"
    assert read.json()["defaults"]["provider_verified"] is False

    update = client.post("/challenge/operator-defaults", json={
        "profit_target": 5.0,
        "daily_loss_limit": 0.05,
        "minimum_trading_days": 5,
        "max_leverage": 1500.0,
        "drawdown_type": "trailing",
        "allowed_instruments": ["BTCUSD", "ETHUSD"],
        "overnight": "crypto_only",
        "weekend": "crypto_only",
        "source": "operator supplied",
    })
    assert update.status_code == 200
    assert update.json()["defaults"]["drawdown_type"] == "trailing"
    assert update.json()["provider_verified"] is False


@pytest.fixture()
def client():
    return TestClient(app)


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    """Leave the account, the registry, the env and the identity store as found.

    The identity maps are restored here for the reason row 731 paid for once:
    a throwaway user left in the store becomes the acting principal for whatever
    runs next, which makes the suite's result depend on collection order. This
    file sorts before `test_subscription_lifecycle.py`, so without the restore
    these tests decide whether that file passes -- sixteen failures that exist
    only because of alphabetical ordering.

    Paid product entitlements are restored for the same reason and by the same
    argument: a purchase left behind outlives its user, and the acting principal
    of the next file would inherit a service nobody in that file bought.

    The service is process-wide too, so it is rebuilt rather than poked at.
    """
    from challenge.service import challenge_service
    from governance.identity import identity
    from governance.products import products

    account = dict(state.account.__dict__)
    users = dict(identity._users)
    subs = dict(identity._subscriptions)
    audit_len = len(identity._audit)
    bought = dict(products._entitlements)
    monkeypatch.delenv("TRADERAIG_CHALLENGE_PROGRAM", raising=False)
    monkeypatch.delenv("TRADERAIG_CHALLENGE_PROVIDER", raising=False)
    fresh = ChallengeService(PolicyRegistry())
    held = {k: v for k, v in fresh.__dict__.items()}
    # The registry OBJECT and its contents, both restored after the attribute
    # swap below and for the same reason it needs its own snapshot: restoring the
    # service attributes points `_registry` at the throwaway registry `fresh` was
    # built with, which happens to be empty -- and an empty registry is not the
    # state this file started in, so whichever test ran first would silently
    # decide the starting state for all the others.
    #
    # Without this, a policy registered by one test is still there for the next,
    # and registration is immutable on purpose ("register a new version rather
    # than replacing one"), so the second test gets a 422 for doing nothing
    # wrong. The registry was right; the fixture was leaking.
    live_registry = challenge_service._registry
    policies = {slot: list(versions)
                for slot, versions in live_registry._policies.items()}
    try:
        yield
    finally:
        for key, value in list(challenge_service.__dict__.items()):
            if key not in held:
                delattr(challenge_service, key)
        for key, value in held.items():
            setattr(challenge_service, key, value)
        # After the attribute swap, because it reassigns `_registry` wholesale.
        challenge_service._registry = live_registry
        live_registry._policies.clear()
        live_registry._policies.update(policies)
        for key, value in account.items():
            if hasattr(state.account, key):
                setattr(state.account, key, value)
        identity._users.clear()
        identity._users.update(users)
        identity._subscriptions.clear()
        identity._subscriptions.update(subs)
        products._entitlements.clear()
        products._entitlements.update(bought)
        del identity._audit[audit_len:]


def _full_policy_payload(**overrides) -> dict:
    payload = {
        "provider": "DemoProp", "program": "Classic 2-Step",
        "policy_version": "2026.09", "account_size": 100_000,
        "account_size_source": SOURCE,
        "effective_from": "2026-09-01",
        "effective_window_source": SOURCE,
        "profit_target": {"value": 0.08, "source": SOURCE},
        "daily_loss_limit": {"value": 0.05, "source": SOURCE},
        "max_drawdown": {"value": 0.04, "source": SOURCE},
        "minimum_trading_days": {"value": 10, "source": SOURCE},
        "max_leverage": {"value": 100, "source": SOURCE},
        "drawdown_type": "static",
        "drawdown_type_source": SOURCE,
        "instruments_default": "allowed",
        "instruments": {"source": SOURCE},
        "overnight": "allowed", "overnight_source": SOURCE,
        "weekend": "denied", "weekend_source": SOURCE,
    }
    payload.update(overrides)
    return payload


def _operator(client, monkeypatch) -> str:
    """Give the caller everything every challenge route requires.

    Returns the acting principal's user id so tests can seed owned records.

    Two authorities, both supplied by the institutional plan under the
    unified model (2026-12-01): the plan supplies `can_manage_risk` and
    `challenge_management` alike. The $9.99 product still supplies the
    second one for non-institutional operators, but this helper's callers
    exercise the plan path, so no purchase is made here.
    """
    email = f"chal{time.time_ns()}@x.co"
    uid = client.post("/users", json={"email": email}).json()["user_id"]
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", email)
    client.post(f"/users/{uid}/subscription/activate", json={"plan": "institutional"})
    return uid


def _owned_mt5_account(owner_uid: str, login: str = "",
                       server: str = "S") -> str:
    """Register an owned MT5 account and return its registry account_id.

    Challenge account routes enforce ownership and MT5 venue; tests that reach
    them must target a real registry record owned by the acting principal.
    The login defaults to a value derived from the unique owner so repeated tests
    cannot collide on a persisted account-registry identity.
    """
    from persistence.repositories_accounts import AccountRegistryRepository

    login = login or f"chal-{owner_uid}"
    account = AccountRegistryRepository().register(
        venue="mt5", venue_login=login, venue_server=server,
        owner_user_id=owner_uid, display_name=f"MT5 {login}",
    )
    return str(account["account_id"])


def _mt5_login_for_account(account_id: str) -> str:
    from persistence.repositories_accounts import AccountRegistryRepository
    account = AccountRegistryRepository().get(account_id)
    return str((account or {}).get("venue_login") or "").strip()


def _unentitled(client, monkeypatch) -> dict:
    """A real user who exists but holds no risk entitlement.

    Not the same as having no user at all: with no principal the guard passes on
    purpose so a fresh install can still enrol itself (row 730's bootstrap
    allowance), so testing a refusal against an empty identity store would
    assert the opposite of what it means.

    ``IDENTITY_PRIMARY_EMAIL`` is left unmatched so the acting principal falls
    back to the first user without becoming the explicitly configured primary
    owner (who would receive institutional entitlements regardless of plan).
    Returns session headers for the plain user; with TRADERAIG_AUTH=0 in tests
    the principal env is what the guards resolve against.
    """
    from governance.identity import SubscriptionPlan

    email = f"plain{time.time_ns()}@x.co"
    uid = client.post("/users", json={"email": email}).json()["user_id"]
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", "unmatched-owner@example.com")
    client.post("/users", json={"email": f"other{time.time_ns()}@x.co"})
    assert SubscriptionPlan.FREE.value == "free"
    return _session(uid)


def _session(user_id: str) -> dict:
    """A session for `user_id`, satisfying I4's multi-tenant enforcement."""
    from governance.auth import auth as auth_svc
    from governance.identity import identity
    identity.set_password(user_id, "challenge-session-password-123")
    return {"Authorization": f"Bearer {auth_svc.issue(user_id)[0]}"}


def _operator_without_challenge_access(client, monkeypatch) -> None:
    """A principal who passes the risk guard but holds no challenge service.

    The split is built by hand: no plan grants `can_manage_risk` without
    the challenge service, so the test grants CAN_MANAGE_RISK directly to
    the user's stored entitlement set after activating the free
    subscription. The identity-side owner override used to supply it
    (removed 2026-12-03, review step 8); the direct grant replaces it.
    `products.has()` still answers from the plan (free here) and finds
    nothing. The callers below need exactly that split, so the refusal
    they assert can only come from the challenge gate.
    """
    from governance.identity import Entitlement, identity
    from governance.products import products

    email = f"unpaid{time.time_ns()}@x.co"
    uid = client.post("/users", json={"email": email}).json()["user_id"]
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", email)
    client.post(f"/users/{uid}/subscription/activate",
                json={"plan": "free"})
    # Direct grant (no plan supplies CAN_MANAGE_RISK without the
    # challenge service): the risk guard reads `identity.can`, which
    # counts the stored set while the subscription is ACTIVE.
    identity.get_user(uid).entitlements.add(Entitlement.CAN_MANAGE_RISK)

    assert identity.can(uid, Entitlement.CAN_MANAGE_RISK) is True
    assert products.has(uid, Entitlement.CHALLENGE_MANAGEMENT) is False


# ---------------------------------------------------------------------------
# the routes answer, and they answer honestly
# ---------------------------------------------------------------------------

def test_the_challenge_routes_are_readable_without_an_entitlement(client):
    """Reads stay open by design (row 732) and must not 403 the dashboard."""
    for path in ("/challenge/status", "/challenge/headroom", "/challenge/policies"):
        assert client.get(path).status_code == 200


def test_a_disconnected_account_reports_unconnected_rather_than_failing(client,
                                                                        monkeypatch):
    """A read with no terminal attached must still answer.

    The account is unconnected here on purpose rather than by luck. `state` is a
    process-wide singleton, and the autouse fixture snapshots whatever it finds,
    so a test in another file that leaves a login behind is faithfully preserved
    into this one -- and the assertion below then fails on the ambient account
    rather than on anything about this route. Arranging login 0 tests what the
    name says: no terminal, still an answer.
    """
    monkeypatch.setattr(state.account, "login", 0)
    payload = client.get("/challenge/status").json()

    assert payload["ok"] is True
    assert payload["account_id"] == "unconnected"


def test_with_no_policy_the_account_is_halted_and_says_why(client):
    """34.6: no policy means UNKNOWN, and the reason is reported, not guessed."""
    payload = client.get("/challenge/status").json()

    assert payload["decision"]["permission"] == "halt"
    assert payload["counts"] is False
    assert any("policy" in reason for reason in payload["blocking_reasons"])


def test_an_allowance_that_does_not_count_is_reported_as_not_counting(client, monkeypatch):
    """The load-bearing field.

    A brand-new service has no baseline, so an ALLOW would be an allowance
    computed from nothing. Downgrading it to PROTECT is what stops a restart
    from turning a breached account into a permission.
    """
    from challenge.service import challenge_service as svc
    svc.observe("12345", equity=100_000, balance=100_000)

    payload = svc.evaluate("12345", None, equity=100_000, balance=100_000)

    assert payload["counts"] is False
    assert payload["decision"]["permission"] != "allow"


def _policy():
    """A fully specified policy, as an object rather than a request payload."""
    from challenge.policy import (ChallengePolicy, DrawdownType, InstrumentPolicy,
                                 Restriction, RuleValue)

    return ChallengePolicy(
        provider="DemoProp", program="Classic 2-Step", account_size=100_000.0,
        policy_version="2026.09",
        profit_target=RuleValue.known(0.08, source=SOURCE),
        daily_loss_limit=RuleValue.known(0.05, source=SOURCE),
        max_drawdown=RuleValue.known(0.04, source=SOURCE),
        minimum_trading_days=RuleValue.known(10, source=SOURCE),
        max_leverage=RuleValue.known(100, source=SOURCE),
        drawdown_type=DrawdownType.STATIC,
        instruments=InstrumentPolicy(default=Restriction.ALLOWED, source=SOURCE),
        overnight=Restriction.ALLOWED, weekend=Restriction.DENIED)


def test_a_conditional_instrument_policy_registered_over_http_protects(
        client, monkeypatch):
    """The defect reached this far because the wire format accepted the value.

    `POST /challenge/policies` validates restrictions by enum membership, so
    `"conditional"` was a 200 -- correctly, since a provider document may well
    say "permitted subject to conditions". The failure was downstream: with only
    UNKNOWN and DENIED handled, CONDITIONAL contributed no rung and the account
    scored `allow` on a symbol whose conditions nothing had checked. This walks
    the whole path so the acceptance and the evaluation cannot drift apart
    again: whatever the wire accepts, the evaluator must give a rung for.
    """
    _operator(client, monkeypatch)
    payload = _full_policy_payload(instruments_default="conditional")

    created = client.post("/challenge/policies", json=payload)
    assert created.status_code == 200, created.text
    # Accepting it on the wire is correct -- a provider document may well say
    # "permitted subject to conditions". The failure was always downstream, so
    # this asserts the two ends separately: the POST must not 400, and a policy
    # carrying that value must not evaluate to a permission. (No route reads a
    # policy back in full -- `versions()` returns a compact summary -- so the
    # stored value is checked at the object level below rather than claimed
    # through an endpoint that does not exist.)
    assert created.json()["ok"] is True

    # And it must not evaluate to a permission.
    from challenge.headroom import AccountSnapshot, Permission, permission_for
    from challenge.policy import (ChallengePolicy as _CP, DrawdownType as _DT,
                                  InstrumentPolicy as _IP, Restriction as _R,
                                  RuleValue as _RV)

    # Every other rule verified, so the conditional instrument policy is the
    # only thing that can decide the outcome. Left under-specified, the policy
    # halts for an unrelated reason and the test would pass without ever
    # reaching the branch it exists to cover.
    def _known(v):
        return _RV.known(v, source=SOURCE)

    registered = _CP(
        provider="DemoProp", program="Classic 2-Step", account_size=100_000,
        policy_version="2026.09", effective_from="2026-09-01",
        profit_target=_known(0.08), daily_loss_limit=_known(0.05),
        max_drawdown=_known(0.04), minimum_trading_days=_known(10),
        max_leverage=_known(100), drawdown_type=_DT.STATIC,
        instruments=_IP(default=_R.CONDITIONAL, source=SOURCE))
    snap = AccountSnapshot(account_id="probe", equity=100_000.0,
                           balance=100_000.0, start_equity=100_000.0,
                           day_start_equity=100_000.0)
    AccountSnapshot.observe(snap)

    decision = permission_for(registered, snap, symbol="XAUUSD")
    assert decision["permission"] == Permission.PROTECT.value, (
        "a conditional permission nobody evaluated must protect, not allow; "
        f"got {decision['permission']}")


def test_a_watched_account_is_not_graded_against_an_inferred_opening_balance():
    """The defect this milestone exists for, in the shape the live account hit it.

    Real account TEST-ACCT-OBSERVED on FTTrading-Server: 10,473 deals over five days, net
    -6,221.32, balance 95,975.13. The process restarted, the first reading was
    taken, and a baseline was built from 95,975.13 -- the account's *current*
    value. Every drawdown is measured from the opening balance, so an account
    roughly 4% down scores 0% used, and the layer would have reported it as
    untouched while a static-drawdown challenge was already most of the way
    spent. The numbers here are that account's real figures.
    """
    from challenge.registry import PolicyRegistry as Registry
    from challenge.service import ChallengeService

    service = ChallengeService(Registry())
    policy = _policy()

    # First reading after a restart: all we know is what it is worth now.
    service.observe("TEST-ACCT-OBSERVED", equity=95_975.13, balance=95_975.13)
    payload = service.evaluate("TEST-ACCT-OBSERVED", policy,
                               equity=95_975.13, balance=95_975.13)

    assert payload["counts"] is False
    assert payload["decision"]["permission"] == "halt"
    assert payload["baseline"]["origin"] == "observed"
    assert payload["baseline"]["gradeable"] is False

    # No dimension may report a number measured from the inferred baseline.
    for name, dimension in payload["headroom"]["dimensions"].items():
        assert dimension["is_known"] is False, f"{name} reported a number"
        assert dimension["used"] is None, f"{name} reported used={dimension['used']}"
        assert dimension["remaining"] is None, f"{name} reported a headroom"

    assert any("inferred" in (r or "") for r in payload["blocking_reasons"])
    # The reason has to reach the operator, not just the boolean. A decision that
    # reports HALT with no visible cause is the kind of halt an operator learns
    # to work around, so the baseline check is asserted to be present and to
    # name the problem.
    checks = {c["check"]: c for c in payload["decision"]["checks"]}
    assert "baseline" in checks, f"no baseline check in {sorted(checks)}"
    assert checks["baseline"]["permission"] == "halt"
    assert "inferred" in checks["baseline"]["detail"]


def test_declaring_the_opening_balance_makes_the_account_gradable():
    """And the fix is the documented number, not a cleverer guess."""
    from challenge.registry import PolicyRegistry as Registry
    from challenge.service import ChallengeService

    service = ChallengeService(Registry())
    policy = _policy()

    service.observe("TEST-ACCT-OBSERVED", equity=95_975.13, balance=95_975.13)
    service.declare_baseline("TEST-ACCT-OBSERVED", 100_000.0, source="FTTrading competition terms, account size", verified=True)
    payload = service.evaluate("TEST-ACCT-OBSERVED", policy,
                               equity=95_975.13, balance=95_975.13)

    assert payload["baseline"]["gradeable"] is True
    assert payload["counts"] is True
    # Now the drawdown is real: 4024.87 of a 4,000 limit is a breach, which is
    # the opposite of what the inferred baseline reported.
    drawdown = payload["headroom"]["dimensions"]["max_drawdown"]
    assert drawdown["is_known"] is True
    assert drawdown["used"] == pytest.approx(4_024.87)
    assert payload["decision"]["permission"] == "halt"


def test_an_opening_balance_with_no_source_is_refused(client, monkeypatch):
    """The route will not accept a number it cannot trace to a document."""
    uid = _operator(client, monkeypatch)
    aid = _owned_mt5_account(uid)

    missing_source = client.post(f"/challenge/accounts/{aid}/baseline",
                                 json={"start_equity": 100_000})
    assert missing_source.status_code == 400
    assert "source is required" in missing_source.json()["detail"]

    missing_amount = client.post(f"/challenge/accounts/{aid}/baseline",
                                 json={"source": "terms"})
    assert missing_amount.status_code == 400

    impossible = client.post(f"/challenge/accounts/{aid}/baseline",
                             json={"start_equity": -5, "source": "terms"})
    assert impossible.status_code == 400


def test_a_declared_baseline_needs_the_risk_entitlement(client, monkeypatch):
    """It is the one route that can make an account gradable.

    The account id is arbitrary: a caller without risk entitlement must be
    refused before any ownership or existence lookup (no existence leak).
    """
    headers = _unentitled(client, monkeypatch)

    assert client.post("/challenge/accounts/nonexistent-account/baseline",
                       json={"start_equity": 100_000,
                             "source": "terms"}, headers=headers).status_code == 403


def test_a_declared_baseline_needs_its_source_at_the_service_too():
    """Not only at the route.

    The route rejects a sourceless baseline, which is what protects the HTTP
    surface. The service is the library, and the next caller will be a script
    or a seeding job that does not go through HTTP at all -- so the guard has to
    live at the level where the baseline is actually written down, or it is
    only a guard on the one path that happened to be built first.
    """
    from challenge.registry import PolicyRegistry as Registry
    from challenge.service import ChallengeService

    service = ChallengeService(Registry())

    for source in ("", "   ", None):
        with pytest.raises(ValueError, match="source"):
            service.declare_baseline("a1", 100_000, source=source)

    with pytest.raises(ValueError, match="positive"):
        service.declare_baseline("a1", 0, source="terms")

    # Same argument for withdrawal, and the same mistake twice: the route checks
    # the reason, so testing withdrawal through HTTP only ever exercises the
    # route. The service guard is the one a script or a seeding job would meet.
    with pytest.raises(ValueError, match="reason"):
        service.withdraw_baseline("a1", reason="")
    with pytest.raises(ValueError, match="reason"):
        service.withdraw_baseline("a1", reason=None)

    # A withdraw naming an account with no baseline is a 404, not a silent
    # success -- nothing was withdrawn, and reporting otherwise would let a
    # caller believe a wrong figure had been cleared.
    assert service.withdraw_baseline("never-seen", reason="x")["withdrawn"] is False

    # And a rejected declaration leaves the account exactly as untrusted as it
    # was, rather than half-seeded.
    assert service.baseline_status("a1")["has_baseline"] is False


def test_an_unverified_declaration_is_recorded_but_never_graded(client, monkeypatch):
    """The mistake this endpoint actually invites, made into a test.

    Somebody who does not have the terms will still want to seed the account,
    and the old signature let them do it by typing a plausible source string
    next to a guessed number -- which is precisely how a 100,000 was written
    into a live account from a conversation that never contained the document.
    A `source` is a promise nobody can check, so the claim about having read the
    document has to be its own field, and lacking it must cost the permission.
    """
    from challenge.service import challenge_service as svc

    uid = _operator(client, monkeypatch)
    aid = _owned_mt5_account(uid)
    login = _mt5_login_for_account(aid)
    svc.observe(login, equity=95_975.13, balance=95_975.13)

    response = client.post(f"/challenge/accounts/{aid}/baseline",
                           json={"start_equity": 100_000,
                                 "source": "FTTrading competition terms",
                                 "verified": False})

    assert response.status_code == 200
    body = response.json()
    assert body["origin"] == "asserted"
    assert body["gradeable"] is False
    assert "ASSERTED" in body["warning"]

    status = svc.baseline_status(login)
    assert status["has_baseline"] is True      # the figure is remembered
    assert status["gradeable"] is False        # but it earns nothing
    assert "asserted" in status["reason"]

    # Omitting `verified` is the same as asserting it is false. Silence must
    # never be read as consent.
    default = client.post(f"/challenge/accounts/{aid}/baseline",
                          json={"start_equity": 100_000,
                                "source": "FTTrading competition terms"})
    assert default.json()["origin"] == "asserted"
    assert default.json()["gradeable"] is False

    # And an asserted baseline still blocks a real decision, it does not just
    # annotate one.
    payload = svc.evaluate(login, _policy(), equity=95_975.13, balance=95_975.13)
    assert payload["counts"] is False
    assert payload["decision"]["permission"] == "halt"


def test_a_verified_declaration_is_graded(client, monkeypatch):
    from challenge.service import challenge_service as svc

    uid = _operator(client, monkeypatch)
    aid = _owned_mt5_account(uid)
    login = _mt5_login_for_account(aid)
    svc.observe(login, equity=100_000, balance=100_000)

    response = client.post(f"/challenge/accounts/{aid}/baseline",
                           json={"start_equity": 100_000,
                                 "source": "DemoProp terms 2026-09 p.1",
                                 "verified": True})

    assert response.json()["origin"] == "declared"
    assert response.json()["graded"] is True
    assert svc.baseline_status(login)["gradeable"] is True


def test_baseline_routes_use_the_mt5_login_key_not_the_registry_uuid(
        client, monkeypatch):
    """A registry UUID and the broker login are different identities."""
    from challenge.service import challenge_service as svc
    from persistence.repositories_accounts import AccountRegistryRepository

    uid = _operator(client, monkeypatch)
    aid = _owned_mt5_account(uid)
    account = AccountRegistryRepository().get(aid)
    login = str(account.get("venue_login") or "").strip()
    assert login

    response = client.post(
        f"/challenge/accounts/{aid}/baseline",
        json={"start_equity": 100_000,
              "source": "Verified competition terms",
              "verified": True},
    )

    assert response.status_code == 200
    assert response.json()["account_id"] == aid
    assert svc.baseline_status(login)["gradeable"] is True
    assert svc.baseline_status(login)["has_baseline"] is True
    assert svc.baseline_status(aid)["has_baseline"] is False

    read = client.get(f"/challenge/accounts/{aid}/baseline")
    assert read.status_code == 200
    assert read.json()["baseline"]["gradeable"] is True
    assert read.json()["baseline"]["start_equity"] == 100_000.0


def test_a_wrong_declaration_can_be_withdrawn_without_a_restart(client, monkeypatch):
    """A declared figure that turns out wrong must be takeable back.

    The alternative is to leave a wrong opening balance in place and restart the
    host, which on a 24/7 box is a much bigger event than admitting a number
    was wrong. The measured low-water marks survive; only the claim is dropped.
    """
    from challenge.service import challenge_service as svc

    uid = _operator(client, monkeypatch)
    aid = _owned_mt5_account(uid)
    login = _mt5_login_for_account(aid)
    svc.observe(login, equity=95_975.13, balance=95_975.13)
    client.post(f"/challenge/accounts/{aid}/baseline",
                json={"start_equity": 100_000, "source": "terms", "verified": True})
    assert svc.baseline_status(login)["gradeable"] is True
    low_before = svc.baseline_status(login)["equity_low"]

    refused = client.post(f"/challenge/accounts/{aid}/baseline/withdraw", json={})
    assert refused.status_code == 400

    response = client.post(f"/challenge/accounts/{aid}/baseline/withdraw",
                           json={"reason": "account size was 50,000, not 100,000"})
    assert response.status_code == 200
    body = response.json()
    assert body["withdrawn"] is True
    assert body["was_start_equity"] == 100_000.0
    assert body["was_origin"] == "declared"

    # Untrusted again, and the measured history is still there.
    status = svc.baseline_status(login)
    assert status["gradeable"] is False
    assert status["equity_low"] == low_before

    # Re-seeding correctly afterwards works, and the wrong figure is gone.
    client.post(f"/challenge/accounts/{aid}/baseline",
                json={"start_equity": 50_000, "source": "corrected terms",
                      "verified": True})
    reseeded = svc.baseline_status(login)
    assert reseeded["gradeable"] is True
    assert reseeded["start_equity"] == 50_000.0


def test_withdrawing_needs_the_risk_entitlement(client, monkeypatch):
    headers = _unentitled(client, monkeypatch)

    assert client.post("/challenge/accounts/nonexistent-account/baseline/withdraw",
                       json={"reason": "x"}, headers=headers).status_code == 403


def test_a_completed_baseline_against_a_real_policy_is_allowed(client, monkeypatch):
    """The end-to-end happy path: real account facts, verified policy, ALLOW."""
    from challenge.service import challenge_service as svc
    from challenge.policy import (ChallengePolicy, DrawdownType, InstrumentPolicy,
                                 Restriction, RuleValue)
    _operator(client, monkeypatch)
    assert client.post("/challenge/policies",
                       json=_full_policy_payload()).status_code == 200

    policy = ChallengePolicy(
        provider="DemoProp", program="Classic 2-Step", account_size=100_000.0,
        policy_version="2026.09",
        profit_target=RuleValue.known(0.08, source=SOURCE),
        daily_loss_limit=RuleValue.known(0.05, source=SOURCE),
        max_drawdown=RuleValue.known(0.04, source=SOURCE),
        minimum_trading_days=RuleValue.known(10, source=SOURCE),
        max_leverage=RuleValue.known(100, source=SOURCE),
        drawdown_type=DrawdownType.STATIC,
        instruments=InstrumentPolicy(default=Restriction.ALLOWED, source=SOURCE),
        overnight=Restriction.ALLOWED, weekend=Restriction.DENIED,
        # The broker's day boundary. The daily loss is measured against the
        # provider's trading day, so an unestablished offset leaves that
        # dimension unscored and PROTECTs the account. Correct behaviour, and
        # the reason the endpoint can now be given one at all -- it was
        # unreachable through registration before this workstream.
        server_utc_offset_hours=3.0)

    svc.observe("acct", equity=100_000, balance=100_000)
    # Watching the account is not knowing how it began. Until the opening
    # balance is declared from the provider's terms this must not read ALLOW,
    # which is what the next test asserts; here we declare it so the rest of the
    # decision -- verified policy, real numbers, room to trade -- is reachable.
    svc.declare_baseline("acct", 100_000, source="DemoProp terms 2026-09 p.1",
                         verified=True)
    payload = svc.evaluate("acct", policy, equity=100_000, balance=100_000)

    assert payload["counts"] is True
    assert payload["decision"]["permission"] == "allow"
    assert payload["headroom"]["dimensions"]["max_drawdown"]["remaining"] \
        == pytest.approx(4_000.0)


def test_program_binding_requires_an_owned_registered_account(client, monkeypatch):
    """The MT5 login is no longer caller-supplied text."""
    uid = _operator(client, monkeypatch)
    headers = _session(uid)
    payload = {
        "account_login": "caller-supplied-login",
        "server": "caller-supplied-server",
        "provider": "For Traders",
        "program": "November Clash",
        "source": SOURCE,
    }

    missing = client.post("/challenge/programs/bind", json=payload,
                          headers=headers)
    assert missing.status_code == 400
    assert "account_id is required" in missing.json()["detail"]

    other_email = f"foreign{time.time_ns()}@x.co"
    other_uid = client.post("/users", json={"email": other_email}).json()["user_id"]
    foreign_id = _owned_mt5_account(other_uid)
    refused = client.post("/challenge/programs/bind",
                          json={**payload, "account_id": foreign_id},
                          headers=headers)
    assert refused.status_code == 403


def test_program_binding_derives_login_and_server_from_the_owned_record(
        client, monkeypatch):
    """A binding cannot be aimed at a login the operator does not own."""
    from challenge.service import challenge_service as svc
    from governance.identity import identity
    from persistence.repositories_accounts import AccountRegistryRepository

    uid = _operator(client, monkeypatch)
    aid = _owned_mt5_account(uid)
    account = AccountRegistryRepository().get(aid)

    response = client.post("/challenge/programs/bind", json={
        "account_id": aid,
        "account_login": "spoofed-login",
        "server": "spoofed-server",
        "provider": "For Traders",
        "program": "November Clash",
        "source": SOURCE,
    })
    assert response.status_code == 200
    assert response.json()["account_id"] == aid

    login = str(account["venue_login"])
    bindings = svc.program_bindings()
    matching = [row for row in bindings
                if str(row.get("account_login") or "").strip() == login]
    assert matching, "no binding was stored for the registered login"
    assert matching[-1]["server"] == str(account["venue_server"])
    assert matching[-1]["program"] == "November Clash"
    assert not any(str(row.get("account_login") or "").strip()
                   == "spoofed-login" for row in bindings)
    assert "challenge.program.bound" in [
        entry.action for entry in identity.audit_log(limit=50)]


def test_program_unbind_uses_the_owned_record_and_needs_no_source(
        client, monkeypatch):
    from challenge.service import challenge_service as svc
    from governance.identity import identity
    from persistence.repositories_accounts import AccountRegistryRepository

    uid = _operator(client, monkeypatch)
    aid = _owned_mt5_account(uid)
    account = AccountRegistryRepository().get(aid)
    login = str(account["venue_login"])
    assert client.post("/challenge/programs/bind", json={
        "account_id": aid,
        "provider": "For Traders",
        "program": "November Clash",
        "source": SOURCE,
    }).status_code == 200

    response = client.post("/challenge/programs/bind", json={
        "account_id": aid,
        "account_login": "spoofed-login",
        "server": "spoofed-server",
        "provider": "For Traders",
        "program": "November Clash",
        "unbind": True,
    })
    assert response.status_code == 200
    assert response.json()["unbound"] is True
    assert not any(str(row.get("account_login") or "").strip() == login
                   for row in svc.program_bindings())
    assert "challenge.program.unbound" in [
        entry.action for entry in identity.audit_log(limit=50)]


# ---------------------------------------------------------------------------
# provenance: the rule that stops invented numbers
# ---------------------------------------------------------------------------

def test_a_rule_with_no_source_document_is_refused(client, monkeypatch):
    """34.6: a number nobody can trace to provider terms is not a rule.

    The 400 matters more than the shape of the check: accepting a bare float
    and storing a blank source would leave the registry looking complete while
    every limit in it was a guess.
    """
    _operator(client, monkeypatch)
    payload = _full_policy_payload(max_drawdown=0.04)

    response = client.post("/challenge/policies", json=payload)

    assert response.status_code == 400
    assert "source" in response.json()["detail"]


def test_a_rule_with_a_value_but_no_source_is_refused(client, monkeypatch):
    _operator(client, monkeypatch)
    payload = _full_policy_payload(max_drawdown={"value": 0.04})

    assert client.post("/challenge/policies", json=payload).status_code == 400


def test_a_sourced_not_applicable_rule_round_trips(client, monkeypatch):
    from challenge.service import challenge_service as svc

    _operator(client, monkeypatch)
    payload = _full_policy_payload(
        profit_target={
            "status": "not_applicable",
            "source": SOURCE,
            "note": "The tournament ranks by balance, not a target.",
        },
    )

    response = client.post("/challenge/policies", json=payload)

    assert response.status_code == 200
    stored = svc._registry.all_policies()[-1].profit_target
    assert stored.is_not_applicable
    assert stored.source == SOURCE
    assert stored.as_dict()["status"] == "not_applicable"


def test_not_applicable_rule_without_source_is_refused(client, monkeypatch):
    _operator(client, monkeypatch)
    payload = _full_policy_payload(
        minimum_trading_days={"status": "not_applicable"},
    )

    response = client.post("/challenge/policies", json=payload)

    assert response.status_code == 400
    assert "source" in response.json()["detail"]


def test_a_policy_registered_without_a_version_is_refused(client, monkeypatch):
    _operator(client, monkeypatch)
    payload = _full_policy_payload()
    payload.pop("policy_version")

    assert client.post("/challenge/policies", json=payload).status_code == 400


def test_a_partial_policy_registers_but_reports_what_is_missing(client, monkeypatch):
    """Registering half a policy is legitimate; not knowing that you did is not."""
    _operator(client, monkeypatch)
    payload = _full_policy_payload(policy_version="draft")
    payload.pop("profit_target")

    body = client.post("/challenge/policies", json=payload).json()

    assert body["is_fully_specified"] is False
    assert "profit_target" in body["missing_rules"]
    assert "RESTRICT" in body["effect"]


def test_registering_a_policy_without_the_risk_entitlement_is_refused(client, monkeypatch):
    """These routes mutate governance state, so they are guarded like any other."""
    headers = _unentitled(client, monkeypatch)

    assert client.post("/challenge/policies",
                       json=_full_policy_payload(),
                       headers=headers).status_code == 403


# ---------------------------------------------------------------------------
# the baseline is advanced only by observation
# ---------------------------------------------------------------------------

def test_reading_headroom_does_not_move_the_reference_points(client):
    """A dashboard refresh must not lower the high-water marks it reports on.

    If a read could set the equity low, then repeatedly polling a losing
    account would keep resetting its own baseline, and the low that decides a
    static breach would drift upward with every page view.
    """
    from challenge.service import challenge_service as svc
    svc.observe("acct", equity=100_000, balance=100_000)
    before = svc.baseline_status("acct")["equity_low"]

    svc.snapshot("acct", equity=10_000, balance=100_000)
    svc.evaluate("acct", None, equity=10_000, balance=100_000)

    assert svc.baseline_status("acct")["equity_low"] == before


def test_the_day_roll_returns_a_floating_accounts_room():
    """Floating drawdown resets daily; without the roll it never would."""
    from challenge.headroom import max_drawdown_headroom
    from challenge.policy import (ChallengePolicy, DrawdownType, InstrumentPolicy,
                                 Restriction, RuleValue)
    from challenge.service import ChallengeService

    service = ChallengeService(PolicyRegistry())
    policy = ChallengePolicy(
        provider="P", program="C", policy_version="v1",
        profit_target=RuleValue.known(0.08, source=SOURCE),
        daily_loss_limit=RuleValue.known(0.05, source=SOURCE),
        max_drawdown=RuleValue.known(0.04, source=SOURCE),
        minimum_trading_days=RuleValue.known(10, source=SOURCE),
        max_leverage=RuleValue.known(100, source=SOURCE),
        drawdown_type=DrawdownType.FLOATING,
        instruments=InstrumentPolicy(default=Restriction.ALLOWED, source=SOURCE),
        overnight=Restriction.ALLOWED, weekend=Restriction.ALLOWED)

    service.observe("a", equity=100_000, balance=100_000, day_epoch=1000)
    service.observe("a", equity=96_000, balance=100_000, day_epoch=1000)
    assert max_drawdown_headroom(
        policy, service.snapshot("a", equity=96_000, balance=100_000)).used \
        == pytest.approx(4_000.0)

    service.observe("a", equity=100_000, balance=100_000, day_epoch=1001)
    next_day = service.snapshot("a", equity=100_000, balance=100_000)
    assert max_drawdown_headroom(policy, next_day).used == pytest.approx(0.0)


def test_a_service_that_has_never_seen_an_account_refuses_to_grade_it():
    """No observation means no baseline, and no baseline means no ALLOW."""
    from challenge.service import ChallengeService
    from challenge.registry import PolicyRegistry as Registry

    service = ChallengeService(Registry())
    payload = service.evaluate("never-seen", None, equity=100_000, balance=100_000)

    assert payload["counts"] is False
    assert payload["baseline"]["has_baseline"] is False
    assert "no observation" in payload["baseline"]["reason"]


def test_an_account_reporting_zero_is_not_graded_as_a_healthy_one():
    """A terminal that is attached but reporting nothing.

    equity=0/balance=0 would otherwise build a baseline of zero, and every limit
    would then read as fully available -- the disconnected account would look
    like the healthiest account on the platform.
    """
    from challenge.registry import PolicyRegistry as Registry
    from challenge.service import ChallengeService

    service = ChallengeService(Registry())
    service.observe("dead-feed", equity=0, balance=0)

    status = service.baseline_status("dead-feed")
    payload = service.evaluate("dead-feed", None, equity=0, balance=0)

    assert status["has_baseline"] is False
    assert payload["counts"] is False
    assert payload["decision"]["permission"] != "allow"


def test_a_complete_baseline_is_graded():
    """The counterpart, so the guard above cannot be satisfied by always refusing."""
    from challenge.registry import PolicyRegistry as Registry
    from challenge.service import ChallengeService

    service = ChallengeService(Registry())
    service.observe("live", equity=100_000, balance=100_000)

    assert service.baseline_status("live")["has_baseline"] is True


def test_the_process_wide_registry_starts_empty():
    """The module-level registry, not a locally constructed one.

    Asserting on a fresh `PolicyRegistry()` proves the class is empty; it says
    nothing about the singleton the API actually resolves against. Seeding the
    shared registry with invented provider terms would leave this test green
    while every account in the deployment got graded against made-up limits.
    """
    from challenge.registry import registry

    assert registry.all_policies() == []
    assert registry.resolve("DemoProp", "Classic 2-Step") is None


def test_two_accounts_do_not_share_a_baseline():
    """34.13/34.14 as a data property: one account's history is another's
    business, and the only thing enforcing it is the keying."""
    from challenge.service import ChallengeService
    from challenge.registry import PolicyRegistry as Registry

    service = ChallengeService(Registry())
    service.observe("acct-1", equity=100_000, balance=100_000)
    service.observe("acct-1", equity=90_000, balance=100_000)
    service.observe("acct-2", equity=100_000, balance=100_000)

    assert service.baseline_status("acct-1")["equity_low"] == pytest.approx(90_000)
    assert service.baseline_status("acct-2")["equity_low"] == pytest.approx(100_000)
    assert service.forget("acct-1") is True
    assert "acct-1" not in service.accounts()
    assert "acct-2" in service.accounts()


# ---------------------------------------------------------------------------
# state transitions over HTTP
# ---------------------------------------------------------------------------

def test_transitioning_without_the_risk_entitlement_is_refused(client, monkeypatch):
    headers = _unentitled(client, monkeypatch)

    assert client.post("/challenge/accounts/nonexistent-account/state",
                       json={"state": "active", "reason": "x"},
                       headers=headers).status_code == 403


def test_a_halted_account_cannot_be_resumed_through_the_route(client, monkeypatch):
    """The wire-level version of 34.10's prohibition."""
    uid = _operator(client, monkeypatch)
    aid = _owned_mt5_account(uid)
    base = {"reason": "connected"}
    assert client.post(f"/challenge/accounts/{aid}/state",
                       json={"state": "active", **base}).status_code == 200
    assert client.post(f"/challenge/accounts/{aid}/state",
                       json={"state": "halted", "reason": "breached"}).status_code == 200

    response = client.post(f"/challenge/accounts/{aid}/state",
                           json={"state": "active", "reason": "feels better"})

    assert response.status_code == 409
    assert "cannot move from halted" in response.json()["detail"]


def test_recovery_without_a_named_authorizer_is_refused(client, monkeypatch):
    uid = _operator(client, monkeypatch)
    aid = _owned_mt5_account(uid)
    client.post(f"/challenge/accounts/{aid}/state",
                json={"state": "active", "reason": "connected"})
    client.post(f"/challenge/accounts/{aid}/state",
                json={"state": "halted", "reason": "breached"})

    response = client.post(f"/challenge/accounts/{aid}/recover",
                           json={"reason": "re-verified"})

    assert response.status_code == 400
    assert "authorized_by" in response.json()["detail"]


def test_a_named_recovery_resumes_the_account_and_is_audited(client, monkeypatch):
    from governance.identity import identity

    uid = _operator(client, monkeypatch)
    aid = _owned_mt5_account(uid)
    client.post(f"/challenge/accounts/{aid}/state",
                json={"state": "active", "reason": "connected"})
    client.post(f"/challenge/accounts/{aid}/state",
                json={"state": "halted", "reason": "breached"})

    response = client.post(f"/challenge/accounts/{aid}/recover", json={
        "reason": "policy re-verified after a terms change",
        "authorized_by": "operator@x.co", "conditions_met": {"policy": "v2"}})

    assert response.status_code == 200
    assert response.json()["state"] == "active"
    actions = [entry.action for entry in identity.audit_log(limit=50)]
    assert "challenge.state.recovered" in actions


def test_an_unknown_state_name_is_a_400_naming_the_legal_values(client, monkeypatch):
    uid = _operator(client, monkeypatch)
    aid = _owned_mt5_account(uid)

    response = client.post(f"/challenge/accounts/{aid}/state",
                           json={"state": "yolo", "reason": "x"})

    assert response.status_code == 400
    assert "halted" in response.json()["detail"]


def test_a_negative_proposed_risk_is_rejected(client):
    response = client.get("/challenge/headroom?proposed_risk=-100")

    assert response.status_code == 400


# ---------------------------------------------------------------------------
# 34.2/34.15/34.18: the $9.99 service, and what refuses without it
# ---------------------------------------------------------------------------

def test_the_challenge_routes_refuse_an_operator_who_has_not_paid(
        client, monkeypatch):
    """§34.18, over the wire.

    The caller holds neither the institutional plan nor a product record, so
    the challenge gate refuses. The plan answers what an operator may do to
    the platform, the product answers what they have paid for, and only the
    second one may unblock challenge protection for a non-institutional
    operator.
    """
    _operator_without_challenge_access(client, monkeypatch)
    payload = _full_policy_payload()

    response = client.post("/challenge/policies", json=payload)

    assert response.status_code == 403
    assert "challenge_management" in response.json()["detail"]


def test_reads_still_answer_when_nobody_has_paid(client, monkeypatch):
    """The panel must be able to say WHY an account is unprotected.

    Gating the reads would leave the operator with a 403 and no information,
    which is the worst of both: no service and no diagnosis.
    """
    _operator_without_challenge_access(client, monkeypatch)

    payload = client.get("/challenge/status").json()

    assert payload["ok"] is True
    assert payload["commercial"]["gate"]["active"] is False
    assert payload["commercial"]["price_usd"] == pytest.approx(9.99)


def test_buying_the_product_activates_it_and_costs_nothing_but_the_price(
        client, monkeypatch):
    """The happy path, end to end, through the real billing service."""
    from governance.identity import Entitlement, identity
    from governance.products import products

    email = f"buyer{time.time_ns()}@x.co"
    uid = client.post("/users", json={"email": email}).json()["user_id"]
    # The buyer is the primary owner on the free plan, granted
    # CAN_MANAGE_RISK directly so the risk guard passes: the identity-side
    # owner override that used to supply it was removed 2026-12-03
    # (review step 8). The challenge gate still refuses until the product
    # is bought -- under the unified model an institutional buyer would
    # already hold the service by plan, so the purchase path can only be
    # exercised on a non-institutional plan.
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", email)
    client.post(f"/users/{uid}/subscription/activate", json={"plan": "free"})
    identity.get_user(uid).entitlements.add(Entitlement.CAN_MANAGE_RISK)
    assert products.has(uid, Entitlement.CHALLENGE_MANAGEMENT) is False

    response = client.post("/payments/product",
                           json={"user_id": uid, "product_id": "challenge_basic"})

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "succeeded"
    assert body["amount_usd"] == pytest.approx(9.99)
    assert body["entitlement"] == "challenge_management"
    assert body["grants_trade_permission"] is False
    assert body["product_activated"] is True
    assert products.has(uid, Entitlement.CHALLENGE_MANAGEMENT) is True

    # Which unblocks the route that was refusing a moment ago.
    assert client.post("/challenge/policies",
                       json=_full_policy_payload()).status_code == 200
    assert "product.grant" in [e.action for e in identity.audit_log(limit=80)]


def test_a_purchase_cannot_change_the_price_or_the_entitlement(client, monkeypatch):
    """The caller names a product. Everything else is the server's answer."""
    email = f"cheater{time.time_ns()}@x.co"
    uid = client.post("/users", json={"email": email}).json()["user_id"]
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", "unmatched-owner@example.com")

    from governance.identity import Entitlement, identity

    body = client.post("/payments/product", json={
        "user_id": uid, "product_id": "challenge_basic",
        "amount_usd": 0.01, "price_usd": 0.01, "plan": "free",
        "entitlement": "can_trade", "duration_days": 3650}).json()

    assert body["amount_usd"] == pytest.approx(9.99)
    assert body["plan"] == ""
    assert body["entitlement"] == "challenge_management"

    user = identity.get_user(uid)
    assert user.plan.value == "free", "a product purchase changed the plan"
    assert Entitlement.CAN_TRADE not in user.entitlements
    assert Entitlement.CHALLENGE_MANAGEMENT not in user.entitlements


def test_an_unknown_product_is_refused_before_any_money_moves(client, monkeypatch):
    from governance.payments import payments_service

    email = f"nosuch{time.time_ns()}@x.co"
    uid = client.post("/users", json={"email": email}).json()["user_id"]
    monkeypatch.setenv("IDENTITY_PRIMARY_EMAIL", "unmatched-owner@example.com")
    before = len(payments_service.wallet(uid)["entries"])

    response = client.post("/payments/product",
                           json={"user_id": uid, "product_id": "challenge_gold"})

    assert response.status_code == 400
    assert "unknown product" in response.json()["detail"]
    assert len(payments_service.wallet(uid)["entries"]) == before


def test_an_expired_entitlement_stops_the_service_and_reports_the_state(
        client, monkeypatch):
    """§34.20: expiry is a state, and it takes the service with it.

    Not by deleting anything. The protection is not removed, so an account that
    was mid-challenge is not suddenly unmanaged by being late on a payment; the
    governor refuses new entries instead. This test only asserts the record and
    the refusal.
    """
    from governance.products import products

    _operator_without_challenge_access(client, monkeypatch)
    from governance.identity import identity
    uid = identity.principal_user_id()

    record = products.get(uid, "challenge_basic")
    assert record is None
    products.grant(uid, "challenge_basic", charge_id="ch_expiring", actor="test")
    record = products.get(uid, "challenge_basic")
    record.expires_at = time.time() - 1.0
    record.grace_until = time.time() - 1.0

    assert products.has(uid, "challenge_management") is False
    assert products.get(uid, "challenge_basic").state == "expired"
    assert client.post("/challenge/policies",
                       json=_full_policy_payload()).status_code == 403


def test_a_failed_activation_leaves_no_entitlement_behind(client, monkeypatch):
    """§34.20: a billing failure must not corrupt operational state.

    Simulated by a provider that refuses, which is the sandbox provider's only
    other behaviour -- a half-granted service is the state this rule forbids.
    """
    from governance.identity import Entitlement
    from governance.payments import ChargeResult, PaymentStatus, payments_service
    from governance.products import products

    _operator_without_challenge_access(client, monkeypatch)
    from governance.identity import identity
    uid = identity.principal_user_id()

    class _Declining:
        name = "sandbox"

        def configured(self) -> bool:
            return True

        def charge(self, amount_usd, description="", metadata=None):
            return {"ok": False, "status": "failed", "error": "card declined"}

        def refund(self, charge_id):
            return {"ok": False, "error": "not refundable"}

        def verify_webhook(self, payload, signature=""):
            return False

    result = payments_service.charge_product(uid, "challenge_basic",
                                             provider=_Declining())

    assert isinstance(result, ChargeResult)
    assert result.status == PaymentStatus.FAILED
    assert result.product_activated is False
    assert products.has(uid, Entitlement.CHALLENGE_MANAGEMENT) is False


# --- the fields the registration endpoint could not express ------------------------
#
# `ChallengePolicy` has clock and weekend terms whose provenance must survive the
# only supported registration path. A dropped offset source makes an observed
# value indistinguishable from an undocumented number.


def test_the_offset_and_the_weekend_terms_survive_registration(client, monkeypatch):
    """What the operator states must arrive at the stored policy intact."""
    from challenge.service import challenge_service as svc

    _operator(client, monkeypatch)
    payload = _full_policy_payload(
        server_utc_offset_hours={"value": 3.0, "source": "FTTrading-Server clock"},
        window_utc_offset_hours={"value": 0.0, "source": "For Traders event times"},
        weekend_close_lead_minutes={"value": 120.0, "source": SOURCE},
        weekend_risk_multiplier={"value": 0.5, "source": SOURCE},
        margin_level_stop_out={"value": 95.0, "source": SOURCE},
        symbol_schedules={"BTCUSD": {"observed_close": 1790896131.0,
                                     "observed_at": 1790896000.0,
                                     "next_open": 1790934000.0,
                                     "source": "mt5 sessions document"}},
    )
    assert client.post("/challenge/policies", json=payload).status_code == 200

    stored = svc._registry.all_policies()[-1]
    assert stored.server_utc_offset_hours == 3.0
    assert stored.server_utc_offset_source == "FTTrading-Server clock"
    assert stored.window_utc_offset_hours == 0.0
    assert stored.window_utc_offset_source == "For Traders event times"
    assert stored.weekend_close_lead_minutes == 120.0
    assert stored.weekend_risk_multiplier == 0.5
    assert stored.margin_level_stop_out == 95.0
    assert stored.margin_level_stop_out_source == SOURCE
    assert stored.symbol_schedules["BTCUSD"]["observed_close"] == 1790896131.0
    # next_open is what bounds the reduced-risk window; losing it here would
    # leave a Friday reading that halves risk forever.
    assert stored.symbol_schedules["BTCUSD"]["next_open"] == 1790934000.0
    from challenge.policy import policy_from_dict

    restored = policy_from_dict(stored.as_dict())
    assert restored.server_utc_offset_source == "FTTrading-Server clock"
    assert restored.window_utc_offset_hours == 0.0
    assert restored.window_utc_offset_source == "For Traders event times"


def test_a_bare_offset_is_refused(client, monkeypatch):
    """A guessed offset is the permissive kind of wrong.

    The daily allowance resets on the provider's day, so an offset nobody
    recorded hands the account a fresh 3% at the wrong hour, on the one rule
    that ends accounts. A bare number is refused for the same reason the
    tournament rules are.
    """
    _operator(client, monkeypatch)
    resp = client.post("/challenge/policies",
                       json=_full_policy_payload(server_utc_offset_hours=3.0))
    assert resp.status_code == 400
    assert "source" in resp.json()["detail"]


def test_a_timed_policy_window_requires_its_own_clock_offset(client, monkeypatch):
    """New timed windows cannot silently inherit the broker's clock."""
    _operator(client, monkeypatch)
    resp = client.post(
        "/challenge/policies",
        json=_full_policy_payload(
            effective_from="2026-11-02T10:00",
            effective_until="2026-11-30T21:00",
        ),
    )
    assert resp.status_code == 400
    assert "window_utc_offset_hours" in resp.json()["detail"]


@pytest.mark.parametrize(
    ("offset", "detail"),
    [("NaN", "finite"), (14.25, "between -14 and 14")],
)
def test_a_timed_window_rejects_invalid_event_clock_offsets(
    client, monkeypatch, offset, detail,
):
    _operator(client, monkeypatch)
    resp = client.post(
        "/challenge/policies",
        json=_full_policy_payload(
            effective_from="2026-11-02T10:00",
            effective_until="2026-11-30T21:00",
            window_utc_offset_hours={"value": offset, "source": SOURCE},
        ),
    )
    assert resp.status_code == 400
    assert detail in resp.json()["detail"]


def test_a_weekend_multiplier_above_one_is_refused(client, monkeypatch):
    """The reduction window must not be registerable as a risk increase.

    It would raise risk on exactly the days positions are held longest, and it
    is refused rather than clamped: a value that needs clamping is one the
    operator did not mean.
    """
    _operator(client, monkeypatch)
    resp = client.post("/challenge/policies", json=_full_policy_payload(
        weekend_risk_multiplier={"value": 1.5, "source": SOURCE}))
    assert resp.status_code == 400
    assert "above 1" in resp.json()["detail"]


def test_a_schedule_without_an_observed_close_is_refused(client, monkeypatch):
    """A close window with no close cannot be placed at all.

    Accepted, it would read as "already shut" for every symbol forever -- safe,
    but for the wrong reason and indistinguishable from a real holiday.
    """
    _operator(client, monkeypatch)
    resp = client.post("/challenge/policies", json=_full_policy_payload(
        symbol_schedules={"BTCUSD": {"observed_at": 1790896000.0}}))
    assert resp.status_code == 400
    assert "observed_close" in resp.json()["detail"]


def test_the_stopout_source_is_what_makes_it_confirmable(client, monkeypatch):
    """A stopout with no source cannot be source-confirmed, by construction.

    This is the whole reason the source is registered: without it the field
    exists but the confirmation that treats it as a real limit can never pass,
    and a limit that can never be confirmed is an internal floor with a
    broker's number on it.
    """
    from challenge.service import challenge_service as svc

    _operator(client, monkeypatch)
    assert client.post("/challenge/policies", json=_full_policy_payload(
        margin_level_stop_out={"value": 95.0, "source": SOURCE})).status_code == 200
    sourced = svc._registry.all_policies()[-1]
    assert sourced.margin_level_stop_out_source == SOURCE

    assert client.post("/challenge/policies", json=_full_policy_payload(
        policy_version="2026.10",
        margin_level_stop_out={"value": 95.0})).status_code == 400


def test_operator_unverified_marker_cannot_be_registered_as_provider_evidence(
        client, monkeypatch):
    """The dashboard's honesty check is not merely cosmetic.

    `ChallengeManager` stamps every operator-prefilled field with this marker and
    forces it back to `unknown` before posting. A direct API caller used to be
    able to skip that step and register the very same text as a *known* provider
    rule. The backend now refuses the marker wherever a source is claimed,
    including inside nested `{value, source}` objects, and registers nothing.
    """
    from challenge.service import challenge_service as svc

    _operator(client, monkeypatch)
    before = len(svc._registry.all_policies())
    marker = "[operator:unverified]"

    for payload, field in (
        (_full_policy_payload(
            drawdown_type_source=f"Operator manual choice {marker}"),
         "drawdown_type_source"),
        (_full_policy_payload(
            profit_target={"value": 0.08, "source": f"manual {marker}"}),
         "profit_target.source"),
        (_full_policy_payload(
            instruments={"source": SOURCE,
                         "allowed_symbols": ["XAUUSD"],
                         "detail": [{"source": f"manual {marker}"}]}),
         "instruments.detail[0].source"),
    ):
        resp = client.post("/challenge/policies", json=payload)
        assert resp.status_code == 400
        detail = resp.json()["detail"]
        assert field in detail, f"refusal did not name the source field: {detail}"
        assert "operator-unverified" in detail

    assert len(svc._registry.all_policies()) == before

    # A genuine document source is still accepted: the check refuses only a
    # source that declares itself unverified, not sources that lack a familiar
    # shape (which would be an invented provider rule).
    assert client.post("/challenge/policies",
                       json=_full_policy_payload()).status_code == 200
