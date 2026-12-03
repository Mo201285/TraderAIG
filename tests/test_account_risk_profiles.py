import sys
from pathlib import Path

import pytest
from sqlalchemy import delete

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from accounts.risk_profiles import (  # noqa: E402
    AccountRiskProfileError,
    AccountRiskProfileService,
)
from governance.identity import RiskPolicy  # noqa: E402
from persistence.db import bind_test_session  # noqa: E402
from persistence.models_accounts import AccountRecord  # noqa: E402
from persistence.repositories_accounts import (  # noqa: E402
    AccountRegistryRepository,
)


@pytest.fixture
def risk_profiles():
    session = bind_test_session()
    session.execute(delete(AccountRecord))
    session.commit()
    repo = AccountRegistryRepository(session)
    first = repo.register(venue="mt5", venue_login="RISK-A",
                         venue_server="S", owner_user_id="risk-owner")
    second = repo.register(venue="mt5", venue_login="RISK-B",
                           venue_server="S", owner_user_id="risk-owner")
    owner_policy = RiskPolicy(
        max_risk_per_trade=0.008,
        max_daily_loss=0.02,
        max_drawdown=0.08,
        max_open_positions=4,
        max_leverage=5.0,
    )
    service = AccountRiskProfileService(
        repo, owner_policy_for=lambda _: owner_policy)
    return service, first["account_id"], second["account_id"], owner_policy


def test_account_overrides_are_isolated_and_inherit_the_owner(risk_profiles):
    service, first, second, owner_policy = risk_profiles

    updated = service.update(first, {
        "max_risk_per_trade": 0.004,
        "max_daily_loss": 0.01,
    })

    assert updated["source"] == "account"
    assert updated["override"] == {
        "max_daily_loss": 0.01,
        "max_risk_per_trade": 0.004,
    }
    assert updated["policy"]["max_risk_per_trade"] == 0.004
    assert service.get(second)["source"] == "owner"
    assert service.get(second)["policy"] == owner_policy.as_dict()

    reset = service.reset(first)
    assert reset["source"] == "owner"
    assert reset["override"] == {}
    assert reset["policy"] == owner_policy.as_dict()


@pytest.mark.parametrize(
    "owner_limit, requested",
    [(0.008, 0.009), (0.05, 0.03)],
)
def test_account_policy_cannot_loosen_owner_or_institutional_limit(
        owner_limit, requested, risk_profiles):
    service, first, _, owner_policy = risk_profiles
    owner_policy.max_risk_per_trade = owner_limit

    with pytest.raises(AccountRiskProfileError) as error:
        service.update(first, {"max_risk_per_trade": requested})

    assert error.value.code == "risk_limit_cannot_be_loosened"


def test_tighter_owner_policy_clamps_an_existing_account_override(risk_profiles):
    service, first, _, owner_policy = risk_profiles
    service.update(first, {"max_risk_per_trade": 0.006})
    owner_policy.max_risk_per_trade = 0.004

    profile = service.get(first)

    assert profile["override"]["max_risk_per_trade"] == 0.006
    assert profile["policy"]["max_risk_per_trade"] == 0.004


def test_invalid_stored_policy_is_not_silently_ignored(risk_profiles):
    service, first, _, _ = risk_profiles
    service._repo.set_risk_policy(first, {"max_risk_per_trade": "invalid"})

    with pytest.raises(AccountRiskProfileError) as error:
        service.get(first)

    assert error.value.code == "invalid_stored_policy"


def test_one_position_only_can_be_enabled_per_account(risk_profiles):
    service, first, second, _ = risk_profiles

    updated = service.update(first, {"one_position_only": True})

    assert updated["override"] == {"one_position_only": True}
    assert updated["policy"]["one_position_only"] is True
    # The other account is untouched: per-account isolation.
    assert service.get(second)["policy"]["one_position_only"] is False


def test_one_position_only_cannot_be_disabled_when_owner_has_it_on(
        risk_profiles):
    service, first, _, owner_policy = risk_profiles
    owner_policy.one_position_only = True

    with pytest.raises(AccountRiskProfileError) as error:
        service.update(first, {"one_position_only": False})

    assert error.value.code == "risk_limit_cannot_be_loosened"


def test_one_position_only_rejects_a_non_boolean_override(risk_profiles):
    service, first, _, _ = risk_profiles

    with pytest.raises(AccountRiskProfileError) as error:
        service.update(first, {"one_position_only": "yes"})

    assert error.value.code == "invalid_stored_policy"


def test_reset_preserves_one_position_only_without_confirmation(
        risk_profiles):
    service, first, _, _ = risk_profiles
    service.update(first, {"one_position_only": True,
                          "max_risk_per_trade": 0.004})

    reset = service.reset(first)

    assert reset["override"] == {"one_position_only": True}
    assert reset["policy"]["one_position_only"] is True
    assert reset["policy"]["max_risk_per_trade"] == 0.008
    assert reset["one_position_only_dropped"] is False
    assert reset["one_position_only_preserved"] is True


def test_reset_with_confirmation_drops_flag_and_audits(risk_profiles):
    service, first, _, _ = risk_profiles
    service.update(first, {"one_position_only": True})
    seen = []

    reset = service.reset(first, confirm_drop_one_position_only=True,
                          actor="risk-owner",
                          audit=lambda *args: seen.append(args))

    assert reset["override"] == {}
    assert reset["policy"]["one_position_only"] is False
    assert reset["one_position_only_dropped"] is True
    assert reset["one_position_only_preserved"] is False
    assert len(seen) == 1
    actor, action, entity, entity_id, details = seen[0]
    assert actor == "risk-owner"
    assert action == "account.risk_policy.one_position_dropped"
    assert entity == "Account"
    assert entity_id == first
    assert details == {"via": "risk-policy reset", "confirmed": True}


def test_reset_with_confirmation_but_no_flag_writes_no_drop_audit(
        risk_profiles):
    service, first, _, _ = risk_profiles
    seen = []

    reset = service.reset(first, confirm_drop_one_position_only=True,
                          actor="risk-owner",
                          audit=lambda *args: seen.append(args))

    assert reset["override"] == {}
    assert reset["one_position_only_dropped"] is False
    assert reset["one_position_only_preserved"] is False
    assert seen == []
