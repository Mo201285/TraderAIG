"""Smart Account Onboarding: evidence-based classification and an honest approval.

This suite pins the properties that make onboarding safe rather than merely
convenient:

- a challenge account needs **both** a recorded binding and an in-force policy;
  a contest trade mode or a prop-firm-looking server name is not enough;
- the probe's evidence outranks the user's declaration, and a mismatch is named
  rather than silently accepted;
- a scan report never contains a credential, and it expires;
- an unverified scan can only be approved with an explicit acknowledgement;
- approval creates the account row and nothing else -- no vault write, no
  engine start, and every payload says so;
- only a genuinely verified provider/server pair becomes durable memory.
"""

from __future__ import annotations

import json

import pytest

from accounts.onboarding import (
    MT5_TRADE_MODE_CONTEST,
    MT5_TRADE_MODE_DEMO,
    MT5_TRADE_MODE_REAL,
    OnboardingError,
    ProbeResult,
    SmartAccountOnboarding,
)
from accounts.tournament_templates import MONTHLY_FORTRADERS_TOURNAMENT_ID
from persistence.db import bind_test_session
from persistence.repositories import ChallengeRepository
from persistence.repositories_accounts import (
    AccountRegistryRepository,
    ExternalProviderRepository,
)
from persistence.repositories_onboarding import OnboardingRepository


class FakeProbe:
    def __init__(self, result: ProbeResult) -> None:
        self.result = result
        self.calls = []

    def verify(self, **kwargs):
        self.calls.append(kwargs)
        return self.result


@pytest.fixture()
def session():
    session = bind_test_session()
    yield session
    session.close()


@pytest.fixture()
def service(session):
    scans = OnboardingRepository(session=session)
    return SmartAccountOnboarding(
        scans=scans,
        memory=scans,
        registry=AccountRegistryRepository(session=session),
        providers=ExternalProviderRepository(session=session),
        challenges=ChallengeRepository(session=session),
        probes={"mt5": FakeProbe(_verified_mt5()), "cex": FakeProbe(
            ProbeResult(ok=True, venue="binance", permissions={
                "read": "verified", "trade": "unknown", "withdraw": "unknown"},
                assets=["BTC", "USDT"], balances_present=True,
                evidence=["probe:cex:binance:balances"]))},
    )


def _verified_mt5(login="TEST-ACCT-ONBOARD", server="FTTrading-Server",
                  trade_mode=MT5_TRADE_MODE_REAL) -> ProbeResult:
    return ProbeResult(
        ok=True, venue="mt5", login=login, server=server,
        provider="ForTraders", display_name="Challenge 100K",
        currency="USD", trade_mode=trade_mode, trade_allowed=False,
        permissions={"read": "verified", "trade": "blocked_by_broker",
                     "withdraw": "unknown"},
        balances_present=True,
        evidence=[f"probe:mt5:trade_mode={trade_mode}"],
    )


def _seed_challenge(session, *, login="TEST-ACCT-ONBOARD", server="FTTrading-Server",
                    provider="ForTraders", program="FTMO-100K",
                    version="2026.10", with_policy=True):
    repo = ChallengeRepository(session=session)
    repo.save_program_binding({
        "account_login": login, "server": server,
        "provider": provider, "program": program,
        "source": "operator-confirmed",
    })
    if with_policy:
        repo.save_policy({
            "provider": provider, "program": program,
            "policy_version": version, "server": server,
            "account_size": 100000,
            "effective_from": "2020-01-01",
            "effective_until": "2099-12-31",
            "profit_target": {"value": 0.10, "status": "verified"},
            "daily_loss_limit": {"value": 0.05, "status": "verified"},
            "max_drawdown": {"value": 0.10, "status": "verified"},
            "minimum_trading_days": {"value": 5, "status": "verified"},
            "max_leverage": {"value": 100, "status": "verified"},
            "missing_rules": ["weekend", "news"],
        })


def test_discovery_prefills_a_verified_server(service, session):
    repo = OnboardingRepository(session=session)
    repo.remember_server(source="mt5", venue="mt5", provider="ForTraders",
                         server="FTTrading-Server", account_kind="challenge",
                         connector="mt5_terminal")

    result = service.discover(owner_user_id="u-1", source="mt5",
                              requested_kind="challenge", hint="ForTraders")

    assert result["ok"] is True
    assert result["candidates"][0]["provider"] == "ForTraders"
    assert result["candidates"][0]["server"] == "FTTrading-Server"
    assert result["candidates"][0]["confidence"] == "verified"
    server_question = next(q for q in result["questions"]
                           if q["field"] == "server")
    assert server_question["prefill"] == "FTTrading-Server"
    assert result["is_authorisation"] is False


def test_challenge_without_binding_is_unknown_and_refused(service):
    result = service.scan(owner_user_id="u-1", source="mt5",
                          requested_kind="challenge", venue="mt5",
                          credentials={"login": "999", "password": "x",
                                       "server": "Some-Prop-Server"})

    report = result["report"]
    assert report["account_kind"] == "unknown"
    assert report["kind_basis"] == "no_binding"
    assert report["kind_confirmed"] is False
    assert report["approval"]["allowed"] is False
    assert "challenge_requires_binding" in report["approval"]["refusals"]

    with pytest.raises(OnboardingError) as exc:
        service.approve(owner_user_id="u-1", scan_id=result["scan_id"])
    assert exc.value.reason == "challenge_requires_binding"
    assert exc.value.status == 409


def test_challenge_binding_without_policy_is_refused(service, session):
    _seed_challenge(session, with_policy=False)
    result = service.scan(owner_user_id="u-1", source="mt5",
                          requested_kind="challenge", venue="mt5",
                          credentials={"login": "TEST-ACCT-ONBOARD", "password": "x",
                                       "server": "FTTrading-Server"})
    assert result["report"]["account_kind"] == "unknown"
    assert result["report"]["kind_basis"] == "binding_without_policy"
    assert "challenge_requires_policy" in result["report"]["approval"]["refusals"]


def test_binding_and_policy_classify_challenge_and_approve(service, session):
    _seed_challenge(session)
    result = service.scan(owner_user_id="u-1", source="mt5",
                          requested_kind="challenge", venue="mt5",
                          credentials={"login": "TEST-ACCT-ONBOARD", "password": "x",
                                       "server": "FTTrading-Server"})
    report = result["report"]
    assert report["account_kind"] == "challenge"
    assert report["kind_confirmed"] is True
    assert report["kind_basis"] == "binding+policy"
    assert report["risk_rules"]["known"] is True
    assert report["risk_rules"]["terms"]["max_drawdown"] == 0.10
    assert report["approval"]["allowed"] is True
    assert report["approval"]["requires_acknowledgement"] is False

    approved = service.approve(owner_user_id="u-1", scan_id=result["scan_id"])
    assert approved["approved"] is True
    assert approved["arms_trading"] is False
    assert approved["is_authorisation"] is False
    assert approved["trade_authority"] == "risk/governor.py"
    assert approved["account"]["venue"] == "mt5"
    assert approved["account"]["program"] == "FTMO-100K"
    assert approved["account"]["provider"] == "ForTraders"

    memory = OnboardingRepository(session=session).find_servers(hint="FTTrading")
    assert len(memory) == 1
    assert memory[0]["account_kind"] == "challenge"


def test_approve_is_idempotent(service, session):
    _seed_challenge(session)
    result = service.scan(owner_user_id="u-1", source="mt5",
                          requested_kind="challenge", venue="mt5",
                          credentials={"login": "TEST-ACCT-ONBOARD", "password": "x",
                                       "server": "FTTrading-Server"})
    first = service.approve(owner_user_id="u-1", scan_id=result["scan_id"])
    second = service.approve(owner_user_id="u-1", scan_id=result["scan_id"])
    assert second["idempotent"] is True
    assert second["account"]["account_id"] == first["account"]["account_id"]


def test_a_second_scan_of_the_same_pair_corrects_one_account(service, session):
    """Re-adding the same login/server for the same owner corrects the row.

    The registry is an ownership record keyed by venue identity, so a second
    approval must not mint a second account for one trading login -- that would
    give the desk two ids for one account and two credential slots to drift.
    """
    service._probes["mt5"] = FakeProbe(_verified_mt5(
        login="9010010", server="Correction-Server"))
    registry = AccountRegistryRepository(session=session)

    first_scan = service.scan(owner_user_id="u-1", source="mt5",
                              requested_kind="real", venue="mt5",
                              credentials={"login": "9010010", "password": "x",
                                           "server": "Correction-Server"})
    first = service.approve(owner_user_id="u-1", scan_id=first_scan["scan_id"],
                            display_name="First name")

    second_scan = service.scan(owner_user_id="u-1", source="mt5",
                               requested_kind="real", venue="mt5",
                               credentials={"login": "9010010", "password": "x",
                                            "server": "Correction-Server"})
    second = service.approve(owner_user_id="u-1", scan_id=second_scan["scan_id"],
                             display_name="Second name")

    assert second["idempotent"] is False  # a different scan, not a replayed one
    assert second["account"]["account_id"] == first["account"]["account_id"]

    rows = [row for row in registry.list_all()
            if row["venue_login"] == "9010010"]
    assert len(rows) == 1, rows
    assert rows[0]["display_name"] == "Second name"


def test_another_owners_pair_is_a_conflict(service, session):
    """A second user cannot claim a login/server someone else already owns."""
    service._probes["mt5"] = FakeProbe(_verified_mt5(
        login="9010011", server="Conflict-Server"))

    mine = service.scan(owner_user_id="u-1", source="mt5",
                        requested_kind="real", venue="mt5",
                        credentials={"login": "9010011", "password": "x",
                                     "server": "Conflict-Server"})
    owned = service.approve(owner_user_id="u-1", scan_id=mine["scan_id"])

    theirs = service.scan(owner_user_id="u-2", source="mt5",
                          requested_kind="real", venue="mt5",
                          credentials={"login": "9010011", "password": "x",
                                       "server": "Conflict-Server"})
    with pytest.raises(OnboardingError) as exc:
        service.approve(owner_user_id="u-2", scan_id=theirs["scan_id"])

    assert exc.value.reason == "account_conflict"
    assert exc.value.status == 409
    # The refusal must not re-home the account it refused to hand over.
    registry = AccountRegistryRepository(session=session)
    row = registry.get_by_identity("mt5", "9010011", "Conflict-Server")
    assert row["account_id"] == owned["account"]["account_id"]
    assert row["owner_user_id"] == "u-1"


def test_probe_evidence_beats_the_declared_kind(service):
    result = service.scan(owner_user_id="u-1", source="mt5",
                          requested_kind="demo", venue="mt5",
                          credentials={"login": "TEST-ACCT-ONBOARD", "password": "x",
                                       "server": "FTTrading-Server"})
    report = result["report"]
    assert report["account_kind"] == "real"
    assert report["kind_confirmed"] is False
    assert report["approval"]["requires_acknowledgement"] is True
    assert any(u["code"] == "account_kind_unconfirmed"
               for u in report["uncertainties"])

    with pytest.raises(OnboardingError) as exc:
        service.approve(owner_user_id="u-1", scan_id=result["scan_id"])
    assert exc.value.reason == "acknowledgement_required"

    approved = service.approve(owner_user_id="u-1", scan_id=result["scan_id"],
                               acknowledge_unverified=True)
    assert approved["account"]["binding_source"] == "onboarding:verified_scan"


def test_contest_mode_without_binding_is_refused(service):
    service._probes["mt5"] = FakeProbe(
        _verified_mt5(trade_mode=MT5_TRADE_MODE_CONTEST))
    result = service.scan(owner_user_id="u-1", source="mt5",
                          requested_kind="real", venue="mt5",
                          credentials={"login": "TEST-ACCT-ONBOARD", "password": "x",
                                       "server": "FTTrading-Server"})
    assert result["report"]["account_kind"] == "unknown"
    assert "challenge_requires_binding" in result["report"]["approval"]["refusals"]


def test_demo_from_evidence_is_confirmed(service):
    service._probes["mt5"] = FakeProbe(
        _verified_mt5(trade_mode=MT5_TRADE_MODE_DEMO))
    result = service.scan(owner_user_id="u-1", source="mt5",
                          requested_kind="demo", venue="mt5",
                          credentials={"login": "TEST-ACCT-ONBOARD", "password": "x",
                                       "server": "FTTrading-Server"})
    assert result["report"]["account_kind"] == "demo"
    assert result["report"]["kind_confirmed"] is True
    assert result["report"]["kind_basis"] == f"probe:trade_mode={MT5_TRADE_MODE_DEMO}"


def test_unverified_requires_explicit_acknowledgement(service, session):
    service._probes["mt5"] = FakeProbe(ProbeResult(
        ok=False, probe_available=False, venue="mt5",
        reason="mt5_probe_disabled", detail="probe is off"))
    result = service.scan(owner_user_id="u-1", source="mt5",
                          requested_kind="real", venue="mt5",
                          credentials={"login": "TEST-ACCT-ONBOARD", "password": "x",
                                       "server": "Unverified-Server"})
    report = result["report"]
    assert report["verification"]["status"] == "unverified"
    assert report["kind_basis"] == "asserted"
    assert report["approval"]["requires_acknowledgement"] is True

    with pytest.raises(OnboardingError) as exc:
        service.approve(owner_user_id="u-1", scan_id=result["scan_id"])
    assert exc.value.reason == "acknowledgement_required"

    approved = service.approve(owner_user_id="u-1", scan_id=result["scan_id"],
                               acknowledge_unverified=True)
    assert approved["account"]["binding_source"] == \
        "onboarding:unverified_acknowledged"
    # An unverified pair must NOT become discovery memory.
    assert OnboardingRepository(session=session).find_servers(
        hint="Unverified-Server") == []


def test_direct_registration_is_unverified_and_does_not_arm_or_store_secrets(
        service):
    from persistence.repositories_accounts import AccountConnectionRepository

    result = service.register_unverified(
        owner_user_id="u-1", source="mt5", venue="mt5",
        venue_login="DIRECT-REAL-1", venue_server="Direct-Server",
        account_kind="real", display_name="Direct real account")

    assert result["account_kind"] == "real"
    assert result["kind_basis"] == "asserted"
    assert result["verification"] == "unverified"
    assert result["credentials_stored"] is False
    assert result["baseline_created"] is False
    assert result["arms_trading"] is False
    assert result["account"]["owner_user_id"] == "u-1"
    assert result["account"]["binding_source"] == "direct:unverified_assertion"
    connections = AccountConnectionRepository(
        session=service._registry._session).list_for_account(
            result["account"]["account_id"])
    assert [row["connection_kind"] for row in connections] == ["mt5_terminal"]


def test_direct_challenge_registration_keeps_binding_and_policy_gate(
        service, session):
    login = "DIRECT-CHALLENGE-1"
    server = "Direct-Challenge-Server"
    with pytest.raises(OnboardingError) as exc:
        service.register_unverified(
            owner_user_id="u-1", source="mt5", venue="mt5",
            venue_login=login, venue_server=server, account_kind="challenge",
            provider="For Traders",
            provider_product_type="tournament_free_entry")
    assert exc.value.reason == "challenge_requires_binding"

    _seed_challenge(session, login=login, server=server, with_policy=False)
    with pytest.raises(OnboardingError) as exc:
        service.register_unverified(
            owner_user_id="u-1", source="mt5", venue="mt5",
            venue_login=login, venue_server=server, account_kind="challenge",
            provider="For Traders",
            provider_product_type="tournament_free_entry")
    assert exc.value.reason == "challenge_requires_policy"

    _seed_challenge(session, login=login, server=server, with_policy=True)
    result = service.register_unverified(
        owner_user_id="u-1", source="mt5", venue="mt5",
        venue_login=login, venue_server=server, account_kind="challenge",
        provider="For Traders",
        provider_product_type="tournament_free_entry")
    assert result["kind_basis"] == "binding+policy"
    assert result["verification"] == "unverified"
    assert result["account"]["provider"] == "ForTraders"
    assert result["account"]["program"] == "FTMO-100K"
    assert result["account"]["provider_product_type"] == "tournament_free_entry"


def test_fortraders_product_label_does_not_infer_kind_or_require_policy(service):
    result = service.register_unverified(
        owner_user_id="u-1", source="mt5", venue="mt5",
        venue_login="FORTRADERS-PRODUCT-1",
        venue_server="ForTraders-Server", account_kind="real",
        provider="For Traders", provider_product_type="forex_fast_1_step")

    assert result["account_kind"] == "real"
    assert result["kind_basis"] == "asserted"
    assert result["account"]["provider_product_type"] == "forex_fast_1_step"
    assert result["account"]["program"] == ""


def test_monthly_tournament_template_persists_without_binding_or_baseline(service):
    result = service.register_unverified(
        owner_user_id="u-1", source="mt5", venue="mt5",
        venue_login="MONTHLY-DEMO-1", venue_server="FTTrading-Server",
        account_kind="demo", provider="For Traders",
        tournament_template_id=MONTHLY_FORTRADERS_TOURNAMENT_ID,
    )

    account = result["account"]
    assert account["tournament_template_id"] == MONTHLY_FORTRADERS_TOURNAMENT_ID
    assert account["provider"] == "For Traders"
    assert account["program"] == ""
    assert account["binding_source"] == "direct:unverified_assertion"
    assert result["verification"] == "unverified"
    assert result["baseline_created"] is False
    assert result["arms_trading"] is False


def test_monthly_tournament_template_rejects_wrong_provider_or_account_kind(service):
    with pytest.raises(OnboardingError) as exc:
        service.register_unverified(
            owner_user_id="u-1", source="mt5", venue="mt5",
            venue_login="MONTHLY-WRONG-PROVIDER", venue_server="FTTrading-Server",
            account_kind="demo", provider="Other Broker",
            tournament_template_id=MONTHLY_FORTRADERS_TOURNAMENT_ID,
        )
    assert exc.value.reason == "tournament_template_provider_mismatch"

    with pytest.raises(OnboardingError) as exc:
        service.register_unverified(
            owner_user_id="u-1", source="mt5", venue="mt5",
            venue_login="MONTHLY-WRONG-KIND", venue_server="FTTrading-Server",
            account_kind="real", provider="For Traders",
            tournament_template_id=MONTHLY_FORTRADERS_TOURNAMENT_ID,
        )
    assert exc.value.reason == "tournament_template_requires_demo"


def test_verified_monthly_template_scan_approves_only_account_record(service):
    service._probes["mt5"] = FakeProbe(_verified_mt5(
        login="MONTHLY-VERIFIED-1", trade_mode=MT5_TRADE_MODE_DEMO))
    scan = service.scan(
        owner_user_id="u-1", source="mt5", requested_kind="demo", venue="mt5",
        provider="For Traders",
        tournament_template_id=MONTHLY_FORTRADERS_TOURNAMENT_ID,
        credentials={
            "login": "MONTHLY-VERIFIED-1",
            "password": "probe-only",
            "server": "FTTrading-Server",
        },
    )

    report = scan["report"]
    assert report["kind_confirmed"] is True
    assert report["identity"]["tournament_template_id"] == \
        MONTHLY_FORTRADERS_TOURNAMENT_ID
    assert report["risk_rules"]["known"] is False
    assert report["approval"]["requires_acknowledgement"] is False

    approved = service.approve(owner_user_id="u-1", scan_id=scan["scan_id"])
    account = approved["account"]
    assert account["tournament_template_id"] == MONTHLY_FORTRADERS_TOURNAMENT_ID
    assert account["program"] == ""
    assert account["binding_source"] == "onboarding:verified_scan"
    assert approved["credentials_stored"] is False
    assert approved["arms_trading"] is False


def test_fortraders_product_selection_rejects_unknown_disabled_and_wrong_paths(
        service):
    with pytest.raises(OnboardingError) as exc:
        service.register_unverified(
            owner_user_id="u-1", source="mt5", venue="mt5",
            venue_login="UNKNOWN-PRODUCT", venue_server="FT-Server",
            provider="For Traders", provider_product_type="not-in-catalog")
    assert exc.value.reason == "unknown_provider_product_type"

    with pytest.raises(OnboardingError) as exc:
        service.register_unverified(
            owner_user_id="u-1", source="mt5", venue="mt5",
            venue_login="NON-MT5-PRODUCT", venue_server="FT-Server",
            provider="For Traders", provider_product_type="futures_fast_1_step")
    assert exc.value.reason == "provider_product_not_mt5_selectable"

    with pytest.raises(OnboardingError) as exc:
        service.register_unverified(
            owner_user_id="u-1", source="cex", venue="binance",
            venue_login="CEX-PRODUCT", provider="For Traders",
            provider_product_type="forex_fast_1_step")
    assert exc.value.reason == "provider_product_requires_mt5"

    with pytest.raises(OnboardingError) as exc:
        service.register_unverified(
            owner_user_id="u-1", source="mt5", venue="mt5",
            venue_login="OTHER-PROVIDER", venue_server="Broker-Server",
            provider="Other Broker",
            provider_product_type="forex_fast_1_step")
    assert exc.value.reason == "provider_product_provider_mismatch"


def test_scan_approval_persists_unverified_product_label_without_changing_kind(
        service):
    scan = service.scan(
        owner_user_id="u-1", source="mt5", requested_kind="real", venue="mt5",
        provider="For Traders", provider_product_type="tournament_paid_entry",
        credentials={
            "login": "TEST-ACCT-ONBOARD",
            "password": "x",
            "server": "FTTrading-Server",
        })

    report = scan["report"]
    assert report["account_kind"] == "real"
    assert report["identity"]["provider"] == "For Traders"
    assert report["identity"]["provider_basis"] == "probe"
    assert report["identity"]["provider_observed"] == "ForTraders"
    assert report["identity"]["provider_program_type"] == "tournament"
    assert report["identity"]["provider_product_type"] == "tournament_paid_entry"
    assert report["identity"]["provider_product_type_basis"] == "user_asserted"
    approved = service.approve(
        owner_user_id="u-1", scan_id=scan["scan_id"])
    assert approved["account"]["provider_product_type"] == "tournament_paid_entry"


def test_fortraders_product_scan_rejects_a_conflicting_verified_company(service):
    service._probes["mt5"] = FakeProbe(ProbeResult(
        ok=True, venue="mt5", login="OTHER-PROVIDER-1", server="Broker-Server",
        provider="Other Broker", trade_mode=MT5_TRADE_MODE_REAL,
        permissions={"read": "verified", "trade": "unknown",
                     "withdraw": "unknown"}))

    with pytest.raises(OnboardingError) as exc:
        service.scan(
            owner_user_id="u-1", source="mt5", requested_kind="real",
            venue="mt5", provider="For Traders",
            provider_product_type="forex_fast_1_step",
            credentials={"login": "OTHER-PROVIDER-1", "password": "x",
                         "server": "Broker-Server"})

    assert exc.value.reason == "provider_product_provider_mismatch"
    assert exc.value.status == 409


def test_disabled_mt5_probe_does_not_require_or_store_a_password(service):
    from accounts.onboarding import MT5Probe

    service._probes["mt5"] = MT5Probe(enabled=False)
    result = service.scan(
        owner_user_id="u-1", source="mt5", requested_kind="real",
        venue="mt5",
        credentials={"login": "1400168", "server": "Unverified-Server"})

    assert result["report"]["verification"]["status"] == "unverified"
    assert result["report"]["approval"]["requires_acknowledgement"] is True
    assert "password" not in json.dumps(result, default=str)


def test_report_and_scan_row_never_contain_credentials(service, session):
    secret = "super-secret-password-value"
    result = service.scan(owner_user_id="u-1", source="mt5",
                          requested_kind="real", venue="mt5",
                          credentials={"login": "TEST-ACCT-ONBOARD", "password": secret,
                                       "server": "FTTrading-Server"})
    assert secret not in json.dumps(result, default=str)
    stored = OnboardingRepository(session=session).get_scan(result["scan_id"])
    assert secret not in json.dumps(stored, default=str)
    assert secret not in (stored.get("report") or {}).get("probe", {}).get(
        "detail", "")


def test_scan_expires(service):
    service.ttl_seconds = -1
    result = service.scan(owner_user_id="u-1", source="mt5",
                          requested_kind="real", venue="mt5",
                          credentials={"login": "TEST-ACCT-ONBOARD", "password": "x",
                                       "server": "FTTrading-Server"})
    with pytest.raises(OnboardingError) as exc:
        service.approve(owner_user_id="u-1", scan_id=result["scan_id"],
                        acknowledge_unverified=True)
    assert exc.value.reason == "scan_expired"
    assert exc.value.status == 410


def test_scan_belongs_to_its_owner(service):
    result = service.scan(owner_user_id="u-1", source="mt5",
                          requested_kind="real", venue="mt5",
                          credentials={"login": "TEST-ACCT-ONBOARD", "password": "x",
                                       "server": "FTTrading-Server"})
    with pytest.raises(OnboardingError) as exc:
        service.approve(owner_user_id="u-2", scan_id=result["scan_id"])
    assert exc.value.reason == "not_owner"
    assert exc.value.status == 403


def test_missing_credentials_are_named(service):
    with pytest.raises(OnboardingError) as exc:
        service.scan(owner_user_id="u-1", source="mt5",
                     requested_kind="real", venue="mt5",
                     credentials={"login": "TEST-ACCT-ONBOARD"})
    assert exc.value.reason == "credentials_incomplete"
    assert "password" in exc.value.payload["missing_fields"]
    assert "server" in exc.value.payload["missing_fields"]


def test_cex_scan_labels_asserted_login(service):
    result = service.scan(owner_user_id="u-1", source="cex",
                          requested_kind="real", venue="binance",
                          credentials={"login": "uid-123", "api_key": "k",
                                       "api_secret": "s"})
    report = result["report"]
    assert report["identity"]["venue"] == "binance"
    assert report["verification"]["status"] == "verified"
    assert report["permissions"]["trade"] == "unknown"
    assert any(u["code"] == "trade_permission_unknown"
               for u in report["uncertainties"])
    assert report["account_kind"] == "real"
    assert report["kind_confirmed"] is False
