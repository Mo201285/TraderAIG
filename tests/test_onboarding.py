"""Smart Account Onboarding: evidence-based classification and an honest approval.

This suite pins the properties that make onboarding safe rather than merely
convenient:

- a challenge account needs **both** a recorded binding and an in-force policy;
  a contest trade mode or a prop-firm-looking server name is not enough;
- the probe's evidence outranks the user's declaration, and a mismatch is named
  rather than silently accepted;
- a scan report never contains a credential, and it expires;
- an unverified scan can only be approved with an explicit acknowledgement;
- approval creates no MT5 account (step 4: the unified entry is the sole
  MT5 path; onboarding is device-operator discovery) and creates a CEX
  account row and nothing else -- no vault write, no engine start;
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



def test_binding_and_policy_classify_challenge_but_approve_is_closed(
        service, session):
    _seed_challenge(session)
    memory_before = len(OnboardingRepository(session=session).find_servers(
        hint="FTTrading"))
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

    # Classification is discovery; creation is the unified entry's alone.
    with pytest.raises(OnboardingError) as exc:
        service.approve(owner_user_id="u-1", scan_id=result["scan_id"])
    assert exc.value.reason == "mt5_onboarding_approve_closed"
    assert exc.value.status == 410
    # No new discovery memory was written by the refused approval
    # (earlier tests in this file may have seeded the shared store).
    memory = OnboardingRepository(session=session).find_servers(
        hint="FTTrading")
    assert not any(row["account_kind"] == "challenge"
                   and row["server"] == "FTTrading-Server"
                   and row["provider"] == "ForTraders"
                   for row in memory) or memory_before == len(memory)


def test_cex_approve_is_idempotent(service, session):
    result = service.scan(owner_user_id="u-1", source="cex",
                          requested_kind="real", venue="binance",
                          credentials={"login": "uid-idem", "api_key": "k",
                                       "api_secret": "s"})
    first = service.approve(owner_user_id="u-1", scan_id=result["scan_id"],
                            acknowledge_unverified=True)
    second = service.approve(owner_user_id="u-1", scan_id=result["scan_id"],
                             acknowledge_unverified=True)
    assert second["idempotent"] is True
    assert second["account"]["account_id"] == first["account"]["account_id"]
    assert first["arms_trading"] is False
    assert first["credentials_stored"] is False


def test_mt5_approve_never_creates_a_second_account(service, session):
    """Repeated MT5 scans approve nothing: no account row is minted
    outside the unified entry, however often discovery runs."""
    service._probes["mt5"] = FakeProbe(_verified_mt5(
        login="9010010", server="Correction-Server"))
    registry = AccountRegistryRepository(session=session)
    for _ in range(2):
        scan = service.scan(owner_user_id="u-1", source="mt5",
                            requested_kind="real", venue="mt5",
                            credentials={"login": "9010010", "password": "x",
                                         "server": "Correction-Server"})
        with pytest.raises(OnboardingError) as exc:
            service.approve(owner_user_id="u-1", scan_id=scan["scan_id"])
        assert exc.value.reason == "mt5_onboarding_approve_closed"
    assert [row for row in registry.list_all()
            if row["venue_login"] == "9010010"] == []


def test_another_owners_mt5_scan_still_cannot_approve(service, session):
    """Ownership conflicts are the unified entry's to refuse; onboarding
    approval creates nothing for either owner."""
    service._probes["mt5"] = FakeProbe(_verified_mt5(
        login="9010011", server="Conflict-Server"))
    for owner in ("u-1", "u-2"):
        scan = service.scan(owner_user_id=owner, source="mt5",
                            requested_kind="real", venue="mt5",
                            credentials={"login": "9010011", "password": "x",
                                         "server": "Conflict-Server"})
        with pytest.raises(OnboardingError) as exc:
            service.approve(owner_user_id=owner, scan_id=scan["scan_id"])
        assert exc.value.reason == "mt5_onboarding_approve_closed"
    registry = AccountRegistryRepository(session=session)
    assert registry.get_by_identity("mt5", "9010011", "Conflict-Server") is None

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

    with pytest.raises(OnboardingError) as exc:
        service.approve(owner_user_id="u-1", scan_id=result["scan_id"],
                        acknowledge_unverified=True)
    assert exc.value.reason == "mt5_onboarding_approve_closed"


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

    with pytest.raises(OnboardingError) as exc:
        service.approve(owner_user_id="u-1", scan_id=result["scan_id"],
                        acknowledge_unverified=True)
    assert exc.value.reason == "mt5_onboarding_approve_closed"
    # An unverified pair must NOT become discovery memory.
    assert OnboardingRepository(session=session).find_servers(
        hint="Unverified-Server") == []



def test_direct_mt5_registration_is_closed_and_cex_still_registers(service):
    with pytest.raises(OnboardingError) as exc:
        service.register_unverified(
            owner_user_id="u-1", source="mt5", venue="mt5",
            venue_login="DIRECT-REAL-1", venue_server="Direct-Server",
            account_kind="real", display_name="Direct real account")
    assert exc.value.reason == "mt5_direct_registration_closed"
    assert exc.value.status == 410

    result = service.register_unverified(
        owner_user_id="u-1", source="cex", venue="binance",
        venue_login="DIRECT-CEX-1", account_kind="real",
        display_name="Direct CEX account")
    assert result["account_kind"] == "real"
    assert result["verification"] == "unverified"
    assert result["credentials_stored"] is False
    assert result["arms_trading"] is False
    assert result["account"]["binding_source"] == "direct:unverified_assertion"


def test_direct_challenge_registration_is_closed_with_the_mt5_path(
        service, session):
    _seed_challenge(session, login="DIRECT-CHALLENGE-1",
                    server="Direct-Challenge-Server", with_policy=True)
    with pytest.raises(OnboardingError) as exc:
        service.register_unverified(
            owner_user_id="u-1", source="mt5", venue="mt5",
            venue_login="DIRECT-CHALLENGE-1",
            venue_server="Direct-Challenge-Server", account_kind="challenge",
            provider="For Traders",
            provider_product_type="tournament_free_entry")
    assert exc.value.reason == "mt5_direct_registration_closed"


def test_fortraders_product_label_scan_does_not_infer_kind(service):
    scan = service.scan(
        owner_user_id="u-1", source="mt5", requested_kind="real", venue="mt5",
        provider="For Traders", provider_product_type="forex_fast_1_step",
        credentials={"login": "FORTRADERS-PRODUCT-1", "password": "x",
                     "server": "ForTraders-Server"})
    report = scan["report"]
    assert report["account_kind"] == "real"
    assert report["identity"]["provider_product_type"] == "forex_fast_1_step"
    with pytest.raises(OnboardingError) as exc:
        service.approve(owner_user_id="u-1", scan_id=scan["scan_id"],
                        acknowledge_unverified=True)
    assert exc.value.reason == "mt5_onboarding_approve_closed"


def test_monthly_tournament_template_scan_creates_nothing(service):
    service._probes["mt5"] = FakeProbe(_verified_mt5(
        login="MONTHLY-DEMO-1", trade_mode=MT5_TRADE_MODE_DEMO))
    scan = service.scan(
        owner_user_id="u-1", source="mt5", requested_kind="demo", venue="mt5",
        provider="For Traders",
        tournament_template_id=MONTHLY_FORTRADERS_TOURNAMENT_ID,
        credentials={"login": "MONTHLY-DEMO-1", "password": "x",
                     "server": "FTTrading-Server"})
    assert scan["report"]["identity"]["tournament_template_id"] == \
        MONTHLY_FORTRADERS_TOURNAMENT_ID
    with pytest.raises(OnboardingError) as exc:
        service.approve(owner_user_id="u-1", scan_id=scan["scan_id"],
                        acknowledge_unverified=True)
    assert exc.value.reason == "mt5_onboarding_approve_closed"


def test_monthly_tournament_template_rejects_wrong_provider_or_account_kind(service):
    service._probes["mt5"] = FakeProbe(ProbeResult(
        ok=True, venue="mt5", login="MONTHLY-WRONG-PROVIDER",
        server="FTTrading-Server", provider="Other Broker",
        trade_mode=MT5_TRADE_MODE_DEMO,
        permissions={"read": "verified", "trade": "unknown",
                     "withdraw": "unknown"}))
    with pytest.raises(OnboardingError) as exc:
        service.scan(
            owner_user_id="u-1", source="mt5", requested_kind="demo",
            venue="mt5", provider="Other Broker",
            tournament_template_id=MONTHLY_FORTRADERS_TOURNAMENT_ID,
            credentials={"login": "MONTHLY-WRONG-PROVIDER", "password": "x",
                         "server": "FTTrading-Server"})
    assert exc.value.reason == "tournament_template_provider_mismatch"

    service._probes["mt5"] = FakeProbe(_verified_mt5(
        trade_mode=MT5_TRADE_MODE_DEMO))
    with pytest.raises(OnboardingError) as exc:
        service.scan(
            owner_user_id="u-1", source="mt5", requested_kind="real",
            venue="mt5", provider="For Traders",
            tournament_template_id=MONTHLY_FORTRADERS_TOURNAMENT_ID,
            credentials={"login": "MONTHLY-WRONG-KIND", "password": "x",
                         "server": "FTTrading-Server"})
    assert exc.value.reason == "tournament_template_requires_demo"


def test_verified_monthly_template_scan_approve_is_closed(service):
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
    with pytest.raises(OnboardingError) as exc:
        service.approve(owner_user_id="u-1", scan_id=scan["scan_id"])
    assert exc.value.reason == "mt5_onboarding_approve_closed"


def test_fortraders_product_selection_rejects_unknown_disabled_and_wrong_paths(
        service):
    with pytest.raises(OnboardingError) as exc:
        service.scan(
            owner_user_id="u-1", source="mt5", requested_kind="real",
            venue="mt5", provider="For Traders",
            provider_product_type="not-in-catalog",
            credentials={"login": "UNKNOWN-PRODUCT", "password": "x",
                         "server": "FT-Server"})
    assert exc.value.reason == "unknown_provider_product_type"

    with pytest.raises(OnboardingError) as exc:
        service.scan(
            owner_user_id="u-1", source="mt5", requested_kind="real",
            venue="mt5", provider="For Traders",
            provider_product_type="futures_fast_1_step",
            credentials={"login": "NON-MT5-PRODUCT", "password": "x",
                         "server": "FT-Server"})
    assert exc.value.reason == "provider_product_not_mt5_selectable"

    with pytest.raises(OnboardingError) as exc:
        service.register_unverified(
            owner_user_id="u-1", source="cex", venue="binance",
            venue_login="CEX-PRODUCT", provider="For Traders",
            provider_product_type="forex_fast_1_step")
    assert exc.value.reason == "provider_product_requires_mt5"

    service._probes["mt5"] = FakeProbe(ProbeResult(
        ok=True, venue="mt5", login="OTHER-PROVIDER", server="Broker-Server",
        provider="Other Broker", trade_mode=MT5_TRADE_MODE_REAL,
        permissions={"read": "verified", "trade": "unknown",
                     "withdraw": "unknown"}))
    with pytest.raises(OnboardingError) as exc:
        service.scan(
            owner_user_id="u-1", source="mt5", requested_kind="real",
            venue="mt5", provider="For Traders",
            provider_product_type="forex_fast_1_step",
            credentials={"login": "OTHER-PROVIDER", "password": "x",
                         "server": "Broker-Server"})
    assert exc.value.reason == "provider_product_provider_mismatch"

def test_scan_labels_unverified_product_without_changing_kind(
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
    with pytest.raises(OnboardingError) as exc:
        service.approve(owner_user_id="u-1", scan_id=scan["scan_id"],
                        acknowledge_unverified=True)
    assert exc.value.reason == "mt5_onboarding_approve_closed"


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
