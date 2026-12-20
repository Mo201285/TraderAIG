"""Repositories: persistence implementations of the core contracts.

Each repository maps ORM rows to/from the domain dataclasses without
leaking SQLAlchemy into business logic.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from governance.identity import (
    AuditEntry,
    Entitlement,
    Subscription,
    User,
)
from learning.experience import ErrorType, ExperienceRecord, MarketSnapshot
from persistence.db import bind_test_session, make_live_session
from persistence.models_events import EVENT_SCHEMA_VERSION, EventLogRecord
from persistence.models import (
    AccountGrowthLedgerDB,
    AuditRecordDB,
    ChallengeBaselineDB,
    ChallengePolicyDB,
    ChallengeProgramBindingDB,
    ChallengeStateDB,
    ExperienceRecordDB,
    EvaluationEvidenceRecord,
    EvaluationHaltRecord,
    EvaluatorRecommendationDB,
    EvaluatorRunDB,
    LearningEvidenceDB,
    LearningLessonDB,
    LearningRecommendationOutcomeDB,
    LiveGrantRequestDB,
    LiveStateSnapshotDB,
    ManualPretradeCheckDB,
    ManagementProofEventDB,
    MirrorAlertDB,
    MirrorAlertWindowDB,
    MirrorLabSummaryDB,
    MirrorAccountTripsDB,
    MirrorVenueCandlesDB,
    Mt5LinkSyncRequestDB,
    OpsRunRecordDB,
    ProductEntitlementDB,
    SizingDecisionDB,
    UserRecord,
    VetoRecordDB,
    dumps,
    loads,
)


class UserRepository:
    """Persists/loads `User` records."""

    def __init__(self, session: Optional[Session] = None) -> None:
        self._session = session or bind_test_session()

    def save(self, user: User, subscription: Optional[Subscription] = None) -> None:
        row = self._session.get(UserRecord, user.user_id)
        if row is None:
            row = UserRecord(user_id=user.user_id)
            self._session.add(row)
        row.email = user.email
        row.display_name = user.display_name
        row.plan = user.plan.value
        row.subscription_status = user.subscription_status.value
        row.entitlements_json = dumps(sorted(e.value for e in user.entitlements))
        row.risk_policy_json = dumps(user.risk_policy.as_dict())
        # Deliberately NOT written from `user.account_ids`.
        #
        # That field is the reason this stage needed an account registry: it is a
        # JSON list on `users` that nothing in `operations/`, `risk/`,
        # `execution/` or `challenge/` has ever read, so an account added to it
        # was invisible to every control that would have to act on it. The
        # registry is the readable record now.
        #
        # It is still persisted, as a mirror, so an older build reading this row
        # does not find an empty list. It is a compatibility copy, not a source of
        # truth, and nothing may read it back.
        row.account_ids_json = dumps(
            self._registered_account_ids(user.user_id))
        row.password_hash = user.password_hash
        if user.password_set_at is not None:
            row.password_set_at = user.password_set_at
        row.banned_at = user.banned_at
        row.banned_reason = user.banned_reason
        row.pre_ban_status = user.pre_ban_status
        if subscription is not None:
            row.expires_at = subscription.expires_at
        row.updated_at = datetime.now(timezone.utc).isoformat()
        self._session.commit()

    def get(self, user_id: str) -> Optional[User]:
        row = self._session.get(UserRecord, user_id)
        if row is None:
            return None
        return self._row_to_user(row)

    def delete(self, user_id: str) -> bool:
        """Remove the user row. Returns True if a row was actually removed.

        Added because this method was missing, not because deletes are new: a
        delete that only touched memory left the row in SQLite, so the user was
        rehydrated on the next boot and the operator had no reason to doubt
        that the deletion had worked.
        """
        row = self._session.get(UserRecord, user_id)
        if row is None:
            return False
        self._session.delete(row)
        self._session.commit()
        return True

    def _registered_account_ids(self, user_id: str) -> List[str]:
        """Account ids owned by `user_id`, for the legacy `account_ids_json` mirror.

        Swallows its own errors on purpose. This runs inside `save()` on the user
        hot path, and the mirrored column is a compatibility copy that no code in
        this build reads. A store that cannot be reached should degrade this
        mirror to an empty list and leave the user row correct; raising would turn
        a cosmetic write into a failed login.
        """
        try:
            from persistence.repositories_accounts import AccountRegistryRepository

            rows = AccountRegistryRepository(self._session).list_for_owner(user_id)
            return [r["account_id"] for r in rows]
        except Exception:
            return []

    def refresh_account_mirror(self, user_id: str) -> Optional[List[str]]:
        """Rewrite `account_ids_json` for one user from the registry, now.

        The mirror is otherwise only refreshed as a side effect of `save()`, which
        means any writer that touches the registry without touching the user row
        leaves the mirror stale. That is exactly what adopting an account does, and
        a stale mirror is worse than a missing one: the column exists so that an
        older build reading the row finds the accounts rather than an empty list,
        and an empty list there reads as "this user owns nothing".

        Returns the ids written, or None when there is no such user row -- an owner
        that is not in `users` is a registry inconsistency, and inventing a user
        here would hide it behind a plausible-looking mirror.
        """
        user_id = str(user_id or "").strip()
        if not user_id:
            return None
        row = self._session.get(UserRecord, user_id)
        if row is None:
            return None
        ids = self._registered_account_ids(user_id)
        row.account_ids_json = dumps(ids)
        self._session.commit()
        return ids

    def get_by_email(self, email: str) -> Optional[User]:
        row = self._session.execute(
            select(UserRecord).where(UserRecord.email == email)
        ).scalar_one_or_none()
        return self._row_to_user(row) if row else None

    def list(self, limit: int = 100) -> List[User]:
        rows = self._session.execute(
            select(UserRecord).limit(limit)
        ).scalars().all()
        return [self._row_to_user(r) for r in rows]

    def save_subscription(self, subscription: Subscription) -> None:
        row = self._session.get(UserRecord, subscription.user_id)
        if row is None:
            return
        row.plan = subscription.plan.value
        row.subscription_status = subscription.status.value
        row.expires_at = subscription.expires_at
        row.updated_at = datetime.now(timezone.utc).isoformat()
        self._session.commit()

    @staticmethod
    def _row_to_user(row: UserRecord) -> User:
        from governance.identity import RiskPolicy

        plan = _enum_cast(row.plan, "governance.identity.SubscriptionPlan")
        status = _enum_cast(
            row.subscription_status, "governance.identity.SubscriptionStatus"
        )
        entitlements_raw = loads(row.entitlements_json) or []
        entitlements = {Entitlement(value) for value in entitlements_raw}

        return User(
            user_id=row.user_id,
            email=row.email,
            display_name=row.display_name,
            plan=plan,
            subscription_status=status,
            entitlements=entitlements,
            risk_policy=RiskPolicy(**loads(row.risk_policy_json)),
            account_ids=loads(row.account_ids_json),
            # A database written before authentication existed has no digest;
            # `getattr` rather than `row.` because the attribute only exists once
            # the column is there, and a user with no credential must rehydrate
            # as a user who cannot log in, not as a crash on boot.
            password_hash=getattr(row, "password_hash", None),
            password_set_at=getattr(row, "password_set_at", None),
            banned_at=getattr(row, "banned_at", None),
            banned_reason=getattr(row, "banned_reason", None),
            pre_ban_status=getattr(row, "pre_ban_status", None),
        )


class ExperienceRepository:
    """Persists/loads `ExperienceRecord` rows."""

    def __init__(self, session: Optional[Session] = None) -> None:
        self._session = session or bind_test_session()

    def save(self, record: ExperienceRecord) -> None:
        row = ExperienceRecordDB(
            record_id=record.record_id,
            decision_id=record.decision_id,
            timestamp=record.timestamp,
            thesis_id=record.thesis_id,
            candidate_id=record.candidate_id,
            market_snapshot_json=dumps(record.market_snapshot.__dict__
                                       if record.market_snapshot else {}),
            risk_decision_json=dumps(record.risk_decision or {}),
            actual_result_json=dumps(record.actual_result or {}),
            metadata_json=dumps(record.metadata or {}),
            error_classification=record.error_classification.value
            if record.error_classification else None,
            slippage=record.slippage,
            fees=record.fees,
            lessons_json=dumps(record.lessons),
            owner_user_id=getattr(record, "owner_user_id", "") or "",
        )
        self._session.merge(row)
        self._session.commit()

    def list(self, limit: int = 100, *, owner_user_id: Optional[str] = None) -> List[ExperienceRecord]:
        q = select(ExperienceRecordDB).order_by(
            ExperienceRecordDB.timestamp.desc())
        if owner_user_id:
            q = q.where(ExperienceRecordDB.owner_user_id == str(owner_user_id))
        rows = self._session.execute(q.limit(limit)).scalars().all()
        return [self._row_to_record(r) for r in rows]

    def list_by_actual_source(self, source: str) -> List[ExperienceRecord]:
        """Every row whose `actual_result.source` equals `source`.

        The truth plane needs the *complete* MT5 close history, while `list()`
        hydrates only the most recent window for the general ledger. Filtering
        in SQL (JSON1, not a text scan) answers that question without loading
        the other ~48k rows into memory.
        """
        q = (select(ExperienceRecordDB)
             .where(func.json_extract(ExperienceRecordDB.actual_result_json,
                                      "$.source") == str(source))
             .order_by(ExperienceRecordDB.timestamp.desc()))
        rows = self._session.execute(q).scalars().all()
        return [self._row_to_record(r) for r in rows]

    @staticmethod
    def _row_to_record(row: ExperienceRecordDB) -> ExperienceRecord:
        market_snapshot_raw = loads(row.market_snapshot_json)
        market_snapshot = MarketSnapshot(**market_snapshot_raw) if market_snapshot_raw else None
        error_classification = ErrorType(row.error_classification) if row.error_classification else None
        return ExperienceRecord(
            record_id=row.record_id,
            decision_id=row.decision_id,
            timestamp=row.timestamp,
            thesis_id=row.thesis_id,
            candidate_id=row.candidate_id,
            market_snapshot=market_snapshot,
            risk_decision=loads(row.risk_decision_json),
            actual_result=loads(row.actual_result_json),
            metadata=loads(row.metadata_json),
            error_classification=error_classification,
            slippage=row.slippage,
            fees=row.fees,
            lessons=loads(row.lessons_json),
        )


class RiskVetoRepository:
    """Persists/loads risk-governor veto records (idempotent by decision_id)."""

    def __init__(self, session: Optional[Session] = None) -> None:
        self._session = session or bind_test_session()

    def save(self, veto: Dict) -> None:
        row = VetoRecordDB(
            decision_id=str(veto.get("decision_id") or ""),
            candidate_id=str(veto.get("candidate_id") or ""),
            kind=str(veto.get("kind") or "vetoed"),
            reason=str(veto.get("reason") or ""),
            checks_json=dumps(veto.get("checks") or []),
            recorded_at=float(veto.get("recorded_at") or 0.0) or None,
            owner_user_id=str(veto.get("owner_user_id") or ""),
            # Complete-row fields (veto-row fix): None stays None -- a row
            # with no strategy at decision time is unattributed, not guessed.
            strategy_id=str(veto.get("strategy_id") or "") or None,
            strategy_stage=str(veto.get("strategy_stage") or "") or None,
            account_id=str(veto.get("account_id") or "") or None,
            symbol=str(veto.get("symbol") or "") or None,
            thesis_id=str(veto.get("thesis_id") or "") or None,
            reason_code=str(veto.get("reason_code") or "") or None,
            proposed_size=(float(veto["proposed_size"])
                           if veto.get("proposed_size") is not None else None),
            guard_values_json=dumps(veto.get("guard_values") or {}),
        )
        self._session.merge(row)
        self._session.commit()

    def list(self, limit: int = 300,
             owner_user_id: Optional[str] = None) -> List[Dict]:
        """Vetoes, newest last; filtered by owner when one is given.

        owner_user_id=None keeps the old unfiltered behaviour (callers that
        legitimately read the whole table, and existing tests). The
        tenant-scoped hydrate path always passes an owner, so a tenant's
        state can never load another tenant's vetoes.
        """
        query = select(VetoRecordDB)
        if owner_user_id is not None:
            query = query.where(
                VetoRecordDB.owner_user_id == owner_user_id)
        rows = self._session.execute(
            query.order_by(VetoRecordDB.recorded_at.desc()).limit(limit)
        ).scalars().all()
        return [self._row_to_veto(r) for r in reversed(rows)]

    def by_strategy(self, limit: int = 1000) -> List[Dict]:
        """Per-strategy veto counts by reason code (the linkage query).

        One row per (strategy_id, reason_code) with its count, most
        refused first. Rows with no strategy are unattributed and are
        not counted here -- use `list()` for the unattributed tail.
        """
        rows = self._session.execute(
            select(VetoRecordDB.strategy_id, VetoRecordDB.reason_code,
                   func.count(VetoRecordDB.decision_id))
            .where(VetoRecordDB.strategy_id.isnot(None))
            .where(VetoRecordDB.strategy_id != "")
            .group_by(VetoRecordDB.strategy_id, VetoRecordDB.reason_code)
            .order_by(func.count(VetoRecordDB.decision_id).desc())
            .limit(limit)
        ).all()
        return [{"strategy_id": s, "reason_code": c, "count": n}
                for s, c, n in rows]

    def list_by_strategy(self, strategy_id: str,
                         limit: int = 300) -> List[Dict]:
        """All veto rows for one strategy, newest last."""
        rows = self._session.execute(
            select(VetoRecordDB).where(
                VetoRecordDB.strategy_id == str(strategy_id or ""),
            ).order_by(VetoRecordDB.recorded_at.desc()).limit(limit)
        ).scalars().all()
        return [self._row_to_veto(r) for r in reversed(rows)]

    @staticmethod
    def _row_to_veto(row: VetoRecordDB) -> Dict:
        return {
            "decision_id": row.decision_id,
            "candidate_id": row.candidate_id,
            "kind": row.kind,
            "reason": row.reason,
            "checks": loads(row.checks_json),
            "strategy_id": row.strategy_id,
            "strategy_stage": row.strategy_stage,
            "account_id": row.account_id,
            "symbol": row.symbol,
            "thesis_id": row.thesis_id,
            "reason_code": row.reason_code,
            "proposed_size": row.proposed_size,
            "guard_values": loads(row.guard_values_json or "{}"),
            "recorded_at": row.recorded_at,
            "owner_user_id": row.owner_user_id or "",
        }


    def list_for_day(self, day_start: float, day_end: float, *,
                     account_id: Optional[str] = None,
                     limit: int = 5000) -> List[Dict]:
        """All veto rows recorded in one UTC day, oldest first.

        `account_id` filters to one account; with none given, all
        accounts are read (the daily review covers both December
        accounts). A row with no recorded_at cannot be placed in a
        day and is excluded, never assigned to a day it may not
        belong to -- the same rule as the proof-event day window.
        """
        query = select(VetoRecordDB).where(
            VetoRecordDB.recorded_at >= float(day_start),
            VetoRecordDB.recorded_at < float(day_end),
        )
        if account_id:
            query = query.where(
                VetoRecordDB.account_id == str(account_id))
        rows = self._session.execute(
            query.order_by(VetoRecordDB.recorded_at,
                           VetoRecordDB.decision_id).limit(limit)
        ).scalars().all()
        return [self._row_to_veto(r) for r in rows]


class ManagementProofRepository:
    """Persists/loads management proof events (idempotent by event_id)."""

    def __init__(self, session: Optional[Session] = None) -> None:
        self._session = session or bind_test_session()

    def save(self, event: Dict) -> None:
        row = ManagementProofEventDB(
            event_id=str(event.get("event_id") or ""),
            account_id=str(event.get("account_id") or ""),
            symbol=str(event.get("symbol") or ""),
            strategy_id=str(event.get("strategy_id") or "") or None,
            position_id=str(event.get("position_id") or ""),
            action=str(event.get("action") or ""),
            kind=str(event.get("kind") or ""),
            recorded_at=float(event.get("recorded_at") or 0.0) or None,
            detail_json=dumps(event.get("detail") or {}),
        )
        self._session.merge(row)
        self._session.commit()

    def list_for_day(self, day_start: float, day_end: float, *,
                     account_id: Optional[str] = None,
                     limit: int = 5000) -> List[Dict]:
        """All proof events in one UTC day, oldest first.

        `account_id` filters to one account; with none given, all
        accounts are read (the daily review covers both December
        accounts).
        """
        query = select(ManagementProofEventDB).where(
            ManagementProofEventDB.recorded_at >= float(day_start),
            ManagementProofEventDB.recorded_at < float(day_end),
        )
        if account_id:
            query = query.where(
                ManagementProofEventDB.account_id == str(account_id))
        rows = self._session.execute(
            query.order_by(ManagementProofEventDB.recorded_at,
                           ManagementProofEventDB.event_id).limit(limit)
        ).scalars().all()
        return [self._row_to_event(r) for r in rows]

    def list_by_position(self, position_id: str,
                         limit: int = 100) -> List[Dict]:
        """All proof events for one position, oldest first."""
        rows = self._session.execute(
            select(ManagementProofEventDB).where(
                ManagementProofEventDB.position_id == str(position_id or ""),
            ).order_by(ManagementProofEventDB.recorded_at,
                       ManagementProofEventDB.event_id).limit(limit)
        ).scalars().all()
        return [self._row_to_event(r) for r in rows]

    @staticmethod
    def _row_to_event(row: ManagementProofEventDB) -> Dict:
        return {
            "event_id": row.event_id,
            "account_id": row.account_id,
            "symbol": row.symbol,
            "strategy_id": row.strategy_id,
            "position_id": row.position_id,
            "action": row.action,
            "kind": row.kind,
            "recorded_at": row.recorded_at,
            "detail": loads(row.detail_json or "{}"),
        }


class GrowthLedgerRepository:
    """Persists/loads per-account per-day growth-ledger rows.

    One row per (account_id, day), upserted by `save_day`: a
    close-of-day re-run rewrites the same row instead of duplicating
    it, because the day's measurement is a revision, not a second
    day. The session defaults to the live store (like
    ChallengeRepository): the ledger is a history that must survive a
    restart, and a test-session default would silently throw it away.
    Callers that need a test session pass one in.
    """

    def __init__(self, session: Optional[Session] = None) -> None:
        self._session = session or make_live_session()

    def save_day(self, row: Dict) -> None:
        account_id = str(row.get("account_id") or "")
        day = str(row.get("day") or "")
        if not account_id or not day:
            raise ValueError("a ledger row needs account_id and day")
        record = AccountGrowthLedgerDB(
            account_id=account_id,
            day=day,
            start_equity=_opt_float(row.get("start_equity")),
            equity_start=_opt_float(row.get("equity_start")),
            equity_end=_opt_float(row.get("equity_end")),
            equity_peak=_opt_float(row.get("equity_peak")),
            realised_pnl_day=_opt_float(row.get("realised_pnl_day")),
            unrealised_pnl_day=_opt_float(row.get("unrealised_pnl_day")),
            trips=_opt_int(row.get("trips")) or 0,
            wins=_opt_int(row.get("wins")) or 0,
            losses=_opt_int(row.get("losses")) or 0,
            breakevens=_opt_int(row.get("breakevens")) or 0,
            profit_factor=_opt_float(row.get("profit_factor")),
            trailing_dd_pct=_opt_float(row.get("trailing_dd_pct")),
            static_dd_pct=_opt_float(row.get("static_dd_pct")),
            trailing_dd_budget_pct=(
                _opt_float(row.get("trailing_dd_budget_pct")) or 10.0),
            target_ratio=_opt_float(row.get("target_ratio")) or 6.0,
            target_progress_pct=_opt_float(row.get("target_progress_pct")),
            milestone_reached=(str(row.get("milestone_reached") or "")
                               or None),
            milestone_next=(str(row.get("milestone_next") or "") or None),
            independent_signals=_opt_int(row.get("independent_signals")),
            feed_health_pct=_opt_float(row.get("feed_health_pct")),
            evaluator_coverage_pct=_opt_float(
                row.get("evaluator_coverage_pct")),
            per_strategy_json=dumps(row.get("per_strategy") or {}),
            unknown_json=dumps(list(row.get("unknown") or [])),
            source=str(row.get("source") or "growth_ledger"),
        )
        self._session.merge(record)
        self._session.commit()

    def get_day(self, account_id: str, day: str) -> Optional[Dict]:
        """One account's ledger row for one UTC day, or None."""
        row = self._session.get(
            AccountGrowthLedgerDB, (str(account_id or ""), str(day or "")))
        return self._row_to_day(row) if row is not None else None

    def list_for_account(self, account_id: str, *, start_day: str = "",
                         end_day: str = "") -> List[Dict]:
        """One account's ledger rows, oldest day first.

        `start_day` / `end_day` are inclusive YYYY-MM-DD bounds; empty
        means open-ended. The growth curve of one account is read
        here, never by mixing accounts.
        """
        query = select(AccountGrowthLedgerDB).where(
            AccountGrowthLedgerDB.account_id == str(account_id or ""))
        if start_day:
            query = query.where(AccountGrowthLedgerDB.day >= str(start_day))
        if end_day:
            query = query.where(AccountGrowthLedgerDB.day <= str(end_day))
        rows = self._session.execute(
            query.order_by(AccountGrowthLedgerDB.day)).scalars().all()
        return [self._row_to_day(r) for r in rows]

    def list_for_day(self, day: str) -> List[Dict]:
        """Every account's ledger row for one UTC day (the fleet view)."""
        rows = self._session.execute(
            select(AccountGrowthLedgerDB).where(
                AccountGrowthLedgerDB.day == str(day or "")
            ).order_by(AccountGrowthLedgerDB.account_id)).scalars().all()
        return [self._row_to_day(r) for r in rows]

    @staticmethod
    def _row_to_day(row: AccountGrowthLedgerDB) -> Dict:
        return {
            "account_id": row.account_id,
            "day": row.day,
            "start_equity": row.start_equity,
            "equity_start": row.equity_start,
            "equity_end": row.equity_end,
            "equity_peak": row.equity_peak,
            "realised_pnl_day": row.realised_pnl_day,
            "unrealised_pnl_day": row.unrealised_pnl_day,
            "trips": row.trips,
            "wins": row.wins,
            "losses": row.losses,
            "breakevens": row.breakevens,
            "profit_factor": row.profit_factor,
            "trailing_dd_pct": row.trailing_dd_pct,
            "static_dd_pct": row.static_dd_pct,
            "trailing_dd_budget_pct": row.trailing_dd_budget_pct,
            "target_ratio": row.target_ratio,
            "target_progress_pct": row.target_progress_pct,
            "milestone_reached": row.milestone_reached,
            "milestone_next": row.milestone_next,
            "independent_signals": row.independent_signals,
            "feed_health_pct": row.feed_health_pct,
            "evaluator_coverage_pct": row.evaluator_coverage_pct,
            "per_strategy": loads(row.per_strategy_json or "{}"),
            "unknown": loads(row.unknown_json or "[]"),
            "source": row.source,
            "computed_at": row.computed_at,
        }


class PretradeCheckRepository:
    """Persists/loads manual pre-trade check records.

    One row per check run (check_id is a uuid): a re-check is a
    second event, never an overwrite of the first row, because the
    loop's question -- "was the check done? when? with what
    verdict?" -- needs the whole history. The session defaults to
    the live store (like ChallengeRepository and the growth ledger):
    the check record is a governance record that must survive a
    restart. Callers that need a test session pass one in.
    """

    def __init__(self, session: Optional[Session] = None) -> None:
        self._session = session or make_live_session()

    def save_check(self, row: Dict) -> None:
        check_id = str(row.get("check_id") or "")
        if not check_id:
            raise ValueError("a check record needs check_id")
        record = ManualPretradeCheckDB(
            check_id=check_id,
            account_id=str(row.get("account_id") or ""),
            profile_name=str(row.get("profile_name") or ""),
            venue=str(row.get("venue") or ""),
            server=str(row.get("server") or ""),
            symbol=str(row.get("symbol") or ""),
            strategy_id=str(row.get("strategy_id") or ""),
            direction=str(row.get("direction") or ""),
            recommendation_key=(str(row.get("recommendation_key") or "")
                                or None),
            verdict=str(row.get("verdict") or ""),
            reason_codes_json=dumps(list(row.get("reason_codes") or [])),
            reasons_json=dumps(list(row.get("reasons") or [])),
            guard_values_json=dumps(row.get("guard_values") or {}),
            unknowns_json=dumps(list(row.get("unknowns") or [])),
            recommendation_json=dumps(row.get("recommendation") or {}),
            checked_at=_opt_float(row.get("checked_at")) or 0.0,
            source=str(row.get("source") or "manual_pretrade_check"),
        )
        self._session.merge(record)
        self._session.commit()

    def get_check(self, check_id: str) -> Optional[Dict]:
        """One check record by its id, or None."""
        row = self._session.get(
            ManualPretradeCheckDB, str(check_id or ""))
        return self._row_to_check(row) if row is not None else None

    def list_for_account(
            self, account_id: str, *, limit: int = 100) -> List[Dict]:
        """One account's check records, newest first."""
        rows = self._session.execute(
            select(ManualPretradeCheckDB).where(
                ManualPretradeCheckDB.account_id == str(account_id or "")
            ).order_by(
                ManualPretradeCheckDB.checked_at.desc()
            ).limit(max(int(limit), 1))).scalars().all()
        return [self._row_to_check(r) for r in rows]

    @staticmethod
    def _row_to_check(row: ManualPretradeCheckDB) -> Dict:
        return {
            "check_id": row.check_id,
            "account_id": row.account_id,
            "profile_name": row.profile_name,
            "venue": row.venue,
            "server": row.server,
            "symbol": row.symbol,
            "strategy_id": row.strategy_id,
            "direction": row.direction,
            "recommendation_key": row.recommendation_key,
            "verdict": row.verdict,
            "reason_codes": loads(row.reason_codes_json or "[]"),
            "reasons": loads(row.reasons_json or "[]"),
            "guard_values": loads(row.guard_values_json or "{}"),
            "unknowns": loads(row.unknowns_json or "[]"),
            "recommendation": loads(row.recommendation_json or "{}"),
            "checked_at": row.checked_at,
            "source": row.source,
        }


class SizingDecisionRepository:
    """Persists/loads sizing decision records.

    One row per sizing decision (sizing_id is a uuid): a re-size
    is a second event, never an overwrite of the first row,
    because the loop's question -- "which slots, which equity
    base, which risk?" -- needs the whole history. The session
    defaults to the live store (like ChallengeRepository and
    the growth ledger): the sizing record is a governance record
    that must survive a restart. Callers that need a test
    session pass one in.
    """

    def __init__(self, session: Optional[Session] = None) -> None:
        self._session = session or make_live_session()

    def save_sizing(self, row: Dict) -> None:
        sizing_id = str(row.get("sizing_id") or "")
        if not sizing_id:
            raise ValueError("a sizing record needs sizing_id")
        record = SizingDecisionDB(
            sizing_id=sizing_id,
            account_id=str(row.get("account_id") or ""),
            day=str(row.get("day") or ""),
            symbol=str(row.get("symbol") or ""),
            strategy_id=str(row.get("strategy_id") or ""),
            mode=str(row.get("mode") or ""),
            verdict=str(row.get("verdict") or ""),
            lots=_opt_float(row.get("lots")) or 0.0,
            risk_usd=_opt_float(row.get("risk_usd")) or 0.0,
            risk_multiplier=_opt_float(row.get("risk_multiplier")),
            trailing_dd_pct=_opt_float(row.get("trailing_dd_pct")),
            target_risk_usd=_opt_float(row.get("target_risk_usd")),
            nominal_cap_lots=_opt_float(row.get("nominal_cap_lots")),
            nominal_cap_exceeded=bool(
                row.get("nominal_cap_exceeded") or False),
            equity=_opt_float(row.get("equity")),
            equity_peak=_opt_float(row.get("equity_peak")),
            sl_distance_usd_per_lot=_opt_float(
                row.get("sl_distance_usd_per_lot")),
            price=_opt_float(row.get("price")),
            contract_size=_opt_float(row.get("contract_size")),
            reason_codes_json=dumps(list(row.get("reason_codes") or [])),
            reasons_json=dumps(list(row.get("reasons") or [])),
            guard_values_json=dumps(row.get("guard_values") or {}),
            unknowns_json=dumps(list(row.get("unknowns") or [])),
            decided_at=_opt_float(row.get("decided_at")) or 0.0,
            source=str(row.get("source") or "position_sizing"),
        )
        self._session.merge(record)
        self._session.commit()

    def get_sizing(self, sizing_id: str) -> Optional[Dict]:
        """One sizing record by its id, or None."""
        row = self._session.get(
            SizingDecisionDB, str(sizing_id or ""))
        return self._row_to_sizing(row) if row is not None else None

    def list_for_account(
            self, account_id: str, *, limit: int = 100) -> List[Dict]:
        """One account's sizing records, newest first."""
        rows = self._session.execute(
            select(SizingDecisionDB).where(
                SizingDecisionDB.account_id == str(account_id or "")
            ).order_by(
                SizingDecisionDB.decided_at.desc()
            ).limit(max(int(limit), 1))).scalars().all()
        return [self._row_to_sizing(r) for r in rows]

    @staticmethod
    def _row_to_sizing(row: SizingDecisionDB) -> Dict:
        return {
            "sizing_id": row.sizing_id,
            "account_id": row.account_id,
            "day": row.day,
            "symbol": row.symbol,
            "strategy_id": row.strategy_id,
            "mode": row.mode,
            "verdict": row.verdict,
            "lots": row.lots,
            "risk_usd": row.risk_usd,
            "risk_multiplier": row.risk_multiplier,
            "trailing_dd_pct": row.trailing_dd_pct,
            "target_risk_usd": row.target_risk_usd,
            "nominal_cap_lots": row.nominal_cap_lots,
            "nominal_cap_exceeded": row.nominal_cap_exceeded,
            "equity": row.equity,
            "equity_peak": row.equity_peak,
            "sl_distance_usd_per_lot": row.sl_distance_usd_per_lot,
            "price": row.price,
            "contract_size": row.contract_size,
            "reason_codes": loads(row.reason_codes_json or "[]"),
            "reasons": loads(row.reasons_json or "[]"),
            "guard_values": loads(row.guard_values_json or "{}"),
            "unknowns": loads(row.unknowns_json or "[]"),
            "decided_at": row.decided_at,
            "source": row.source,
        }


class LearningEvidenceRepository:
    """Persists/loads per-strategy per-regime per-day evidence rows.

    One row per (account_id, strategy_id, regime, day), upserted by
    `save_day`: a re-run rewrites the same row instead of duplicating
    it, because the day's measurement is a revision, not a second
    day. The session defaults to the live store (like
    GrowthLedgerRepository): the learning ledger is a history that
    must survive a restart, and a test-session default would silently
    throw it away. Callers that need a test session pass one in.
    """

    def __init__(self, session: Optional[Session] = None) -> None:
        self._session = session or make_live_session()

    def save_day(self, row: Dict) -> None:
        account_id = str(row.get("account_id") or "")
        strategy_id = str(row.get("strategy_id") or "")
        day = str(row.get("day") or "")
        if not account_id or not strategy_id or not day:
            raise ValueError(
                "an evidence row needs account_id, strategy_id and day")
        record = LearningEvidenceDB(
            account_id=account_id,
            strategy_id=strategy_id,
            regime=str(row.get("regime") or ""),
            day=day,
            bar_source=str(row.get("bar_source") or "cloud"),
            trips=_opt_int(row.get("trips")) or 0,
            wins=_opt_int(row.get("wins")) or 0,
            losses=_opt_int(row.get("losses")) or 0,
            breakevens=_opt_int(row.get("breakevens")) or 0,
            net_pnl=_opt_float(row.get("net_pnl")) or 0.0,
            gross_win=_opt_float(row.get("gross_win")) or 0.0,
            gross_loss=_opt_float(row.get("gross_loss")) or 0.0,
            profit_factor=_opt_float(row.get("profit_factor")),
            ev_per_trip_usd=_opt_float(row.get("ev_per_trip_usd")),
            ev_per_trip_r=_opt_float(row.get("ev_per_trip_r")),
            independent_signals=_opt_int(row.get("independent_signals")),
            vetoes_total=_opt_int(row.get("vetoes_total")) or 0,
            vetoes_by_reason_json=dumps(row.get("vetoes_by_reason") or {}),
            tp2_opportunities=_opt_int(row.get("tp2_opportunities")) or 0,
            tp2_fires=_opt_int(row.get("tp2_fires")) or 0,
            tp2_missed=_opt_int(row.get("tp2_missed")) or 0,
            tp2_fire_rate=_opt_float(row.get("tp2_fire_rate")),
            time_stop_opportunities=(
                _opt_int(row.get("time_stop_opportunities")) or 0),
            time_stop_fires=_opt_int(row.get("time_stop_fires")) or 0,
            time_stop_missed=_opt_int(row.get("time_stop_missed")) or 0,
            time_stop_fire_rate=_opt_float(row.get("time_stop_fire_rate")),
            breakeven_opportunities=(
                _opt_int(row.get("breakeven_opportunities")) or 0),
            breakeven_fires=_opt_int(row.get("breakeven_fires")) or 0,
            breakeven_missed=_opt_int(row.get("breakeven_missed")) or 0,
            breakeven_fire_rate=_opt_float(row.get("breakeven_fire_rate")),
            stop_hits=_opt_int(row.get("stop_hits")) or 0,
            stop_hits_after_tp2=_opt_int(row.get("stop_hits_after_tp2")) or 0,
            stop_hits_after_breakeven=(
                _opt_int(row.get("stop_hits_after_breakeven")) or 0),
            stop_hits_after_time_stop=(
                _opt_int(row.get("stop_hits_after_time_stop")) or 0),
            stop_hits_nothing_fired=(
                _opt_int(row.get("stop_hits_nothing_fired")) or 0),
            stop_hit_rate=_opt_float(row.get("stop_hit_rate")),
            unknown_reason_exits=_opt_int(row.get("unknown_reason_exits")) or 0,
            equity_end=_opt_float(row.get("equity_end")),
            trailing_dd_pct=_opt_float(row.get("trailing_dd_pct")),
            target_progress_pct=_opt_float(row.get("target_progress_pct")),
            feed_health_pct=_opt_float(row.get("feed_health_pct")),
            evaluator_coverage_pct=_opt_float(
                row.get("evaluator_coverage_pct")),
            symbols_json=dumps(list(row.get("symbols") or [])),
            unknown_json=dumps(list(row.get("unknown") or [])),
            source=str(row.get("source") or "learning_core"),
        )
        self._session.merge(record)
        self._session.commit()

    def get_day(self, account_id: str, strategy_id: str,
                regime: Optional[str], day: str) -> Optional[Dict]:
        """One account's evidence row for one strategy/regime/day."""
        row = self._session.get(
            LearningEvidenceDB,
            (str(account_id or ""), str(strategy_id or ""),
             str(regime or ""), str(day or "")))
        return self._row_to_evidence(row) if row is not None else None

    def list_for_day(self, day: str, *,
                     account_id: Optional[str] = None) -> List[Dict]:
        """Every account's evidence rows for one UTC day."""
        query = select(LearningEvidenceDB).where(
            LearningEvidenceDB.day == str(day or ""))
        if account_id:
            query = query.where(
                LearningEvidenceDB.account_id == str(account_id))
        rows = self._session.execute(
            query.order_by(LearningEvidenceDB.account_id,
                           LearningEvidenceDB.strategy_id,
                           LearningEvidenceDB.regime)).scalars().all()
        return [self._row_to_evidence(r) for r in rows]

    def list_for_strategy(self, strategy_id: str, *,
                          start_day: str = "", end_day: str = "",
                          account_id: Optional[str] = None) -> List[Dict]:
        """One strategy's evidence rows, oldest day first.

        `start_day` / `end_day` are inclusive YYYY-MM-DD bounds;
        empty means open-ended. The weekly verdict reads a strategy
        here, regime by regime, never by mixing strategies.
        """
        query = select(LearningEvidenceDB).where(
            LearningEvidenceDB.strategy_id == str(strategy_id or ""))
        if start_day:
            query = query.where(LearningEvidenceDB.day >= str(start_day))
        if end_day:
            query = query.where(LearningEvidenceDB.day <= str(end_day))
        if account_id:
            query = query.where(
                LearningEvidenceDB.account_id == str(account_id))
        rows = self._session.execute(
            query.order_by(LearningEvidenceDB.day,
                           LearningEvidenceDB.account_id,
                           LearningEvidenceDB.regime)).scalars().all()
        return [self._row_to_evidence(r) for r in rows]

    def list_for_window(self, start_day: str, end_day: str, *,
                        account_id: Optional[str] = None) -> List[Dict]:
        """All evidence rows in an inclusive YYYY-MM-DD window."""
        query = select(LearningEvidenceDB).where(
            LearningEvidenceDB.day >= str(start_day),
            LearningEvidenceDB.day <= str(end_day))
        if account_id:
            query = query.where(
                LearningEvidenceDB.account_id == str(account_id))
        rows = self._session.execute(
            query.order_by(LearningEvidenceDB.day,
                           LearningEvidenceDB.account_id,
                           LearningEvidenceDB.strategy_id,
                           LearningEvidenceDB.regime)).scalars().all()
        return [self._row_to_evidence(r) for r in rows]

    @staticmethod
    def _row_to_evidence(row: LearningEvidenceDB) -> Dict:
        return {
            "account_id": row.account_id,
            "strategy_id": row.strategy_id,
            # "" in storage means no regime label was supplied.
            "regime": row.regime or None,
            "day": row.day,
            "bar_source": row.bar_source,
            "trips": row.trips,
            "wins": row.wins,
            "losses": row.losses,
            "breakevens": row.breakevens,
            "net_pnl": row.net_pnl,
            "gross_win": row.gross_win,
            "gross_loss": row.gross_loss,
            "profit_factor": row.profit_factor,
            "ev_per_trip_usd": row.ev_per_trip_usd,
            "ev_per_trip_r": row.ev_per_trip_r,
            "independent_signals": row.independent_signals,
            "vetoes_total": row.vetoes_total,
            "vetoes_by_reason": loads(row.vetoes_by_reason_json or "{}"),
            "tp2_opportunities": row.tp2_opportunities,
            "tp2_fires": row.tp2_fires,
            "tp2_missed": row.tp2_missed,
            "tp2_fire_rate": row.tp2_fire_rate,
            "time_stop_opportunities": row.time_stop_opportunities,
            "time_stop_fires": row.time_stop_fires,
            "time_stop_missed": row.time_stop_missed,
            "time_stop_fire_rate": row.time_stop_fire_rate,
            "breakeven_opportunities": row.breakeven_opportunities,
            "breakeven_fires": row.breakeven_fires,
            "breakeven_missed": row.breakeven_missed,
            "breakeven_fire_rate": row.breakeven_fire_rate,
            "stop_hits": row.stop_hits,
            "stop_hits_after_tp2": row.stop_hits_after_tp2,
            "stop_hits_after_breakeven": row.stop_hits_after_breakeven,
            "stop_hits_after_time_stop": row.stop_hits_after_time_stop,
            "stop_hits_nothing_fired": row.stop_hits_nothing_fired,
            "stop_hit_rate": row.stop_hit_rate,
            "unknown_reason_exits": row.unknown_reason_exits,
            "equity_end": row.equity_end,
            "trailing_dd_pct": row.trailing_dd_pct,
            "target_progress_pct": row.target_progress_pct,
            "feed_health_pct": row.feed_health_pct,
            "evaluator_coverage_pct": row.evaluator_coverage_pct,
            "symbols": loads(row.symbols_json or "[]"),
            "unknown": loads(row.unknown_json or "[]"),
            "source": row.source,
            "computed_at": row.computed_at,
        }


class LearningLessonRepository:
    """Persists/loads learning lessons (idempotent by lesson_id).

    The session defaults to the test store (like
    ManagementProofRepository): lessons are recorded through
    `CanonicalState.record_learning_lesson`, which passes an explicit
    live session when persistence is on. Callers that need a live
    session pass one in.
    """

    def __init__(self, session: Optional[Session] = None) -> None:
        self._session = session or bind_test_session()

    def save(self, lesson: Dict) -> None:
        lesson_id = str(lesson.get("lesson_id") or "")
        if not lesson_id:
            raise ValueError("a lesson needs a lesson_id")
        if not str(lesson.get("statement") or "").strip():
            raise ValueError("a lesson needs a non-empty statement")
        row = LearningLessonDB(
            lesson_id=lesson_id,
            day=str(lesson.get("day") or ""),
            account_id=str(lesson.get("account_id") or ""),
            strategy_id=(str(lesson.get("strategy_id") or "") or None),
            regime=(str(lesson.get("regime") or "") or None),
            statement=str(lesson.get("statement") or ""),
            evidence_refs_json=dumps(lesson.get("evidence_refs") or {}),
            what_changed=(str(lesson.get("what_changed") or "") or None),
            pending_decision=(
                str(lesson.get("pending_decision") or "") or None),
            owner=str(lesson.get("owner") or ""),
            review_by=(str(lesson.get("review_by") or "") or None),
            status=str(lesson.get("status") or "proposed"),
            source=str(lesson.get("source") or "daily_review"),
            decided_by=(str(lesson.get("decided_by") or "") or None),
            decided_at=_opt_float(lesson.get("decided_at")),
            recorded_at=_opt_float(lesson.get("recorded_at")) or 0.0,
        )
        self._session.merge(row)
        self._session.commit()

    def get(self, lesson_id: str) -> Optional[Dict]:
        """One lesson by id, or None."""
        row = self._session.get(LearningLessonDB, str(lesson_id or ""))
        return self._row_to_lesson(row) if row is not None else None

    def list(self, *, status: Optional[str] = None,
             strategy_id: Optional[str] = None,
             account_id: Optional[str] = None,
             limit: int = 500) -> List[Dict]:
        """Lessons, newest day first. Filters are exact matches;
        with none given, all lessons are read."""
        query = select(LearningLessonDB)
        if status:
            query = query.where(LearningLessonDB.status == str(status))
        if strategy_id:
            query = query.where(
                LearningLessonDB.strategy_id == str(strategy_id))
        if account_id is not None:
            query = query.where(
                LearningLessonDB.account_id == str(account_id))
        rows = self._session.execute(
            query.order_by(LearningLessonDB.day.desc(),
                           LearningLessonDB.lesson_id).limit(limit)
        ).scalars().all()
        return [self._row_to_lesson(r) for r in rows]

    def update_status(self, lesson_id: str, status: str, *,
                      what_changed: Optional[str] = None,
                      decided_by: Optional[str] = None,
                      decided_at: Optional[float] = None) -> Optional[Dict]:
        """Record governance's verdict on a lesson. Bookkeeping only:
        this changes the lesson's standing, it never performs the
        change the lesson proposes. Returns the updated lesson, or
        None when the id is unknown."""
        row = self._session.get(LearningLessonDB, str(lesson_id or ""))
        if row is None:
            return None
        row.status = str(status)
        if what_changed is not None:
            row.what_changed = str(what_changed).strip() or None
        if decided_by is not None:
            row.decided_by = str(decided_by).strip() or None
        row.decided_at = (
            float(decided_at) if decided_at is not None else row.decided_at)
        self._session.commit()
        return self._row_to_lesson(row)

    @staticmethod
    def _row_to_lesson(row: LearningLessonDB) -> Dict:
        return {
            "lesson_id": row.lesson_id,
            "day": row.day,
            "account_id": row.account_id,
            "strategy_id": row.strategy_id,
            "regime": row.regime,
            "statement": row.statement,
            "evidence_refs": loads(row.evidence_refs_json or "{}"),
            "what_changed": row.what_changed,
            "pending_decision": row.pending_decision,
            "owner": row.owner,
            "review_by": row.review_by,
            "status": row.status,
            "source": row.source,
            "decided_by": row.decided_by,
            "decided_at": row.decided_at,
            "recorded_at": row.recorded_at,
            # Every stored lesson is a proposal until governance
            # records a final verdict; "watching" still needs one.
            "requires_governance": row.status in ("proposed", "watching"),
        }

class LearningRecommendationOutcomeRepository:
    """Persists/loads per-strategy per-day recommendation-outcome rows.

    One row per (account_id, strategy_id, day), upserted by
    `save_day`: a re-run rewrites the same row instead of duplicating
    it, because the day's measurement is a revision, not a second
    day. The session defaults to the live store (like
    LearningEvidenceRepository): the learning ledger is a history
    that must survive a restart, and a test-session default would
    silently throw it away. Callers that need a test session pass one
    in.
    """

    def __init__(self, session: Optional[Session] = None) -> None:
        self._session = session or make_live_session()

    def save_day(self, row: Dict) -> None:
        account_id = str(row.get("account_id") or "")
        strategy_id = str(row.get("strategy_id") or "")
        day = str(row.get("day") or "")
        if not account_id or not strategy_id or not day:
            raise ValueError(
                "a recommendation-outcome row needs account_id, "
                "strategy_id and day")
        record = LearningRecommendationOutcomeDB(
            account_id=account_id,
            strategy_id=strategy_id,
            day=day,
            venue=str(row.get("venue") or ""),
            alerts_settled=_opt_int(row.get("alerts_settled")) or 0,
            alerts_entered=_opt_int(row.get("alerts_entered")) or 0,
            won=_opt_int(row.get("won")) or 0,
            lost=_opt_int(row.get("lost")) or 0,
            expired_open=_opt_int(row.get("expired_open")) or 0,
            expired_untouched=_opt_int(row.get("expired_untouched")) or 0,
            indeterminate=_opt_int(row.get("indeterminate")) or 0,
            realised_r=_opt_float(row.get("realised_r")) or 0.0,
            unrealised_r=_opt_float(row.get("unrealised_r")) or 0.0,
            total_r=_opt_float(row.get("total_r")) or 0.0,
            gross_win_r=_opt_float(row.get("gross_win_r")) or 0.0,
            gross_loss_r=_opt_float(row.get("gross_loss_r")) or 0.0,
            profit_factor_r=_opt_float(row.get("profit_factor_r")),
            win_rate=_opt_float(row.get("win_rate")),
            ev_per_entered_r=_opt_float(row.get("ev_per_entered_r")),
            entry_rate=_opt_float(row.get("entry_rate")),
            symbols_json=dumps(list(row.get("symbols") or [])),
            alert_ids_json=dumps(list(row.get("alert_ids") or [])),
            unknown_json=dumps(list(row.get("unknown") or [])),
            source=str(row.get("source") or "recommendation_outcome"),
        )
        self._session.merge(record)
        self._session.commit()

    def get_day(self, account_id: str, strategy_id: str,
                day: str) -> Optional[Dict]:
        """One account's recommendation-outcome row for one day."""
        row = self._session.get(
            LearningRecommendationOutcomeDB,
            (str(account_id or ""), str(strategy_id or ""),
             str(day or "")))
        return self._row_to_outcome(row) if row is not None else None

    def list_for_day(self, day: str, *,
                     account_id: Optional[str] = None) -> List[Dict]:
        """Every account's recommendation-outcome rows for one UTC day."""
        query = select(LearningRecommendationOutcomeDB).where(
            LearningRecommendationOutcomeDB.day == str(day or ""))
        if account_id:
            query = query.where(
                LearningRecommendationOutcomeDB.account_id
                == str(account_id))
        rows = self._session.execute(
            query.order_by(LearningRecommendationOutcomeDB.account_id,
                           LearningRecommendationOutcomeDB.strategy_id)
            ).scalars().all()
        return [self._row_to_outcome(r) for r in rows]

    def list_for_strategy(self, strategy_id: str, *,
                          start_day: str = "", end_day: str = "",
                          account_id: Optional[str] = None) -> List[Dict]:
        """One strategy's recommendation-outcome rows, oldest day first.

        `start_day` / `end_day` are inclusive YYYY-MM-DD bounds;
        empty means open-ended. The weekly verdict reads a strategy
        here, never by mixing strategies.
        """
        query = select(LearningRecommendationOutcomeDB).where(
            LearningRecommendationOutcomeDB.strategy_id
            == str(strategy_id or ""))
        if start_day:
            query = query.where(
                LearningRecommendationOutcomeDB.day >= str(start_day))
        if end_day:
            query = query.where(
                LearningRecommendationOutcomeDB.day <= str(end_day))
        if account_id:
            query = query.where(
                LearningRecommendationOutcomeDB.account_id
                == str(account_id))
        rows = self._session.execute(
            query.order_by(LearningRecommendationOutcomeDB.day,
                           LearningRecommendationOutcomeDB.account_id)
            ).scalars().all()
        return [self._row_to_outcome(r) for r in rows]

    def list_for_window(self, start_day: str, end_day: str, *,
                        account_id: Optional[str] = None) -> List[Dict]:
        """All recommendation-outcome rows in an inclusive window."""
        query = select(LearningRecommendationOutcomeDB).where(
            LearningRecommendationOutcomeDB.day >= str(start_day),
            LearningRecommendationOutcomeDB.day <= str(end_day))
        if account_id:
            query = query.where(
                LearningRecommendationOutcomeDB.account_id
                == str(account_id))
        rows = self._session.execute(
            query.order_by(LearningRecommendationOutcomeDB.day,
                           LearningRecommendationOutcomeDB.account_id,
                           LearningRecommendationOutcomeDB.strategy_id)
            ).scalars().all()
        return [self._row_to_outcome(r) for r in rows]

    @staticmethod
    def _row_to_outcome(row: LearningRecommendationOutcomeDB) -> Dict:
        return {
            "account_id": row.account_id,
            "strategy_id": row.strategy_id,
            "venue": row.venue,
            "day": row.day,
            "alerts_settled": row.alerts_settled,
            "alerts_entered": row.alerts_entered,
            "won": row.won,
            "lost": row.lost,
            "expired_open": row.expired_open,
            "expired_untouched": row.expired_untouched,
            "indeterminate": row.indeterminate,
            "realised_r": row.realised_r,
            "unrealised_r": row.unrealised_r,
            "total_r": row.total_r,
            "gross_win_r": row.gross_win_r,
            "gross_loss_r": row.gross_loss_r,
            "profit_factor_r": row.profit_factor_r,
            "win_rate": row.win_rate,
            "ev_per_entered_r": row.ev_per_entered_r,
            "entry_rate": row.entry_rate,
            "symbols": loads(row.symbols_json or "[]"),
            "alert_ids": loads(row.alert_ids_json or "[]"),
            "unknown": loads(row.unknown_json or "[]"),
            "source": row.source,
            "computed_at": row.computed_at,
        }

class EvaluationHaltRepository:
    """Persists/loads evaluation-halt rows (one row per halt)."""

    def __init__(self, session: Optional[Session] = None) -> None:
        self._session = session or bind_test_session()

    def get_open_halt(self, account_id: str) -> Optional[Dict]:
        rows = self._session.execute(
            select(EvaluationHaltRecord).where(
                EvaluationHaltRecord.account_id == str(account_id or ""),
                EvaluationHaltRecord.status == "open",
            ).order_by(EvaluationHaltRecord.halted_at.desc()).limit(1)
        ).scalars().all()
        return self._row_to_dict(rows[0]) if rows else None

    def get_halt(self, halt_id: str) -> Optional[Dict]:
        row = self._session.get(EvaluationHaltRecord, str(halt_id or ""))
        return self._row_to_dict(row) if row is not None else None

    def list_halts(self, account_id: str, *, limit: int = 100) -> List[Dict]:
        rows = self._session.execute(
            select(EvaluationHaltRecord).where(
                EvaluationHaltRecord.account_id == str(account_id or ""),
            ).order_by(EvaluationHaltRecord.halted_at.desc()).limit(limit)
        ).scalars().all()
        return [self._row_to_dict(r) for r in rows]

    def save(self, halt: Dict) -> Dict:
        row = self._session.get(
            EvaluationHaltRecord, str(halt.get("halt_id") or ""))
        if row is None:
            row = EvaluationHaltRecord(halt_id=str(halt.get("halt_id") or ""))
            self._session.add(row)
        row.account_id = str(halt.get("account_id") or "")
        row.trigger = str(halt.get("trigger") or "")
        row.status = str(halt.get("status") or "open")
        row.halted_at = float(halt.get("halted_at") or 0.0)
        for column in ("daily_pnl_at_halt", "peak_equity_at_halt",
                       "current_equity_at_halt", "drawdown_pct_at_halt",
                       "decided_at"):
            value = halt.get(column)
            setattr(row, column, None if value is None else float(value))
        row.open_positions_at_halt = int(halt.get("open_positions_at_halt") or 0)
        row.open_symbols_at_halt_json = dumps(halt.get("open_symbols_at_halt") or [])
        row.facts_brief_json = dumps(halt.get("facts_brief") or {})
        row.operator_judgements_json = dumps(halt.get("operator_judgements") or [])
        row.learning_proposals_json = dumps(halt.get("learning_proposals") or [])
        row.resume_decision = halt.get("resume_decision")
        row.resume_conditions_json = dumps(halt.get("resume_conditions") or {})
        decided_by = halt.get("decided_by")
        row.decided_by = None if decided_by is None else str(decided_by)
        self._session.commit()
        return self._row_to_dict(row)

    @staticmethod
    def _row_to_dict(row: EvaluationHaltRecord) -> Dict:
        return {
            "halt_id": row.halt_id,
            "account_id": row.account_id,
            "trigger": row.trigger,
            "status": row.status,
            "halted_at": row.halted_at,
            "daily_pnl_at_halt": row.daily_pnl_at_halt,
            "peak_equity_at_halt": row.peak_equity_at_halt,
            "current_equity_at_halt": row.current_equity_at_halt,
            "drawdown_pct_at_halt": row.drawdown_pct_at_halt,
            "open_positions_at_halt": row.open_positions_at_halt,
            "open_symbols_at_halt": loads(row.open_symbols_at_halt_json),
            "facts_brief": loads(row.facts_brief_json),
            "operator_judgements": loads(row.operator_judgements_json),
            "learning_proposals": loads(row.learning_proposals_json),
            "resume_decision": row.resume_decision,
            "resume_conditions": loads(row.resume_conditions_json),
            "decided_by": row.decided_by,
            "decided_at": row.decided_at,
        }


class EvaluationEvidenceRepository:
    """Persists/loads durable reconciliation/health evidence rows."""

    def __init__(self, session: Optional[Session] = None) -> None:
        self._session = session or bind_test_session()

    def save(self, evidence: Dict) -> Dict:
        row = self._session.get(
            EvaluationEvidenceRecord, str(evidence.get("evidence_id") or ""))
        if row is None:
            row = EvaluationEvidenceRecord(
                evidence_id=str(evidence.get("evidence_id") or ""))
            self._session.add(row)
        row.halt_id = str(evidence.get("halt_id") or "")
        row.account_id = str(evidence.get("account_id") or "")
        row.kind = str(evidence.get("kind") or "")
        row.recorded_at = float(evidence.get("recorded_at") or 0.0)
        row.payload_json = dumps(evidence.get("payload") or {})
        self._session.commit()
        return self._row_to_dict(row)

    def list_for_halt(self, halt_id: str) -> List[Dict]:
        rows = self._session.execute(
            select(EvaluationEvidenceRecord).where(
                EvaluationEvidenceRecord.halt_id == str(halt_id or ""),
            ).order_by(EvaluationEvidenceRecord.recorded_at.asc())
        ).scalars().all()
        return [self._row_to_dict(r) for r in rows]

    def list_for_account(self, account_id: str, *,
                         limit: int = 100) -> List[Dict]:
        rows = self._session.execute(
            select(EvaluationEvidenceRecord).where(
                EvaluationEvidenceRecord.account_id == str(account_id or ""),
            ).order_by(EvaluationEvidenceRecord.recorded_at.desc()).limit(limit)
        ).scalars().all()
        return [self._row_to_dict(r) for r in rows]

    @staticmethod
    def _row_to_dict(row: EvaluationEvidenceRecord) -> Dict:
        return {
            "evidence_id": row.evidence_id,
            "halt_id": row.halt_id,
            "account_id": row.account_id,
            "kind": row.kind,
            "recorded_at": row.recorded_at,
            "payload": loads(row.payload_json),
        }


class ChallengeRepository:
    """Persists challenge baselines and states so a restart forgets nothing.

    Every method here is written to be *safe* when the database is not: a read
    that cannot reach the store returns nothing rather than raising, and a write
    that fails is swallowed by the caller. The reason is asymmetry. Losing a
    baseline write downgrades an account to untrusted, which costs the operator
    a re-declaration. Raising out of the observation path would take the API
    down, and on a 24/7 host that turns a storage problem into an outage. The
    in-memory copy is always the authority for the current process; the row is
    the copy that has to survive it.
    """

    def __init__(self, session: Optional[Session] = None) -> None:
        # `make_live_session()`, NOT `bind_test_session()`.
        #
        # Every other repository in this file defaults to an in-memory SQLite
        # with a StaticPool, which is the right trade for a cache you are happy
        # to lose. It is the wrong trade for the one repository whose entire
        # reason to exist is to survive a restart: an in-memory database dies
        # with the process, so the running backend would have answered
        # `durable: true` on every `/challenge/status` while keeping every
        # baseline in RAM. The control would report itself armed with no memory.
        self._injected = session
        self._session = session

    @contextmanager
    def _db(self):
        """A session for one call, closed afterwards.

        Holding a session for the lifetime of the repository pins a connection
        out of the pool for the lifetime of the process, and the pool is five
        plus ten. That is not a theoretical ceiling: a service constructed per
        account, or per test, exhausts it, and every later call then blocks for
        30 seconds and raises. The failure was quiet in the worst possible way
        -- `challenge.service` degrades a store error rather than raising, so
        pool exhaustion surfaced as a log full of warnings and a `durability:
        false` nobody was watching, while the suite stayed green. A degraded
        control that nobody notices is precisely what this repository exists to
        prevent, so the leak is closed here rather than tolerated.

        An injected session belongs to the caller, so it is used as-is and not
        closed; that is the path the tests take when they hand in their own
        engine, and closing it out from under them would break the next call.
        """
        if self._injected is not None:
            yield self._injected
            return
        session = self._session or make_live_session()
        try:
            yield session
        finally:
            session.close()

    # -- baselines ------------------------------------------------------

    def save_baseline(self, baseline: Dict[str, Any]) -> None:
        with self._db() as session:
            row = ChallengeBaselineDB(
                account_id=str(baseline.get("account_id") or ""),
                start_equity=_opt_float(baseline.get("start_equity")),
                equity_low=_opt_float(baseline.get("equity_low")),
                equity_peak=_opt_float(baseline.get("equity_peak")),
                day_start_equity=_opt_float(baseline.get("day_start_equity")),
                day_low_equity=_opt_float(baseline.get("day_low_equity")),
                day_epoch=_opt_int(baseline.get("day_epoch")),
                trading_days=int(baseline.get("trading_days") or 0),
                origin=str(baseline.get("origin") or "observed"),
                source=(str(baseline["source"]) if baseline.get("source") else None),
                seeded_at=_opt_float(baseline.get("seeded_at")),
            )
            session.merge(row)
            session.commit()

    def load_baselines(self) -> List[Dict]:
        with self._db() as session:
            rows = session.execute(
                select(ChallengeBaselineDB)).scalars().all()
        return [{
            "account_id": r.account_id,
            "start_equity": r.start_equity,
            "equity_low": r.equity_low,
            "equity_peak": r.equity_peak,
            "day_start_equity": r.day_start_equity,
            "day_low_equity": r.day_low_equity,
            "day_epoch": r.day_epoch,
            "trading_days": int(r.trading_days or 0),
            "origin": r.origin or "observed",
            "source": r.source,
            "seeded_at": r.seeded_at,
        } for r in rows]

    def delete_baseline(self, account_id: str) -> bool:
        with self._db() as session:
            row = session.get(ChallengeBaselineDB, account_id)
            if row is None:
                return False
            session.delete(row)
            session.commit()
            return True

    # -- states ---------------------------------------------------------

    def save_state(self, account_id: str, state: str) -> None:
        with self._db() as session:
            session.merge(ChallengeStateDB(account_id=account_id, state=state))
            session.commit()

    def load_states(self) -> List[Dict]:
        with self._db() as session:
            rows = session.execute(
                select(ChallengeStateDB)).scalars().all()
        return [{"account_id": r.account_id, "state": r.state or "onboarding"}
                for r in rows]

    # -- policies --------------------------------------------------------

    def save_policy(self, policy: Dict[str, Any]) -> None:
        """Persist one policy version.

        The row is keyed by content, not by the registry's composite `key`:
        `key` folds in account size and server scope, so registering the same
        version for two account sizes produces two rows with one version label.
        That is correct -- they are two different policies -- and it means
        the payload is part of the uniqueness constraint rather than an
        afterthought. The constraint itself is over the payload's SHA-256
        (`payload_hash`): the document is kilobytes long, past the index
        entry limit of a PostgreSQL btree.
        """
        payload = json.dumps(policy, sort_keys=True, default=str)
        payload_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        with self._db() as session:
            existing = session.execute(
                select(ChallengePolicyDB).where(
                    ChallengePolicyDB.provider
                    == str(policy.get("provider") or ""),
                    ChallengePolicyDB.program
                    == str(policy.get("program") or ""),
                    ChallengePolicyDB.policy_version
                    == str(policy.get("policy_version") or ""),
                    ChallengePolicyDB.payload == payload,
                )).scalars().first()
            if existing is not None:
                return
            session.add(ChallengePolicyDB(
                provider=str(policy.get("provider") or ""),
                program=str(policy.get("program") or ""),
                policy_version=str(policy.get("policy_version") or ""),
                payload=payload,
                payload_hash=payload_hash))
            session.commit()

    def load_policies(self) -> List[Dict]:
        with self._db() as session:
            rows = session.execute(
                select(ChallengePolicyDB).order_by(
                    ChallengePolicyDB.registered_at)).scalars().all()
        out: List[Dict] = []
        for r in rows:
            try:
                decoded = json.loads(r.payload)
            except (TypeError, ValueError):
                # A row that will not parse is skipped and named by the caller,
                # never loaded optimistically: half a policy produces confident
                # wrong numbers, which is the failure this whole path exists to
                # prevent.
                out.append({"provider": r.provider, "program": r.program,
                            "policy_version": r.policy_version,
                            "_unreadable": True})
                continue
            decoded["provider"] = r.provider
            decoded["program"] = r.program
            decoded["policy_version"] = r.policy_version
            out.append(decoded)
        return out

    def save_program_binding(self, binding: Dict[str, Any]) -> None:
        """Record which program one MT5 account belongs to.

        Upsert by (login, server) rather than append: re-binding an account to a
        corrected program is the operator fixing their own record, and a table
        that only grows would leave two answers for one account with nothing
        saying which one is in force.
        """
        login = str(binding.get("account_login") or "").strip()
        if not login:
            raise ValueError("a program binding needs the MT5 login it describes")
        with self._db() as session:
            row = session.execute(
                select(ChallengeProgramBindingDB).where(
                    ChallengeProgramBindingDB.account_login == login,
                    func.lower(ChallengeProgramBindingDB.server)
                    == str(binding.get("server") or "").lower(),
                )).scalars().first()
            if row is None:
                session.add(ChallengeProgramBindingDB(
                    account_login=login,
                    server=str(binding.get("server") or ""),
                    provider=str(binding.get("provider") or ""),
                    program=str(binding.get("program") or ""),
                    source=str(binding.get("source") or "")))
            else:
                row.provider = str(binding.get("provider") or "")
                row.program = str(binding.get("program") or "")
                row.source = str(binding.get("source") or "")
                row.bound_at = datetime.now(timezone.utc).timestamp()
            session.commit()

    def load_program_bindings(self) -> List[Dict[str, Any]]:
        with self._db() as session:
            rows = session.execute(
                select(ChallengeProgramBindingDB).order_by(
                    ChallengeProgramBindingDB.bound_at)).scalars().all()
        return [{"account_login": r.account_login, "server": r.server,
                 "provider": r.provider, "program": r.program,
                 "source": r.source, "bound_at": r.bound_at}
                for r in rows]

    def delete_program_binding(self, account_login: str,
                              server: str = "") -> bool:
        """Forget a binding. Used by the route that unbinds an account."""
        with self._db() as session:
            rows = session.execute(
                select(ChallengeProgramBindingDB).where(
                    ChallengeProgramBindingDB.account_login
                    == str(account_login),
                    func.lower(ChallengeProgramBindingDB.server)
                    == str(server or "").lower(),
                )).scalars().all()
            if not rows:
                return False
            for row in rows:
                session.delete(row)
            session.commit()
            return True


class ProductRepository:
    """Persists paid-product entitlements (§34.2).

    `make_live_session()`, not the in-memory default, for the same reason
    `ChallengeRepository` uses it: an in-memory store would let the running
    backend report `challenge_management: true` for a customer who paid, and then
    lose the receipt at restart. The row is the part that has to survive.

    One row per (user, product) rather than one row per purchase, because the
    question this table answers is "what does this user hold right now", not
    "what has this user ever bought". Renewals are recorded by the audit trail;
    keeping both here would mean two answers to the same question.
    """

    def __init__(self, session: Optional[Session] = None) -> None:
        self._session = session or make_live_session()

    @staticmethod
    def _values(ent: Any) -> Dict[str, Any]:
        # P1.4 Phase A: an empty event key is stored as SQL NULL so the unique
        # index permits many keyless rows (legacy rows / sources without a
        # stable event id, D5). charge_id stays a tracking field only
        # (DD-P1.3-06).
        source_event_key = (
            str(getattr(ent, "source_event_key", "") or "").strip() or None)
        return {
            "entitlement_id": str(ent.entitlement_id),
            "user_id": str(ent.user_id),
            "product_id": str(ent.product_id),
            "entitlement": str(ent.entitlement),
            "state": str(ent.state),
            "price_usd": float(ent.price_usd or 0.0),
            "currency": str(ent.currency or "USD"),
            "charge_id": str(ent.charge_id or ""),
            "source_event_key": source_event_key,
            "started_at": float(ent.started_at or 0.0),
            "expires_at": float(ent.expires_at or 0.0),
            "grace_until": float(ent.grace_until or 0.0),
            "note": str(ent.note or ""),
        }

    @staticmethod
    def _row_to_dict(r: ProductEntitlementDB) -> Dict[str, Any]:
        return {
            "entitlement_id": r.entitlement_id,
            "user_id": r.user_id,
            "product_id": r.product_id,
            "entitlement": r.entitlement,
            "state": r.state or "active",
            "price_usd": float(r.price_usd or 0.0),
            "currency": r.currency or "USD",
            "charge_id": r.charge_id or "",
            "source_event_key": r.source_event_key or "",
            "started_at": float(r.started_at or 0.0),
            "expires_at": float(r.expires_at or 0.0),
            "grace_until": float(r.grace_until or 0.0),
            "note": r.note or "",
        }

    def save(self, ent: Any) -> None:
        # Kept with merge() semantics: revoke/suspend/reinstate/roll all call
        # save() with an existing entitlement_id and must update that same row.
        row = ProductEntitlementDB(**self._values(ent))
        self._session.merge(row)
        self._session.commit()

    def reserve(self, ent: Any) -> Dict[str, Any]:
        """Atomically claim one entitlement row (P1.4 Phase A, D2/D3/D7).

        ``on_conflict_do_nothing`` makes the claim idempotent across workers and
        restarts once the two unique indexes exist. SQLite installs them through
        ``ensure_schema``; PostgreSQL uses the explicit Phase B migration.
        An unsupported dialect fails closed instead of silently losing that
        guarantee (D7). On conflict the pre-existing row is returned unchanged —
        a different event is never an implicit renewal (D3); the caller audits
        and returns the original.
        """
        values = self._values(ent)
        session = self._session
        dialect = session.get_bind().dialect.name
        if dialect == "sqlite":
            insert = sqlite_insert(ProductEntitlementDB)
        elif dialect == "postgresql":
            insert = postgresql_insert(ProductEntitlementDB)
        else:
            raise RuntimeError(
                f"unsupported product entitlement store dialect: {dialect}")
        result = session.execute(insert.values(**values).on_conflict_do_nothing())
        session.commit()
        created = result.rowcount == 1

        conflict = ""
        record = None
        source_event_key = values.get("source_event_key")
        if source_event_key:
            record = session.execute(
                select(ProductEntitlementDB).where(
                    ProductEntitlementDB.source_event_key == source_event_key)
            ).scalars().first()
            if record is not None:
                conflict = "source_event_key"
        if record is None:
            record = session.execute(
                select(ProductEntitlementDB).where(
                    ProductEntitlementDB.user_id == values["user_id"],
                    ProductEntitlementDB.product_id == values["product_id"],
                )
            ).scalars().first()
            if record is not None:
                conflict = "user_product"
        if record is None:
            raise RuntimeError(
                "product entitlement reservation did not persist")
        return {
            "created": created,
            "conflict": "" if created else conflict,
            "record": self._row_to_dict(record),
        }

    def load_all(self) -> List[Dict[str, Any]]:
        rows = self._session.execute(
            select(ProductEntitlementDB)).scalars().all()
        return [self._row_to_dict(r) for r in rows]

    def delete_for_user(self, user_id: str) -> int:
        rows = self._session.execute(
            select(ProductEntitlementDB).where(
                ProductEntitlementDB.user_id == str(user_id))).scalars().all()
        for row in rows:
            self._session.delete(row)
        self._session.commit()
        return len(rows)


def _opt_float(value: Any) -> Optional[float]:
    """None stays None; 0.0 is a real measurement and must not vanish.

    A baseline of zero is not a baseline (row 735's zero-equity guard), but the
    *stored* value of a legitimately-zero field still has to round-trip, and a
    truthiness filter here would quietly turn 0.0 into NULL.
    """
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _opt_int(value: Any) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class OpsRunRepository:
    """Persists/loads the summary of the last exercise run (singleton id=1)."""

    def __init__(self, session: Optional[Session] = None) -> None:
        self._session = session or bind_test_session()

    def save_last(self, last_run: Optional[str] = None,
                  duration_s: float = 0.0, error: Optional[str] = None) -> None:
        self._session.merge(OpsRunRecordDB(
            id=1, last_run=last_run, duration_s=duration_s, error=error))
        self._session.commit()

    def get_last(self) -> Optional[Dict]:
        row = self._session.execute(
            select(OpsRunRecordDB).where(OpsRunRecordDB.id == 1)
        ).scalars().first()
        if row is None:
            return None
        return {"last_run": row.last_run, "duration_s": row.duration_s,
                "error": row.error}


class AuditRepository:
    """Append-only audit persistence."""

    def __init__(self, session: Optional[Session] = None) -> None:
        self._session = session or bind_test_session()

    def append(self, entry: AuditEntry) -> None:
        row = AuditRecordDB(
            entry_id=entry.entry_id,
            timestamp=entry.timestamp,
            actor=entry.actor,
            action=entry.action,
            object_type=entry.object_type,
            object_id=entry.object_id,
            # An empty string is stored as NULL so "this action concerned no
            # account" stays distinguishable in SQL from a lookup that filtered
            # on the column and found nothing.
            account_id=entry.account_id or None,
            details_json=dumps(entry.details),
            success=entry.success,
        )
        self._session.add(row)
        self._session.commit()

    def list(self, limit: int = 100) -> List[AuditEntry]:
        rows = self._session.execute(
            select(AuditRecordDB).order_by(
                AuditRecordDB.timestamp.desc()).limit(limit)
        ).scalars().all()
        return [self._row_to_entry(r) for r in rows]

    @staticmethod
    def _row_to_entry(row: AuditRecordDB) -> AuditEntry:
        return AuditEntry(
            entry_id=row.entry_id,
            timestamp=row.timestamp,
            actor=row.actor,
            action=row.action,
            object_type=row.object_type,
            object_id=row.object_id,
            details=loads(row.details_json),
            success=row.success,
            account_id=row.account_id or "",
        )


class EventLogRepository:
    """Append-only persistence for the unified event log.

    `make_live_session()` by default, for the same reason the challenge and
    product repositories use it: the point of the log is to outlive the process
    that wrote it, and an in-memory store would report a full history that is
    gone at the next restart. An injected session is used as-is (the test path).
    """

    def __init__(self, session: Optional[Session] = None) -> None:
        self._session = session or make_live_session()

    def append(self, event: Dict[str, Any]) -> str:
        event_id = str(event.get("event_id") or "").strip()
        if not event_id:
            raise ValueError("an event log row needs an event_id")
        row = EventLogRecord(
            event_id=event_id,
            schema_version=str(
                event.get("schema_version") or EVENT_SCHEMA_VERSION),
            event_type=str(event.get("event_type") or ""),
            occurred_at=float(event.get("occurred_at") or 0.0),
            recorded_at=float(event.get("recorded_at") or 0.0),
            account_id=(str(event["account_id"])
                        if event.get("account_id") else None),
            actor=str(event.get("actor") or ""),
            subject_type=str(event.get("subject_type") or ""),
            subject_id=str(event.get("subject_id") or ""),
            correlation_id=str(event.get("correlation_id") or ""),
            causation_id=(str(event["causation_id"])
                          if event.get("causation_id") else None),
            source=str(event.get("source") or ""),
            provider=str(event.get("provider") or ""),
            content_hash=str(event.get("content_hash") or ""),
            retention_class=str(event.get("retention_class") or "operational"),
            payload_json=dumps(event.get("payload") or {}),
        )
        # `merge`, not `add`: event_id is the identity and a re-emitted event is
        # the same event, so the second write is a no-op rather than a duplicate
        # or a primary-key crash.
        self._session.merge(row)
        self._session.commit()
        return event_id

    def get(self, event_id: str) -> Optional[Dict[str, Any]]:
        row = self._session.get(EventLogRecord, str(event_id))
        return self._row_to_event(row) if row is not None else None

    def list(self, limit: int = 200, *, event_type: Optional[str] = None,
             account_id: Optional[str] = None) -> List[Dict[str, Any]]:
        stmt = select(EventLogRecord)
        if event_type:
            stmt = stmt.where(EventLogRecord.event_type == str(event_type))
        if account_id:
            stmt = stmt.where(EventLogRecord.account_id == str(account_id))
        stmt = stmt.order_by(EventLogRecord.occurred_at.desc()).limit(int(limit))
        rows = self._session.execute(stmt).scalars().all()
        return [self._row_to_event(r) for r in reversed(rows)]

    def by_correlation(self, correlation_id: str,
                       limit: int = 500) -> List[Dict[str, Any]]:
        rows = self._session.execute(
            select(EventLogRecord).where(
                EventLogRecord.correlation_id == str(correlation_id)
            ).order_by(EventLogRecord.occurred_at.asc()).limit(int(limit))
        ).scalars().all()
        return [self._row_to_event(r) for r in rows]

    def count(self, *, event_type: Optional[str] = None) -> int:
        stmt = select(func.count()).select_from(EventLogRecord)
        if event_type:
            stmt = stmt.where(EventLogRecord.event_type == str(event_type))
        return int(self._session.execute(stmt).scalar_one())

    @staticmethod
    def _row_to_event(row: EventLogRecord) -> Dict[str, Any]:
        return {
            "event_id": row.event_id,
            "schema_version": row.schema_version or EVENT_SCHEMA_VERSION,
            "event_type": row.event_type or "",
            "occurred_at": row.occurred_at,
            "recorded_at": row.recorded_at,
            "account_id": row.account_id,
            "actor": row.actor or "",
            "subject_type": row.subject_type or "",
            "subject_id": row.subject_id or "",
            "correlation_id": row.correlation_id or "",
            "causation_id": row.causation_id,
            "source": row.source or "",
            "provider": row.provider or "",
            "content_hash": row.content_hash or "",
            "retention_class": row.retention_class or "operational",
            "payload": loads(row.payload_json),
        }


def _enum_cast(value: str, enum_dotted: str) -> object:
    """Cast string back to the enum member defined in the given module path."""
    import importlib

    mod_name, _, attr = enum_dotted.rpartition(".")
    module = importlib.import_module(mod_name)
    enum_cls = getattr(module, attr)
    return enum_cls(value)


class LiveStateRepository:
    """Latest device-pushed live-trading snapshots (Phase 1 bridge)."""

    def __init__(self, session: Optional[Session] = None) -> None:
        self._session = session if session is not None else bind_test_session()

    def save_snapshot(self, account_id: str, payload: Dict[str, Any], *,
                      received_at: float, source: str = "device") -> Dict[str, Any]:
        row = LiveStateSnapshotDB(
            account_id=str(account_id),
            payload_json=dumps(payload),
            received_at=float(received_at),
            source=str(source),
            updated_at=float(received_at),
        )
        self._session.merge(row)
        self._session.commit()
        return self._row_to_snapshot(row)

    def get_snapshot(self, account_id: str) -> Optional[Dict[str, Any]]:
        row = self._session.get(LiveStateSnapshotDB, str(account_id))
        return self._row_to_snapshot(row) if row is not None else None

    @staticmethod
    def _row_to_snapshot(row: LiveStateSnapshotDB) -> Dict[str, Any]:
        return {
            "account_id": row.account_id,
            "payload": loads(row.payload_json),
            "received_at": row.received_at,
            "source": row.source or "device",
            "updated_at": row.updated_at,
        }

    def latest_received_at(self) -> Optional[float]:
        """Newest received_at across live_state_snapshots, or None.

        The health mirror line reads through this so a missing table or
        an empty store degrades to "missing" instead of raising.
        """
        value = self._session.execute(
            select(func.max(LiveStateSnapshotDB.received_at))).scalar_one_or_none()
        return float(value) if value is not None else None


class MirrorRepository:
    """Display-only mirror snapshots pushed by the device (cloud mirror).

    Append-only with a bounded history: lab summaries keep 288 rows
    (24h at a 5-minute push); full venue-candle and account-trip payloads
    keep 12 rows per stream (1h) because reads return the latest row only
    and 288 full payloads per stream filled the cloud disk. Older rows
    are pruned on save. Nothing here is ever read by a governance path.
    """

    def __init__(self, session: Optional[Session] = None) -> None:
        self._session = session if session is not None else bind_test_session()

    def save_lab_summary(self, payload: Dict[str, Any], *,
                         received_at: float) -> Dict[str, Any]:
        row = MirrorLabSummaryDB(
            payload_json=dumps(payload),
            content_hash=str(payload.get("content_hash") or ""),
            collected_at=float(payload.get("collected_at") or 0.0),
            received_at=float(received_at),
            source=str(payload.get("source") or "device"),
            published_by=str(payload.get("published_by") or ""),
        )
        self._session.add(row)
        self._session.commit()
        self._prune(MirrorLabSummaryDB)
        return self._row_to_entry(row)

    def get_latest_lab_summary(self) -> Optional[Dict[str, Any]]:
        row = self._session.execute(
            select(MirrorLabSummaryDB)
            .order_by(MirrorLabSummaryDB.id.desc())).scalars().first()
        return self._row_to_entry(row) if row is not None else None

    def save_venue_candles(self, symbol: str, timeframe: str,
                           payload: Dict[str, Any], *,
                           received_at: float,
                           venue: Optional[str] = None) -> Dict[str, Any]:
        venue = str(venue or payload.get("venue") or "mt5").strip().lower()
        row = MirrorVenueCandlesDB(
            venue=venue,
            symbol=str(symbol or "").upper(),
            timeframe=str(timeframe or "").upper(),
            payload_json=dumps(payload),
            content_hash=str(payload.get("content_hash") or ""),
            collected_at=float(payload.get("collected_at") or 0.0),
            received_at=float(received_at),
            source=str(payload.get("source") or "device"),
            published_by=str(payload.get("published_by") or ""),
        )
        self._session.add(row)
        self._session.commit()
        from operations.mirror import MIRROR_VENUE_MAX_SNAPSHOTS

        self._prune(MirrorVenueCandlesDB, venue=row.venue,
                    symbol=row.symbol, timeframe=row.timeframe,
                    limit=MIRROR_VENUE_MAX_SNAPSHOTS)
        return self._row_to_entry(row)

    def get_latest_venue_candles(self, symbol: str,
                                 timeframe: str,
                                 venue: str = "mt5") -> Optional[Dict[str, Any]]:
        venue = str(venue or "mt5").strip().lower()
        row = self._session.execute(
            select(MirrorVenueCandlesDB)
            .where(MirrorVenueCandlesDB.venue == venue)
            .where(MirrorVenueCandlesDB.symbol == str(symbol).upper())
            .where(MirrorVenueCandlesDB.timeframe == str(timeframe).upper())
            .order_by(MirrorVenueCandlesDB.id.desc())).scalars().first()
        return self._row_to_entry(row) if row is not None else None

    def save_account_trips(self, payload: Dict[str, Any], *,
                           received_at: float) -> Dict[str, Any]:
        row = MirrorAccountTripsDB(
            account_key=str(payload.get("account_key") or ""),
            account_alias=str(payload.get("account_alias") or ""),
            payload_json=dumps(payload),
            content_hash=str(payload.get("content_hash") or ""),
            collected_at=float(payload.get("collected_at") or 0.0),
            received_at=float(received_at),
            source=str(payload.get("source") or "device"),
            published_by=str(payload.get("published_by") or ""),
        )
        self._session.add(row)
        self._session.commit()
        from operations.mirror import MIRROR_TRIPS_MAX_SNAPSHOTS

        self._prune(MirrorAccountTripsDB, account_key=row.account_key,
                    limit=MIRROR_TRIPS_MAX_SNAPSHOTS)
        return self._row_to_entry(row)

    def get_latest_account_trips(self, account_key: str) -> Optional[Dict[str, Any]]:
        row = self._session.execute(
            select(MirrorAccountTripsDB)
            .where(MirrorAccountTripsDB.account_key == str(account_key))
            .order_by(MirrorAccountTripsDB.id.desc())).scalars().first()
        return self._row_to_entry(row) if row is not None else None

    def save_alert_window(self, alert_id: str, payload: Dict[str, Any], *,
                          received_at: float) -> Dict[str, Any]:
        """Upsert one alert's evaluation window, keyed by alert_id.

        No pruning: a finished alert's window is evidence and stays
        (design §10.1). Re-saving the same alert_id replaces the row
        whole — the window is one payload, never a partial merge.
        """
        alert_id = str(alert_id or "").strip()
        row = MirrorAlertWindowDB(
            alert_id=alert_id,
            venue=str(payload.get("venue") or "").strip().lower(),
            symbol=str(payload.get("symbol") or "").upper(),
            timeframe=str(payload.get("timeframe") or "").upper(),
            payload_json=dumps(payload),
            window_start=float(payload.get("window_start") or 0.0),
            window_end=float(payload.get("window_end") or 0.0),
            content_hash=str(payload.get("content_hash") or ""),
            collected_at=float(payload.get("collected_at") or 0.0),
            received_at=float(received_at),
            source=str(payload.get("source") or "device"),
            published_by=str(payload.get("published_by") or ""),
        )
        self._session.merge(row)
        self._session.commit()
        return self._row_to_entry(row)

    def get_alert_window(self, alert_id: str) -> Optional[Dict[str, Any]]:
        row = self._session.execute(
            select(MirrorAlertWindowDB)
            .where(MirrorAlertWindowDB.alert_id
                   == str(alert_id or "").strip())
        ).scalars().first()
        return self._row_to_entry(row) if row is not None else None

    def append_alert_bars(self, alert_id: str, bars, *,
                          received_at: float) -> Optional[Dict[str, Any]]:
        """Append post-issue bars to a stored window (design §2.2).

        Returns None when no window exists for the alert: the evaluator
        must write the window first (step b) — an append never creates
        one. Otherwise the merged window is saved whole and returned.
        """
        from operations.mirror import append_alert_bars as _append_bars

        entry = self.get_alert_window(alert_id)
        if entry is None:
            return None
        merged = _append_bars(entry["payload"], bars)
        return self.save_alert_window(alert_id, merged,
                                      received_at=received_at)

    def save_alert_record(self, alert_id: str, payload: Dict[str, Any], *,
                          received_at: float) -> Dict[str, Any]:
        """Upsert one alert record, keyed by alert_id.

        No pruning: the register is permanent (design §10.1). Re-saving
        the same alert_id replaces the row whole — the record is one
        payload, never a partial merge. Only the outcome job (step (c))
        moves the status, and only the revocation route (step 3) moves
        open/entered to ``revoked``; the push writes ``open``.
        """
        alert_id = str(alert_id or "").strip()
        row = MirrorAlertDB(
            alert_id=alert_id,
            venue=str(payload.get("venue") or "").strip().lower(),
            symbol=str(payload.get("symbol") or "").upper(),
            timeframe=str(payload.get("timeframe") or "").upper(),
            status=str(payload.get("status") or "open"),
            account=str(payload.get("account") or ""),
            payload_json=dumps(payload),
            content_hash=str(payload.get("content_hash") or ""),
            collected_at=float(payload.get("collected_at") or 0.0),
            received_at=float(received_at),
            source=str(payload.get("source") or "device"),
            runner=str(payload.get("runner") or ""),
            published_by=str(payload.get("published_by") or ""),
        )
        self._session.merge(row)
        self._session.commit()
        return self._row_to_entry(row)

    def get_alert_record(self, alert_id: str) -> Optional[Dict[str, Any]]:
        row = self._session.execute(
            select(MirrorAlertDB)
            .where(MirrorAlertDB.alert_id
                   == str(alert_id or "").strip())
        ).scalars().first()
        return self._row_to_entry(row) if row is not None else None

    def list_alert_records(self, *, statuses: Optional[Sequence[str]] = None,
                           venue: Optional[str] = None,
                           symbol: Optional[str] = None,
                           account: Optional[str] = None,
                           limit: int = 100) -> List[Dict[str, Any]]:
        """The register list (design §10.1): newest first.

        ``statuses`` selects the group — ("open", "entered") is NEW,
        the settled statuses are FINISHED. ``account`` restricts the
        list to one account (step 3: per-account separation -- the
        register never mixes accounts into one total). No filter
        returns every record, newest first; the register is never
        pruned.
        """
        stmt = select(MirrorAlertDB).order_by(
            MirrorAlertDB.received_at.desc(),
            MirrorAlertDB.alert_id.desc())
        if statuses:
            stmt = stmt.where(MirrorAlertDB.status.in_(list(statuses)))
        if venue:
            stmt = stmt.where(MirrorAlertDB.venue
                              == str(venue).strip().lower())
        if symbol:
            stmt = stmt.where(MirrorAlertDB.symbol
                              == str(symbol).strip().upper())
        if account:
            stmt = stmt.where(MirrorAlertDB.account
                              == str(account).strip())
        stmt = stmt.limit(max(1, min(int(limit), 500)))
        return [self._row_to_entry(row)
                for row in self._session.execute(stmt).scalars().all()]

    def _prune(self, model, *, venue: Optional[str] = None,
               symbol: Optional[str] = None,
               timeframe: Optional[str] = None,
               account_key: Optional[str] = None,
               limit: Optional[int] = None) -> None:
        """Keep only the newest ``limit`` rows per stream."""
        from operations.mirror import MIRROR_MAX_SNAPSHOTS

        keep = MIRROR_MAX_SNAPSHOTS if limit is None else max(1, int(limit))

        stmt = select(model.id).order_by(model.id.desc())
        if venue is not None:
            stmt = stmt.where(model.venue == venue)
        if symbol is not None:
            stmt = stmt.where(model.symbol == symbol)
        if timeframe is not None:
            stmt = stmt.where(model.timeframe == timeframe)
        if account_key is not None:
            stmt = stmt.where(model.account_key == account_key)
        stale_ids = self._session.execute(
            stmt.offset(keep)).scalars().all()
        if stale_ids:
            self._session.execute(
                delete(model).where(model.id.in_(stale_ids)))
            self._session.commit()

    @staticmethod
    def _row_to_entry(row) -> Dict[str, Any]:
        entry = {
            "payload": loads(row.payload_json),
            "content_hash": row.content_hash,
            "collected_at": row.collected_at,
            "received_at": row.received_at,
            "source": row.source or "device",
            "published_by": row.published_by,
        }
        if isinstance(row, MirrorVenueCandlesDB):
            entry["venue"] = row.venue
            entry["symbol"] = row.symbol
            entry["timeframe"] = row.timeframe
        if isinstance(row, MirrorAccountTripsDB):
            entry["account_key"] = row.account_key
            entry["account_alias"] = row.account_alias
        if isinstance(row, MirrorAlertWindowDB):
            entry["alert_id"] = row.alert_id
            entry["venue"] = row.venue
            entry["symbol"] = row.symbol
            entry["timeframe"] = row.timeframe
            entry["window_start"] = row.window_start
            entry["window_end"] = row.window_end
        if isinstance(row, MirrorAlertDB):
            entry["alert_id"] = row.alert_id
            entry["venue"] = row.venue
            entry["symbol"] = row.symbol
            entry["timeframe"] = row.timeframe
            entry["status"] = row.status
            entry["account"] = row.account
            entry["runner"] = row.runner or ""
        return entry


class LiveGrantRequestRepository:
    """Deferred live-authorization requests (bundle §5.3)."""

    def __init__(self, session: Optional[Session] = None) -> None:
        self._session = session if session is not None else bind_test_session()

    def create_request(self, *, request_id: str, account_id: str,
                       owner_user_id: str, kind: str = "grant",
                       venue_login: str = "", venue_server: str = "",
                       requested_at: float) -> Dict[str, Any]:
        row = LiveGrantRequestDB(
            request_id=str(request_id),
            account_id=str(account_id),
            owner_user_id=str(owner_user_id),
            kind=str(kind),
            venue_login=str(venue_login),
            venue_server=str(venue_server),
            status="pending",
            reason="",
            requested_at=float(requested_at),
            resolved_at=None,
            resolved_by="",
        )
        self._session.add(row)
        self._session.commit()
        return self._row_to_request(row)

    def get_request(self, request_id: str) -> Optional[Dict[str, Any]]:
        row = self._session.get(LiveGrantRequestDB, str(request_id))
        return self._row_to_request(row) if row is not None else None

    def pending_for_account(self, account_id: str, *,
                            kind: Optional[str] = None) -> List[Dict[str, Any]]:
        stmt = select(LiveGrantRequestDB).where(
            LiveGrantRequestDB.account_id == str(account_id),
            LiveGrantRequestDB.status == "pending",
        )
        if kind:
            stmt = stmt.where(LiveGrantRequestDB.kind == str(kind))
        rows = self._session.execute(
            stmt.order_by(LiveGrantRequestDB.requested_at.asc())
        ).scalars().all()
        return [self._row_to_request(r) for r in rows]

    def list_pending(self, limit: int = 100) -> List[Dict[str, Any]]:
        rows = self._session.execute(
            select(LiveGrantRequestDB).where(
                LiveGrantRequestDB.status == "pending"
            ).order_by(LiveGrantRequestDB.requested_at.asc()).limit(int(limit))
        ).scalars().all()
        return [self._row_to_request(r) for r in rows]

    def list_for_account(self, account_id: str,
                         limit: int = 20) -> List[Dict[str, Any]]:
        rows = self._session.execute(
            select(LiveGrantRequestDB).where(
                LiveGrantRequestDB.account_id == str(account_id)
            ).order_by(LiveGrantRequestDB.requested_at.desc()).limit(int(limit))
        ).scalars().all()
        return [self._row_to_request(r) for r in rows]

    def resolve(self, request_id: str, *, status: str, reason: str = "",
                resolved_by: str = "", resolved_at: float) -> Optional[Dict[str, Any]]:
        """Transition a pending row to granted/refused.

        Returns None when the row is unknown or already resolved, so a
        duplicate resolve is a no-op rather than a second outcome.
        """
        row = self._session.get(LiveGrantRequestDB, str(request_id))
        if row is None or row.status != "pending":
            return None
        row.status = str(status)
        row.reason = str(reason)
        row.resolved_by = str(resolved_by)
        row.resolved_at = float(resolved_at)
        self._session.commit()
        return self._row_to_request(row)

    @staticmethod
    def _row_to_request(row: LiveGrantRequestDB) -> Dict[str, Any]:
        return {
            "request_id": row.request_id,
            "account_id": row.account_id,
            "owner_user_id": row.owner_user_id,
            "kind": row.kind or "grant",
            "venue_login": row.venue_login or "",
            "venue_server": row.venue_server or "",
            "status": row.status or "pending",
            "reason": row.reason or "",
            "requested_at": row.requested_at,
            "resolved_at": row.resolved_at,
            "resolved_by": row.resolved_by or "",
        }


class Mt5LinkSyncRequestRepository:
    """Cloud -> device MT5 link-sync queue (entry unification step 5).

    One pending row per cloud account: re-linking while a sync is
    pending refreshes the row's metadata instead of queueing a second
    device verification (the credential itself is read live from the
    cloud vault at poll time, so a corrected password is picked up
    without a new row). Terminal outcomes are ``verified`` /
    ``refused``; a deferred attempt stays ``pending`` with the
    attempt counted and the reason recorded, never silently dropped.
    """

    def __init__(self, session: Optional[Session] = None) -> None:
        self._session = session if session is not None else bind_test_session()

    def enqueue(self, *, request_id: str, account_id: str,
                owner_user_id: str, owner_email: str = "",
                venue_login: str = "", venue_server: str = "",
                account_type: str = "", program: str = "",
                provider: str = "", plan: str = "",
                effective_from: str = "", effective_until: str = "",
                requested_at: float) -> Dict[str, Any]:
        existing = self.pending_for_account(account_id)
        if existing is not None:
            row = self._session.get(
                Mt5LinkSyncRequestDB, existing["request_id"])
            row.owner_user_id = str(owner_user_id)
            row.owner_email = str(owner_email or "")
            row.venue_login = str(venue_login or "")
            row.venue_server = str(venue_server or "")
            row.account_type = str(account_type or "")
            row.program = str(program or "")
            row.provider = str(provider or "")
            row.plan = str(plan or "")
            row.effective_from = str(effective_from or "")
            row.effective_until = str(effective_until or "")
            self._session.commit()
            return {**self._row_to_request(row), "already_queued": True}
        row = Mt5LinkSyncRequestDB(
            request_id=str(request_id),
            account_id=str(account_id),
            owner_user_id=str(owner_user_id),
            owner_email=str(owner_email or ""),
            venue_login=str(venue_login or ""),
            venue_server=str(venue_server or ""),
            account_type=str(account_type or ""),
            program=str(program or ""),
            provider=str(provider or ""),
            plan=str(plan or ""),
            effective_from=str(effective_from or ""),
            effective_until=str(effective_until or ""),
            status="pending",
            reason="",
            attempts=0,
            device_account_id="",
            credential_erased=False,
            requested_at=float(requested_at),
            resolved_at=None,
            resolved_by="",
        )
        self._session.add(row)
        self._session.commit()
        return {**self._row_to_request(row), "already_queued": False}

    def get_request(self, request_id: str) -> Optional[Dict[str, Any]]:
        row = self._session.get(Mt5LinkSyncRequestDB, str(request_id))
        return self._row_to_request(row) if row is not None else None

    def pending_for_account(self, account_id: str
                            ) -> Optional[Dict[str, Any]]:
        stmt = select(Mt5LinkSyncRequestDB).where(
            Mt5LinkSyncRequestDB.account_id == str(account_id),
            Mt5LinkSyncRequestDB.status == "pending",
        ).order_by(Mt5LinkSyncRequestDB.requested_at.asc())
        row = self._session.execute(stmt).scalars().first()
        return self._row_to_request(row) if row is not None else None

    def list_pending(self, limit: int = 100) -> List[Dict[str, Any]]:
        rows = self._session.execute(
            select(Mt5LinkSyncRequestDB).where(
                Mt5LinkSyncRequestDB.status == "pending"
            ).order_by(
                Mt5LinkSyncRequestDB.requested_at.asc()).limit(int(limit))
        ).scalars().all()
        return [self._row_to_request(r) for r in rows]

    def latest_for_accounts(self, account_ids: Sequence[str]
                            ) -> Dict[str, Dict[str, Any]]:
        """Newest sync row per account, for the accounts list surface."""
        ids = [str(a) for a in account_ids if str(a or "")]
        if not ids:
            return {}
        rows = self._session.execute(
            select(Mt5LinkSyncRequestDB).where(
                Mt5LinkSyncRequestDB.account_id.in_(ids)
            ).order_by(Mt5LinkSyncRequestDB.requested_at.desc())
        ).scalars().all()
        latest: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            latest.setdefault(row.account_id, self._row_to_request(row))
        return latest

    def defer(self, request_id: str, *, reason: str = ""
              ) -> Optional[Dict[str, Any]]:
        """Record a transient device attempt; the row stays pending."""
        row = self._session.get(Mt5LinkSyncRequestDB, str(request_id))
        if row is None or row.status != "pending":
            return None
        row.attempts = int(row.attempts or 0) + 1
        row.reason = str(reason or "")
        self._session.commit()
        return self._row_to_request(row)

    def resolve(self, request_id: str, *, status: str, reason: str = "",
                device_account_id: str = "",
                credential_erased: bool = False,
                resolved_by: str = "", resolved_at: float
                ) -> Optional[Dict[str, Any]]:
        """Transition a pending row to verified/refused (idempotent).

        Returns None when the row is unknown or already resolved, so a
        duplicate resolve is a no-op rather than a second outcome --
        and the cloud credential erase that rides on it runs once.
        """
        row = self._session.get(Mt5LinkSyncRequestDB, str(request_id))
        if row is None or row.status != "pending":
            return None
        row.status = str(status)
        row.reason = str(reason or "")
        row.attempts = int(row.attempts or 0) + 1
        row.device_account_id = str(device_account_id or "")
        row.credential_erased = bool(credential_erased)
        row.resolved_at = float(resolved_at)
        row.resolved_by = str(resolved_by or "")
        self._session.commit()
        return self._row_to_request(row)

    @staticmethod
    def _row_to_request(row: Mt5LinkSyncRequestDB) -> Dict[str, Any]:
        return {
            "request_id": row.request_id,
            "account_id": row.account_id,
            "owner_user_id": row.owner_user_id,
            "owner_email": row.owner_email or "",
            "venue_login": row.venue_login or "",
            "venue_server": row.venue_server or "",
            "account_type": row.account_type or "",
            "program": row.program or "",
            "provider": row.provider or "",
            "plan": row.plan or "",
            "effective_from": row.effective_from or "",
            "effective_until": row.effective_until or "",
            "status": row.status or "pending",
            "reason": row.reason or "",
            "attempts": int(row.attempts or 0),
            "device_account_id": row.device_account_id or "",
            "credential_erased": bool(row.credential_erased),
            "requested_at": row.requested_at,
            "resolved_at": row.resolved_at,
            "resolved_by": row.resolved_by or "",
        }


class EvaluatorChainRepository:
    """Persists/loads evaluator-chain run + recommendation records.

    One row per run (run_id is a uuid) and one row per issued
    recommendation (alert_id is the key): a re-run is a second
    event, never an overwrite of the first run row, because the
    loop's question -- "what did the evaluator see, what did it
    refuse, and why?" -- needs the whole history. A re-issue of
    the same alert merges into the same recommendation row: the
    alert is the recommendation's identity (chart-alerts design
    §10). The session defaults to the live store (like
    ChallengeRepository and the growth ledger): the run record is
    a governance record that must survive a restart. Callers
    that need a test session pass one in.
    """

    def __init__(self, session: Optional[Session] = None) -> None:
        self._session = session or make_live_session()

    def save_run(self, row: Dict) -> None:
        run_id = str(row.get("run_id") or "")
        if not run_id:
            raise ValueError("a run record needs run_id")
        record = EvaluatorRunDB(
            run_id=run_id,
            account_id=str(row.get("account_id") or ""),
            profile_name=str(row.get("profile_name") or ""),
            venue=str(row.get("venue") or ""),
            server=str(row.get("server") or ""),
            mode=str(row.get("mode") or ""),
            verdict=str(row.get("verdict") or ""),
            cleared_seen=int(row.get("cleared_seen") or 0),
            recommendations_count=int(
                row.get("recommendations_count") or 0),
            evaluated_count=int(row.get("evaluated_count") or 0),
            global_refusal=(str(row.get("global_refusal") or "")
                            or None),
            global_refusal_code=(
                str(row.get("global_refusal_code") or "") or None),
            notes_json=dumps(list(row.get("notes") or [])),
            evaluated_json=dumps(list(row.get("evaluated") or [])),
            alert_events_json=dumps(
                list(row.get("alert_events") or [])),
            generated_at=_opt_float(row.get("generated_at")) or 0.0,
            source=str(row.get("source") or "evaluator_chain"),
        )
        self._session.merge(record)
        self._session.commit()

    def get_run(self, run_id: str) -> Optional[Dict]:
        """One run record by its id, or None."""
        row = self._session.get(
            EvaluatorRunDB, str(run_id or ""))
        return self._row_to_run(row) if row is not None else None

    def list_for_account(
            self, account_id: str, *, limit: int = 100) -> List[Dict]:
        """One account's run records, newest first."""
        rows = self._session.execute(
            select(EvaluatorRunDB).where(
                EvaluatorRunDB.account_id == str(account_id or "")
            ).order_by(
                EvaluatorRunDB.generated_at.desc()
            ).limit(max(int(limit), 1))).scalars().all()
        return [self._row_to_run(r) for r in rows]

    def save_recommendation(
            self, run_id: str, rec: Dict) -> None:
        alert_id = str(rec.get("alert_id") or "")
        if not alert_id:
            raise ValueError("a recommendation needs alert_id")
        record = EvaluatorRecommendationDB(
            alert_id=alert_id,
            run_id=str(run_id or ""),
            account_id=str(rec.get("account") or ""),
            venue=str(rec.get("venue") or ""),
            server=str(rec.get("server") or ""),
            strategy_id=str(rec.get("strategy_id") or ""),
            symbol=str(rec.get("symbol") or ""),
            direction=str(rec.get("direction") or ""),
            entry=_opt_float(rec.get("entry")) or 0.0,
            entry_range_json=dumps(
                list(rec.get("entry_range") or [])),
            entry_bar_time=str(rec.get("entry_bar_time") or ""),
            expires_at=str(rec.get("expires_at") or ""),
            stop_loss=_opt_float(rec.get("stop_loss")) or 0.0,
            sl_distance=_opt_float(rec.get("sl_distance")) or 0.0,
            sl_distance_usd_per_lot=_opt_float(
                rec.get("sl_distance_usd_per_lot")) or 0.0,
            risk_usd=_opt_float(rec.get("risk_usd")) or 0.0,
            risk_pct_equity=_opt_float(
                rec.get("risk_pct_equity")) or 0.0,
            take_profit_1=_opt_float(rec.get("take_profit_1")),
            take_profit_2=_opt_float(rec.get("take_profit_2")),
            lots=_opt_float(rec.get("lots")) or 0.0,
            volume_min=_opt_float(rec.get("volume_min")) or 0.0,
            volume_max=_opt_float(rec.get("volume_max")) or 0.0,
            volume_step=_opt_float(rec.get("volume_step")) or 0.0,
            competition_max_lots=_opt_float(
                rec.get("competition_max_lots")),
            commission_usd=_opt_float(
                rec.get("commission_usd")) or 0.0,
            net_ev_usd=_opt_float(rec.get("net_ev_usd")) or 0.0,
            reason_json=dumps(rec.get("reason") or {}),
            invalidation=(str(rec.get("invalidation") or "")
                          or None),
            condition=(str(rec.get("condition") or "") or None),
            issued_at=str(rec.get("issued_at") or ""),
            bar_window_ref_json=dumps(
                rec.get("bar_window_ref") or {}),
            source=str(rec.get("source") or "evaluator_chain"),
        )
        self._session.merge(record)
        self._session.commit()

    def get_recommendation(self, alert_id: str) -> Optional[Dict]:
        """One recommendation by its alert id, or None."""
        row = self._session.get(
            EvaluatorRecommendationDB, str(alert_id or ""))
        return (self._row_to_recommendation(row)
                if row is not None else None)

    def list_recommendations_for_run(
            self, run_id: str, *, limit: int = 100) -> List[Dict]:
        """One run's recommendations, newest issued first."""
        rows = self._session.execute(
            select(EvaluatorRecommendationDB).where(
                EvaluatorRecommendationDB.run_id == str(run_id or "")
            ).order_by(
                EvaluatorRecommendationDB.issued_at.desc()
            ).limit(max(int(limit), 1))).scalars().all()
        return [self._row_to_recommendation(r) for r in rows]

    @staticmethod
    def _row_to_run(row: EvaluatorRunDB) -> Dict:
        return {
            "run_id": row.run_id,
            "account_id": row.account_id,
            "profile_name": row.profile_name,
            "venue": row.venue,
            "server": row.server,
            "mode": row.mode,
            "verdict": row.verdict,
            "cleared_seen": row.cleared_seen,
            "recommendations_count": row.recommendations_count,
            "evaluated_count": row.evaluated_count,
            "global_refusal": row.global_refusal,
            "global_refusal_code": row.global_refusal_code,
            "notes": loads(row.notes_json or "[]"),
            "evaluated": loads(row.evaluated_json or "[]"),
            "alert_events": loads(row.alert_events_json or "[]"),
            "generated_at": row.generated_at,
            "source": row.source,
        }

    @staticmethod
    def _row_to_recommendation(
            row: EvaluatorRecommendationDB) -> Dict:
        return {
            "alert_id": row.alert_id,
            "run_id": row.run_id,
            "account": row.account_id,
            "venue": row.venue,
            "server": row.server,
            "strategy_id": row.strategy_id,
            "symbol": row.symbol,
            "direction": row.direction,
            "entry": row.entry,
            "entry_range": loads(row.entry_range_json or "[]"),
            "entry_bar_time": row.entry_bar_time,
            "expires_at": row.expires_at,
            "stop_loss": row.stop_loss,
            "sl_distance": row.sl_distance,
            "sl_distance_usd_per_lot": row.sl_distance_usd_per_lot,
            "risk_usd": row.risk_usd,
            "risk_pct_equity": row.risk_pct_equity,
            "take_profit_1": row.take_profit_1,
            "take_profit_2": row.take_profit_2,
            "lots": row.lots,
            "volume_min": row.volume_min,
            "volume_max": row.volume_max,
            "volume_step": row.volume_step,
            "competition_max_lots": row.competition_max_lots,
            "commission_usd": row.commission_usd,
            "net_ev_usd": row.net_ev_usd,
            "reason": loads(row.reason_json or "{}"),
            "invalidation": row.invalidation,
            "condition": row.condition,
            "issued_at": row.issued_at,
            "bar_window_ref": loads(row.bar_window_ref_json or "{}"),
            "source": row.source,
        }
