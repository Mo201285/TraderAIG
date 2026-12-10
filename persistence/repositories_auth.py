"""Repository for the durable auth failure ledger.

Like every other repository here, SQLAlchemy stays inside this module. The
limiter receives plain values.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Optional

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from persistence.db import make_live_session
from persistence.models_auth import AuthRateAttemptRecord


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
