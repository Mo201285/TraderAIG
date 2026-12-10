"""Durable auth records for the public-auth abuse limiter.

The shared failure ledger (``auth_rate_attempts``) lets every worker see one
failure budget. It holds only a limiter key and a timestamp -- never a
credential, token, email body or identity -- so a read of this table grants
nothing.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Float, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def _now_ts() -> float:
    return datetime.now(timezone.utc).timestamp()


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
