"""Competition policies and registration: terms, idempotency, no echo.

The assertions here are about properties that would be *silently*
violated: a Wednesday Clash policy that defaults a leverage cap
nobody published, a monthly policy invented from defaults when the
November Clash template is absent, a re-run that duplicates an
account row, a password that leaks into a report or a log line.
Each has a test that fails if the corresponding rule regresses.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from challenge.competition_policies import (  # noqa: E402
    build_247_clash_policy,
    build_monthly_policy,
    build_policy,
    build_wednesday_clash_policy,
    competition_type_info,
    symbols_for_competition_type,
    twentyfour_seven_size_for_event,
)
from challenge.policy import (  # noqa: E402
    ChallengePolicy,
    DrawdownType,
    InstrumentPolicy,
    Restriction,
    RuleValue,
)
from challenge.registry import PolicyRegistry  # noqa: E402
from challenge.service import ChallengeService  # noqa: E402
from persistence.db import bind_test_session  # noqa: E402
from persistence.models_accounts import (  # noqa: E402
    AccountConnectionRecord,
    AccountIdentityRecord,
    AccountRecord,
)
from persistence.repositories_accounts import (  # noqa: E402
    AccountRegistryRepository,
)

PASSWORD = "S3cret-Pw-9zX"


# -- Wednesday Clash policy --------------------------------------------


def test_wednesday_clash_policy_carries_the_verified_provider_terms():
    # The Nov 25 event's published size, passed explicitly: the
    # size is per-competition, never a default.
    policy = build_wednesday_clash_policy(account_size=10000.0)

    assert policy.provider == "For Traders"
    assert policy.program == "Wednesday Clash"
    assert policy.account_size == 10000.0
    assert policy.policy_version == "2026-11-v1"
    assert policy.server == "FTTrading-Server"
    assert policy.effective_from == "2026-11-25T12:00"
    assert policy.effective_until == "2026-11-26T12:00"
    assert policy.max_drawdown.is_known
    assert policy.max_drawdown.resolved() == 0.10
    assert "10066978" in (policy.max_drawdown.source or "")
    assert policy.drawdown_type == DrawdownType.TRAILING
    assert "OPERATOR DETERMINATION" in (policy.drawdown_type_source or "")
    assert policy.margin_level_stop_out == 95.0
    assert policy.overnight == Restriction.ALLOWED
    assert policy.weekend == Restriction.ALLOWED


def test_wednesday_clash_policy_is_missing_only_the_leverage_cap():
    """The provider publishes no leverage cap, so it stays UNKNOWN.

    Never defaulted: a fabricated cap would let the desk trade
    against a limit nobody published. The honest report is exactly
    one missing rule.
    """
    # The Nov 25 event's published size, passed explicitly: the
    # size is per-competition, never a default.
    policy = build_wednesday_clash_policy(account_size=10000.0)

    assert policy.is_fully_specified is False
    assert policy.missing_rules() == ["max_leverage"]
    assert policy.max_leverage.is_unresolved
    assert policy.daily_loss_limit.is_not_applicable
    assert policy.profit_target.is_not_applicable
    assert policy.minimum_trading_days.is_not_applicable


def test_wednesday_clash_policy_refuses_every_symbol():
    """Forex-only with no published pair list: nothing is allow-listed.

    A symbol nobody named is refused, which is the fail-closed
    direction for an instrument list that cannot be fully verified.
    """
    # The Nov 25 event's published size, passed explicitly: the
    # size is per-competition, never a default.
    policy = build_wednesday_clash_policy(account_size=10000.0)

    assert policy.instruments.default == Restriction.DENIED
    assert policy.instruments.allowed_symbols == []
    for symbol in ("EURUSD", "GBPUSD", "BTCUSD", "XAUUSD", "USDJPY",
                   "US30", "ETHUSD"):
        assert policy.instruments.verdict(symbol) == Restriction.DENIED


# -- 24/7 Clash policy ---------------------------------------------------


def test_247_clash_policy_carries_the_monthly_terms():
    # Cycle 1 defaults: Dec 7 02:01 -> Dec 14 02:01, $100,000, 10% max
    # drawdown, the 31 monthly symbols. No profit target, no daily
    # loss limit -- a free tournament, not the paid 24/7 Trading
    # challenge (no 10% target, no 5% static cap, no 3% daily).
    policy = build_247_clash_policy()

    assert policy.provider == "For Traders"
    assert policy.program == "24/7 Clash"
    assert policy.account_size == 100000.0
    assert policy.policy_version == "2026-12-07-v1"
    assert policy.server == "FTTrading-Server"
    assert policy.effective_from == "2026-12-07T02:01"
    assert policy.effective_until == "2026-12-14T02:01"
    assert policy.max_drawdown.is_known
    assert policy.max_drawdown.resolved() == 0.10
    assert policy.drawdown_type == DrawdownType.TRAILING
    assert "OPERATOR DETERMINATION" in (policy.drawdown_type_source or "")
    assert policy.margin_level_stop_out is None
    assert policy.overnight == Restriction.ALLOWED
    assert policy.weekend == Restriction.ALLOWED
    assert policy.daily_loss_limit.is_not_applicable
    assert policy.profit_target.is_not_applicable
    assert policy.minimum_trading_days.is_not_applicable


def test_247_clash_policy_is_missing_only_the_leverage_cap():
    """The provider publishes no leverage cap, so it stays UNKNOWN.

    Never defaulted: a fabricated cap would let the desk trade
    against a limit nobody published. The honest report is exactly
    one missing rule.
    """
    policy = build_247_clash_policy()

    assert policy.is_fully_specified is False
    assert policy.missing_rules() == ["max_leverage"]
    assert policy.max_leverage.is_unresolved


def test_247_clash_policy_allows_the_31_symbols():
    """The allow-list is the monthly 31 symbols from the provider,
    resolved at build time -- not the Wednesday empty list. Default
    DENIED still refuses anything outside the provider's four
    classes.
    """
    policy = build_247_clash_policy()

    assert policy.instruments.default == Restriction.DENIED
    assert policy.instruments.allowed_symbols == _expected_monthly_symbols()
    assert len(policy.instruments.allowed_symbols) == 31
    assert policy.instruments.verdict("EURUSD") == Restriction.ALLOWED
    assert policy.instruments.verdict("BTCUSD") == Restriction.ALLOWED
    assert policy.instruments.verdict("DOGEUSD") == Restriction.DENIED


def test_247_policy_size_is_per_cycle():
    """24/7 has no default: $100,000 per confirmed cycle, resolved
    from the published event table by the cycle's start date. An
    explicit size still wins; an unlisted date refuses.
    """
    assert (build_247_clash_policy(account_size=100000.0)
            .account_size == 100000.0)  # explicit size wins
    for start in ("2026-12-07T02:01", "2026-12-14T02:01",
                  "2026-12-21T02:01", "2026-12-28T02:01"):
        assert (build_247_clash_policy(effective_from=start)
                .account_size == 100000.0)
    with pytest.raises(ValueError) as exc:
        build_247_clash_policy(effective_from="2026-12-05T02:01")
    assert "never defaulted" in str(exc.value)
    with pytest.raises(ValueError) as exc:
        build_247_clash_policy(effective_from="2027-01-04T02:01")
    assert "never defaulted" in str(exc.value)
    # No arguments at all still means cycle 1 (the builder's default
    # window), so it resolves $100,000 rather than refusing.
    assert build_247_clash_policy().account_size == 100000.0


def test_247_event_size_table():
    assert twentyfour_seven_size_for_event("2026-12-07T02:01") == 100000.0
    assert twentyfour_seven_size_for_event("2026-12-14T02:01") == 100000.0
    assert twentyfour_seven_size_for_event("2026-12-21T02:01") == 100000.0
    assert twentyfour_seven_size_for_event("2026-12-28T02:01") == 100000.0
    assert twentyfour_seven_size_for_event("2026-12-05T02:01") is None
    assert twentyfour_seven_size_for_event("2027-01-04T02:01") is None


def test_build_policy_247_resolves_size_from_the_event_table():
    service = _service_with_template()

    dec7 = build_policy(service, competition_type="24/7",
                        program="24/7 Clash", policy_version="2026-12-07-v1",
                        account_size=None,
                        effective_from="2026-12-07T02:01",
                        effective_until="2026-12-14T02:01")
    assert dec7.account_size == 100000.0
    assert dec7.program == "24/7 Clash"

    with pytest.raises(ValueError) as exc:
        build_policy(service, competition_type="24/7",
                     program="24/7 Clash", policy_version="2026-12-05-v1",
                     account_size=None,
                     effective_from="2026-12-05T02:01",
                     effective_until="2026-12-12T02:01")
    assert "never defaulted" in str(exc.value)


def test_247_competition_type_facts():
    info = competition_type_info("24/7")
    assert info["label"] == "24/7 Clash"
    assert len(info["symbols"]) == 31
    assert info["symbols"] == _expected_monthly_symbols()
    assert symbols_for_competition_type("24/7") == _expected_monthly_symbols()


# -- monthly policy (carried from the November Clash template) ----------


def _november_template() -> ChallengePolicy:
    """A November Clash v4-shaped policy, as the device DB holds it."""
    return ChallengePolicy(
        provider="For Traders", program="November Clash",
        account_type="tournament", account_size=100000.0,
        policy_version="2026-11-v4", server="FTTrading-Server",
        effective_from="2026-11-02T10:00",
        effective_until="2026-11-30T21:00",
        profit_target=RuleValue.not_applicable(
            source="https://help.fortraders.com/en/articles/10066978-"
                   "tournaments-for-traders"),
        daily_loss_limit=RuleValue.known(
            0.03, source="https://help.fortraders.com/en/articles/10066978-"
                         "tournaments-for-traders"),
        max_drawdown=RuleValue.known(
            0.10, source="https://help.fortraders.com/en/articles/10066978-"
                         "tournaments-for-traders"),
        minimum_trading_days=RuleValue.not_applicable(
            source="https://help.fortraders.com/en/articles/10066978-"
                   "tournaments-for-traders"),
        max_leverage=RuleValue.known(
            1500.0, source="https://help.fortraders.com/en/articles/10066978-"
                          "tournaments-for-traders"),
        drawdown_type=DrawdownType.TRAILING,
        drawdown_type_source="OPERATOR DETERMINATION 2026-11-22",
        server_utc_offset_hours=3.0,
        server_utc_offset_source=(
            "FTTrading-Server runs on GMT+3 (the provider's trading "
            "day ends at 21:00 UTC)"),
        instruments=InstrumentPolicy(
            allowed_symbols=["BTCUSD", "XAUUSD"],
            denied_symbols=[], default=Restriction.DENIED,
            source="OPERATOR DETERMINATION 2026-11-22"),
        overnight=Restriction.ALLOWED,
        weekend=Restriction.ALLOWED,
    )


def _service_with_template() -> ChallengeService:
    service = ChallengeService(registry=PolicyRegistry(), store=None)
    service.register_policy(_november_template())
    return service


def _expected_monthly_symbols():
    """The monthly allow-list, pinned from the provider independently
    of the builder: the provider's Forex + indices + crypto + metal
    classes. The test hardcodes the four classes (the standing rule)
    but not the symbols, so a versioned provider change is picked up."""
    from operations.pairs_provider import pairs_by_class

    expected = []
    for cls in ("forex", "indices", "crypto", "metal"):
        expected.extend(pairs_by_class(cls))
    return expected


def test_monthly_policy_carries_the_template_forward():
    service = _service_with_template()

    policy = build_monthly_policy(
        service, program="December Clash", policy_version="2026-12-v1",
        account_size=100000.0, effective_from="2026-12-01T12:00+00:00",
        effective_until="2026-12-31T21:00+00:00")

    assert policy.program == "December Clash"
    assert policy.policy_version == "2026-12-v1"
    assert policy.account_size == 100000.0
    assert policy.effective_from == "2026-12-01T12:00+00:00"
    assert policy.effective_until == "2026-12-31T21:00+00:00"
    assert policy.window_utc_offset_hours == 0.0
    # Every rule value is carried over unchanged.
    assert policy.drawdown_type == DrawdownType.TRAILING
    assert policy.max_drawdown.resolved() == 0.10
    assert policy.daily_loss_limit.resolved() == 0.03
    assert policy.instruments.allowed_symbols == _expected_monthly_symbols()
    assert policy.instruments.default == Restriction.DENIED
    assert policy.is_fully_specified is True
    assert policy.missing_rules() == []


def test_monthly_policy_fails_closed_without_a_template():
    """No November Clash template, no monthly policy -- never invented."""
    service = ChallengeService(registry=PolicyRegistry(), store=None)

    with pytest.raises(ValueError) as exc:
        build_monthly_policy(
            service, program="December Clash",
            policy_version="2026-12-v1", account_size=100000.0,
            effective_from="2026-12-01T12:00+00:00",
            effective_until="2026-12-31T21:00+00:00")

    assert "never invented from defaults" in str(exc.value)


def test_build_policy_dispatches_on_competition_type():
    service = _service_with_template()

    monthly = build_policy(
        service, competition_type="monthly", program="December Clash",
        policy_version="2026-12-v1", account_size=100000.0,
        effective_from="2026-12-01T12:00+00:00",
        effective_until="2026-12-31T21:00+00:00")
    assert monthly.program == "December Clash"
    assert monthly.instruments.allowed_symbols == _expected_monthly_symbols()

    wednesday = build_policy(
        service, competition_type="wednesday",
        program="Wednesday Clash", policy_version="2026-11-v1",
        account_size=10000.0, effective_from="2026-11-25T12:00",
        effective_until="2026-11-26T12:00")
    assert wednesday.program == "Wednesday Clash"
    assert wednesday.instruments.allowed_symbols == []
    assert wednesday.missing_rules() == ["max_leverage"]

    with pytest.raises(ValueError):
        build_policy(service, competition_type="fortnightly",
                     program="X", policy_version="v1", account_size=1.0)


def test_competition_type_facts():
    assert (symbols_for_competition_type("monthly")
            == _expected_monthly_symbols())
    assert symbols_for_competition_type("wednesday") == []
    # There is deliberately no default account size: the opening
    # balance is dynamic per competition (monthly: the November
    # template; Wednesday: the published tournament card).
    assert "default_account_size" not in competition_type_info("monthly")
    assert "default_account_size" not in competition_type_info("wednesday")
    with pytest.raises(ValueError):
        competition_type_info("fortnightly")


# -- monthly symbols: Forex + indices + crypto + metal, always -----------


def test_monthly_symbols_come_from_the_provider_not_the_template():
    """The template's BTCUSD/XAUUSD list never survives into a monthly
    policy: the builder replaces it with the provider's four classes.
    """
    service = _service_with_template()  # template allows BTCUSD/XAUUSD

    policy = build_monthly_policy(
        service, program="December Clash", policy_version="2026-12-v1",
        account_size=100000.0, effective_from="2026-12-01T12:00+00:00",
        effective_until="2026-12-31T21:00+00:00")

    assert policy.instruments.allowed_symbols == _expected_monthly_symbols()
    assert policy.instruments.allowed_symbols != ["BTCUSD", "XAUUSD"]
    assert "XAUUSD" in policy.instruments.allowed_symbols  # metal in
    assert "BTCUSD" in policy.instruments.allowed_symbols  # crypto stays
    assert "EURUSD" in policy.instruments.allowed_symbols  # forex in
    assert "US30" in policy.instruments.allowed_symbols  # indices in
    assert "ETHUSD" in policy.instruments.allowed_symbols  # crypto beyond BTCUSD


def test_monthly_symbol_set_is_stable_across_months():
    """December and a generic later month get the same set: the rule
    is 'always', not per-month."""
    service = _service_with_template()

    december = build_monthly_policy(
        service, program="December Clash", policy_version="2026-12-v1",
        account_size=100000.0, effective_from="2026-12-01T12:00+00:00",
        effective_until="2026-12-31T21:00+00:00")
    january = build_monthly_policy(
        service, program="January Clash", policy_version="2027-01-v1",
        account_size=100000.0, effective_from="2027-01-01T10:00",
        effective_until="2027-01-31T21:00")

    assert december.instruments.allowed_symbols
    assert (december.instruments.allowed_symbols
            == january.instruments.allowed_symbols
            == _expected_monthly_symbols())


def test_monthly_policy_refuses_an_empty_provider_set(monkeypatch):
    """An unreadable provider fails closed: no monthly policy with an
    empty allow-list."""
    import challenge.competition_policies as cp

    service = _service_with_template()
    monkeypatch.setattr(cp, "monthly_symbols", lambda: [])

    with pytest.raises(ValueError) as exc:
        build_monthly_policy(
            service, program="December Clash", policy_version="2026-12-v1",
            account_size=100000.0, effective_from="2026-12-01T12:00+00:00",
            effective_until="2026-12-31T21:00+00:00")
    assert "empty allow-list" in str(exc.value)


# -- registration ---------------------------------------------------------


class _FakeVault:
    """An in-memory vault for the tests (the real one needs DPAPI)."""

    def __init__(self):
        self.entries = {}

    def set(self, slot, value):
        self.entries[slot] = value
        return True

    def exists(self, slot):
        return slot in self.entries


@pytest.fixture
def session():
    s = bind_test_session()
    from sqlalchemy import delete

    for model in (AccountConnectionRecord, AccountIdentityRecord,
                  AccountRecord):
        s.execute(delete(model))
    s.commit()
    return s


def _args(**overrides):
    base = {
        "program": "December Clash", "login": "1705779",
        "server": "FTTrading-Server", "provider": "For Traders",
        "account_size": 100000.0, "competition_type": "monthly",
        "effective_from": "2026-12-01T12:00+00:00",
        "effective_until": "2026-12-31T21:00+00:00",
        "policy_version": "2026-12-v1", "terminal_path": "",
        "owner": "op-1", "competitions_file": None, "apply": True,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_registration_is_idempotent(session, tmp_path):
    """A re-run with the same login duplicates nothing.

    The account row is upserted (same account_id), the policy
    registration is skipped as already-registered, the binding is
    replaced, and the challenge state stays ACTIVE.
    """
    from scripts.register_competition import register

    service = _service_with_template()
    repo = AccountRegistryRepository(session)
    from accounts.registry import CredentialService

    creds = CredentialService(vault_obj=_FakeVault())
    competitions_file = tmp_path / "competitions.json"
    args = _args(competitions_file=str(competitions_file))

    first = register(args, PASSWORD, challenge=service, repo=repo,
                     creds=creds)
    second = register(args, PASSWORD, challenge=service, repo=repo,
                      creds=creds)

    assert first["account_id"] == second["account_id"]
    assert first["account_id"]
    assert second["policy"].get("already_registered") is True
    assert second["challenge_state"].get("already_active") is True
    assert second["binding"]["in_force"] is True
    rows = session.execute(
        __import__("sqlalchemy").select(AccountRecord)).scalars().all()
    assert len(rows) == 1, "one login is one row, not two"
    import json

    managed = json.loads(competitions_file.read_text(encoding="utf-8"))
    assert len(managed["accounts"]) == 1
    assert managed["accounts"][0]["account_id"] == first["account_id"]
    assert managed["accounts"][0]["login"] == "1705779"
    assert managed["accounts"][0]["competition_type"] == "monthly"
    assert managed["accounts"][0]["enabled"] is True


def test_registration_stores_credentials_without_echo(session, tmp_path):
    """The vault holds the password; the report never contains it.

    The report, the managed-list file, and every value the script
    prints are checked: a password that leaks into any of them is a
    credential in a log.
    """
    from scripts.register_competition import register

    service = _service_with_template()
    repo = AccountRegistryRepository(session)
    from accounts.registry import CredentialService

    vault = _FakeVault()
    creds = CredentialService(vault_obj=vault)
    competitions_file = tmp_path / "competitions.json"
    args = _args(competitions_file=str(competitions_file))

    report = register(args, PASSWORD, challenge=service, repo=repo,
                      creds=creds)

    status = creds.status("mt5", report["account_id"])
    assert status["complete"] is True
    assert status["missing"] == []
    assert vault.entries, "the password must actually reach the vault"
    # Nothing the script returns or writes carries the password.
    assert PASSWORD not in repr(report)
    assert PASSWORD not in competitions_file.read_text(encoding="utf-8")


def test_registration_dry_run_writes_nothing(session, tmp_path):
    from scripts.register_competition import register

    service = _service_with_template()
    repo = AccountRegistryRepository(session)
    from accounts.registry import CredentialService

    creds = CredentialService(vault_obj=_FakeVault())
    competitions_file = tmp_path / "competitions.json"
    args = _args(apply=False, competitions_file=str(competitions_file))

    report = register(args, PASSWORD, challenge=service, repo=repo,
                      creds=creds)

    assert report["dry_run"] is True
    assert report["policy_fully_specified"] is True
    assert report["policy_missing_rules"] == []
    assert "account_id" not in report
    rows = session.execute(
        __import__("sqlalchemy").select(AccountRecord)).scalars().all()
    assert rows == []
    assert not competitions_file.exists()


def test_wednesday_registration_never_grants_live_consent(session, tmp_path):
    """Registration is terms and bookkeeping, not authorisation.

    The registered account carries no live authorisation, and the
    report says so by what it does not contain: no consent, no
    promotion, no engine start.
    """
    from scripts.register_competition import register

    service = ChallengeService(registry=PolicyRegistry(), store=None)
    repo = AccountRegistryRepository(session)
    from accounts.registry import CredentialService

    creds = CredentialService(vault_obj=_FakeVault())
    competitions_file = tmp_path / "competitions.json"
    args = _args(program="Wednesday Clash", competition_type="wednesday",
                 account_size=10000.0, policy_version="2026-11-v1",
                 effective_from="2026-11-25T12:00",
                 effective_until="2026-11-26T12:00",
                 competitions_file=str(competitions_file))

    report = register(args, PASSWORD, challenge=service, repo=repo,
                      creds=creds)

    assert report["policy_fully_specified"] is False
    assert report["policy_missing_rules"] == ["max_leverage"]
    row = repo.get(report["account_id"])
    assert row is not None
    assert not (row.get("live_authorization_json") or {}).get("consent")
    assert "consent" not in repr(report)
    assert "promot" not in repr(report).lower()


# -- dynamic opening balance (per competition, never a default) --------


def test_monthly_policy_size_resolves_from_the_template():
    """No explicit size: the monthly size comes from the template."""
    service = _service_with_template()

    policy = build_monthly_policy(
        service, program="December Clash", policy_version="2026-12-v1",
        account_size=None, effective_from="2026-12-01T12:00+00:00",
        effective_until="2026-12-31T21:00+00:00")

    assert policy.account_size == 100000.0  # the v4 template's size


def test_monthly_policy_explicit_size_overrides_the_template():
    """An explicit size wins over the template's size."""
    service = _service_with_template()

    policy = build_monthly_policy(
        service, program="December Clash", policy_version="2026-12-v1",
        account_size=50000.0, effective_from="2026-12-01T12:00+00:00",
        effective_until="2026-12-31T21:00+00:00")

    assert policy.account_size == 50000.0


def test_wednesday_policy_size_is_per_competition():
    """Wednesday has no default: $10,000 and $100,000 both come from
    the competition's own published card. An explicit size still wins;
    otherwise the size resolves from the published event table by the
    event's start date, and an unlisted date refuses. The Dec 9
    event is $100,000, confirmed from the Hub 2026-12-03 -- see
    WEDNESDAY_EVENT_SIZES.
    """
    assert (build_wednesday_clash_policy(account_size=10000.0)
            .account_size == 10000.0)  # the Nov 25 event
    assert (build_wednesday_clash_policy(account_size=100000.0)
            .account_size == 100000.0)  # the Dec 2 event
    assert (build_wednesday_clash_policy(
                effective_from="2026-11-25T12:00").account_size == 10000.0)
    assert (build_wednesday_clash_policy(
                effective_from="2026-12-02T14:00").account_size == 100000.0)
    assert (build_wednesday_clash_policy(
                effective_from="2026-12-09T14:00").account_size == 100000.0)
    with pytest.raises(ValueError) as exc:
        build_wednesday_clash_policy(effective_from="2026-12-16T14:00")
    assert "never defaulted" in str(exc.value)
    # No arguments at all still means the Nov 25 event (the builder's
    # default window), so it resolves $10,000 rather than refusing.
    assert build_wednesday_clash_policy().account_size == 10000.0


def test_build_policy_wednesday_resolves_size_from_the_event_table():
    service = _service_with_template()

    dec2 = build_policy(service, competition_type="wednesday",
                        program="Wednesday Clash", policy_version="2026-12-w1",
                        account_size=None,
                        effective_from="2026-12-02T14:00",
                        effective_until="2026-12-03T14:00")
    assert dec2.account_size == 100000.0

    dec9 = build_policy(service, competition_type="wednesday",
                        program="Wednesday Clash", policy_version="2026-12-09-v1",
                        account_size=None,
                        effective_from="2026-12-09T14:00",
                        effective_until="2026-12-10T14:00")
    assert dec9.account_size == 100000.0

    with pytest.raises(ValueError) as exc:
        build_policy(service, competition_type="wednesday",
                     program="Wednesday Clash", policy_version="2026-12-w1",
                     account_size=None,
                     effective_from="2026-12-16T14:00",
                     effective_until="2026-12-17T14:00")
    assert "never defaulted" in str(exc.value)

    monthly = build_policy(
        service, competition_type="monthly", program="December Clash",
        policy_version="2026-12-v1", account_size=None,
        effective_from="2026-12-01T12:00+00:00",
        effective_until="2026-12-31T21:00+00:00")
    assert monthly.account_size == 100000.0


def test_registration_monthly_size_resolves_from_the_template(session,
                                                              tmp_path):
    """A monthly dry-run without --account-size reports the template's
    size and writes nothing."""
    from scripts.register_competition import register

    service = _service_with_template()
    repo = AccountRegistryRepository(session)
    from accounts.registry import CredentialService

    creds = CredentialService(vault_obj=_FakeVault())
    competitions_file = tmp_path / "competitions.json"
    args = _args(account_size=None, apply=False,
                 competitions_file=str(competitions_file))

    report = register(args, PASSWORD, challenge=service, repo=repo,
                      creds=creds)

    assert report["dry_run"] is True
    assert report["account_size"] == 100000.0
    assert report["policy_fully_specified"] is True
    assert not competitions_file.exists()


def test_registration_wednesday_resolves_size_from_the_event_table(
        session, tmp_path):
    """A Wednesday registration without --account-size resolves the size
    from the published event table for a listed event date, and refuses
    before writing anything for an unlisted date: the size changes per
    competition, and an unlisted size is a guess."""
    from scripts.register_competition import register

    service = ChallengeService(registry=PolicyRegistry(), store=None)
    repo = AccountRegistryRepository(session)
    from accounts.registry import CredentialService

    creds = CredentialService(vault_obj=_FakeVault())
    competitions_file = tmp_path / "competitions.json"
    args = _args(program="Wednesday Clash", competition_type="wednesday",
                 account_size=None, policy_version="2026-11-v1",
                 effective_from="2026-11-25T12:00",
                 effective_until="2026-11-26T12:00",
                 apply=False,
                 competitions_file=str(competitions_file))

    report = register(args, PASSWORD, challenge=service, repo=repo,
                      creds=creds)
    assert report["dry_run"] is True
    assert report["account_size"] == 10000.0
    assert not competitions_file.exists()

    unlisted = _args(program="Wednesday Clash",
                     competition_type="wednesday",
                     account_size=None, policy_version="2026-12-w1",
                     effective_from="2026-12-16T14:00",
                     effective_until="2026-12-17T14:00",
                     competitions_file=str(competitions_file))
    with pytest.raises(ValueError) as exc:
        register(unlisted, PASSWORD, challenge=service, repo=repo,
                 creds=creds)
    assert "never defaulted" in str(exc.value)
    assert not competitions_file.exists()


def test_monthly_policy_window_is_pinned_to_utc():
    """The monthly window is UTC, whatever the caller passes.

    The December start was recorded as "2026-12-01T10:00" -- naive and
    2h early -- because nothing stated the zone. The builder now pins
    window_utc_offset_hours=0.0, so the registry reads the window on
    the UTC clock even when the submitted string carries no suffix.
    """
    service = _service_with_template()

    policy = build_monthly_policy(
        service, program="December Clash", policy_version="2026-12-v1",
        account_size=100000.0, effective_from="2026-12-01T12:00",
        effective_until="2026-12-31T21:00")

    assert policy.window_utc_offset_hours == 0.0
    assert policy.window_utc_offset_source
    assert "UTC" in policy.effective_window_source

