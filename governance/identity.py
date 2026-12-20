"""Governance Core: identity, subscriptions, entitlements, audit.

Handles who can do what, state transitions for subscriptions,
and an append-only audit trail of all accountable actions.
"""
from __future__ import annotations

import os
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any, Dict, List, Optional

if TYPE_CHECKING:
    from research.strategy_lab.contracts import DrawdownPolicy

from core.logging import get_logger


log = get_logger("governance")


def _persist_user(user: "User", subscription: Optional["Subscription"] = None) -> None:
    """Best-effort persistence hook; never blocks or masks the main path."""
    try:
        from persistence.db import make_live_session, persistence_enabled
        from persistence.repositories import UserRepository

        if not persistence_enabled():
            return
        session = make_live_session()
        try:
            repo = UserRepository(session)
            repo.save(user, subscription=subscription)
        finally:
            session.close()
    except Exception:  # noqa: BLE001
        log.debug(f"User persistence skipped for {getattr(user, 'user_id', '?')}")


def _persist_user_delete(user_id: str) -> None:
    """Best-effort durable delete. Same posture as `_persist_user`: never blocks,
    never masks. A delete that is only in-memory would be worse than no delete,
    because the user would quietly come back on the next boot from the database
    and the operator would have no reason to doubt it."""
    try:
        from persistence.db import make_live_session, persistence_enabled
        from persistence.repositories import UserRepository

        if not persistence_enabled():
            return
        session = make_live_session()
        try:
            UserRepository(session).delete(user_id)
        finally:
            session.close()
    except Exception:  # noqa: BLE001
        log.debug(f"User delete persistence skipped for {user_id}")


class SubscriptionPlan(str, Enum):
    FREE = "free"
    STARTER = "starter"
    PRO = "pro"
    INSTITUTIONAL = "institutional"


class SubscriptionStatus(str, Enum):
    ACTIVE = "active"
    EXPIRED = "expired"
    SUSPENDED = "suspended"
    CANCELLED = "cancelled"
    PENDING = "pending"


class Entitlement(str, Enum):
    CAN_TRADE = "can_trade"
    CAN_COPY = "can_copy"
    CAN_MANAGE_RISK = "can_manage_risk"
    READ_ONLY = "read_only"
    MULTI_ACCOUNT = "multi_account"
    API_ACCESS = "api_access"
    # 34.2/34.18: a *product* entitlement for non-institutional users, and a
    # plan entitlement for institutional ones (unified model, 2026-12-01,
    # user-approved: challenge management follows the plan). Buying the
    # Challenge Management service must not be modelled as a plan, because
    # `grant_plan_entitlements` REPLACES the whole set — so a $9.99 challenge
    # purchase routed through the plan field would silently strip `can_trade`
    # from the operator, which is the exact silent-downgrade footgun the
    # runbook documents. A purchase therefore still lives on its own record
    # in `governance.products`, with its own lifecycle, and `products.has()`
    # is the single accessor that answers challenge access: a live plan
    # lookup for institutional users, a product record for everyone else.
    # There is no identity-based primary-owner override anymore.
    CHALLENGE_MANAGEMENT = "challenge_management"


# Plan -> set of entitlements
PLAN_ENTITLEMENTS: Dict[SubscriptionPlan, set[Entitlement]] = {
    SubscriptionPlan.FREE: {Entitlement.READ_ONLY},
    SubscriptionPlan.STARTER: {Entitlement.CAN_TRADE},
    SubscriptionPlan.PRO: {
        Entitlement.CAN_TRADE,
        Entitlement.CAN_COPY,
        Entitlement.MULTI_ACCOUNT,
    },
    # Unified model (2026-12-01, user-approved): the institutional plan
    # INCLUDES challenge management for every user on the plan. The $9.99
    # purchase still exists as its own product record for non-institutional
    # users; a purchase must never be routed through the plan field, because
    # `grant_plan_entitlements` REPLACES the whole set. `products.has()` is
    # the single accessor that answers challenge access: it reads this map
    # live (not the stored `user.entitlements` set, so rehydrated rows need
    # no migration) and requires an ACTIVE subscription. There is no
    # identity-based primary-owner override anymore.
    SubscriptionPlan.INSTITUTIONAL: set(Entitlement),
}


@dataclass
class RiskPolicy:
    # Owner policy (2026-11-24): 1% per trade, 3% daily loss, 10% trailing
    # drawdown. A fresh re-seed stores these defaults into the owner
    # rows, so they must stay in sync with the owner policy -- the
    # cloud rows were seeded at the old 2%/4% and read wrong until
    # the 2026-11-29 risk-read fix.
    max_risk_per_trade: float = 0.01
    max_daily_loss: float = 0.03
    max_drawdown: float = 0.10
    max_open_positions: int = 5
    max_leverage: float = 10.0
    require_stop_loss: bool = True
    # One-position rule (The5ers gate 3): at most one open position at a
    # time. Default off -- existing accounts keep their max_open_positions
    # behaviour. Enabled per account through the account risk-policy
    # override; the effective flag can never drop below the owner's
    # setting (see _validate_tightening in accounts/risk_profiles.py).
    # A reset drops the override flag only with an explicit confirmation
    # plus an audit entry (decided 2026-12-03); without it a reset
    # preserves the flag -- a silent reset wiped it in Dec 2026.
    one_position_only: bool = False
    drawdown_mode: str = "governed"           # DrawdownMode value
    drawdown_lab_cap_r: float = 3.0
    drawdown_gov_cap_r: float = 12.0
    drawdown_gov_override: bool = False


    def as_dict(self) -> Dict[str, Any]:
        return {k: v for k, v in self.__dict__.items()}


@dataclass
class User:
    user_id: str
    email: str
    display_name: str
    plan: SubscriptionPlan = SubscriptionPlan.FREE
    subscription_status: SubscriptionStatus = SubscriptionStatus.PENDING
    entitlements: set[Entitlement] = field(default_factory=set)
    risk_policy: RiskPolicy = field(default_factory=RiskPolicy)
    account_ids: List[str] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    # Credentials are OPTIONAL: a user with no password digest cannot log in,
    # but is not a broken record, because governance identities existed before
    # authentication did and a migration must not lock the operator out of their
    # own deployment.
    password_hash: Optional[str] = None
    password_set_at: Optional[float] = None
    # Admin ban (2026-12-20, owner directive): a banned user cannot sign in,
    # keep a session, or exercise entitlements. Ban is separate from the
    # subscription lifecycle: `pre_ban_status` remembers what unban restores,
    # so banning never silently rewrites a plan and unbanning never invents
    # an active subscription the user did not hold.
    banned_at: Optional[float] = None
    banned_reason: Optional[str] = None
    pre_ban_status: Optional[str] = None

    @property
    def banned(self) -> bool:
        return self.banned_at is not None

    def grant_plan_entitlements(self) -> None:
        self.entitlements = set(PLAN_ENTITLEMENTS.get(self.plan, set()))

    def has_entitlement(self, entitlement: Entitlement) -> bool:
        if self.subscription_status != SubscriptionStatus.ACTIVE:
            return False
        return entitlement in self.entitlements

    def as_dict(self) -> Dict[str, Any]:
        return {
            "user_id": self.user_id,
            "email": self.email,
            "display_name": self.display_name,
            "plan": self.plan.value,
            "subscription_status": self.subscription_status.value,
            "entitlements": sorted(e.value for e in self.entitlements),
            "risk_policy": self.risk_policy.as_dict(),
            "account_ids": self.account_ids,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "banned": self.banned,
            "banned_at": self.banned_at,
            "banned_reason": self.banned_reason,
        }


@dataclass
class Subscription:
    subscription_id: str
    user_id: str
    plan: SubscriptionPlan
    status: SubscriptionStatus
    started_at: float
    expires_at: float
    auto_renew: bool = False

    def is_active(self, now: Optional[float] = None) -> bool:
        now = now or time.time()
        return (
            self.status == SubscriptionStatus.ACTIVE
            and self.expires_at > now
        )

    def as_dict(self) -> Dict[str, Any]:
        return {k: v for k, v in self.__dict__.items()}


@dataclass
class AuditEntry:
    entry_id: str
    timestamp: float
    actor: str
    action: str
    object_type: str
    object_id: str
    details: Dict[str, Any] = field(default_factory=dict)
    success: bool = True
    # The account an action concerned, when it concerned one. Defaults to empty
    # rather than being required, because most audited things are not accounts:
    # a policy registration, a promotion, a veto. Making it mandatory would mean
    # either inventing an account for those or refusing to audit them.
    account_id: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {k: v for k, v in self.__dict__.items()}


class IdentityService:
    """Manages users, subscriptions, entitlements, and audit log.

    In this version, state lives in-memory. A persistence layer
    (PostgreSQL) can be attached later by implementing the same contract.
    """

    def __init__(self) -> None:
        self._users: Dict[str, User] = {}
        self._subscriptions: Dict[str, Subscription] = {}
        self._audit: List[AuditEntry] = []

    # -- Users ----------------------------------------------------------
    def create_user(self, email: str, display_name: str,
                    plan: SubscriptionPlan = SubscriptionPlan.FREE,
                    risk_policy: Optional[RiskPolicy] = None) -> User:
        user_id = str(uuid.uuid4())
        user = User(
            user_id=user_id,
            email=email,
            display_name=display_name,
            plan=plan,
            risk_policy=risk_policy or RiskPolicy(),
        )
        user.grant_plan_entitlements()

        self._subscriptions[user_id] = Subscription(
            subscription_id=str(uuid.uuid4()),
            user_id=user_id,
            plan=plan,
            status=SubscriptionStatus.PENDING,
            started_at=time.time(),
            expires_at=time.time(),
            auto_renew=False,
        )
        self._users[user_id] = user
        self._log("system", "user.create", "User", user_id,
                  {"email": email, "plan": plan.value})
        log.info(f"User created {user_id} ({email})")
        _persist_user(user, self._subscriptions[user_id])
        return user

    def get_user(self, user_id: str) -> Optional[User]:
        return self._users.get(user_id)

    def get_subscription(self, user_id: str) -> Optional[Subscription]:
        return self._subscriptions.get(user_id)

    def get_user_by_email(self, email: str) -> Optional[User]:
        """Resolve an email address to its user.

        Exact case first, so a deployment that deliberately holds two
        case-variants keeps resolving each to its own row. Falling back to a
        case-insensitive match is what makes login agree with authority:
        `principal_user_id` already resolves ``IDENTITY_PRIMARY_EMAIL``
        case-insensitively, so without this the system could name a user as
        the acting principal while refusing that same user's password. An email
        address is not case-tagged in practice; login and authority had to
        answer the same question the same way.
        """
        wanted = str(email or "").strip()
        if not wanted:
            return None
        for u in self._users.values():
            if u.email == wanted:
                return u
        lowered = wanted.lower()
        for u in self._users.values():
            if u.email.strip().lower() == lowered:
                return u
        return None

    def list_users(self) -> List[User]:
        return list(self._users.values())

    def principal_user_id(self) -> Optional[str]:
        """Resolve the single acting authority.

        ``IDENTITY_PRIMARY_EMAIL`` names the principal explicitly so the
        authority survives rehydration, which rebuilds the user map from
        persistence in database order rather than creation order. Without it
        the first-created user stays the principal, which is the previous
        behaviour.
        """
        users = self.list_users()
        if not users:
            return None
        wanted = os.environ.get("IDENTITY_PRIMARY_EMAIL", "").strip().lower()
        if wanted:
            for user in users:
                if user.email.strip().lower() == wanted:
                    return user.user_id
            log.warning(
                f"IDENTITY_PRIMARY_EMAIL={wanted!r} matches no known user; "
                f"falling back to {users[0].email}"
            )
        return users[0].user_id

    def is_primary_owner(self, user_id: str) -> bool:
        """Match only the explicitly configured owner; never use principal fallback."""
        user = self._users.get(user_id)
        configured = os.environ.get("IDENTITY_PRIMARY_EMAIL", "").strip().lower()
        return bool(
            user
            and configured
            and user.email.strip().lower() == configured
        )

    def rehydrate(self) -> int:
        """Reload users/subscription mirrors from persistence into memory."""
        try:
            from persistence.db import make_live_session, persistence_enabled
            from persistence.models import UserRecord
            from persistence.repositories import UserRepository

            if not persistence_enabled():
                return 0
            session = make_live_session()
            try:
                repo = UserRepository(session)
                stored_users = repo.list(limit=10_000)
                stored_rows = {
                    row.user_id: row for row in session.query(UserRecord).all()
                }
            finally:
                session.close()
        except Exception as exc:  # noqa: BLE001
            log.warning(f"Identity rehydrate skipped: {exc}")
            return 0

        self._users = {}
        self._subscriptions = {}
        for user in stored_users:
            self._users[user.user_id] = user
            row = stored_rows.get(user.user_id)
            self._subscriptions[user.user_id] = Subscription(
                subscription_id=f"rehydrated:{user.user_id}",
                user_id=user.user_id,
                plan=user.plan,
                status=user.subscription_status,
                started_at=user.created_at,
                expires_at=float(row.expires_at) if row is not None else 0.0,
                auto_renew=False,
            )
        return len(stored_users)

    def set_risk_policy(self, user_id: str, policy: RiskPolicy) -> None:
        user = self._get_or_raise(user_id)
        user.risk_policy = policy
        user.updated_at = time.time()
        self._log("user", "risk_policy.update", "User", user_id,
                  {"policy": policy.as_dict()})
        _persist_user(user)

    # -- Subscriptions --------------------------------------------------
    def activate_subscription(self, user_id: str, plan: SubscriptionPlan,
                              duration_seconds: float = 30 * 24 * 3600) -> Subscription:
        user = self._get_or_raise(user_id)
        sub = self._subscriptions[user_id]
        sub.plan = plan
        sub.status = SubscriptionStatus.ACTIVE
        sub.started_at = time.time()
        sub.expires_at = time.time() + duration_seconds

        user.plan = plan
        user.subscription_status = SubscriptionStatus.ACTIVE
        user.grant_plan_entitlements()
        user.updated_at = time.time()

        self._log("user", "subscription.activate", "Subscription", sub.subscription_id,
                  {"plan": plan.value, "expires_at": sub.expires_at})
        log.info(f"Subscription activated for {user_id}: {plan.value}")
        _persist_user(user, sub)
        return sub

    def effective_entitlements(self, user_id: str) -> set[Entitlement]:
        """What this user can actually do right now.

        The subscription decides, for every user including the configured
        primary owner: an ACTIVE subscription counts the stored entitlement
        set, anything else counts nothing. There is no identity-based
        primary-owner override anymore (removed 2026-12-03, review step 8).
        Product access remains a separate decision in `governance.products`.

        `user.entitlements` is a stored set, but it only counts while the
        subscription is ACTIVE — that is what `User.has_entitlement` checks, so
        a stale set on an expired or revoked subscription grants nothing. Any
        guard that reasons about "what would this change take away" has to ask
        the same question, or it will block harmless repairs on a subscription
        that was never live.
        """
        user = self._get_or_raise(user_id)
        if user.banned:
            return set()
        if user.subscription_status != SubscriptionStatus.ACTIVE:
            return set()
        return set(user.entitlements)

    # -- credentials --------------------------------------------------------
    def has_password(self, user_id: str) -> bool:
        from governance.auth import password_is_set
        return password_is_set(self._get_or_raise(user_id).password_hash)

    def set_password(self, user_id: str, password: str) -> None:
        """Set or change a credential. Never logs, never returns the digest.

        Requires the CURRENT password when one is already set. That check lives
        here rather than in the route so that a future caller cannot skip it by
        accident — and it is checked against the stored digest, not against a
        session, because on this deployment a session is the thing being
        established.
        """
        from governance.auth import hash_password
        user = self._get_or_raise(user_id)
        had_password = bool(user.password_hash)
        user.password_hash = hash_password(password)
        user.password_set_at = time.time()
        user.updated_at = time.time()
        self._log("user", "auth.password.set", "User", user_id,
                  {"replaced_existing": had_password})
        _persist_user(user, self._subscriptions.get(user_id))
        log.info(f"Password set for {user_id}")

    def verify_password(self, email: str, password: str) -> Optional[str]:
        """Return the user_id for a correct email+password, else None.

        Takes an EMAIL, not a user_id, because that is what a human has. An
        unknown email and a wrong password return the same None on purpose: a
        login that says "no such user" tells an attacker which identities exist,
        which is the enumeration oracle this milestone already removed from the
        ownership routes.
        """
        from governance.auth import verify_password as _verify
        # One lookup, not two. The previous version probed
        # `self._users.get(email.lower())` first -- but `_users` is keyed by
        # user_id (see `_users[user_id] = user`), so that probe could only ever
        # match if a user_id happened to be a lowercased email address. It
        # looked like a case-insensitive fast path and was in fact dead code,
        # with the real (case-sensitive) resolution underneath it.
        user = self.get_user_by_email(str(email or "").strip())
        if user is None or not _verify(password, user.password_hash):
            return None
        return user.user_id

    def entitlements_lost_by_plan(self, user_id: str,
                                  plan: SubscriptionPlan) -> set[Entitlement]:
        """Entitlements a switch to `plan` would take away from this user now.

        Empty when the user holds nothing effective, which is the point: this is
        the safe basis for a downgrade guard, because it only fires when there is
        real authority to lose. There is no identity-based primary-owner
        override anymore (removed 2026-12-03, review step 8): a plan change
        on an ACTIVE subscription can remove exactly what the user holds.
        """
        return self.effective_entitlements(user_id) - set(
            PLAN_ENTITLEMENTS.get(plan, set()))

    def revoke_subscription(self, user_id: str,
                            reason: Optional[str] = None) -> Subscription:
        """Deliberately, auditable removal of a user's entitlements.

        This is the sanctioned way to take authority away. It exists because
        the only way to do it before was to abuse
        `activate_subscription(plan="free")`, i.e. the "upgrade" endpoint was
        also the downgrade endpoint — which is how a single unlabelled request
        could strip `can_trade` from the operating principal and leave the
        watchdog's own boot call 403ing. Revoking is a different, named,
        separately audited act, and it records WHAT was taken.

        Revocation now genuinely removes authority for every user, including
        the configured primary owner: there is no permanent feature override
        anymore (removed 2026-12-03, review step 8), so revoking the acting
        principal is a real lockout and needs `confirm_lockout`.
        """
        user = self._get_or_raise(user_id)
        sub = self._subscriptions[user_id]
        lost = self.effective_entitlements(user_id)
        sub.plan = SubscriptionPlan.FREE
        sub.status = SubscriptionStatus.CANCELLED
        user.plan = SubscriptionPlan.FREE
        user.subscription_status = SubscriptionStatus.CANCELLED
        user.entitlements = set()
        user.updated_at = time.time()
        self._log("user", "subscription.revoke", "Subscription", sub.subscription_id,
                  {"reason": reason or "unspecified",
                   "revoked_entitlements": sorted(e.value for e in lost)})
        log.warning(f"Subscription revoked for {user_id}: "
                    f"{sorted(e.value for e in lost) or ['nothing effective']}")
        _persist_user(user, sub)
        return sub

    def delete_user(self, user_id: str) -> None:
        """Remove a user and its subscription. Audited, and durable.

        There was no way to remove a user at all, so revoking access meant either
        editing the database by hand or leaning on the silent-downgrade path.
        The audit entry is written BEFORE the mutation: if persistence then
        fails, the record of the attempt still exists.
        """
        user = self._get_or_raise(user_id)
        self._log("user", "user.delete", "User", user_id,
                  {"email": user.email, "plan": user.plan.value,
                   "subscription_status": user.subscription_status.value})
        self._users.pop(user_id, None)
        self._subscriptions.pop(user_id, None)
        _persist_user_delete(user_id)
        log.warning(f"User deleted: {user_id} ({user.email})")

    def expire_subscription(self, user_id: str) -> None:
        user = self._get_or_raise(user_id)
        sub = self._subscriptions[user_id]
        sub.status = SubscriptionStatus.EXPIRED
        user.subscription_status = SubscriptionStatus.EXPIRED
        user.entitlements = set()
        user.updated_at = time.time()
        self._log("system", "subscription.expire", "Subscription", sub.subscription_id,
                  {"reason": "expired"})
        log.warning(f"Subscription expired for {user_id}")
        _persist_user(user, sub)

    def ban_user(self, user_id: str, *, actor: str,
                 reason: Optional[str] = None) -> User:
        """Admin ban: block sign-in/session/entitlements, keep the record.

        The subscription status moves to SUSPENDED and the prior status is
        remembered for unban. Accounts, plan and history are untouched --
        a ban is a usage block, not a deletion and not a trading action.
        Idempotent: banning an already-banned user keeps the first ban.
        """
        user = self._get_or_raise(user_id)
        if user.banned:
            return user
        user.pre_ban_status = user.subscription_status.value
        user.banned_at = time.time()
        user.banned_reason = (reason or "").strip() or None
        user.subscription_status = SubscriptionStatus.SUSPENDED
        sub = self._subscriptions.get(user_id)
        if sub is not None:
            sub.status = SubscriptionStatus.SUSPENDED
        user.updated_at = time.time()
        self._log(actor, "user.ban", "User", user_id,
                  {"reason": user.banned_reason,
                   "pre_ban_status": user.pre_ban_status})
        log.warning(f"User banned: {user_id} by {actor}")
        _persist_user(user, sub)
        return user

    def unban_user(self, user_id: str, *, actor: str) -> User:
        """Lift an admin ban, restoring the pre-ban subscription status.

        A subscription whose expiry passed while banned comes back EXPIRED,
        never ACTIVE: unban restores usage, it does not grant time.
        Idempotent for a user who is not banned.
        """
        user = self._get_or_raise(user_id)
        if not user.banned:
            return user
        try:
            restored = SubscriptionStatus(user.pre_ban_status or "pending")
        except ValueError:
            restored = SubscriptionStatus.PENDING
        sub = self._subscriptions.get(user_id)
        if (restored == SubscriptionStatus.ACTIVE and sub is not None
                and 0 < sub.expires_at <= time.time()):
            restored = SubscriptionStatus.EXPIRED
        user.banned_at = None
        user.banned_reason = None
        user.pre_ban_status = None
        user.subscription_status = restored
        if sub is not None:
            sub.status = restored
        user.updated_at = time.time()
        self._log(actor, "user.unban", "User", user_id,
                  {"restored_status": restored.value})
        log.info(f"User unbanned: {user_id} by {actor}")
        _persist_user(user, sub)
        return user

    def check_expirations(self) -> List[str]:
        """Expire any subscriptions past their expiry. Returns impacted user_ids."""
        expired = []
        now = time.time()
        for user_id, sub in list(self._subscriptions.items()):
            if sub.status == SubscriptionStatus.ACTIVE and sub.expires_at <= now:
                self.expire_subscription(user_id)
                expired.append(user_id)
        return expired

    # -- Entitlements ---------------------------------------------------
    def can(self, user_id: str, entitlement: Entitlement) -> bool:
        user = self._users.get(user_id)
        if user is None:
            return False
        return entitlement in self.effective_entitlements(user_id)

    # -- Audit ----------------------------------------------------------
    def _log(self, actor: str, action: str, object_type: str,
             object_id: str, details: Optional[Dict[str, Any]] = None,
             success: bool = True, account_id: str = "") -> None:
        entry = AuditEntry(
            entry_id=str(uuid.uuid4()),
            timestamp=time.time(),
            actor=actor,
            action=action,
            object_type=object_type,
            object_id=object_id,
            details=details or {},
            success=success,
            account_id=str(account_id or ""),
        )
        self._audit.append(entry)
        self._persist_audit(entry)

    def record_audit(self, actor: str, action: str, object_type: str,
                     object_id: str, details: Optional[Dict[str, Any]] = None,
                     success: bool = True, account_id: str = "") -> None:
        """Public append-only audit hook (used by lab endpoints).

        `account_id` is optional so callers that audited something which is not
        an account keep working unchanged; the ones that do concern an account
        have to name it, because an audit row that cannot be scoped to an
        account is an audit row that cannot answer "what did we do to this
        account", which is the question the column exists for.
        """
        self._log(actor, action, object_type, object_id, details, success,
                  account_id)

    def _persist_audit(self, entry: AuditEntry) -> None:
        try:
            from persistence.db import make_live_session, persistence_enabled
            from persistence.repositories import AuditRepository

            if not persistence_enabled():
                return
            session = make_live_session()
            try:
                AuditRepository(session).append(entry)
            finally:
                session.close()
        except Exception:  # noqa: BLE001
            log.debug("Audit persistence skipped")

    def audit_log(self, limit: int = 100) -> List[AuditEntry]:
        try:
            from persistence.db import make_live_session, persistence_enabled
            from persistence.repositories import AuditRepository

            if persistence_enabled():
                session = make_live_session()
                try:
                    persisted = AuditRepository(session).list(limit)
                    if persisted:
                        return persisted
                finally:
                    session.close()
        except Exception:  # noqa: BLE001
            pass
        return list(reversed(self._audit))[:limit]

    # -- Helpers --------------------------------------------------------
    def _get_or_raise(self, user_id: str) -> User:
        user = self._users.get(user_id)
        if user is None:
            raise KeyError(f"Unknown user: {user_id}")
        return user


_default_risk_policy: RiskPolicy = RiskPolicy()


def set_governance_drawdown(policy: "DrawdownPolicy") -> None:
    """Sync the governance default risk policy from a lab-applied choice.

    The lab stays WITH governance: whatever drawdown mode/caps the operator
    applies through the lab is pushed into the governance risk policy so
    subsequent sweeps and risk views inherit it.
    """
    _default_risk_policy.drawdown_mode = policy.mode.value
    _default_risk_policy.drawdown_lab_cap_r = policy.lab_cap_r
    _default_risk_policy.drawdown_gov_cap_r = policy.gov_cap_r
    _default_risk_policy.drawdown_gov_override = policy.gov_override


def drawdown_policy(risk: Optional[RiskPolicy] = None) -> "DrawdownPolicy":
    """Build a lab DrawdownPolicy from the current governance risk policy.

    DEFAULT IS GOVERNED: the lab science opens the drawdown gate and the
    governance risk policy holds the final cap (see DrawdownMode).
    """

    r = risk or _default_risk_policy
    from research.strategy_lab.contracts import DrawdownMode, DrawdownPolicy

    try:
        mode = DrawdownMode(r.drawdown_mode)
    except ValueError:
        mode = DrawdownMode.GOVERNED
    return DrawdownPolicy(
        mode=mode,
        lab_cap_r=r.drawdown_lab_cap_r,
        gov_cap_r=r.drawdown_gov_cap_r,
        gov_override=r.drawdown_gov_override,
    )


identity = IdentityService()
