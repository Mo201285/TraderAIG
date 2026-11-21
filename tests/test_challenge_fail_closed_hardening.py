"""Fail-closed seams for an unresolved tournament context.

Two readings used to fail open here:

* a binding that named no program, or two programs in force at once, was treated
  as "not a tournament account" -- switching every cap off at the moment the
  governing terms were least certain;
* a policy could report an UNKNOWN drawdown basis or an unregistered broker day
  boundary in its check list while the headline decision still read ALLOW.

Both are about the same mistake: letting the absence of an answer be read as
permission instead of as a reason to restrict.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from challenge import live  # noqa: E402
from challenge.policy import (  # noqa: E402
    ChallengePolicy,
    DrawdownType,
    InstrumentPolicy,
    Restriction,
    RuleValue,
)
from challenge.programs import ProgramDecision  # noqa: E402
from challenge.registry import PolicyRegistry  # noqa: E402
from challenge.service import ChallengeService  # noqa: E402
from core.state import AccountState, CanonicalState  # noqa: E402
from challenge.headroom import Permission  # noqa: E402

PROVIDER = "For Traders"
SERVER = "FTTrading-Server"
ACCOUNT = "FAIL-CLOSED-TEST"


def _state(login=ACCOUNT, server=SERVER) -> CanonicalState:
    store = CanonicalState()
    store.account = AccountState(login=login, broker="", server=server,
                                 balance=100_000.0, equity=100_000.0)
    return store


def _policy(**over) -> ChallengePolicy:
    base = dict(
        provider=PROVIDER, program="Clash", account_size=100_000.0,
        policy_version="v1", server=SERVER,
        profit_target=RuleValue.known(10_000.0, source="doc"),
        daily_loss_limit=RuleValue.known(5_000.0, source="doc"),
        max_drawdown=RuleValue.known(10_000.0, source="doc"),
        minimum_trading_days=RuleValue.known(5, source="doc"),
        max_leverage=RuleValue.known(100, source="doc"),
        drawdown_type=DrawdownType.STATIC,
        instruments=InstrumentPolicy(default=Restriction.ALLOWED),
        overnight=Restriction.ALLOWED,
        weekend=Restriction.ALLOWED,
        server_utc_offset_hours=3.0,
    )
    base.update(over)
    return ChallengePolicy(**base)


def _service(policy: ChallengePolicy) -> ChallengeService:
    svc = ChallengeService(registry=PolicyRegistry(), store=None)
    svc.declare_baseline(ACCOUNT, 100_000.0, source="published terms", verified=True)
    return svc


@pytest.mark.parametrize("reason", ["ambiguous", "binding_without_program"])
def test_unresolved_tournament_context_is_not_an_unmanaged_account(
    monkeypatch, reason,
):
    """A binding with no program, or two programs at once, refuses entries.

    The previous fall-through gave `applies=False`, which the status reads as
    "no tournament governs this account" and therefore allows new entries.
    """
    decision = ProgramDecision(None, reason, "test detail", PROVIDER, SERVER)
    monkeypatch.setattr(live, "configured_provider", lambda *a, **k: PROVIDER)

    class _Service:
        def resolve_account_program(self, provider, *, login=None, server=None):
            return decision

    import challenge.service as service_module
    monkeypatch.setattr(service_module, "challenge_service", _Service())

    status = live.tournament_status(_state())

    assert status.applies is True
    assert status.policy is None
    assert status.managed is False
    assert status.reason == reason
    assert status.can_open_new_position is False
    assert status.refusal_reason() == "policy_unknown"
    payload = status.as_dict()
    assert payload["can_open_new_position"] is False
    assert payload["clock_known"] is False


def test_missing_broker_day_boundary_downgrades_the_headline_to_protect():
    """An unscorable daily-loss dimension cannot coexist with an ALLOW verdict."""
    policy = _policy(server_utc_offset_hours=None)
    assert "server_utc_offset_hours" in policy.missing_rules()

    report = _service(policy).evaluate(ACCOUNT, policy, equity=100_000.0,
                                       balance=100_000.0)

    assert report["decision"]["permission"] == Permission.PROTECT.value
    assert any("server_utc_offset_hours" in r
               for r in report["blocking_reasons"])


def test_unknown_drawdown_basis_downgrades_the_headline_to_protect():
    """The check list saying UNKNOWN is not enough if the headline says ALLOW."""
    policy = _policy(drawdown_type=None)
    assert "drawdown_type" in policy.missing_rules()

    report = _service(policy).evaluate(ACCOUNT, policy, equity=100_000.0,
                                       balance=100_000.0)

    assert report["decision"]["permission"] == Permission.PROTECT.value
    assert any("drawdown_type" in r for r in report["blocking_reasons"])
