"""Account isolation checks for account-scoped reads and writes.

This module answers one question -- "may this principal touch this account?" --
and it is written so that the answer is **deny** whenever it cannot establish
otherwise. Every failure mode resolves that way on purpose.

The deployment's effective authentication posture is runtime configuration.
`governance/auth.py` defaults `TRADERAIG_AUTH` to enforcement **on**; explicitly
setting it to `0`/`false`/`no`/`off` disables that gate unless multi-tenant mode
forces it back on. This module reports the effective policy and does not pretend
that comparing a row with the server-selected principal authenticates a human
caller. Any deployment-specific claim must be checked against its live health
report, not inferred from this source file.

`own_record_access()` is wired into account-registry and account-attribution
routes. It checks whether the resolved principal owns the row; it does not
identify the HTTP caller. In particular, when auth enforcement is off, the
request can fall back to `principal_user_id()`, which is the server-selected
principal rather than proof of who is asking. `guard_account()` is not called by
those API routes; it refuses while auth enforcement is off instead of presenting
that fallback as verified ownership. `enforced()` reports effective policy,
not whether the current request has a user session.
"""

from __future__ import annotations

import os
from typing import Any, Dict, Optional, Tuple

from governance.auth import AuthService
from governance.identity import IdentityService
from persistence.repositories_accounts import AccountRegistryRepository


# Owned here rather than imported lazily at each call site so the dependency on
# the identity module is visible in the signature of the guard.
identity = IdentityService()
auth = AuthService()


def enforced() -> bool:
    """Whether authentication enforcement is enabled by effective policy.

    This does not prove that the current request carried a user session: a
    service token is authenticated as a machine and an enforcement flag is
    deployment policy, not caller identity.
    """
    return bool(auth.enforcement_enabled())


def resolve_account(account_id: str,
                    repo: Optional[AccountRegistryRepository] = None
                    ) -> Optional[Dict[str, Any]]:
    """Look up an account, or None when it cannot be read.

    None conflates three cases that must stay apart: the account does not exist,
    it exists with no owner recorded, or the store could not be reached. Every
    caller here treats None as denial, which is the safe reading, so the
    conflation costs nothing at this layer. Anything that needs to report *why*
    an account was unavailable must catch the store error itself rather than
    infer a reason from None.
    """
    repository = repo or AccountRegistryRepository()
    return repository.get(account_id)


def owns_account(principal_user_id: str, account_id: str, *,
                 repo: Optional[AccountRegistryRepository] = None) -> bool:
    """True only when `principal_user_id` is the recorded owner of the account.

    False on every path that cannot prove ownership: unknown account, missing
    principal, store failure, or a row with no owner. A registry row whose owner
    is empty is an account nobody is accountable for, and treating it as
    accessible would hand it to whoever asked first.
    """
    if not principal_user_id or not account_id:
        return False
    try:
        account = resolve_account(account_id, repo=repo)
    except Exception:
        return False
    if not account:
        return False
    return bool(account.get("owner_user_id")) and \
        account["owner_user_id"] == principal_user_id


def guard_account(principal_user_id: str, account_id: str, *,
                  repo: Optional[AccountRegistryRepository] = None) -> Dict[str, Any]:
    """A guard result shaped for a route: allowed flag plus a reason.

    Returned as a dict rather than a bool so the reason survives to the audit
    trail. A guard that returns False with no explanation is indistinguishable
    from a guard that was never called, and those two need different fixes.

    The `enforced` field is in every result, including the allowed ones. A
    caller must not be able to read "allowed: true" and conclude that ownership
    was verified when authentication enforcement is off and the principal was
    assumed.

    API routes use `own_record_access()` to preserve a narrower
    principal-ownership check in the explicit auth opt-out posture. This guard
    requires the effective auth policy to be enabled before it can allow access.
    """
    if not enforced():
        return {
            "allowed": False,
            "reason": "auth_enforcement_off",
            "detail": (
                "account-scoped access cannot be verified while TRADERAIG_AUTH "
                "is off; no caller has a proven principal"),
            "enforced": False,
            "account_id": str(account_id or ""),
        }
    if not principal_user_id:
        return {
            "allowed": False,
            "reason": "no_principal",
            "detail": "request carries no authenticated principal",
            "enforced": True,
            "account_id": str(account_id or ""),
        }
    access = own_record_access(principal_user_id, account_id, repo=repo)
    return {
        "allowed": access["allowed"],
        "reason": access["reason"],
        "detail": access["detail"],
        "enforced": True,
        "account_id": str(account_id or ""),
    }


def scope_query(account_id: str, rows: Any, id_key: str = "account_id"
                ) -> list:
    """Drop any row that does not belong to `account_id`.

    A backstop for the case where a query forgot its WHERE clause, not a
    substitute for it. It is here because the failure it catches is silent --
    every assertion downstream still passes, on another account's data.

    Filters rather than raises, so a leaked row reduces the response instead of
    turning into a 500 on a read path. Callers that need to know a filter fired
    should use the scoped repository methods, which take `account_id` as a
    required argument and therefore cannot omit it.
    """
    target = str(account_id or "")
    if not target:
        return []
    return [row for row in (rows or []) if str(row.get(id_key, "")) == target]


def own_record_access(principal_user_id: str, account_id: str, *,
                      repo: Optional[AccountRegistryRepository] = None
                      ) -> Dict[str, Any]:
    """Whether the acting principal is this account's recorded owner.

    **This is not `guard_account()`, and the difference matters.** `guard_account`
    denies outright while authentication is off, because it is asking "is this
    caller proven to be somebody?" and the answer is no. This asks the narrower
    question that *can* still be answered on an unauthenticated host: "is this
    record the acting principal's own?" That is the redirect check `_tenancy_report`
    describes -- ownership stops a caller from aiming the operator's authority at
    another user's record; it does not establish who the caller is.

    So this never returns another user's account, on any deployment, and it is
    never *stronger* than `guard_account`: with authentication enforcement on,
    the two agree for the owner and both deny everyone else. The legacy
    `caller_authenticated` field mirrors policy enforcement for compatibility;
    it is not proof that this request used a user session. `auth_enforced` names
    that policy explicitly.

    Deny by default: unknown account, missing principal, no recorded owner and an
    unreachable store all return `allowed: False`. An account with no owner is not
    handed to whoever asked first.
    """
    result = {"allowed": False, "reason": "", "detail": "",
              "ownership_verified": False,
              "caller_authenticated": False,
              "auth_enforced": enforced(),
              "account_id": str(account_id or ""),
              "owner_user_id": None}
    if not principal_user_id:
        result["reason"] = "no_principal"
        result["detail"] = ("no acting principal, so no account can be shown to "
                            "belong to this caller")
        return result
    try:
        account = resolve_account(account_id, repo=repo)
    except Exception:
        result["reason"] = "store_unavailable"
        result["detail"] = "the registry could not be read, so ownership is unknown"
        return result
    if not account:
        result["reason"] = "unknown_account"
        result["detail"] = "no such account in the registry"
        return result

    owner = account.get("owner_user_id")
    result["owner_user_id"] = owner
    if not owner:
        result["reason"] = "unowned_account"
        result["detail"] = ("this account has no recorded owner, so it belongs to "
                            "nobody and is not handed out")
        return result
    if owner == principal_user_id:
        result["allowed"] = True
        result["reason"] = "owner"
        result["ownership_verified"] = True
        # This is a compatibility field for existing API clients. It reports
        # the policy setting, not whether this request used a user session.
        result["caller_authenticated"] = result["auth_enforced"]
        return result
    result["reason"] = "not_owner"
    result["detail"] = "this account is registered to another user"
    return result


def visible_accounts(principal_user_id: str, accounts: Any, *,
                     owner_key: str = "owner_user_id") -> list:
    """Only the accounts the acting principal owns.

    The list form of `own_record_access`. An account list is the one read where
    the guard has nothing to compare against, so filtering it here is what stops
    `GET /accounts` from becoming the endpoint that hands out the whole registry
    to an anonymous caller while every single-account route denies.
    """
    if not principal_user_id:
        return []
    return [row for row in (accounts or [])
            if str(row.get(owner_key, "")) == principal_user_id]


#: Explicit operator allowlist for the account *list* only. Empty (the
#: default) means no operator view anywhere: every caller sees exactly the
#: accounts they own, as before. Naming an operator here grants list
#: visibility of other owners' accounts, marked read-only; it never grants
#: ownership, consent, worker, credential or trading authority --
#: `own_record_access` and every single-account route are unchanged.
OPERATOR_EMAILS_ENV = "TRADERAIG_OPERATOR_EMAILS"


def operator_emails() -> set:
    """The configured operator emails, lower-cased; empty when unset."""
    raw = os.environ.get(OPERATOR_EMAILS_ENV, "")
    return {part.strip().lower()
            for part in raw.replace(";", ",").split(",")
            if part.strip()}


def is_operator(caller_user_id: Optional[str],
                identity_service: Any = None) -> bool:
    """True only for an authenticated caller on the operator allowlist.

    `caller_user_id` must come from a proven session (`current_caller()`),
    never from the server-selected principal fallback: on a deployment with
    auth enforcement off nobody has proved who they are, so nobody gets the
    operator view. Fail-closed on every uncertainty.
    """
    if not caller_user_id:
        return False
    allowed = operator_emails()
    if not allowed:
        return False
    service = identity_service or identity
    try:
        user = service.get_user(caller_user_id)
    except Exception:
        return False
    if user is not None and getattr(user, "banned", False):
        return False
    return bool(user) and str(getattr(user, "email", "")).strip().lower() \
        in allowed


def list_visible_accounts(caller_user_id: Optional[str],
                          principal_user_id: str, accounts: Any, *,
                          identity_service: Any = None
                          ) -> Tuple[list, bool]:
    """Rows for `GET /accounts`, plus whether the operator view applied.

    Own rows are annotated ``visibility: "owner"``. An allowlisted operator
    with a proven session additionally sees other owners' rows annotated
    ``visibility: "operator_read_only"`` with the owner's display name (never
    their email). Unowned rows are shown to nobody. Rows are copies; the
    registry's own dicts are never mutated.
    """
    rows = []
    for row in visible_accounts(principal_user_id, accounts):
        annotated = dict(row)
        annotated["visibility"] = "owner"
        annotated["owned_by_caller"] = True
        rows.append(annotated)
    if not is_operator(caller_user_id, identity_service):
        return rows, False
    service = identity_service or identity
    for row in (accounts or []):
        owner = str(row.get("owner_user_id") or "")
        if not owner or owner == principal_user_id:
            continue
        annotated = dict(row)
        annotated["visibility"] = "operator_read_only"
        annotated["owned_by_caller"] = False
        owner_user = None
        try:
            owner_user = service.get_user(owner)
        except Exception:
            owner_user = None
        annotated["owner_display_name"] = (
            str(getattr(owner_user, "display_name", "") or "") or None)
        rows.append(annotated)
    return rows, True


def isolation_report(repo: Optional[AccountRegistryRepository] = None
                     ) -> Dict[str, Any]:
    """The true state of account isolation, for a status or health endpoint.

    Reports what is enforced, not what is configured. `wired_into_api` names the
    account routes that derive or check registry ownership and, separately,
    states that no route calls `guard_account()` -- so the report cannot be read
    as "account isolation is active" on a deployment where `auth_enforced` is
    False.
    """
    try:
        from persistence.repositories_accounts import AccountConsistencyChecker

        report = AccountConsistencyChecker().report()
    except Exception as exc:
        report = {"ok": False, "error": str(exc)}

    return {
        "auth_enforced": enforced(),
        "wired_into_api": True,
        "ownership_checked_on": [
            "GET /accounts",
            "GET /accounts/{account_id}",
            "GET /accounts/{account_id}/bindings",
            "PUT /accounts/{account_id}/bindings/{strategy_id}",
            "DELETE /accounts/{account_id}/bindings/{strategy_id}",
            "GET /accounts/{account_id}/risk-policy",
            "PUT /accounts/{account_id}/risk-policy",
            "DELETE /accounts/{account_id}/risk-policy",
            "GET /accounts/{account_id}/decision-desk",
            "POST /accounts/{account_id}/decision-desk/start",
            "POST /accounts/{account_id}/decision-desk/stop",
            "GET /accounts/{account_id}/positions",
            "GET /accounts/{account_id}/learning",
            "GET /accounts/{account_id}/challenge",
            "POST /accounts/{account_id}/challenge-binding",
            "POST /accounts/{account_id}/challenge-binding/unbind",
            "POST /accounts/{account_id}/challenge-baseline",
            "GET /accounts/{account_id}/opportunities",
            "POST /accounts/{account_id}/opportunities/{opportunity_id}/approve",
            "POST /accounts/{account_id}/opportunities/{opportunity_id}/reject",
            "POST /accounts (owner resolved from acting tenant)",
            "POST /accounts/onboarding/approve (owner resolved from acting tenant)",
            "GET /accounts/{account_id}/credentials",
            "PUT /accounts/{account_id}/credentials",
            "DELETE /accounts/{account_id}",
            "GET /accounts/{account_id}/runtime",
            "POST /accounts/{account_id}/runtime/start",
            "POST /accounts/{account_id}/runtime/stop",
        ],
        "not_owner_scoped_surfaces": [
            "GET /challenge/status, GET /challenge/headroom, "
            "GET /challenge/programs, GET /challenge/window (connected-account "
            "challenge state is process-wide; session middleware may require a "
            "credential, but these routes do not resolve an account owner)",
            "GET /challenge/accounts/{account_id}/baseline and POST "
            "/challenge/accounts/{account_id}/baseline, "
            "POST /challenge/accounts/{account_id}/baseline/withdraw, "
            "POST /challenge/accounts/{account_id}/state, "
            "POST /challenge/accounts/{account_id}/recover (challenge storage "
            "is keyed by broker login; mutation routes check risk and challenge "
            "entitlements but do not resolve a registry owner)",
            "POST /challenge/programs/bind (the payload names a broker login "
            "and server; risk and challenge entitlements are checked, but no "
            "registry-owner check is performed)",
        ],
        "guard_account_called_by_any_route": False,
        "registry_consistent": bool(report.get("ok")),
        "detail": report,
        "note": (
            "the routes in ownership_checked_on check that the acting principal "
            "OWNS the record. The separate not_owner_scoped_surfaces list names "
            "shared/login-keyed challenge APIs, not additional protected routes. "
            "With TRADERAIG_AUTH off no caller has a proven principal, so that "
            "check stops a caller reaching another user's account but does not "
            "identify the caller -- guard_account() is still called by no route, "
            "which is why auth_enforced is what a reader has to look at"
        ),
    }
