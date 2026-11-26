"""The durable link between a Firebase identity and a local user.

A Firebase UID is the subject of every ID token, but it is not a local
`users.user_id`: local identities existed before Firebase, own accounts and
audit rows, and must not be re-keyed. This table is the one place that says
"this Firebase subject is this local user".

It stores no credential -- no password, no refresh token, no ID token. The UID,
email and provider are identifiers, and the row is only ever read after
`governance.firebase_auth` has verified a token signed by Google. Nothing in the
trade path consults this table: being able to sign in is not being allowed to
trade, and the Risk Governor still decides the latter.

One row per local user (`user_id` unique) and one per Firebase subject
(`firebase_uid` primary key). The uniqueness is the guard against two Firebase
accounts resolving to the same local identity, or a UID being re-pointed at a
different user after an email change.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, Float, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def _now_ts() -> float:
    return datetime.now(timezone.utc).timestamp()


class FirebaseIdentityRecord(Base):
    """One verified Firebase subject bound to one local user."""

    __tablename__ = "firebase_identities"

    firebase_uid: Mapped[str] = mapped_column(String(128), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String(64), unique=True, index=True)
    email: Mapped[str] = mapped_column(String(255), default="")
    sign_in_provider: Mapped[str] = mapped_column(String(64), default="")
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[float] = mapped_column(Float, default=_now_ts)
    last_login_at: Mapped[float] = mapped_column(Float, default=_now_ts)


class CognitoIdentityRecord(Base):
    """One verified Cognito subject bound to one local user.

    The Cognito twin of `FirebaseIdentityRecord`, same shape and same
    uniqueness: one row per local user (`user_id` unique) and one per Cognito
    subject (`cognito_sub` primary key). The subject is the Cognito ``sub``
    claim of the ID token -- never an access token, which carries no email.
    The old `firebase_identities` rows are left untouched by this table;
    reusing them would 409, because a Firebase UID is never a Cognito ``sub``.

    It stores no credential -- no password, no refresh token, no ID token.
    The ``sub``, email and provider are identifiers, and the row is only ever
    read after `governance.cognito_auth` has verified a token signed by
    Amazon. Nothing in the trade path consults this table: being able to sign
    in is not being allowed to trade, and the Risk Governor still decides the
    latter.
    """

    __tablename__ = "cognito_identities"

    cognito_sub: Mapped[str] = mapped_column(String(128), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String(64), unique=True, index=True)
    email: Mapped[str] = mapped_column(String(255), default="")
    sign_in_provider: Mapped[str] = mapped_column(String(64), default="")
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[float] = mapped_column(Float, default=_now_ts)
    last_login_at: Mapped[float] = mapped_column(Float, default=_now_ts)


class AuthRateAttemptRecord(Base):
    """One failed public-auth attempt, shared across workers and restarts.

    The in-process limiter alone protects one process: a multi-worker control
    plane could be ground down by spreading failures across workers, each of
    which sees a fresh budget. These rows are the shared failure ledger. They
    hold only a limiter key and a timestamp -- never a credential, token, email
    body or identity -- so a read of this table grants nothing. The limiter
    counts rows newer than a cutoff; a success deletes the target key's rows,
    which is how forgiveness is visible to every worker at once.

    `id` is an auto-increment key, not a per-key primary key, because many
    failures can share one key inside a window. Concurrency needs no distributed
    transaction: each failure is an independent insert and each check is a
    count, so two workers racing a check can only ever let one extra attempt
    through, which is acceptable for an abuse backstop (never for an authority
    decision -- nothing here grants a trade or an entitlement).
    """

    __tablename__ = "auth_rate_attempts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True,
                                    autoincrement=True)
    key: Mapped[str] = mapped_column(String(255), index=True)
    at: Mapped[float] = mapped_column(Float, index=True)
