"""Bundle §5.6: refuse a live start while a real-account evaluation is open.

The evaluation check lives in the static section of
collect_mt5_runtime_checks (before `if include_operational:`), so these
tests run with include_operational=False and still exercise it. The
fakes are minimal: a non-challenge account, a valid owner policy, and a
stubbed configured_status that carries the consented environment.
"""
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.launch import collect_mt5_runtime_checks  # noqa: E402


def _mt5(login=1234, server="Broker-Demo"):
    return SimpleNamespace(
        terminal="C:/MT5/terminal64.exe", login=login, server=server)


def _settings(mt5=None):
    return SimpleNamespace(mt5=mt5 or _mt5(), cex=None, payments=None)


def _accounts():
    class _Accounts:
        def get_by_identity(self, venue, login, server):
            return {
                "account_id": "account-1",
                "owner_user_id": "owner",
                "status": "active",
            }

    return _Accounts()


def _identity():
    class _Identity:
        def get_user(self, user_id):
            return SimpleNamespace(risk_policy=SimpleNamespace(
                max_risk_per_trade=0.01, max_daily_loss=0.03,
                max_drawdown=0.1, max_open_positions=5,
                max_leverage=10, require_stop_loss=True))

        def can(self, user_id, entitlement):
            return True

    return _Identity()


class _Challenge:
    def program_bindings(self):
        return []


class _EvaluationStore:
    """Fake halt store: an open halt, none, or a failure on demand."""

    def __init__(self, halt=None, error=None):
        self._halt = halt
        self._error = error
        self.seen = []

    def get_open_halt(self, account_id):
        self.seen.append(account_id)
        if self._error is not None:
            raise self._error
        return self._halt


def _checks(monkeypatch, environment, store):
    from accounts.live_authorization import account_live_authorizations

    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    monkeypatch.setattr(
        account_live_authorizations, "configured_status",
        lambda **kwargs: {"authorized": True, "reason": "",
                          "account_environment": environment},
    )
    return collect_mt5_runtime_checks(
        settings=_settings(), accounts=_accounts(),
        identity_service=_identity(), challenge=_Challenge(),
        enforcement=True, eligible_strategies=["strategy-1"],
        evaluation_store=store, include_operational=False)


def _check(checks, identifier):
    for check in checks:
        if check["id"] == identifier:
            return check
    raise KeyError(identifier)


def test_real_account_with_an_open_halt_is_refused(monkeypatch):
    halt = {"halt_id": "halt_abc", "status": "open"}
    store = _EvaluationStore(halt=halt)

    checks = _checks(monkeypatch, "real", store)

    evaluation = _check(checks, "mt5_evaluation_open")
    assert evaluation["ok"] is False
    assert "halt_abc" in evaluation["detail"]
    assert store.seen == ["account-1"]


def test_real_account_with_no_open_halt_passes(monkeypatch):
    store = _EvaluationStore(halt=None)

    checks = _checks(monkeypatch, "real", store)

    evaluation = _check(checks, "mt5_evaluation_open")
    assert evaluation["ok"] is True
    assert evaluation["detail"] == "no open real-account evaluation"


def test_demo_account_with_an_open_halt_is_unaffected(monkeypatch):
    """The gate is real-account only; a demo halt is not this gate's job."""
    halt = {"halt_id": "halt_abc", "status": "open"}
    store = _EvaluationStore(halt=halt)

    checks = _checks(monkeypatch, "demo", store)

    evaluation = _check(checks, "mt5_evaluation_open")
    assert evaluation["ok"] is True
    assert evaluation["detail"] == "not a real account — no evaluation gate"
    assert store.seen == []


def test_real_account_with_an_unverifiable_halt_state_is_refused(monkeypatch):
    store = _EvaluationStore(error=RuntimeError("store unavailable"))

    checks = _checks(monkeypatch, "real", store)

    evaluation = _check(checks, "mt5_evaluation_open")
    assert evaluation["ok"] is False
    assert "could not be verified" in evaluation["detail"]


def test_real_account_fails_closed_when_the_evaluation_module_is_missing(
        monkeypatch):
    """A deployment whose code predates risk/evaluation.py refuses real
    starts instead of crashing (the ImportError branch)."""
    store = _EvaluationStore(error=ImportError("no module named risk.evaluation"))

    checks = _checks(monkeypatch, "real", store)

    evaluation = _check(checks, "mt5_evaluation_open")
    assert evaluation["ok"] is False
    assert "cannot be verified on this deployment" in evaluation["detail"]


def test_unverified_authorization_adds_no_evaluation_blocker(monkeypatch):
    """Without a verified authorization there is no environment to gate
    on; the authorization check itself is the blocker."""
    from accounts.live_authorization import account_live_authorizations

    monkeypatch.setenv("MT5_LIVE_TRADING", "1")
    monkeypatch.setattr(
        account_live_authorizations, "configured_status",
        lambda **kwargs: {
            "authorized": False,
            "reason": "explicit per-account live authorization is required",
        },
    )
    store = _EvaluationStore(halt={"halt_id": "halt_abc"})

    checks = collect_mt5_runtime_checks(
        settings=_settings(), accounts=_accounts(),
        identity_service=_identity(), challenge=_Challenge(),
        enforcement=True, eligible_strategies=["strategy-1"],
        evaluation_store=store, include_operational=False)

    assert _check(checks, "mt5_evaluation_open")["ok"] is True
    assert store.seen == []
    assert _check(checks, "mt5_account_live_authorization")["ok"] is False
