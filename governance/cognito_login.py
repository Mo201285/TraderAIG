"""Turn a verified Cognito identity into a local governance user.

`governance.cognito_auth` answers "did Amazon mint this token for this pool and
client, and who is it about". This module answers the next question without ever
trusting the browser: "which local user is that, may the link be made, and what
must be recorded".

This is the Cognito twin of `governance.firebase_login`, kept deliberately
parallel in structure and failure behaviour. The subject is a Cognito ``sub``
rather than a Firebase UID, and the link table is ``cognito_identities`` rather
than ``firebase_identities``; every decision below is the same decision.

Decisions, stated
-----------------
* A **new** Cognito subject with no local match creates a normal `free` /
  `pending` user. Registration grants no entitlement, no account and no trade
  authority -- the same posture `POST /users` has. The user then goes through
  onboarding like everyone else.
* An existing Cognito link is reused only while the local user still exists and
  the verified email still matches. A deleted user is **not** quietly recreated
  from a token: the link is kept and the login refused (`linked_account_missing`)
  so an operator can decide. A changed email is refused (`email_changed`) rather
  than silently re-pointed, because the local user's email is authority, not a
  display field.
* An existing local user may be attached to a **verified** Cognito email when
  `COGNITO_LINK_BY_EMAIL` is on (default). This is what lets the operator's
  pre-Cognito account sign in without a migration -- and what re-links both
  existing users by email after a redeploy wipes the cloud database, so their
  institutional plans survive. It is safe only because the verifier refuses an
  unverified address by default; with `COGNITO_ALLOW_UNVERIFIED_EMAIL=1` an
  operator is deliberately accepting that anyone who can type an address may
  claim a matching local account.
* A ``sub`` is never moved to another local user, and a local user never gets a
  second Cognito ``sub``. `cognito_identities` enforces both; this service
  refuses with 409 instead of merging two histories.

What this module does not do: issue a session, write a vault credential, start an
engine, or decide an entitlement. `operations/api.py` issues the same local
session every other login issues, and the existing entitlement gate remains the
only thing that answers "may this user do X".
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Optional

from governance import cognito_auth, identity as identity_module
from governance.cognito_auth import CognitoIdentity
from governance.identity import User
from persistence.repositories_auth import (
    CognitoIdentityConflict,
    CognitoIdentityRepository,
)


class CognitoLoginError(Exception):
    """A verified token that still cannot be linked to a local account."""

    def __init__(self, detail: str, status_code: int = 409) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


@dataclass(frozen=True)
class CognitoLoginResult:
    user: User
    created: bool
    linked_by_email: bool
    mapping: dict

    def as_dict(self) -> dict:
        return {
            "user_id": self.user.user_id,
            "email": self.user.email,
            "plan": self.user.plan.value,
            "created": self.created,
            "linked_by_email": self.linked_by_email,
            "cognito_sub": self.mapping.get("cognito_sub", ""),
            "sign_in_provider": self.mapping.get("sign_in_provider", ""),
        }


# One lock per process. The database's uniqueness is the real invariant across
# processes; this only stops two threads racing between "no user" and "create".
_lock = threading.RLock()


def _same_email(left: str, right: str) -> bool:
    return (left or "").strip().lower() == (right or "").strip().lower()


def _display_name(claims: CognitoIdentity) -> str:
    name = (claims.display_name or "").strip()
    if not name:
        name = claims.email.split("@", 1)[0]
    return name[:255]


def login(claims: CognitoIdentity, *,
          repository: Optional[CognitoIdentityRepository] = None
          ) -> CognitoLoginResult:
    """Resolve a verified identity to a local user, creating or linking if allowed.

    Raises `CognitoLoginError` for every refusal. The caller maps that to an
    HTTP status and never gets a session for a refused link.
    """
    identity = identity_module.identity
    with _lock:
        repo = repository or CognitoIdentityRepository()
        existing = repo.get_by_sub(claims.sub)

        if existing is not None:
            user = identity.get_user(existing["user_id"])
            if user is None:
                # The link outlives the user row on purpose. Recreating the
                # account from a token would undo a deliberate deletion.
                raise CognitoLoginError("linked_account_missing")
            if not _same_email(user.email, claims.email):
                raise CognitoLoginError("email_changed")
            try:
                mapping = repo.touch(claims.sub) or existing
            except Exception:  # noqa: BLE001
                # A failed last-login timestamp is not a reason to refuse an
                # otherwise valid identity; the link itself is unchanged.
                mapping = existing
            return CognitoLoginResult(
                user=user, created=False, linked_by_email=False, mapping=mapping)

        user = identity.get_user_by_email(claims.email)
        if user is not None:
            if not cognito_auth.link_by_email():
                raise CognitoLoginError(
                    "cognito_email_linking_disabled", status_code=403)
            other = repo.get_by_user_id(user.user_id)
            if other is not None and other["cognito_sub"] != claims.sub:
                raise CognitoLoginError("user_already_has_cognito_identity")
            try:
                mapping = repo.link(
                    cognito_sub=claims.sub,
                    user_id=user.user_id,
                    email=claims.email,
                    sign_in_provider=claims.sign_in_provider,
                    email_verified=claims.email_verified,
                )
            except CognitoIdentityConflict as exc:
                raise CognitoLoginError(exc.detail) from None
            identity.record_audit(
                "cognito", "auth.cognito.link", "User", user.user_id,
                {"cognito_sub": claims.sub, "linked_by_email": True,
                 "provider": claims.sign_in_provider,
                 "email_verified": claims.email_verified})
            return CognitoLoginResult(
                user=user, created=False, linked_by_email=True, mapping=mapping)

        created_user = identity.create_user(
            email=claims.email, display_name=_display_name(claims))
        try:
            mapping = repo.link(
                cognito_sub=claims.sub,
                user_id=created_user.user_id,
                email=claims.email,
                sign_in_provider=claims.sign_in_provider,
                email_verified=claims.email_verified,
            )
        except Exception as exc:  # noqa: BLE001
            # The user row must not survive a failed link: an account with no
            # way to sign in is a half-created identity, and leaving it would let
            # the next attempt collide with its own email.
            identity.delete_user(created_user.user_id)
            if isinstance(exc, CognitoIdentityConflict):
                raise CognitoLoginError(exc.detail) from None
            raise CognitoLoginError("cognito_link_write_failed",
                                    status_code=503) from None
        identity.record_audit(
            "cognito", "auth.cognito.register", "User", created_user.user_id,
            {"cognito_sub": claims.sub,
             "provider": claims.sign_in_provider,
             "email_verified": claims.email_verified})
        return CognitoLoginResult(
            user=created_user, created=True, linked_by_email=False,
            mapping=mapping)
