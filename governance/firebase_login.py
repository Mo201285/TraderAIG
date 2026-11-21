"""Turn a verified Firebase identity into a local governance user.

`governance.firebase_auth` answers "did Google mint this token for this project,
and who is it about". This module answers the next question without ever trusting
the browser: "which local user is that, may the link be made, and what must be
recorded".

Decisions, stated
-----------------
* A **new** Firebase subject with no local match creates a normal `free` /
  `pending` user. Registration grants no entitlement, no account and no trade
  authority -- the same posture `POST /users` has. The user then goes through
  onboarding like everyone else.
* An existing Firebase link is reused only while the local user still exists and
  the verified email still matches. A deleted user is **not** quietly recreated
  from a token: the link is kept and the login refused (`linked_account_missing`)
  so an operator can decide. A changed email is refused (`email_changed`) rather
  than silently re-pointed, because the local user's email is authority, not a
  display field.
* An existing local user may be attached to a **verified** Firebase email when
  `FIREBASE_LINK_BY_EMAIL` is on (default). This is what lets the operator's
  pre-Firebase account sign in without a migration. It is safe only because the
  verifier refuses an unverified address by default; with
  `FIREBASE_ALLOW_UNVERIFIED_EMAIL=1` an operator is deliberately accepting that
  anyone who can type an address may claim a matching local account.
* A UID is never moved to another local user, and a local user never gets a
  second Firebase UID. `firebase_identities` enforces both; this service refuses
  with 409 instead of merging two histories.

What this module does not do: issue a session, write a vault credential, start an
engine, or decide an entitlement. `operations/api.py` issues the same local
session every other login issues, and the existing entitlement gate remains the
only thing that answers "may this user do X".
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Optional

from governance import firebase_auth, identity as identity_module
from governance.firebase_auth import FirebaseIdentity
from governance.identity import User
from persistence.repositories_auth import (
    FirebaseIdentityConflict,
    FirebaseIdentityRepository,
)


class FirebaseLoginError(Exception):
    """A verified token that still cannot be linked to a local account."""

    def __init__(self, detail: str, status_code: int = 409) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


@dataclass(frozen=True)
class FirebaseLoginResult:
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
            "firebase_uid": self.mapping.get("firebase_uid", ""),
            "sign_in_provider": self.mapping.get("sign_in_provider", ""),
        }


# One lock per process. The database's uniqueness is the real invariant across
# processes; this only stops two threads racing between "no user" and "create".
_lock = threading.RLock()


def _same_email(left: str, right: str) -> bool:
    return (left or "").strip().lower() == (right or "").strip().lower()


def _display_name(claims: FirebaseIdentity) -> str:
    name = (claims.display_name or "").strip()
    if not name:
        name = claims.email.split("@", 1)[0]
    return name[:255]


def login(claims: FirebaseIdentity, *,
          repository: Optional[FirebaseIdentityRepository] = None
          ) -> FirebaseLoginResult:
    """Resolve a verified identity to a local user, creating or linking if allowed.

    Raises `FirebaseLoginError` for every refusal. The caller maps that to an
    HTTP status and never gets a session for a refused link.
    """
    identity = identity_module.identity
    with _lock:
        repo = repository or FirebaseIdentityRepository()
        existing = repo.get_by_uid(claims.uid)

        if existing is not None:
            user = identity.get_user(existing["user_id"])
            if user is None:
                # The link outlives the user row on purpose. Recreating the
                # account from a token would undo a deliberate deletion.
                raise FirebaseLoginError("linked_account_missing")
            if not _same_email(user.email, claims.email):
                raise FirebaseLoginError("email_changed")
            try:
                mapping = repo.touch(claims.uid) or existing
            except Exception:  # noqa: BLE001
                # A failed last-login timestamp is not a reason to refuse an
                # otherwise valid identity; the link itself is unchanged.
                mapping = existing
            return FirebaseLoginResult(
                user=user, created=False, linked_by_email=False, mapping=mapping)

        user = identity.get_user_by_email(claims.email)
        if user is not None:
            if not firebase_auth.link_by_email():
                raise FirebaseLoginError(
                    "firebase_email_linking_disabled", status_code=403)
            other = repo.get_by_user_id(user.user_id)
            if other is not None and other["firebase_uid"] != claims.uid:
                raise FirebaseLoginError("user_already_has_firebase_identity")
            try:
                mapping = repo.link(
                    firebase_uid=claims.uid,
                    user_id=user.user_id,
                    email=claims.email,
                    sign_in_provider=claims.sign_in_provider,
                    email_verified=claims.email_verified,
                )
            except FirebaseIdentityConflict as exc:
                raise FirebaseLoginError(exc.detail) from None
            identity.record_audit(
                "firebase", "auth.firebase.link", "User", user.user_id,
                {"firebase_uid": claims.uid, "linked_by_email": True,
                 "provider": claims.sign_in_provider,
                 "email_verified": claims.email_verified})
            return FirebaseLoginResult(
                user=user, created=False, linked_by_email=True, mapping=mapping)

        created_user = identity.create_user(
            email=claims.email, display_name=_display_name(claims))
        try:
            mapping = repo.link(
                firebase_uid=claims.uid,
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
            if isinstance(exc, FirebaseIdentityConflict):
                raise FirebaseLoginError(exc.detail) from None
            raise FirebaseLoginError("firebase_link_write_failed",
                                     status_code=503) from None
        identity.record_audit(
            "firebase", "auth.firebase.register", "User", created_user.user_id,
            {"firebase_uid": claims.uid,
             "provider": claims.sign_in_provider,
             "email_verified": claims.email_verified})
        return FirebaseLoginResult(
            user=created_user, created=True, linked_by_email=False,
            mapping=mapping)
