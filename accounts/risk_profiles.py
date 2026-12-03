"""Owner-inherited, account-scoped risk limits.

An account starts with its owner's policy. Its stored override may only tighten
the owner's effective limits and the institutional defaults; challenge-specific
terms remain an additional, account-bound gate in the Risk Governor.
"""
from __future__ import annotations

import math
from typing import Any, Callable, Dict, Optional

from governance.identity import RiskPolicy
from persistence.repositories_accounts import AccountRegistryRepository


_LIMIT_FIELDS = (
    "max_risk_per_trade",
    "max_daily_loss",
    "max_drawdown",
    "max_open_positions",
    "max_leverage",
    "require_stop_loss",
    "one_position_only",
)


class AccountRiskProfileError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class AccountRiskProfileService:
    def __init__(
        self,
        repo: Optional[AccountRegistryRepository] = None,
        owner_policy_for: Optional[Callable[[str], Optional[RiskPolicy]]] = None,
    ) -> None:
        self._repo = repo or AccountRegistryRepository()
        self._owner_policy_for = owner_policy_for or _owner_policy_for

    def get(self, account_id: str) -> Dict[str, Any]:
        account = self._account(account_id)
        owner_policy = self._owner_policy(account["owner_user_id"])
        override = self._repo.get_risk_policy(account_id)
        if override is None:
            raise AccountRiskProfileError("unknown_account", "unknown account", 404)
        effective = _effective_policy(owner_policy, override)
        return {
            "account_id": account_id,
            "policy": effective.as_dict(),
            "override": override,
            "source": "account" if override else "owner",
            "is_authorisation": False,
            "authoritative_body": "risk/governor.py",
        }

    def policy_for(self, account_id: str) -> RiskPolicy:
        return RiskPolicy(**self.get(account_id)["policy"])

    def update(self, account_id: str,
               changes: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(changes, dict) or not changes:
            raise AccountRiskProfileError(
                "empty_policy", "provide at least one account risk limit", 400)
        unknown = set(changes) - set(_LIMIT_FIELDS)
        if unknown:
            raise AccountRiskProfileError(
                "unknown_policy_fields",
                f"unknown account risk policy fields: {sorted(unknown)}", 400)

        account = self._account(account_id)
        owner_policy = self._owner_policy(account["owner_user_id"])
        current = self._repo.get_risk_policy(account_id)
        if current is None:
            raise AccountRiskProfileError("unknown_account", "unknown account", 404)
        override = {**current, **changes}
        _validate_override_shape(override)
        _validate_tightening(changes, owner_policy)
        if not self._repo.set_risk_policy(account_id, override):
            raise AccountRiskProfileError("unknown_account", "unknown account", 404)
        return self.get(account_id)

    def reset(self, account_id: str, *,
              confirm_drop_one_position_only: bool = False,
              actor: str = "operator",
              audit: Optional[Callable[..., None]] = None
              ) -> Dict[str, Any]:
        """Remove account overrides and resume inheriting the owner policy.

        The one-position guard is the exception (decided 2026-12-03):
        a reset preserves it unless the caller explicitly confirms
        dropping it. A confirmed drop writes an audit entry naming
        the actor and the account, because a silent reset wiped the
        flag in Dec 2026.
        """
        self._account(account_id)
        current = self._repo.get_risk_policy(account_id)
        if current is None:
            raise AccountRiskProfileError("unknown_account", "unknown account", 404)
        had_flag = bool(current.get("one_position_only"))
        dropped = had_flag and confirm_drop_one_position_only
        preserved = had_flag and not confirm_drop_one_position_only
        new_override = {"one_position_only": True} if preserved else {}
        if not self._repo.set_risk_policy(account_id, new_override):
            raise AccountRiskProfileError("unknown_account", "unknown account", 404)
        if dropped:
            _audit_one_position_drop(actor, account_id, audit)
        result = self.get(account_id)
        result["one_position_only_dropped"] = dropped
        result["one_position_only_preserved"] = preserved
        return result

    def _account(self, account_id: str) -> Dict[str, Any]:
        account = self._repo.get(str(account_id or ""))
        if account is None:
            raise AccountRiskProfileError(
                "unknown_account", "unknown account", 404)
        return account

    def _owner_policy(self, owner_user_id: str) -> RiskPolicy:
        policy = self._owner_policy_for(owner_user_id)
        if policy is None:
            raise AccountRiskProfileError(
                "account_owner_not_found",
                "the account owner has no governance identity")
        if isinstance(policy, dict):
            try:
                policy = RiskPolicy(**policy)
            except TypeError as exc:
                raise AccountRiskProfileError(
                    "invalid_owner_policy",
                    f"the account owner's risk policy is invalid: {exc}") from exc
        if not isinstance(policy, RiskPolicy):
            raise AccountRiskProfileError(
                "invalid_owner_policy",
                "the account owner's risk policy is invalid")
        _validate_policy_shape(policy.as_dict())
        return policy


def _audit_one_position_drop(actor: str, account_id: str,
                             audit: Optional[Callable[..., None]]) -> None:
    """Audit a confirmed drop of the one-position guard via a reset.

    The injected audit wins in tests; otherwise the call goes to the
    identity singleton (the same shape as accounts/mt5_registration.
    _audit). Audit never breaks the reset itself.
    """
    action = "account.risk_policy.one_position_dropped"
    details = {"via": "risk-policy reset", "confirmed": True}
    if audit is not None:
        audit(actor, action, "Account", account_id, details)
        return
    from governance.identity import identity

    try:
        identity.record_audit(actor, action, "Account", account_id,
                              details, account_id=account_id)
    except Exception:  # noqa: BLE001 - audit never breaks a reset
        pass


def _owner_policy_for(owner_user_id: str) -> Optional[RiskPolicy]:
    from governance.identity import identity

    owner = identity.get_user(owner_user_id)
    if owner is None:
        return None
    return owner.risk_policy


def policy_for_account(account_id: str) -> RiskPolicy:
    return AccountRiskProfileService().policy_for(account_id)


def _validate_policy_shape(policy: Dict[str, Any]) -> None:
    for field in ("max_risk_per_trade", "max_daily_loss", "max_drawdown",
                  "max_leverage"):
        value = policy.get(field)
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or not math.isfinite(float(value)) or float(value) <= 0:
            raise AccountRiskProfileError(
                "invalid_owner_policy",
                f"{field} must be a finite positive number")
    positions = policy.get("max_open_positions")
    if isinstance(positions, bool) or not isinstance(positions, int) \
            or positions < 1:
        raise AccountRiskProfileError(
            "invalid_owner_policy",
            "max_open_positions must be a positive integer")
    if not isinstance(policy.get("require_stop_loss"), bool):
        raise AccountRiskProfileError(
            "invalid_owner_policy", "require_stop_loss must be a boolean")
    if not isinstance(policy.get("one_position_only"), bool):
        raise AccountRiskProfileError(
            "invalid_owner_policy", "one_position_only must be a boolean")


def _validate_override_shape(override: Dict[str, Any]) -> None:
    if set(override) - set(_LIMIT_FIELDS):
        raise AccountRiskProfileError(
            "invalid_stored_policy", "stored account risk policy has unknown fields")
    try:
        _validate_policy_shape({**RiskPolicy().as_dict(), **override})
    except AccountRiskProfileError as exc:
        raise AccountRiskProfileError(
            "invalid_stored_policy",
            f"stored account risk policy is invalid: {exc}") from exc


def _validate_tightening(changes: Dict[str, Any],
                         owner_policy: RiskPolicy) -> None:
    base = RiskPolicy()
    limits = {
        "max_risk_per_trade": min(owner_policy.max_risk_per_trade,
                                  base.max_risk_per_trade),
        "max_daily_loss": min(owner_policy.max_daily_loss, base.max_daily_loss),
        "max_drawdown": min(owner_policy.max_drawdown, base.max_drawdown),
        "max_open_positions": min(owner_policy.max_open_positions,
                                  base.max_open_positions),
        "max_leverage": min(owner_policy.max_leverage, base.max_leverage),
    }
    for field, cap in limits.items():
        if field in changes and float(changes[field]) > cap:
            raise AccountRiskProfileError(
                "risk_limit_cannot_be_loosened",
                f"{field} cannot exceed the owner's and institutional limits "
                f"({cap})", 400)
    if (owner_policy.require_stop_loss
            and changes.get("require_stop_loss") is False):
        raise AccountRiskProfileError(
            "risk_limit_cannot_be_loosened",
            "require_stop_loss cannot be disabled for this account", 400)
    if (owner_policy.one_position_only
            and changes.get("one_position_only") is False):
        raise AccountRiskProfileError(
            "risk_limit_cannot_be_loosened",
            "one_position_only cannot be disabled for this account", 400)


def _effective_policy(owner_policy: RiskPolicy,
                      override: Dict[str, Any]) -> RiskPolicy:
    _validate_override_shape(override)
    institutional = RiskPolicy()
    values = owner_policy.as_dict()
    for field in _LIMIT_FIELDS:
        if field in ("require_stop_loss", "one_position_only"):
            values[field] = bool(
                getattr(owner_policy, field)
                or override.get(field, False))
        else:
            values[field] = min(
                float(getattr(owner_policy, field)),
                float(getattr(institutional, field)),
                float(override.get(field, getattr(owner_policy, field))),
            ) if field != "max_open_positions" else min(
                int(owner_policy.max_open_positions),
                int(institutional.max_open_positions),
                int(override.get(field, owner_policy.max_open_positions)),
            )
    return RiskPolicy(**values)
