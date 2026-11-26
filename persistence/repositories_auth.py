"""Repository for Firebase identity links.

`make_live_session()`, not the in-memory default: a link that only lived in one
process would make the next login create a second local user for the same
person, so the row is the part that has to survive a restart.

Like every other repository here, SQLAlchemy stays inside this module. The login
service receives plain dictionaries.
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from typing import Any, Dict, Optional

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from persistence.db import make_live_session
from persistence.models_auth import (
    AuthRateAttemptRecord,
    CognitoIdentityRecord,
    FirebaseIdentityRecord,
)


class FirebaseIdentityConflict(RuntimeError):
    """The requested link would violate the one-UID/one-user invariant."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class FirebaseIdentityRepository:
    """Reads and writes `firebase_identities`."""

    def __init__(self, session: Optional[Session] = None) -> None:
        self._session = session or make_live_session()

    def get_by_uid(self, firebase_uid: str) -> Optional[Dict[str, Any]]:
        row = self._session.get(FirebaseIdentityRecord, str(firebase_uid))
        return self._row(row) if row is not None else None

    def get_by_user_id(self, user_id: str) -> Optional[Dict[str, Any]]:
        row = self._session.execute(
            select(FirebaseIdentityRecord).where(
                FirebaseIdentityRecord.user_id == str(user_id))
        ).scalar_one_or_none()
        return self._row(row) if row is not None else None

    def link(self, *, firebase_uid: str, user_id: str, email: str,
             sign_in_provider: str = "", email_verified: bool = False,
             now: Optional[float] = None) -> Dict[str, Any]:
        """Create or refresh the link for one UID.

        Refuses to move an existing UID to a different local user. That is not a
        convenience limitation: silently re-homing a subject would hand every
        account and audit row of one identity to another.
        """
        uid = str(firebase_uid or "").strip()
        owner = str(user_id or "").strip()
        if not uid or not owner:
            raise FirebaseIdentityConflict("uid_and_user_id_required")
        moment = time.time() if now is None else float(now)

        row = self._session.get(FirebaseIdentityRecord, uid)
        if row is None:
            row = FirebaseIdentityRecord(
                firebase_uid=uid, user_id=owner, created_at=moment)
            self._session.add(row)
        elif row.user_id != owner:
            raise FirebaseIdentityConflict("firebase_uid_already_linked")
        else:
            row.last_login_at = moment
        row.email = str(email or "")[:255]
        row.sign_in_provider = str(sign_in_provider or "")[:64]
        row.email_verified = bool(email_verified)

        try:
            self._session.commit()
        except IntegrityError:
            # The other unique key: this local user already has a Firebase
            # identity. Roll back so the session is usable and report the fact.
            self._session.rollback()
            raise FirebaseIdentityConflict("user_already_has_firebase_identity") from None
        return self._row(row)

    def touch(self, firebase_uid: str, *,
              now: Optional[float] = None) -> Optional[Dict[str, Any]]:
        row = self._session.get(FirebaseIdentityRecord, str(firebase_uid))
        if row is None:
            return None
        row.last_login_at = time.time() if now is None else float(now)
        self._session.commit()
        return self._row(row)

    def delete_by_uid(self, firebase_uid: str) -> bool:
        row = self._session.get(FirebaseIdentityRecord, str(firebase_uid))
        if row is None:
            return False
        self._session.delete(row)
        self._session.commit()
        return True

    @staticmethod
    def _row(row: FirebaseIdentityRecord) -> Dict[str, Any]:
        return {
            "firebase_uid": row.firebase_uid,
            "user_id": row.user_id,
            "email": row.email or "",
            "sign_in_provider": row.sign_in_provider or "",
            "email_verified": bool(row.email_verified),
            "created_at": float(row.created_at or 0.0),
            "last_login_at": float(row.last_login_at or 0.0),
        }


class CognitoIdentityConflict(RuntimeError):
    """The requested link would violate the one-sub/one-user invariant."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class CognitoIdentityRepository:
    """Reads and writes `cognito_identities`.

    The Cognito twin of `FirebaseIdentityRepository`, same shape and same
    invariants, with the Cognito ``sub`` in place of the Firebase UID. The
    old `firebase_identities` rows are never read or written here.
    """

    def __init__(self, session: Optional[Session] = None) -> None:
        self._session = session or make_live_session()

    def get_by_sub(self, cognito_sub: str) -> Optional[Dict[str, Any]]:
        row = self._session.get(CognitoIdentityRecord, str(cognito_sub))
        return self._row(row) if row is not None else None

    def get_by_user_id(self, user_id: str) -> Optional[Dict[str, Any]]:
        row = self._session.execute(
            select(CognitoIdentityRecord).where(
                CognitoIdentityRecord.user_id == str(user_id))
        ).scalar_one_or_none()
        return self._row(row) if row is not None else None

    def link(self, *, cognito_sub: str, user_id: str, email: str,
             sign_in_provider: str = "", email_verified: bool = False,
             now: Optional[float] = None) -> Dict[str, Any]:
        """Create or refresh the link for one ``sub``.

        Refuses to move an existing ``sub`` to a different local user. That is
        not a convenience limitation: silently re-homing a subject would hand
        every account and audit row of one identity to another.
        """
        sub = str(cognito_sub or "").strip()
        owner = str(user_id or "").strip()
        if not sub or not owner:
            raise CognitoIdentityConflict("sub_and_user_id_required")
        moment = time.time() if now is None else float(now)

        row = self._session.get(CognitoIdentityRecord, sub)
        if row is None:
            row = CognitoIdentityRecord(
                cognito_sub=sub, user_id=owner, created_at=moment)
            self._session.add(row)
        elif row.user_id != owner:
            raise CognitoIdentityConflict("cognito_sub_already_linked")
        else:
            row.last_login_at = moment
        row.email = str(email or "")[:255]
        row.sign_in_provider = str(sign_in_provider or "")[:64]
        row.email_verified = bool(email_verified)

        try:
            self._session.commit()
        except IntegrityError:
            # The other unique key: this local user already has a Cognito
            # identity. Roll back so the session is usable and report the fact.
            self._session.rollback()
            raise CognitoIdentityConflict("user_already_has_cognito_identity") from None
        return self._row(row)

    def touch(self, cognito_sub: str, *,
              now: Optional[float] = None) -> Optional[Dict[str, Any]]:
        row = self._session.get(CognitoIdentityRecord, str(cognito_sub))
        if row is None:
            return None
        row.last_login_at = time.time() if now is None else float(now)
        self._session.commit()
        return self._row(row)

    def delete_by_sub(self, cognito_sub: str) -> bool:
        row = self._session.get(CognitoIdentityRecord, str(cognito_sub))
        if row is None:
            return False
        self._session.delete(row)
        self._session.commit()
        return True

    @staticmethod
    def _row(row: CognitoIdentityRecord) -> Dict[str, Any]:
        return {
            "cognito_sub": row.cognito_sub,
            "user_id": row.user_id,
            "email": row.email or "",
            "sign_in_provider": row.sign_in_provider or "",
            "email_verified": bool(row.email_verified),
            "created_at": float(row.created_at or 0.0),
            "last_login_at": float(row.last_login_at or 0.0),
        }


class AuthRateAttemptRepository:
    """Durable, cross-worker failure ledger for the public auth limiter.

    Deliberately dumb: the sliding-window arithmetic lives in
    ``AuthAttemptLimiter``; this repository only stores timestamps per key and
    answers count/oldest questions. Each method opens its own live session, so
    two limiter instances in two workers share one ledger through the configured
    database. Every method raises on a store failure rather than guessing --
    the limiter decides whether to fail open to its in-process backstop or to
    refuse, and does so with full knowledge that the shared check was lost.
    """

    def __init__(self, session: Optional[Session] = None) -> None:
        self._session = session

    @contextmanager
    def _db(self):
        if self._session is not None:
            yield self._session
            return
        session = make_live_session()
        try:
            yield session
        finally:
            session.close()

    def add(self, key: str, at: float) -> None:
        """Record one failure at ``at`` for ``key``."""
        with self._db() as session:
            session.add(AuthRateAttemptRecord(
                key=str(key)[:255], at=float(at)))
            session.commit()

    def count_since(self, key: str, cutoff: float) -> tuple:
        """Return ``(count, oldest_at)`` for ``key`` with ``at > cutoff``.

        ``oldest_at`` is ``None`` when no row survives the cutoff. A count query
        rather than a row fetch keeps the read bounded even if a key accumulated
        a long history before a deployment restart.
        """
        with self._db() as session:
            count, oldest = session.execute(
                select(func.count(AuthRateAttemptRecord.id),
                       func.min(AuthRateAttemptRecord.at)).where(
                    AuthRateAttemptRecord.key == str(key),
                    AuthRateAttemptRecord.at > float(cutoff))
            ).one()
            return int(count), (float(oldest) if oldest is not None else None)

    def clear(self, key: str) -> None:
        """Forget one key (used when a real success forgives a target)."""
        with self._db() as session:
            session.execute(delete(AuthRateAttemptRecord).where(
                AuthRateAttemptRecord.key == str(key)))
            session.commit()

    def reset(self) -> None:
        """Forget every key. Test isolation only; never called from a route."""
        with self._db() as session:
            session.execute(delete(AuthRateAttemptRecord))
            session.commit()
