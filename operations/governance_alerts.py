"""Governance-aligned alerts: missing requirements and violations.

Owner directive 2026-12-20, beside the admin-only users/accounts rule.
Two alert families, both notify-only:

* **Missing requirements** -- a governance prerequisite is absent, named
  by code (no admin allowlist configured, a ban recorded without a
  reason, an account with no owner, a user stuck pending). The alert
  names what is missing and whose decision fixes it; it fixes nothing.
* **Violations** -- a refused attempt against a governance boundary
  (non-admin reaching for users/accounts or ban/unban, a banned user
  trying to sign in, an attempt to ban the admin). The refusal already
  happened at the gate; the alert only makes it visible and audited.

Governance alignment, stated plainly: an alert grants no clearance,
consent, promotion or execution, bans nobody by itself, and carries no
credential, email or account login -- actor/target are truncated ids.
Delivery rides the existing AlertRouter (console guaranteed) and is
throttled per (code, actor, target) so a grinding caller cannot turn
the alert channel itself into the denial of service.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, List, Optional

THROTTLE_SECONDS = 15 * 60

_lock = threading.Lock()
_last_sent: Dict[str, float] = {}


def _alert(code: str, severity: str, en: str, ar: str,
           *, owner: str = "admin") -> Dict[str, Any]:
    return {
        "code": code,
        "severity": severity,
        "message_en": en,
        "message_ar": ar,
        "decision_owner": owner,
        "live_effect": "none",
        "is_authorisation": False,
    }


def missing_requirements(users: List[Any], accounts: List[Dict[str, Any]],
                         operator_emails: Any) -> List[Dict[str, Any]]:
    """Named governance prerequisites that are currently absent.

    Pure/read-only: callers pass already-read rows. Empty list means no
    missing requirement was found -- not that governance is satisfied
    in general.
    """
    alerts: List[Dict[str, Any]] = []
    if not operator_emails:
        alerts.append(_alert(
            "admin_allowlist_empty", "critical",
            "No admin is configured (TRADERAIG_OPERATOR_EMAILS is empty): "
            "nobody can see users/accounts or ban/unban.",
            "لا أدمين مهيأً (TRADERAIG_OPERATOR_EMAILS فارغة): لا أحد يستطيع "
            "رؤية المستخدمين والحسابات أو الحظر وفك الحظر."))
    for user in users or []:
        uid = str(getattr(user, "user_id", "") or "")
        if getattr(user, "banned", False) and not (
                getattr(user, "banned_reason", None) or "").strip():
            alerts.append(_alert(
                "ban_without_reason", "warn",
                f"Banned user {uid[:8]} has no recorded ban reason; "
                "governance requires a written reason.",
                f"المستخدم المحظور {uid[:8]} بلا سبب حظر مسجل؛ "
                "الحوكمة تتطلب سبباً مكتوباً."))
        status = getattr(getattr(user, "subscription_status", None),
                         "value", "")
        if status == "pending" and not getattr(user, "banned", False):
            alerts.append(_alert(
                "user_subscription_pending", "info",
                f"User {uid[:8]} is still pending: no plan decision "
                "has been recorded.",
                f"المستخدم {uid[:8]} ما زال معلقاً: لا قرار خطة مسجل بعد."))
    for row in accounts or []:
        if not str(row.get("owner_user_id") or ""):
            alerts.append(_alert(
                "account_without_owner", "warn",
                "An account has no recorded owner and is visible to "
                "nobody; ownership must be assigned by decision, "
                "never guessed.",
                "حساب بلا مالك مسجل ولا يراه أحد؛ تُسند الملكية بقرار، "
                "لا بالتخمين أبداً."))
    return alerts


def record_violation(code: str, *, actor_id: Optional[str],
                     target_id: Optional[str] = None,
                     identity_service: Any = None,
                     sender: Optional[Callable[..., Any]] = None,
                     now: Optional[float] = None) -> bool:
    """Audit + alert one refused governance-boundary attempt.

    Returns True when an alert was sent, False when throttled. Never
    raises into the request path and never changes any state beyond
    the audit row and the notification itself.
    """
    stamp = time.time() if now is None else now
    key = f"{code}:{(actor_id or 'anonymous')[:8]}:{(target_id or '')[:8]}"
    with _lock:
        if stamp - _last_sent.get(key, 0.0) < THROTTLE_SECONDS:
            return False
        _last_sent[key] = stamp
    try:
        if identity_service is not None:
            identity_service.record_audit(
                "governance", f"governance.alert.{code}", "User",
                str(target_id or actor_id or "unknown"),
                {"actor": (actor_id or "anonymous")[:8],
                 "live_effect": "none"})
    except Exception:  # noqa: BLE001 - alerting must not break refusal
        pass
    try:
        send = sender
        if send is None:
            from operations.alerts import alerts as _router

            send = _router.alert
        send("governance", f"Governance violation: {code}",
             f"actor={(actor_id or 'anonymous')[:8]} "
             f"target={(target_id or '-')[:8]} live_effect=none")
    except Exception:  # noqa: BLE001
        pass
    return True


def reset_throttle_for_tests() -> None:
    with _lock:
        _last_sent.clear()
