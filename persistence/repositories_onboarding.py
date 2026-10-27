"""Persistence for Smart Account Onboarding.

The repository is deliberately boring: it stores the scan report and the
provider/server memory, and it never touches a credential. Every method that
returns a row returns a plain dict so the domain layer can add facts without
the storage layer growing opinions.

The memory upsert is the only subtle piece. Two requests can add the same
provider/server at once (the first two users at a new broker), and the unique
constraint is what decides the winner. The loser retries as an update instead
of surfacing an ``IntegrityError`` as "this server is invalid", which would be
a lie.
"""

from __future__ import annotations

import json
import uuid
from contextlib import contextmanager
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .db import make_live_session
from .models_onboarding import OnboardingScanRecord, ProviderServerMemoryRecord


def _now_ts() -> float:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).timestamp()


class OnboardingRepository:
    def __init__(self, session: Optional[Session] = None) -> None:
        self._injected = session
        self._session = session

    @contextmanager
    def _db(self):
        if self._injected is not None:
            yield self._injected
            return
        session = self._session or make_live_session()
        try:
            yield session
        finally:
            session.close()

    # -- scans ----------------------------------------------------------

    def create_scan(self, record: Dict[str, Any]) -> Dict[str, Any]:
        payload = dict(record or {})
        report = payload.pop("report", None)
        payload["scan_id"] = str(payload.get("scan_id") or uuid.uuid4().hex)
        payload["report_json"] = json.dumps(report or {}, sort_keys=True,
                                            default=str)
        payload.setdefault("created_at", _now_ts())
        with self._db() as session:
            row = OnboardingScanRecord(**payload)
            session.add(row)
            session.commit()
            session.refresh(row)
            return self._scan_to_dict(row)

    def get_scan(self, scan_id: str) -> Optional[Dict[str, Any]]:
        with self._db() as session:
            row = session.get(OnboardingScanRecord, str(scan_id or ""))
            return self._scan_to_dict(row) if row is not None else None

    def list_scans_for_owner(self, owner_user_id: str,
                             limit: int = 50) -> List[Dict[str, Any]]:
        with self._db() as session:
            rows = session.execute(
                select(OnboardingScanRecord).where(
                    OnboardingScanRecord.owner_user_id == str(owner_user_id or "")
                ).order_by(OnboardingScanRecord.created_at.desc()).limit(limit)
            ).scalars().all()
            return [self._scan_to_dict(row) for row in rows]

    def mark_approved(self, scan_id: str, account_id: str) -> bool:
        with self._db() as session:
            row = session.get(OnboardingScanRecord, str(scan_id or ""))
            if row is None or row.status != "scanned":
                return False
            row.status = "approved"
            row.approved_account_id = str(account_id or "")
            row.approved_at = _now_ts()
            session.commit()
            return True

    def expire_scan(self, scan_id: str) -> bool:
        with self._db() as session:
            row = session.get(OnboardingScanRecord, str(scan_id or ""))
            if row is None or row.status == "approved":
                return False
            row.status = "expired"
            session.commit()
            return True

    # -- provider/server memory ----------------------------------------

    def remember_server(self, *, source: str, venue: str, provider: str,
                        server: str, account_kind: str = "",
                        connector: str = "", notes: str = "") -> Dict[str, Any]:
        """Upsert one verified provider/server pair, incrementing its hit count.

        An empty provider *and* server carries no discovery value, so it is not
        stored: a memory row keyed on nothing would match every hint and turn
        "we have seen this before" into a false statement.
        """
        provider = str(provider or "").strip()
        server = str(server or "").strip()
        if not provider and not server:
            raise ValueError(
                "provider/server memory needs at least a provider or a server")
        identity = (str(source or "").strip().lower(),
                    str(venue or "").strip().lower(), provider, server)
        with self._db() as session:
            row = session.execute(
                select(ProviderServerMemoryRecord).where(
                    ProviderServerMemoryRecord.source == identity[0],
                    ProviderServerMemoryRecord.venue == identity[1],
                    ProviderServerMemoryRecord.provider == identity[2],
                    ProviderServerMemoryRecord.server == identity[3],
                )).scalars().first()
            if row is None:
                row = ProviderServerMemoryRecord(
                    memory_id=uuid.uuid4().hex,
                    source=identity[0], venue=identity[1],
                    provider=identity[2], server=identity[3],
                    account_kind=str(account_kind or ""),
                    connector=str(connector or ""),
                    last_verified_at=_now_ts(), hits=1,
                    notes=str(notes or ""),
                )
                session.add(row)
                try:
                    session.commit()
                except IntegrityError:
                    # Lost the race to another writer; fall through to update.
                    session.rollback()
                    row = session.execute(
                        select(ProviderServerMemoryRecord).where(
                            ProviderServerMemoryRecord.source == identity[0],
                            ProviderServerMemoryRecord.venue == identity[1],
                            ProviderServerMemoryRecord.provider == identity[2],
                            ProviderServerMemoryRecord.server == identity[3],
                        )).scalars().first()
                    if row is None:
                        raise
            row.hits = int(row.hits or 0) + 1
            row.last_verified_at = _now_ts()
            if account_kind:
                row.account_kind = str(account_kind)
            if connector:
                row.connector = str(connector)
            if notes:
                row.notes = str(notes)
            session.commit()
            session.refresh(row)
            return self._memory_to_dict(row)

    def find_servers(self, *, source: str = "", hint: str = "",
                     limit: int = 25) -> List[Dict[str, Any]]:
        needle = str(hint or "").strip().casefold()
        with self._db() as session:
            query = select(ProviderServerMemoryRecord)
            if source:
                query = query.where(
                    ProviderServerMemoryRecord.source == str(source).strip().lower())
            rows = session.execute(
                query.order_by(ProviderServerMemoryRecord.last_verified_at.desc())
            ).scalars().all()
        found = []
        for row in rows:
            if needle:
                haystack = " ".join((row.provider or "", row.server or "",
                                     row.venue or "")).casefold()
                if needle not in haystack:
                    continue
            found.append(self._memory_to_dict(row))
            if len(found) >= limit:
                break
        return found

    def list_memory(self, *, source: str = "",
                    limit: int = 100) -> List[Dict[str, Any]]:
        return self.find_servers(source=source, limit=limit)

    # -- serialization --------------------------------------------------

    @staticmethod
    def _scan_to_dict(row: OnboardingScanRecord) -> Dict[str, Any]:
        try:
            report = json.loads(row.report_json or "{}")
        except (TypeError, ValueError):
            report = {}
        return {
            "scan_id": row.scan_id,
            "owner_user_id": row.owner_user_id,
            "source": row.source,
            "requested_kind": row.requested_kind,
            "account_kind": row.account_kind,
            "venue": row.venue,
            "venue_login": row.venue_login,
            "venue_server": row.venue_server,
            "provider": row.provider,
            "program": row.program,
            "status": row.status,
            "verification": row.verification,
            "report": report,
            "created_at": row.created_at,
            "expires_at": row.expires_at,
            "approved_account_id": row.approved_account_id,
            "approved_at": row.approved_at,
        }

    @staticmethod
    def _memory_to_dict(row: ProviderServerMemoryRecord) -> Dict[str, Any]:
        return {
            "memory_id": row.memory_id,
            "source": row.source,
            "venue": row.venue,
            "provider": row.provider,
            "server": row.server,
            "account_kind": row.account_kind,
            "connector": row.connector,
            "last_verified_at": row.last_verified_at,
            "hits": row.hits,
            "notes": row.notes,
            "is_authorisation": False,
        }
