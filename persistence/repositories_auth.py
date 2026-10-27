"""Repository for Firebase identity links.

`make_live_session()`, not the in-memory default: a link that only lived in one
process would make the next login create a second local user for the same
person, so the row is the part that has to survive a restart.

Like every other repository here, SQLAlchemy stays inside this module. The login
service receives plain dictionaries.
"""

from __future__ import annotations

import time
from typing import Any, Dict, Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from persistence.db import make_live_session
from persistence.models_auth import FirebaseIdentityRecord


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
