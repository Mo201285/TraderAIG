"""Launch-readiness gate: pure evidence checks on a settings object.

``operations.launch.assess`` takes the *live* configuration and reports, from
the real values, whether the hard preconditions for accepting live orders are
met. It never enables anything, so these tests only inspect the report the
gate produces for a given (fake) config.
"""

import json
from types import SimpleNamespace

import pytest

from operations.launch import (
    ADVISORY,
    HARD,
    assess,
    cex_armed,
    collect_mt5_runtime_checks,
    mt5_armed,
    payments_armed,
)


@pytest.fixture(autouse=True)
def _mt5_live_consent_off(monkeypatch):
    monkeypatch.delenv("MT5_LIVE_TRADING", raising=False)


def _mt5(terminal="C:/MT5/terminal64.exe", login=1000, server="MetaQuotes-Demo"):
    return SimpleNamespace(terminal_path=terminal, login=login, server=server)


def _cex(mode="paper", live_allowed=False, venue="binance",
         binance_key="", binance_secret="",
         okx_key="", okx_secret="", okx_passphrase="",
         bybit_key="", bybit_secret=""):
    return SimpleNamespace(
        mode=mode, live_allowed=live_allowed, venue=venue,
        binance_api_key=binance_key, binance_api_secret=binance_secret,
        okx_api_key=okx_key, okx_api_secret=okx_secret,
        okx_passphrase=okx_passphrase,
        bybit_api_key=bybit_key, bybit_api_secret=bybit_secret)


def _payments(mode="sandbox", live_allowed=False, provider="sandbox",
              stripe_secret="", pi_key=""):
    return SimpleNamespace(
        mode=mode, live_allowed=live_allowed, provider=provider,
        stripe_secret_key=stripe_secret, pi_api_key=pi_key)


def _settings(mt5=None, cex=None, payments=None):
    # default = everything off: no login, paper CEX, sandbox payments
    return SimpleNamespace(
        mt5=mt5 or _mt5(login=0), cex=cex or _cex(),
        payments=payments or _payments())


def _ids(report):
    return {c["id"] for c in report["checks"]}


def _ok(report, identifier):
    for c in report["checks"]:
        if c["id"] == identifier:
            return c["ok"]
    raise KeyError(identifier)


def _passing_mt5_runtime_checks():
    return [
        {"id": identifier, "label": identifier, "ok": True,
         "severity": HARD, "detail": "verified"}
        for identifier in (
            "mt5_live_consent", "mt5_auth_enforced",
            "mt5_account_registered", "mt5_account_live_authorization",
            "mt5_owner_can_trade",
            "mt5_risk_policy_valid", "mt5_challenge_binding",
            "mt5_challenge_policy", "mt5_challenge_baseline",
            "mt5_strategy_eligible", "mt5_account_connected",
            "mt5_session_live_authorized",
            "mt5_reconciliation_fresh",
        )
    ]


def test_default_all_off_refuses_to_be_ready():
    """Out of the box the gate must say NOT ready, naming the hard blockers."""
    report = assess(_settings(), enforcement=False)
    assert report["ready"] is False
    assert "auth_enforced" in report["blocking"]
    assert "live_rail_armed" in report["blocking"]
    assert "live_gates_consistent" not in report["blocking"]
    assert report["is_authorisation"] is False
    assert report["trade_authority"] == "risk/governor.py"


def test_enforcement_alone_is_not_enough():
    """Auth on with no live rail must still refuse."""
    report = assess(_settings(), enforcement=True)
    assert report["ready"] is False
    assert "live_rail_armed" in report["blocking"]
    assert "auth_enforced" not in report["blocking"]


def test_mt5_rail_with_enforcement_is_ready():
    report = assess(_settings(mt5=_mt5()), enforcement=True,
                    mt5_live_allowed=True,
                    mt5_runtime_checks=_passing_mt5_runtime_checks())
    assert report["ready"] is True
    assert report["blocking"] == []


def test_mt5_rail_without_operator_consent_is_not_armed():
    report = assess(_settings(mt5=_mt5()), enforcement=True,
                    mt5_live_allowed=False)
    assert report["ready"] is False
    assert "live_rail_armed" in report["blocking"]
    assert _ok(report, "mt5_ready") is False


def test_mt5_live_consent_without_configured_terminal_is_inconsistent():
    report = assess(_settings(), enforcement=True, mt5_live_allowed=True,
                    mt5_runtime_checks=_passing_mt5_runtime_checks())
    assert report["ready"] is False
    assert "live_rail_armed" in report["blocking"]
    assert "live_gates_consistent" in report["blocking"]


def test_mt5_runtime_checks_are_required_when_rail_is_armed():
    report = assess(_settings(mt5=_mt5()), enforcement=True,
                    mt5_live_allowed=True)
    assert report["ready"] is False
    assert "mt5_runtime_evidence" in report["blocking"]


def test_cex_live_with_keys_is_ready():
    cex = _cex(mode="live", live_allowed=True, binance_key="k", binance_secret="s")
    report = assess(_settings(cex=cex), enforcement=True)
    assert _ok(report, "live_rail_armed") is True
    assert _ok(report, "live_gates_consistent") is True
    assert report["ready"] is True


def test_cex_half_armed_gate_blocks():
    """live_allowed on with no keys is a misconfiguration, not a launch."""
    cex = _cex(mode="live", live_allowed=True)
    report = assess(_settings(cex=cex), enforcement=True)
    assert report["ready"] is False
    assert "live_rail_armed" in report["blocking"]
    assert "live_gates_consistent" in report["blocking"]
    assert _ok(report, "cex_ready") is False


def test_okx_requires_passphrase():
    partial = _cex(mode="live", live_allowed=True, venue="okx",
                   okx_key="k", okx_secret="s")
    assert _ok(assess(_settings(cex=partial), enforcement=True),
               "live_gates_consistent") is False
    complete = _cex(mode="live", live_allowed=True, venue="okx",
                    okx_key="k", okx_secret="s", okx_passphrase="p")
    assert _ok(assess(_settings(cex=complete), enforcement=True),
               "live_gates_consistent") is True


def test_payments_half_armed_gate_blocks():
    """A payments live gate on without its provider key is blocking too."""
    pay = _payments(mode="live", live_allowed=True, provider="stripe")
    report = assess(_settings(payments=pay), enforcement=True)
    assert report["ready"] is False
    assert "live_gates_consistent" in report["blocking"]


def test_payments_armed_is_consistent():
    pay = _payments(mode="live", live_allowed=True, provider="stripe",
                    stripe_secret="sk-live-x")
    cex = _cex(mode="live", live_allowed=True,
               binance_key="k", binance_secret="s")
    report = assess(_settings(cex=cex, payments=pay), enforcement=True)
    assert _ok(report, "live_gates_consistent") is True
    assert _ok(report, "payments_ready") is True
    assert report["ready"] is True


def test_mt5_priority_helpers():
    assert mt5_armed(_mt5()) is True
    assert mt5_armed(_mt5(login=0)) is False
    assert mt5_armed(_mt5(login="not-a-login")) is False
    assert mt5_armed(_mt5(terminal="")) is False
    assert cex_armed(_cex(mode="live", live_allowed=True,
                          binance_key="k", binance_secret="s")) is True
    assert cex_armed(_cex(mode="paper", live_allowed=True,
                          binance_key="k", binance_secret="s")) is False
    assert payments_armed(_payments(mode="live", live_allowed=True,
                                    provider="stripe",
                                    stripe_secret="sk-live-x")) is True
    assert payments_armed(_payments(provider="sandbox")) is False


def test_hard_and_advisory_severities_are_complete():
    report = assess(_settings(), enforcement=False)
    assert {c["severity"] for c in report["checks"]} <= {HARD, ADVISORY}
    blocking_ids = {c["id"] for c in report["checks"]
                    if c["severity"] == HARD and not c["ok"]}
    assert report["blocking"] == sorted(report["blocking"])
    assert set(report["blocking"]) == blocking_ids
    # the three hard preconditions are always present
    assert {"auth_enforced", "live_rail_armed", "live_gates_consistent"} <= \
        _ids(report)


def test_registered_accounts_reported_as_advisory():
    none_report = assess(_settings(), enforcement=False)
    assert "registered_accounts" not in _ids(none_report)
    zero_report = assess(_settings(), enforcement=False,
                         registered_accounts=0)
    assert _ok(zero_report, "registered_accounts") is False
    assert zero_report["ready"] is False  # still blocked by hard checks
    three_report = assess(_settings(mt5=_mt5()), enforcement=True,
                          registered_accounts=3, mt5_live_allowed=True,
                          mt5_runtime_checks=_passing_mt5_runtime_checks())
    assert _ok(three_report, "registered_accounts") is True
    assert three_report["ready"] is True


def test_secrets_never_serialize_into_the_payload():
    """Presence is reported; the key values themselves must never leak."""
    cex = _cex(mode="live", live_allowed=True,
               binance_key="k-BINANCE-HUSH-99", binance_secret="s-BINANCE-HUSH-99")
    pay = _payments(mode="live", live_allowed=True, provider="stripe",
                    stripe_secret="sk-live-STRIPE-HUSH-99")
    report = assess(_settings(cex=cex, payments=pay), enforcement=True)
    dumped = json.dumps(report)
    assert "k-BINANCE-HUSH-99" not in dumped
    assert "s-BINANCE-HUSH-99" not in dumped
    assert "sk-live-STRIPE-HUSH-99" not in dumped
    assert report["ready"] is True


def test_runtime_evidence_checks_exact_challenge_and_account_facts(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    settings = _settings(mt5=_mt5(login=1234, server="Broker-Challenge"))
    account = {
        "account_id": "account-id",
        "owner_user_id": "owner-id",
        "status": "active",
        "provider": "Provider",
        "program": "Challenge",
        "binding_source": "onboarding:challenge_binding",
    }

    class _Accounts:
        def get_by_identity(self, venue, login, server):
            assert (venue, login, server) == ("mt5", "1234", "Broker-Challenge")
            return account

    class _Identity:
        def get_user(self, user_id):
            assert user_id == "owner-id"
            return SimpleNamespace(risk_policy=SimpleNamespace(
                max_risk_per_trade=0.01, max_daily_loss=0.03,
                max_drawdown=0.1, max_open_positions=5,
                max_leverage=10, require_stop_loss=True))

        def can(self, user_id, entitlement):
            return user_id == "owner-id" and entitlement.value == "can_trade"

    class _Challenge:
        def program_bindings(self):
            return [{
                "account_login": "1234", "server": "Broker-Challenge",
                "provider": "Provider", "program": "Challenge",
                "source": "provider terms",
            }]

        def policy_for(self, provider, program, *, account_size=None, server):
            assert (provider, program, server) == (
                "Provider", "Challenge", "Broker-Challenge")
            return SimpleNamespace(is_fully_resolved=True)

        def baseline_status(self, account_id):
            assert account_id == "1234"
            return {"gradeable": True}

    class _Adapter:
        def status(self):
            return {"connected": True, "trade_allowed": True}

        def live_identity(self):
            return {"venue_login": "1234", "venue_server": "Broker-Challenge",
                    "trade_mode": 1}

    from accounts.live_authorization import account_live_authorizations
    monkeypatch.setattr(
        account_live_authorizations, "configured_status",
        lambda **kwargs: {"authorized": True, "reason": ""},
    )
    monkeypatch.setattr(
        account_live_authorizations, "session_status",
        lambda identity: {"authorized": True, "reason": ""},
    )

    engine = SimpleNamespace(_adapter=_Adapter())
    checks = collect_mt5_runtime_checks(
        settings=settings, engine=engine, accounts=_Accounts(),
        identity_service=_Identity(), challenge=_Challenge(),
        reconciliation=SimpleNamespace(summary=lambda recent: {
            "attempted": 1, "last_ok": True, "last_at": 950}),
        canonical_state=SimpleNamespace(get_account=lambda: SimpleNamespace(
            login=1234, server="Broker-Challenge")),
        enforcement=True, eligible_strategies=["strategy-1"], now=1000)
    assert all(check["ok"] for check in checks), checks


def test_runtime_evidence_blocks_when_account_consent_is_missing(monkeypatch):
    from accounts.live_authorization import account_live_authorizations

    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    monkeypatch.setattr(
        account_live_authorizations, "configured_status",
        lambda **kwargs: {
            "authorized": False,
            "reason": "explicit per-account live authorization is required",
        },
    )
    checks = collect_mt5_runtime_checks(
        settings=_settings(mt5=_mt5()),
        engine=SimpleNamespace(_adapter=SimpleNamespace(status=lambda: {})),
        accounts=SimpleNamespace(get_by_identity=lambda *args: {
            "account_id": "account-1", "owner_user_id": "owner",
            "status": "active",
        }),
        identity_service=SimpleNamespace(
            get_user=lambda _: SimpleNamespace(risk_policy=None),
            can=lambda *_: True),
        eligible_strategies=["strategy-1"],
    )

    authorization = next(
        check for check in checks
        if check["id"] == "mt5_account_live_authorization")
    assert authorization["ok"] is False
    assert "explicit per-account live authorization" in authorization["detail"]


def test_sourced_binding_cannot_be_ignored_when_account_metadata_is_missing(
        monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    account = {"owner_user_id": "owner-id", "status": "active",
               "provider": "", "program": "", "binding_source": ""}

    class _Challenge:
        def program_bindings(self):
            return [{
                "account_login": "1234", "server": "Broker-Challenge",
                "provider": "Provider", "program": "Challenge",
                "source": "provider terms",
            }]

        def baseline_status(self, account_id):
            return {"gradeable": True}

        def policy_for(self, *args, **kwargs):
            raise AssertionError("mismatched metadata cannot resolve policy")

    checks = collect_mt5_runtime_checks(
        settings=_settings(mt5=_mt5(login=1234, server="Broker-Challenge")),
        engine=SimpleNamespace(_adapter=SimpleNamespace(status=lambda: {
            "connected": True, "trade_allowed": True})),
        accounts=SimpleNamespace(get_by_identity=lambda *args: account),
        identity_service=SimpleNamespace(
            get_user=lambda _: SimpleNamespace(risk_policy=SimpleNamespace(
                max_risk_per_trade=0.01, max_daily_loss=0.03,
                max_drawdown=0.1, max_open_positions=5,
                max_leverage=10, require_stop_loss=True)),
            can=lambda *_: True),
        challenge=_Challenge(),
        reconciliation=SimpleNamespace(summary=lambda recent: {
            "attempted": 1, "last_ok": True, "last_at": 950}),
        canonical_state=SimpleNamespace(get_account=lambda: SimpleNamespace(
            login=1234, server="Broker-Challenge")),
        enforcement=True, eligible_strategies=["strategy-1"], now=1000)

    assert next(check for check in checks
                if check["id"] == "mt5_challenge_binding")["ok"] is False


@pytest.mark.parametrize(
    ("binding", "policy_exists", "baseline_gradeable", "expected_id"),
    [
        (False, True, True, "mt5_challenge_binding"),
        (True, False, True, "mt5_challenge_policy"),
        (True, True, False, "mt5_challenge_baseline"),
    ],
)
def test_runtime_evidence_fails_closed_for_missing_challenge_proof(
        monkeypatch, binding, policy_exists, baseline_gradeable, expected_id):
    from types import SimpleNamespace

    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    account = {
        "owner_user_id": "owner-id", "status": "active",
        "provider": "Provider", "program": "Challenge",
        "binding_source": "onboarding:challenge_binding",
    }

    class _Challenge:
        def program_bindings(self):
            return ([{
                "account_login": "1234", "server": "Broker-Challenge",
                "provider": "Provider", "program": "Challenge",
                "source": "provider terms",
            }] if binding else [])

        def policy_for(self, provider, program, *, account_size=None, server):
            return SimpleNamespace(is_fully_resolved=False) if policy_exists else None

        def baseline_status(self, account_id):
            return {"gradeable": baseline_gradeable}

    checks = collect_mt5_runtime_checks(
        settings=_settings(mt5=_mt5(login=1234, server="Broker-Challenge")),
        engine=SimpleNamespace(_adapter=SimpleNamespace(status=lambda: {
            "connected": True, "trade_allowed": True})),
        accounts=SimpleNamespace(get_by_identity=lambda *args: account),
        identity_service=SimpleNamespace(
            get_user=lambda _: SimpleNamespace(risk_policy=SimpleNamespace(
                max_risk_per_trade=0.01, max_daily_loss=0.03,
                max_drawdown=0.1, max_open_positions=5,
                max_leverage=10, require_stop_loss=True)),
            can=lambda *_: True),
        challenge=_Challenge(),
        reconciliation=SimpleNamespace(summary=lambda recent: {
            "attempted": 1, "last_ok": True, "last_at": 950}),
        canonical_state=SimpleNamespace(get_account=lambda: SimpleNamespace(
            login=1234, server="Broker-Challenge")),
        enforcement=True, eligible_strategies=["strategy-1"], now=1000)
    assert next(check for check in checks
                if check["id"] == expected_id)["ok"] is False
