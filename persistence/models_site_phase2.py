"""ORM model for site phase 2 — «حساباتي والمراقبة» monitoring accounts.

Monitoring only: a row here grants no clearance, no live consent and no
Algo. The venue login itself is never stored — only its masked form
(last 4) and a SHA-256 fingerprint for duplicate detection. Secrets are
never stored. A missing snapshot is NULL (غير متاح), never zero-filled.
Ownership is the Cognito subject (`owner_sub`); every query in
``operations.site_phase2`` is owner-scoped and non-owner access answers
an indistinguishable 404.
"""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


class SitePhase2MonitoringAccount(Base):
    __tablename__ = "site_phase2_monitoring_accounts"
    __table_args__ = (
        UniqueConstraint(
            "owner_sub", "login_fingerprint",
            name="uq_site_phase2_owner_fingerprint"),
    )

    account_ref: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_sub: Mapped[str] = mapped_column(String(128), index=True)
    alias: Mapped[str] = mapped_column(String(128))
    platform: Mapped[str] = mapped_column(String(16))
    server: Mapped[str] = mapped_column(String(128))
    login_masked: Mapped[str] = mapped_column(String(32))
    login_fingerprint: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(
        String(32), default="identity_unverified")
    # Count/status snapshot JSON with source+as_of; NULL = غير متاح.
    snapshot_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(String(64), default=_now_iso)
