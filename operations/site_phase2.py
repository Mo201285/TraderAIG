"""Site phase 2 — «حساباتي والمراقبة» owner-only monitoring accounts.

Design: site-phase2-accounts-monitoring-design-2027-01-01.md (Mohamed,
2027-01-01). Monitoring only: registration grants no clearance, no live
consent, no Algo. Secrets are accepted once, never stored, never echoed,
never logged. Non-owner access returns an indistinguishable 404, as in
phase 1 operator panels. Missing snapshot data is ``None`` (غير متاح),
never zero. No browser-to-device/MT5 connection; snapshots are count/
status records with source and timestamp.
"""
from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime

PLATFORMS = ("mt5", "cex")
STATUSES = ("monitoring_only", "identity_unverified", "unavailable")


def _now() -> str:
    return datetime.now(UTC).isoformat()


def mask_login(login: str) -> str:
    login = str(login).strip()
    return ("••••" + login[-4:]) if len(login) >= 4 else "••••"


@dataclass
class MonitoringAccount:
    account_ref: str          # opaque, unguessable
    owner_id: str             # Cognito subject of the owner
    alias: str
    platform: str
    server: str               # literal, as read from the terminal
    login_masked: str
    login_fingerprint: str    # sha256 of login, for duplicate detection only
    status: str = "identity_unverified"
    snapshot: dict | None = None   # count/status only, with source+as_of
    created_at: str = field(default_factory=_now)

    def public_view(self) -> dict:
        snap = self.snapshot
        return {
            "account_ref": self.account_ref,
            "alias": self.alias,
            "platform": self.platform,
            "server": self.server,
            "login_masked": self.login_masked,
            "status": self.status,
            "monitoring_only": True,
            "clearance": [],
            "live_consent": "not_granted",
            "snapshot": snap,  # None = غير متاح, never zero-filled
        }


class Phase2Store:
    """In-memory reference store (tests); DbPhase2Store is production."""

    def __init__(self) -> None:
        self._accounts: dict[str, MonitoringAccount] = {}

    # -- owner paths -----------------------------------------------------
    def register(self, owner_id: str, *, alias: str, platform: str,
                 server: str, login: str, secret: str | None = None) -> tuple[int, dict]:
        if not owner_id:
            return 404, {"detail": "not_found"}
        if platform not in PLATFORMS or not str(server).strip() \
                or not str(login).strip() or not str(alias).strip():
            return 422, {"detail": "invalid_registration"}
        # Secret is used once by the (future) verification step and dropped
        # here: never stored on the record, never returned, never logged.
        del secret
        fingerprint = hashlib.sha256(
            f"{owner_id}|{platform}|{server}|{login}".encode()).hexdigest()
        for existing in self._accounts.values():
            if existing.login_fingerprint == fingerprint:
                return 409, {"detail": "already_registered",
                             "account": existing.public_view()}
        account = MonitoringAccount(
            account_ref=secrets.token_urlsafe(18),
            owner_id=owner_id, alias=str(alias).strip(), platform=platform,
            server=str(server).strip(), login_masked=mask_login(login),
            login_fingerprint=fingerprint)
        self._accounts[account.account_ref] = account
        return 201, {"account": account.public_view(),
                     "notice": "monitoring_only_no_clearance_no_consent"}

    def list_mine(self, owner_id: str) -> tuple[int, dict]:
        if not owner_id:
            return 404, {"detail": "not_found"}
        mine = [a.public_view() for a in self._accounts.values()
                if a.owner_id == owner_id]
        return 200, {"accounts": mine, "count": len(mine)}

    def get_mine(self, owner_id: str, account_ref: str) -> tuple[int, dict]:
        account = self._accounts.get(account_ref)
        # Indistinguishable 404: unknown ref and someone else's account
        # look identical, so existence never leaks across owners.
        if account is None or account.owner_id != owner_id or not owner_id:
            return 404, {"detail": "not_found"}
        return 200, {"account": account.public_view()}

    def delete_mine(self, owner_id: str, account_ref: str) -> tuple[int, dict]:
        account = self._accounts.get(account_ref)
        if account is None or account.owner_id != owner_id or not owner_id:
            return 404, {"detail": "not_found"}
        del self._accounts[account_ref]
        return 200, {"deleted": True}

    # -- operator path: alias counts/status only, as in phase 1 ----------
    def operator_counts(self, *, is_operator: bool) -> tuple[int, dict]:
        if not is_operator:
            return 404, {"detail": "not_found"}
        by_status = {s: 0 for s in STATUSES}
        for a in self._accounts.values():
            by_status[a.status] = by_status.get(a.status, 0) + 1
        return 200, {"total": len(self._accounts), "by_status": by_status}


class DbPhase2Store:
    """Database-backed store (persistence.models_site_phase2).

    Same owner-scoped contract as the in-memory reference store: masked
    login only, secret dropped, clearance [] / consent not_granted
    constants, missing snapshot None, non-owner indistinguishable 404.
    ``session_factory`` is injectable for tests; production wiring uses
    ``persistence.db.make_live_session`` (schema ensured there).
    """

    def __init__(self, session_factory=None) -> None:
        if session_factory is None:
            from persistence.db import make_live_session
            session_factory = make_live_session
        self._session_factory = session_factory

    @staticmethod
    def _view(row) -> dict:
        import json
        snapshot = None
        if row.snapshot_json:
            try:
                snapshot = json.loads(row.snapshot_json)
            except ValueError:
                snapshot = None  # unreadable snapshot is unavailable, not zero
        return MonitoringAccount(
            account_ref=row.account_ref, owner_id=row.owner_sub,
            alias=row.alias, platform=row.platform, server=row.server,
            login_masked=row.login_masked,
            login_fingerprint=row.login_fingerprint, status=row.status,
            snapshot=snapshot, created_at=row.created_at).public_view()

    def register(self, owner_id: str, *, alias: str, platform: str,
                 server: str, login: str,
                 secret: str | None = None) -> tuple[int, dict]:
        if not owner_id:
            return 404, {"detail": "not_found"}
        if platform not in PLATFORMS or not str(server).strip() \
                or not str(login).strip() or not str(alias).strip():
            return 422, {"detail": "invalid_registration"}
        del secret  # used once by verification, never stored/echoed/logged
        from persistence.models_site_phase2 import SitePhase2MonitoringAccount
        fingerprint = hashlib.sha256(
            f"{owner_id}|{platform}|{server}|{login}".encode()).hexdigest()
        session = self._session_factory()
        try:
            existing = session.query(SitePhase2MonitoringAccount).filter_by(
                owner_sub=owner_id, login_fingerprint=fingerprint).first()
            if existing is not None:
                return 409, {"detail": "already_registered",
                             "account": self._view(existing)}
            row = SitePhase2MonitoringAccount(
                account_ref=secrets.token_urlsafe(18), owner_sub=owner_id,
                alias=str(alias).strip(), platform=platform,
                server=str(server).strip(), login_masked=mask_login(login),
                login_fingerprint=fingerprint)
            session.add(row)
            session.commit()
            return 201, {"account": self._view(row),
                         "notice": "monitoring_only_no_clearance_no_consent"}
        finally:
            session.close()

    def list_mine(self, owner_id: str) -> tuple[int, dict]:
        if not owner_id:
            return 404, {"detail": "not_found"}
        from persistence.models_site_phase2 import SitePhase2MonitoringAccount
        session = self._session_factory()
        try:
            rows = session.query(SitePhase2MonitoringAccount).filter_by(
                owner_sub=owner_id).order_by(
                SitePhase2MonitoringAccount.created_at).all()
            mine = [self._view(r) for r in rows]
            return 200, {"accounts": mine, "count": len(mine)}
        finally:
            session.close()

    def get_mine(self, owner_id: str, account_ref: str) -> tuple[int, dict]:
        from persistence.models_site_phase2 import SitePhase2MonitoringAccount
        session = self._session_factory()
        try:
            row = session.get(SitePhase2MonitoringAccount, account_ref)
            if row is None or row.owner_sub != owner_id or not owner_id:
                return 404, {"detail": "not_found"}
            return 200, {"account": self._view(row)}
        finally:
            session.close()

    def delete_mine(self, owner_id: str,
                    account_ref: str) -> tuple[int, dict]:
        from persistence.models_site_phase2 import SitePhase2MonitoringAccount
        session = self._session_factory()
        try:
            row = session.get(SitePhase2MonitoringAccount, account_ref)
            if row is None or row.owner_sub != owner_id or not owner_id:
                return 404, {"detail": "not_found"}
            session.delete(row)
            session.commit()
            return 200, {"deleted": True}
        finally:
            session.close()

    def operator_counts(self, *, is_operator: bool) -> tuple[int, dict]:
        if not is_operator:
            return 404, {"detail": "not_found"}
        from persistence.models_site_phase2 import SitePhase2MonitoringAccount
        session = self._session_factory()
        try:
            rows = session.query(SitePhase2MonitoringAccount).all()
            by_status = {s: 0 for s in STATUSES}
            for r in rows:
                by_status[r.status] = by_status.get(r.status, 0) + 1
            return 200, {"total": len(rows), "by_status": by_status}
        finally:
            session.close()
