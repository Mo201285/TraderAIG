"""Schema for Smart Account Onboarding.

Two tables, and the split between them is the design:

* ``onboarding_scans`` is a **short-lived report**. A scan is the system's
  reading of one account -- source, connector, classification, verification
  result, permissions and known risk rules -- produced after the user supplied
  credentials. It expires, because a report that says "this key is read-only"
  must not still be shown a week after the key was rotated. The report is JSON
  and **never contains a credential**: the probe consumes secrets, the report
  keeps only booleans and masked facts.
* ``provider_server_memory`` is **durable, non-secret discovery memory**. It
  records which provider/server/connector combinations have actually been
  verified before, so the next user adding an account at the same broker is not
  asked to guess a server name the platform already knows. No login, no key,
  no password, no account identifier beyond the provider/server pair.

Neither table carries a trade-permission column, and neither is consulted by
the Risk Governor. Adding an account is not arming one.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def _now_ts() -> float:
    return datetime.now(timezone.utc).timestamp()


class OnboardingScanRecord(Base):
    """One discovery/verification report, owned by the user who requested it."""

    __tablename__ = "onboarding_scans"

    scan_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_user_id: Mapped[str] = mapped_column(String(64), index=True)
    source: Mapped[str] = mapped_column(String(16), index=True)
    requested_kind: Mapped[str] = mapped_column(String(32), default="")
    account_kind: Mapped[str] = mapped_column(String(32), default="unknown",
                                               index=True)
    venue: Mapped[str] = mapped_column(String(32), default="", index=True)
    venue_login: Mapped[str] = mapped_column(String(64), default="")
    venue_server: Mapped[str] = mapped_column(String(128), default="")
    provider: Mapped[str] = mapped_column(String(128), default="", index=True)
    program: Mapped[str] = mapped_column(String(128), default="")
    status: Mapped[str] = mapped_column(String(16), default="scanned",
                                        index=True)
    verification: Mapped[str] = mapped_column(String(16), default="unverified")
    report_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[float] = mapped_column(Float, default=_now_ts)
    expires_at: Mapped[float] = mapped_column(Float, default=0.0, index=True)
    approved_account_id: Mapped[str] = mapped_column(String(64), default="")
    approved_at: Mapped[float] = mapped_column(Float, default=0.0)


class ProviderServerMemoryRecord(Base):
    """A provider/server/connector combination the platform has verified before.

    ``hits`` counts how many times the pair has been seen. It is a discovery
    signal ("this is a real server, not a typo"), never a permission and never
    evidence that today's credentials work.

    The unique constraint is on the *identity* of the memory, so an upsert
    corrects a row rather than accumulating duplicates that disagree with each
    other about ``last_verified_at``.
    """

    __tablename__ = "provider_server_memory"

    memory_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source: Mapped[str] = mapped_column(String(16), default="", index=True)
    venue: Mapped[str] = mapped_column(String(32), default="", index=True)
    provider: Mapped[str] = mapped_column(String(128), default="", index=True)
    server: Mapped[str] = mapped_column(String(128), default="", index=True)
    account_kind: Mapped[str] = mapped_column(String(32), default="")
    connector: Mapped[str] = mapped_column(String(64), default="")
    last_verified_at: Mapped[float] = mapped_column(Float, default=_now_ts)
    hits: Mapped[int] = mapped_column(Integer, default=1)
    notes: Mapped[str] = mapped_column(Text, default="")

    __table_args__ = (
        UniqueConstraint("source", "venue", "provider", "server",
                         name="uq_provider_server_memory"),
    )
