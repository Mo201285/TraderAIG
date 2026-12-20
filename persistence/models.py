"""SQLAlchemy ORM models mirroring the canonical state contracts."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    Float,
    Index,
    Integer,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class UserRecord(Base):
    """Persisted user + subscription + entitlements (governance)."""

    __tablename__ = "users"

    user_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(255), default="")
    plan: Mapped[str] = mapped_column(String(32), default="free")
    subscription_status: Mapped[str] = mapped_column(String(32), default="pending")
    entitlements_json: Mapped[str] = mapped_column(Text, default="[]")
    risk_policy_json: Mapped[str] = mapped_column(Text, default="{}")
    account_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    expires_at: Mapped[float] = mapped_column(Float, default=0.0)
    # Credentials. Nullable on purpose: identities predate authentication, and a
    # migration that required a password would lock the operator out of the
    # deployment they are trying to secure.
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    password_set_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Admin ban state; nullable/additive like the credential columns.
    banned_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    banned_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    pre_ban_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[str] = mapped_column(String(64), default=_now_iso)
    updated_at: Mapped[str] = mapped_column(String(64), default=_now_iso)


class ExperienceRecordDB(Base):
    """Persisted experience records from the learning ledger."""

    __tablename__ = "experiences"

    record_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    decision_id: Mapped[str] = mapped_column(String(64), index=True)
    timestamp: Mapped[float] = mapped_column(Float, default=0.0)
    thesis_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    candidate_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    market_snapshot_json: Mapped[str] = mapped_column(Text, default="{}")
    risk_decision_json: Mapped[str] = mapped_column(Text, default="{}")
    actual_result_json: Mapped[str] = mapped_column(Text, default="{}")
    metadata_json: Mapped[str] = mapped_column(Text, default="{}")
    error_classification: Mapped[str | None] = mapped_column(String(32), nullable=True)
    slippage: Mapped[float] = mapped_column(Float, default=0.0)
    fees: Mapped[float] = mapped_column(Float, default=0.0)
    lessons_json: Mapped[str] = mapped_column(Text, default="[]")
    owner_user_id: Mapped[str] = mapped_column(String(64), default="", index=True)


class VetoRecordDB(Base):
    """Persisted risk-governor veto records (idempotent by decision_id)."""

    __tablename__ = "risk_vetoes"

    decision_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    candidate_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    kind: Mapped[str] = mapped_column(String(32), default="vetoed")
    reason: Mapped[str] = mapped_column(Text, default="")
    checks_json: Mapped[str] = mapped_column(Text, default="[]")
    recorded_at: Mapped[float] = mapped_column(
        Float, default=lambda: datetime.now(timezone.utc).timestamp())
    # Phase 4 tenant isolation: which state's veto this is. "" is the
    # default (operator) state, whose owner_id is None; a tenant state
    # stamps its owner id. Rows written before the partition carry "".
    owner_user_id: Mapped[str] = mapped_column(String(64), default="",
                                               index=True)

    # Complete-row fields (veto-row fix, 2026-12-07): the strategy the
    # refusal belongs to, the account/symbol/signal it was for, the
    # proposed size, the reason CODE, and the guard values at decision
    # time. All nullable: a row written before the fix has no strategy
    # to name, and inventing one would attribute a historical refusal
    # to a strategy it never touched.
    strategy_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    strategy_stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    account_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    symbol: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    thesis_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    proposed_size: Mapped[float | None] = mapped_column(Float, nullable=True)
    guard_values_json: Mapped[str] = mapped_column(Text, default="{}")


class ManagementProofEventDB(Base):
    """Persisted management proof-of-fire events (idempotent by event_id).

    One row per (position, action, kind): an opportunity is the manager
    first seeing the condition hold, a fire is the action executing (or
    observed done after a restart), an observation is a measurement note
    (a position with no time-stop configured). Stop-loss hits are NOT
    recorded here -- they are derived at read time from the deals
    table's own close reason, so no second write path can disagree
    with the venue about why a deal closed.
    """

    __tablename__ = "management_proof_events"

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    symbol: Mapped[str] = mapped_column(String(32), default="", index=True)
    strategy_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    position_id: Mapped[str] = mapped_column(String(64), index=True)
    action: Mapped[str] = mapped_column(String(32), index=True)
    kind: Mapped[str] = mapped_column(String(16), index=True)
    recorded_at: Mapped[float] = mapped_column(
        Float, default=lambda: datetime.now(timezone.utc).timestamp())
    detail_json: Mapped[str] = mapped_column(Text, default="{}")


class EvaluationHaltRecord(Base):
    """One halted real account awaiting its comprehensive evaluation.

    One row per halt (bundle §3.3, §5.2): the time, the trigger, the
    figures at the halt, the generated facts brief, the operator's
    judgements, the learning proposals, and the resume decision with its
    conditions. The live halted state derives from this table: an open halt
    is a row with status "open" (no resume decision). It is not a
    subscription status and never touches `SubscriptionStatus`.
    """

    __tablename__ = "evaluation_halts"

    halt_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(String(64), index=True)
    trigger: Mapped[str] = mapped_column(String(32), default="")
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)
    halted_at: Mapped[float] = mapped_column(
        Float, default=lambda: datetime.now(timezone.utc).timestamp())
    daily_pnl_at_halt: Mapped[float | None] = mapped_column(Float, nullable=True)
    peak_equity_at_halt: Mapped[float | None] = mapped_column(Float, nullable=True)
    current_equity_at_halt: Mapped[float | None] = mapped_column(Float, nullable=True)
    drawdown_pct_at_halt: Mapped[float | None] = mapped_column(Float, nullable=True)
    open_positions_at_halt: Mapped[int] = mapped_column(Integer, default=0)
    open_symbols_at_halt_json: Mapped[str] = mapped_column(Text, default="[]")
    facts_brief_json: Mapped[str] = mapped_column(Text, default="{}")
    operator_judgements_json: Mapped[str] = mapped_column(Text, default="[]")
    learning_proposals_json: Mapped[str] = mapped_column(Text, default="[]")
    resume_decision: Mapped[str | None] = mapped_column(String(16), nullable=True)
    resume_conditions_json: Mapped[str] = mapped_column(Text, default="{}")
    decided_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decided_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[str] = mapped_column(String(64), default=_now_iso)


class EvaluationEvidenceRecord(Base):
    """One durable reconciliation/health evidence row for an evaluation halt.

    One row per snapshot (bundle §4 item 5, decided 2026-11-30): the halt
    it belongs to, the evidence kind, when it was recorded, and a
    structured payload. The facts brief reads these rows instead of
    parsing logs -- a row that does not exist is evidence that does not
    exist, and the brief says so rather than inventing it.
    """

    __tablename__ = "evaluation_evidence"

    evidence_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    halt_id: Mapped[str] = mapped_column(String(64), index=True)
    account_id: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(32), default="")
    recorded_at: Mapped[float] = mapped_column(
        Float, default=lambda: datetime.now(timezone.utc).timestamp())
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[str] = mapped_column(String(64), default=_now_iso)


class OpsRunRecordDB(Base):
    """Persisted summary of the last in-process exercise run (singleton row)."""

    __tablename__ = "ops_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    last_run: Mapped[str | None] = mapped_column(String(64), nullable=True)
    duration_s: Mapped[float] = mapped_column(Float, default=0.0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[float] = mapped_column(
        Float, default=lambda: datetime.now(timezone.utc).timestamp())


class ChallengeBaselineDB(Base):
    """Persisted challenge baselines: the numbers a restart must not forget.

    The opening equity and the all-time low are a *history*. A static-drawdown
    account that breached and recovered comes back after a restart with no
    memory of the breach, and a control whose purpose is to notice breaches
    would then report the allowance as untouched. So the low-water marks are
    durable.

    `day_epoch` is stored alongside them for the same reason and is easy to
    overlook: a restart at 14:00 would otherwise treat 14:00 as the start of
    the trading day and hand the account a fresh daily-loss allowance every
    afternoon. Persisting the epoch means the day boundary survives a restart,
    and the room already spent today stays spent.

    `origin` is persisted too, and deliberately. Writing the row must not
    promote a baseline: an `observed` row comes back observed, and an
    `asserted` one comes back asserted. Storing a fact about how the figure was
    obtained cannot improve it, and a load path that upgraded it would be
    laundering a guess through a disk write.
    """

    __tablename__ = "challenge_baselines"

    account_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    start_equity: Mapped[float | None] = mapped_column(Float, nullable=True)
    equity_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    # The all-time equity PEAK, added for trailing drawdown. It is nullable and
    # absent on every row written before it existed, which is the honest state:
    # a peak that was never recorded cannot be reconstructed from the opening
    # balance or from today's readings, and backfilling one of those would
    # fabricate a high-water mark that the account may never have reached --
    # which is the same class of error as row 735's invented 100,000. Until an
    # observation supplies a real peak the column stays NULL and the trailing
    # calculator falls back to the widest plausible basis it has.
    equity_peak: Mapped[float | None] = mapped_column(Float, nullable=True)
    day_start_equity: Mapped[float | None] = mapped_column(Float, nullable=True)
    day_low_equity: Mapped[float | None] = mapped_column(Float, nullable=True)
    day_epoch: Mapped[int | None] = mapped_column(Integer, nullable=True)
    trading_days: Mapped[int] = mapped_column(Integer, default=0)
    origin: Mapped[str] = mapped_column(String(32), default="observed")
    source: Mapped[str | None] = mapped_column(Text, nullable=True)
    seeded_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    # `onupdate` is the baseline fix (integration-design step 4):
    # without it a merge-save that changed the equity figures left
    # `updated_at` at the seed time, because merge copies only the
    # attributes the transient object carries and `updated_at` is never
    # one of them. The stamp now advances on every real update, so a
    # frozen stamp means "no update since seed" instead of lying about
    # it. No migration: the column is unchanged, only the write rule.
    updated_at: Mapped[float] = mapped_column(
        Float, default=lambda: datetime.now(timezone.utc).timestamp(),
        onupdate=lambda: datetime.now(timezone.utc).timestamp())


class AccountGrowthLedgerDB(Base):
    """One durable row per account per UTC day: the growth ledger.

    Integration-design step 4 (design §4/§5/§6): the loop's
    measurement joint. Growth is measured per account instead of
    only per day, so the 500% mandate (6x the declared start equity)
    can be tracked as compounding on each account -- December's
    1556265 and 1848210 today, any future account (manual or
    advisory) tomorrow, with the same shape.

    `start_equity` is the account's declared opening equity (the
    growth base, e.g. 100,000); `equity_start` is the equity at the
    start of *this* day. Milestones and the target are measured
    against `start_equity`; the day's own P&L is measured against
    `equity_start`. They are different numbers and must not be
    confused.

    A field the evidence does not establish is NULL, never a guessed
    zero, and is listed in `unknown_json`: a day with no closed trips
    is an honest empty day (trips 0, profit_factor NULL), and the
    three design fields with no counter to read yet (independent
    signals, feed health, evaluator coverage) stay unknown rather
    than fabricated. `milestone_reached` / `milestone_next` are
    labels ("+50%", "+100%", "+200%", "+350%", "+500%") or NULL.

    `target_ratio` is 6.0 (500% = 6x) by default; an account whose
    growth target differs carries its own ratio, so the ledger never
    assumes every account chases the same multiple.
    """

    __tablename__ = "account_growth_ledger"
    __table_args__ = (
        PrimaryKeyConstraint("account_id", "day",
                             name="pk_account_growth_ledger"),
    )

    account_id: Mapped[str] = mapped_column(String(64))
    day: Mapped[str] = mapped_column(String(10))  # YYYY-MM-DD (UTC)
    start_equity: Mapped[float | None] = mapped_column(Float, nullable=True)
    equity_start: Mapped[float | None] = mapped_column(Float, nullable=True)
    equity_end: Mapped[float | None] = mapped_column(Float, nullable=True)
    equity_peak: Mapped[float | None] = mapped_column(Float, nullable=True)
    realised_pnl_day: Mapped[float | None] = mapped_column(Float, nullable=True)
    unrealised_pnl_day: Mapped[float | None] = mapped_column(Float, nullable=True)
    trips: Mapped[int] = mapped_column(Integer, default=0)
    wins: Mapped[int] = mapped_column(Integer, default=0)
    losses: Mapped[int] = mapped_column(Integer, default=0)
    breakevens: Mapped[int] = mapped_column(Integer, default=0)
    profit_factor: Mapped[float | None] = mapped_column(Float, nullable=True)
    trailing_dd_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    static_dd_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    trailing_dd_budget_pct: Mapped[float] = mapped_column(Float, default=10.0)
    target_ratio: Mapped[float] = mapped_column(Float, default=6.0)
    target_progress_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    milestone_reached: Mapped[str | None] = mapped_column(String(16), nullable=True)
    milestone_next: Mapped[str | None] = mapped_column(String(16), nullable=True)
    independent_signals: Mapped[int | None] = mapped_column(Integer, nullable=True)
    feed_health_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    evaluator_coverage_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    per_strategy_json: Mapped[str] = mapped_column(Text, default="{}")
    unknown_json: Mapped[str] = mapped_column(Text, default="[]")
    source: Mapped[str] = mapped_column(String(64), default="growth_ledger")
    computed_at: Mapped[float] = mapped_column(
        Float, default=lambda: datetime.now(timezone.utc).timestamp())


class ManualPretradeCheckDB(Base):
    """One durable row per manual pre-trade check run -- the recorded
    step before a manual entry.

    Integration-design step 8 (design §2/§5/§6, joint m7): on manual
    venues the loop's output is a recommendation + a pre-trade
    check, never an order. Every run writes one row, pass or fail,
    so the loop can answer "was the check done? when? with what
    verdict?" -- the question the Dec 7 manual XAUUSD trade (3 lots,
    no SL, uncleared symbol, -$1,611) could never answer.

    The recommendation itself is snapshotted in
    `recommendation_json`: the verdict is evidence about THAT
    recommendation, not a pointer to a file that may change. The
    numbers the verdict was made on live in `guard_values_json`, so
    the record never needs a later re-derivation. `check_id` is a
    uuid; a re-run is a new row, never an overwrite, because a
    re-check is a second event.
    """

    __tablename__ = "manual_pretrade_checks"
    __table_args__ = (
        PrimaryKeyConstraint("check_id",
                             name="pk_manual_pretrade_checks"),
    )

    check_id: Mapped[str] = mapped_column(String(64))
    account_id: Mapped[str] = mapped_column(String(64))
    profile_name: Mapped[str] = mapped_column(String(128))
    venue: Mapped[str] = mapped_column(String(64))
    server: Mapped[str] = mapped_column(String(128))
    symbol: Mapped[str] = mapped_column(String(32))
    strategy_id: Mapped[str] = mapped_column(String(128))
    direction: Mapped[str] = mapped_column(String(16))
    recommendation_key: Mapped[str | None] = mapped_column(
        String(128), nullable=True)
    verdict: Mapped[str] = mapped_column(String(8))  # pass / fail
    reason_codes_json: Mapped[str] = mapped_column(Text, default="[]")
    reasons_json: Mapped[str] = mapped_column(Text, default="[]")
    guard_values_json: Mapped[str] = mapped_column(Text, default="{}")
    unknowns_json: Mapped[str] = mapped_column(Text, default="[]")
    recommendation_json: Mapped[str] = mapped_column(
        Text, default="{}")
    checked_at: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(
        String(64), default="manual_pretrade_check")


class SizingDecisionDB(Base):
    """One durable row per sizing decision -- the recorded size
    behind every trade the loop sizes.

    Integration-design step 9 (design §2/§3.2/§5/§6, joint م2):
    fractional slots + compounding sizing. Every decision writes
    one row, sized or refused, so the loop can answer "which
    slots, which equity base, which risk?" -- the question the
    ledger (step 4) and the step-8 check need to verify a size
    after the fact. `sizing_id` is a uuid; a re-size is a new
    row, never an overwrite, because a re-size is a second event.

    `mode` is "measure" (compute + record, do not apply -- the
    only mode step 9 uses) or "live" (the same computation
    applied, switched on only by a later governance decision).
    The numbers the decision was made on live in the row itself
    (`equity`, `equity_peak`, `target_risk_usd`,
    `nominal_cap_lots`) and in `guard_values_json`, so the record
    never needs a later re-derivation. A field the sizer could
    not measure is NULL and is listed in `unknowns_json`, never
    a guessed zero.
    """

    __tablename__ = "sizing_decisions"
    __table_args__ = (
        PrimaryKeyConstraint("sizing_id",
                             name="pk_sizing_decisions"),
    )

    sizing_id: Mapped[str] = mapped_column(String(64))
    account_id: Mapped[str] = mapped_column(String(64))
    day: Mapped[str] = mapped_column(String(10))  # YYYY-MM-DD (UTC)
    symbol: Mapped[str] = mapped_column(String(32))
    strategy_id: Mapped[str] = mapped_column(String(128))
    mode: Mapped[str] = mapped_column(String(16))  # measure / live
    verdict: Mapped[str] = mapped_column(String(8))  # sized / refused
    lots: Mapped[float] = mapped_column(Float, default=0.0)
    risk_usd: Mapped[float] = mapped_column(Float, default=0.0)
    risk_multiplier: Mapped[float | None] = mapped_column(
        Float, nullable=True)
    trailing_dd_pct: Mapped[float | None] = mapped_column(
        Float, nullable=True)
    target_risk_usd: Mapped[float | None] = mapped_column(
        Float, nullable=True)
    nominal_cap_lots: Mapped[float | None] = mapped_column(
        Float, nullable=True)
    nominal_cap_exceeded: Mapped[bool] = mapped_column(
        Boolean, default=False)
    equity: Mapped[float | None] = mapped_column(Float, nullable=True)
    equity_peak: Mapped[float | None] = mapped_column(
        Float, nullable=True)
    sl_distance_usd_per_lot: Mapped[float | None] = mapped_column(
        Float, nullable=True)
    price: Mapped[float | None] = mapped_column(Float, nullable=True)
    contract_size: Mapped[float | None] = mapped_column(
        Float, nullable=True)
    reason_codes_json: Mapped[str] = mapped_column(Text, default="[]")
    reasons_json: Mapped[str] = mapped_column(Text, default="[]")
    guard_values_json: Mapped[str] = mapped_column(Text, default="{}")
    unknowns_json: Mapped[str] = mapped_column(Text, default="[]")
    decided_at: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(
        String(64), default="position_sizing")


class LearningEvidenceDB(Base):
    """One durable row per (account, strategy, regime, day): the
    shared learning core's evidence ledger.

    Integration-design step 5 (design §1/§3.2/§5 joint م1, §6 step 5):
    the loop's learning joint. Every account's measured evidence --
    growth ledger rows (step 4), management proof-of-fire counters
    (step 3), veto/refusal rows (step 1), exit deals and round trips
    -- is aggregated here (operations.learning_core) into a live
    ledger per strategy per regime, attributable to its account.
    The fleet view is computed on read (rollup_window), never by
    blending rows.

    `regime` is stored verbatim ("" when no label was supplied --
    the core never invents one) and is part of the key because the
    same strategy's evidence splits by regime. `bar_source` is
    "cloud" today (verified 2026-12-06) and "venue" after step 6.
    A field the evidence does not establish is NULL and is listed in
    `unknown_json`, never a guessed zero: `independent_signals`,
    `feed_health_pct`, `evaluator_coverage_pct` and `ev_per_trip_r`
    have no counter to read yet, and `profit_factor` is undefined
    without losses.
    """

    __tablename__ = "learning_evidence"
    __table_args__ = (
        PrimaryKeyConstraint("account_id", "strategy_id", "regime", "day",
                             name="pk_learning_evidence"),
    )

    account_id: Mapped[str] = mapped_column(String(64))
    strategy_id: Mapped[str] = mapped_column(String(128))
    regime: Mapped[str] = mapped_column(String(64), default="")
    day: Mapped[str] = mapped_column(String(10))  # YYYY-MM-DD (UTC)
    bar_source: Mapped[str] = mapped_column(String(16), default="cloud")
    trips: Mapped[int] = mapped_column(Integer, default=0)
    wins: Mapped[int] = mapped_column(Integer, default=0)
    losses: Mapped[int] = mapped_column(Integer, default=0)
    breakevens: Mapped[int] = mapped_column(Integer, default=0)
    net_pnl: Mapped[float] = mapped_column(Float, default=0.0)
    gross_win: Mapped[float] = mapped_column(Float, default=0.0)
    gross_loss: Mapped[float] = mapped_column(Float, default=0.0)
    profit_factor: Mapped[float | None] = mapped_column(Float, nullable=True)
    ev_per_trip_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    ev_per_trip_r: Mapped[float | None] = mapped_column(Float, nullable=True)
    independent_signals: Mapped[int | None] = mapped_column(Integer, nullable=True)
    vetoes_total: Mapped[int] = mapped_column(Integer, default=0)
    vetoes_by_reason_json: Mapped[str] = mapped_column(Text, default="{}")
    tp2_opportunities: Mapped[int] = mapped_column(Integer, default=0)
    tp2_fires: Mapped[int] = mapped_column(Integer, default=0)
    tp2_missed: Mapped[int] = mapped_column(Integer, default=0)
    tp2_fire_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    time_stop_opportunities: Mapped[int] = mapped_column(Integer, default=0)
    time_stop_fires: Mapped[int] = mapped_column(Integer, default=0)
    time_stop_missed: Mapped[int] = mapped_column(Integer, default=0)
    time_stop_fire_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    breakeven_opportunities: Mapped[int] = mapped_column(Integer, default=0)
    breakeven_fires: Mapped[int] = mapped_column(Integer, default=0)
    breakeven_missed: Mapped[int] = mapped_column(Integer, default=0)
    breakeven_fire_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    stop_hits: Mapped[int] = mapped_column(Integer, default=0)
    stop_hits_after_tp2: Mapped[int] = mapped_column(Integer, default=0)
    stop_hits_after_breakeven: Mapped[int] = mapped_column(Integer, default=0)
    stop_hits_after_time_stop: Mapped[int] = mapped_column(Integer, default=0)
    stop_hits_nothing_fired: Mapped[int] = mapped_column(Integer, default=0)
    stop_hit_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    unknown_reason_exits: Mapped[int] = mapped_column(Integer, default=0)
    equity_end: Mapped[float | None] = mapped_column(Float, nullable=True)
    trailing_dd_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_progress_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    feed_health_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    evaluator_coverage_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    symbols_json: Mapped[str] = mapped_column(Text, default="[]")
    unknown_json: Mapped[str] = mapped_column(Text, default="[]")
    source: Mapped[str] = mapped_column(String(64), default="learning_core")
    computed_at: Mapped[float] = mapped_column(
        Float, default=lambda: datetime.now(timezone.utc).timestamp())


class LearningLessonDB(Base):
    """One durable lesson in the sprint-ledger shape (step 5).

    A lesson is a proposal until governance decides: `status` is
    "proposed" at record time and only governance moves it (via
    `record_lesson_status`, which records the verdict -- it never
    performs the change the lesson proposes). `account_id` "" means
    the lesson generalises across accounts (the shared ledger); a
    per-account lesson names its account. `what_changed` stays NULL
    until the lesson is acted on or documented as "watch another
    week" (status "watching" + `review_by`).
    """

    __tablename__ = "learning_lessons"

    lesson_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    day: Mapped[str] = mapped_column(String(10), index=True)
    account_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    strategy_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    regime: Mapped[str | None] = mapped_column(String(64), nullable=True)
    statement: Mapped[str] = mapped_column(Text, default="")
    evidence_refs_json: Mapped[str] = mapped_column(Text, default="{}")
    what_changed: Mapped[str | None] = mapped_column(Text, nullable=True)
    pending_decision: Mapped[str | None] = mapped_column(Text, nullable=True)
    owner: Mapped[str] = mapped_column(String(64), default="")
    review_by: Mapped[str | None] = mapped_column(String(10), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="proposed", index=True)
    source: Mapped[str] = mapped_column(String(32), default="daily_review")
    decided_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decided_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    recorded_at: Mapped[float] = mapped_column(
        Float, default=lambda: datetime.now(timezone.utc).timestamp())

class LearningRecommendationOutcomeDB(Base):
    """One durable row per (account, strategy, day): the learning
    core's `recommendation_outcome` evidence kind (chart-alerts
    step (e), design §7/§8e).

    Settled chart-alert outcomes, chart-measured in R, aggregated
    per strategy per day: alerts settled, entered, won / lost /
    expired / indeterminate, realised R, win rate, EV in R. This
    is recommendation evidence, not money: it never enters the
    growth ledger (step 4) or the proof-of-fire counters (step 3),
    and it never promotes, demotes, revokes or clears a strategy --
    the weekly verdict reads it and governance alone decides.
    Alerts carry no regime label, so there is no regime column and
    no regime in the key; `unknown_json` always carries "regime",
    "independent_signals" and "sample_adequate" (alerts are not
    certified as independent signals, and adequacy is never claimed
    from an alert count -- same rule as the core's trip counts).
    The day is the UTC day of the outcome's `decided_at`: the day
    the outcome was measured, like round trips counted by
    `closed_at`.
    """

    __tablename__ = "learning_recommendation_outcomes"
    __table_args__ = (
        PrimaryKeyConstraint("account_id", "strategy_id", "day",
                             name="pk_learning_recommendation_outcomes"),
    )

    account_id: Mapped[str] = mapped_column(String(64))
    strategy_id: Mapped[str] = mapped_column(String(128))
    day: Mapped[str] = mapped_column(String(10))  # YYYY-MM-DD (UTC)
    venue: Mapped[str] = mapped_column(String(32), default="")
    alerts_settled: Mapped[int] = mapped_column(Integer, default=0)
    alerts_entered: Mapped[int] = mapped_column(Integer, default=0)
    won: Mapped[int] = mapped_column(Integer, default=0)
    lost: Mapped[int] = mapped_column(Integer, default=0)
    expired_open: Mapped[int] = mapped_column(Integer, default=0)
    expired_untouched: Mapped[int] = mapped_column(Integer, default=0)
    indeterminate: Mapped[int] = mapped_column(Integer, default=0)
    realised_r: Mapped[float] = mapped_column(Float, default=0.0)
    unrealised_r: Mapped[float] = mapped_column(Float, default=0.0)
    total_r: Mapped[float] = mapped_column(Float, default=0.0)
    gross_win_r: Mapped[float] = mapped_column(Float, default=0.0)
    gross_loss_r: Mapped[float] = mapped_column(Float, default=0.0)
    profit_factor_r: Mapped[float | None] = mapped_column(Float, nullable=True)
    win_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    ev_per_entered_r: Mapped[float | None] = mapped_column(Float, nullable=True)
    entry_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    symbols_json: Mapped[str] = mapped_column(Text, default="[]")
    alert_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    unknown_json: Mapped[str] = mapped_column(Text, default="[]")
    source: Mapped[str] = mapped_column(String(64), default="recommendation_outcome")
    computed_at: Mapped[float] = mapped_column(
        Float, default=lambda: datetime.now(timezone.utc).timestamp())

class ChallengeStateDB(Base):
    """Persisted challenge account states, so a HALTED account stays halted.

    An in-memory state machine is a machine that forgets. If the last thing that
    happened to an account was a halt, a restart must not hand it back a clean
    ONBOARDING and a fresh chance -- the terminal states exist precisely
    because an account that already failed does not get to retry. This is one
    row per account, not a transition log: the audit trail already records how
    it got here, and duplicating it here would be a second source of truth
    about the same fact.
    """

    __tablename__ = "challenge_states"

    account_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    state: Mapped[str] = mapped_column(String(32), default="onboarding")
    updated_at: Mapped[float] = mapped_column(
        Float, default=lambda: datetime.now(timezone.utc).timestamp())


class ChallengePolicyDB(Base):
    """Persisted challenge policy versions, so a restart forgets no terms.

    A policy held only in memory is a policy an operator has to re-type after
    every deploy, and re-typing it is how a subtly different set of numbers
    ends up governing an account that was verified against the first one. The
    whole `as_dict()` is stored rather than a column per rule: the rule set
    grows, and a schema that has to be migrated every time a provider publishes
    another term is a schema that will be wrong on the day it matters.

    Keyed by (provider, program, policy_version) with a monotonic `registered_at`
    rather than by the registry's own composite key, because `key` embeds the
    account size and server scope -- and two registrations of the same version at
    two sizes are two different policies, both of which have to come back.
    """

    __tablename__ = "challenge_policies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(128), index=True)
    program: Mapped[str] = mapped_column(String(128), index=True)
    policy_version: Mapped[str] = mapped_column(String(64))
    payload: Mapped[str] = mapped_column(Text)
    # The uniqueness below is over the payload's SHA-256, not the payload
    # itself: the document runs to kilobytes, and a PostgreSQL btree
    # index entry is capped near 2,704 bytes, so indexing the text made
    # large policies uninsertable there. The hash distinguishes exactly
    # what the text did -- same version, different document (a second
    # account size) is a second row; the identical document is the same.
    payload_hash: Mapped[str] = mapped_column(String(64), default="")
    registered_at: Mapped[float] = mapped_column(
        Float, default=lambda: datetime.now(timezone.utc).timestamp())

    __table_args__ = (
        UniqueConstraint("provider", "program", "policy_version",
                         "payload_hash",
                         name="uq_challenge_policy_version_payload_hash"),
    )


class ChallengeProgramBindingDB(Base):
    """Which tournament program an MT5 account belongs to.

    A registered policy says what a program's terms ARE. It cannot say which
    program a given login signed up for: a broker runs several programs at once
    -- a monthly one, a weekly one on its own schedule, a weekend one -- and
    every one of them arrives as an ordinary MT5 login reporting a server, a
    balance and a leverage. Nothing on the terminal names the tournament, so
    that fact has to be recorded here, against (login, server), or read off a
    deployment-wide environment variable that can only ever name one.

    The environment variable is the reason this table exists. `For Traders` has a
    catalogue of programs, and a deployment connected to more than one of their
    accounts has to decide per account which catalogue entry applies. Keyed by
    (login, server) rather than login alone because the same login number on a
    different server is a different account with different terms.

    `source` is required, not decorative: a binding is an operator's claim about
    what a login signed up for, and a claim with nothing behind it is the same
    guess this whole path refuses elsewhere.
    """

    __tablename__ = "challenge_program_bindings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_login: Mapped[str] = mapped_column(String(64), index=True)
    server: Mapped[str] = mapped_column(String(128), default="", index=True)
    provider: Mapped[str] = mapped_column(String(128), index=True)
    program: Mapped[str] = mapped_column(String(128), index=True)
    source: Mapped[str] = mapped_column(Text, default="")
    bound_at: Mapped[float] = mapped_column(
        Float, default=lambda: datetime.now(timezone.utc).timestamp())

    __table_args__ = (
        UniqueConstraint("account_login", "server",
                         name="uq_challenge_program_binding_account"),
    )


class ProductEntitlementDB(Base):
    """Persisted paid-product entitlements (�34.2/�34.20).

    A separate table, not a column on `users`, for the same reason the challenge
    state is a separate table from the challenge baseline: they are different
    facts with different lifecycles. A subscription expires on the plan's clock
    and a product expires on the charge's clock, and conflating them would mean
    one of them can silently rewrite the other. `charge_id` is stored so a
    grant can always be traced back to the payment that caused it � a row with
    no charge is a row nobody can explain, and `grant` is the only writer.
    """

    __tablename__ = "product_entitlements"

    entitlement_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    product_id: Mapped[str] = mapped_column(String(64), index=True)
    entitlement: Mapped[str] = mapped_column(String(64), default="")
    state: Mapped[str] = mapped_column(String(32), default="active", index=True)
    price_usd: Mapped[float] = mapped_column(Float, default=0.0)
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    charge_id: Mapped[str] = mapped_column(String(64), default="")
    # P1.4 Phase A (D1/D2/D5): trusted Backend event identity, "namespace:key".
    # NULL for legacy/keyless rows so the unique index permits many of them —
    # no backfill (D5). Distinct from charge_id, which stays a tracking field.
    source_event_key: Mapped[str | None] = mapped_column(
        String(128), nullable=True, default=None)
    started_at: Mapped[float] = mapped_column(Float, default=0.0)
    expires_at: Mapped[float] = mapped_column(Float, default=0.0)
    grace_until: Mapped[float] = mapped_column(Float, default=0.0)
    note: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[float] = mapped_column(
        Float, default=lambda: datetime.now(timezone.utc).timestamp())

    __table_args__ = (
        # D2 — two distinct questions: "was this event handled?" and "what does
        # this holder currently own?" NULL keys never collide with each other.
        UniqueConstraint(
            "source_event_key", name="uq_product_entitlement_source_event_key"),
        UniqueConstraint(
            "user_id", "product_id", name="uq_product_entitlement_user_product"),
    )


class AuditRecordDB(Base):
    account_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    """Persisted governance audit trail."""

    __tablename__ = "audit"

    entry_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    timestamp: Mapped[float] = mapped_column(Float, default=0.0, index=True)
    actor: Mapped[str] = mapped_column(String(128), default="")
    action: Mapped[str] = mapped_column(String(128), index=True)
    object_type: Mapped[str] = mapped_column(String(64), default="")
    # An audit row names whatever object an action touched -- ids from
    # outside this schema included -- and real rows already run to 74
    # characters. String(64) survived on SQLite, which does not enforce
    # VARCHAR lengths; PostgreSQL refused the copy outright.
    object_id: Mapped[str] = mapped_column(String(255), default="")
    # Which account the audited action concerned, when it concerned one. Nullable
    # and additive: rows written before the account registry existed have no
    # account to name, and leaving that NULL is the honest record. It is separate
    # from `object_id` because most audited objects (a policy, a promotion, a
    # veto) are identified by their own id, and overloading that column would make
    # "what was acted on" and "whose account was affected" the same field.
    account_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    details_json: Mapped[str] = mapped_column(Text, default="{}")
    success: Mapped[bool] = mapped_column(Boolean, default=True)


# ---------------------------------------------------------------------------
# JSON helpers
# ---------------------------------------------------------------------------


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def loads(text: str):
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return {}


class LiveStateSnapshotDB(Base):
    """Latest live-trading snapshot pushed by the device (Phase 1 bridge).

    One row per account. The payload is the device's own authorization +
    readiness reading, stored verbatim as JSON. The cloud never derives
    authorization from its own tables while a snapshot exists: a missing
    or stale row means "unavailable", never "unauthorized" (bundle §3.3).
    """

    __tablename__ = "live_state_snapshots"

    account_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    received_at: Mapped[float] = mapped_column(Float, default=0.0)
    source: Mapped[str] = mapped_column(String(32), default="device")
    updated_at: Mapped[float] = mapped_column(
        Float, default=lambda: datetime.now(timezone.utc).timestamp())


class MirrorLabSummaryDB(Base):
    """Latest device-pushed lab-summary snapshots (cloud mirror, design §3.1).

    Display-only: counts per stage/asset + the paper list + the registry
    hash. The cloud never governs from this table.
    """

    __tablename__ = "mirror_lab_summaries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    content_hash: Mapped[str] = mapped_column(String(64), default="")
    collected_at: Mapped[float] = mapped_column(Float, default=0.0)
    received_at: Mapped[float] = mapped_column(Float, default=0.0)
    source: Mapped[str] = mapped_column(String(32), default="device")
    published_by: Mapped[str] = mapped_column(String(64), default="")


class MirrorVenueCandlesDB(Base):
    """Latest device-pushed venue-candle windows (cloud mirror, design §3.2b).

    Display-only: one row per venue + symbol + timeframe. The cloud
    never governs from this table, and these bars are never mixed into
    the canonical plane (Twelve Data bars own the plane; venue bars
    live here only).
    """

    __tablename__ = "mirror_venue_candles"
    __table_args__ = (
        # Latest-window reads filter by stream and order by id; without
        # this index SQLite scans every retained payload, which took
        # chart reads to tens of seconds at the former 288-row retention.
        Index("ix_mirror_venue_candles_stream",
              "venue", "symbol", "timeframe", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    venue: Mapped[str] = mapped_column(String(32), default="mt5")
    symbol: Mapped[str] = mapped_column(String(16), default="")
    timeframe: Mapped[str] = mapped_column(String(8), default="")
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    content_hash: Mapped[str] = mapped_column(String(64), default="")
    collected_at: Mapped[float] = mapped_column(Float, default=0.0)
    received_at: Mapped[float] = mapped_column(Float, default=0.0)
    source: Mapped[str] = mapped_column(String(32), default="device")
    published_by: Mapped[str] = mapped_column(String(64), default="")


class MirrorAccountTripsDB(Base):
    """Latest sanitized per-account round-trips window (cloud mirror).

    Display-only: alias + opaque hashed account key + whitelisted trip
    fields for the per-trade execution table. No login/server ever
    stored; the cloud never governs from this table.
    """

    __tablename__ = "mirror_account_trips"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_key: Mapped[str] = mapped_column(String(64), default="")
    account_alias: Mapped[str] = mapped_column(String(64), default="")
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    content_hash: Mapped[str] = mapped_column(String(64), default="")
    collected_at: Mapped[float] = mapped_column(Float, default=0.0)
    received_at: Mapped[float] = mapped_column(Float, default=0.0)
    source: Mapped[str] = mapped_column(String(32), default="device")
    published_by: Mapped[str] = mapped_column(String(64), default="")


class MirrorAlertWindowDB(Base):
    """One alert's evaluation bar window (chart-alerts design §2.2).

    Display + measurement only: the window is the single source of truth
    for the alert's chart-measured outcome. One row per alert_id; the
    window is never pruned — a finished alert's window is evidence and
    stays (register retention, design §10.1). The cloud never governs
    from this table.
    """

    __tablename__ = "mirror_alert_windows"

    alert_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    venue: Mapped[str] = mapped_column(String(32), default="")
    symbol: Mapped[str] = mapped_column(String(16), default="")
    timeframe: Mapped[str] = mapped_column(String(8), default="")
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    window_start: Mapped[float] = mapped_column(Float, default=0.0)
    window_end: Mapped[float] = mapped_column(Float, default=0.0)
    content_hash: Mapped[str] = mapped_column(String(64), default="")
    collected_at: Mapped[float] = mapped_column(Float, default=0.0)
    received_at: Mapped[float] = mapped_column(Float, default=0.0)
    source: Mapped[str] = mapped_column(String(32), default="device")
    published_by: Mapped[str] = mapped_column(String(64), default="")


class MirrorAlertDB(Base):
    """One alert event in the mirror register (chart-alerts design §1/§10).

    Display only: the recommendation as issued (status ``open``), keyed
    by alert_id. The ``runner`` column records which evaluator-chain
    runner issued the alert (step 3). The record references its
    evaluation window by the same alert_id; the bars live in
    alert_id; the bars live in ``mirror_alert_windows``, never here. One
    row per alert_id, never pruned — the register is permanent (design
    §10.1). The cloud never governs from this table; the outcome job
    (step (c)) moves the status from here.
    """

    __tablename__ = "mirror_alerts"

    alert_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    venue: Mapped[str] = mapped_column(String(32), default="")
    symbol: Mapped[str] = mapped_column(String(16), default="")
    timeframe: Mapped[str] = mapped_column(String(8), default="")
    status: Mapped[str] = mapped_column(String(32), default="open")
    account: Mapped[str] = mapped_column(String(64), default="")
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    content_hash: Mapped[str] = mapped_column(String(64), default="")
    collected_at: Mapped[float] = mapped_column(Float, default=0.0)
    received_at: Mapped[float] = mapped_column(Float, default=0.0)
    source: Mapped[str] = mapped_column(String(32), default="device")
    # Step 3: the runner that issued the alert (the event's `source`,
    # e.g. "evaluator-chain:fundednext"). The `source` column above
    # is the envelope provenance ("device"), not the runner.
    runner: Mapped[str] = mapped_column(String(64), default="")
    published_by: Mapped[str] = mapped_column(String(64), default="")


class LiveGrantRequestDB(Base):
    """Deferred live-authorization request (bundle §5.3).

    The site records the request; the device polls for pending rows,
    verifies MT5 identity through the existing probe + grant path, and
    resolves the row (granted/refused + reason). A grant never completes
    without the device probe. ``kind`` is "grant" or "revoke": a revoke
    request goes through the same device-owned path, so the site can
    never claim a revocation the device did not perform.
    """

    __tablename__ = "live_grant_requests"

    request_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(String(64), index=True)
    owner_user_id: Mapped[str] = mapped_column(String(64), default="")
    kind: Mapped[str] = mapped_column(String(16), default="grant")
    # Venue identity (MT5 login + server) attached by the cloud from its
    # own accounts table when the request is recorded. Device and cloud
    # use different account_id namespaces for the same account, so the
    # device resolves its own account by this identity, never by the
    # cloud account_id. The cloud owner_user_id stays for audit only.
    venue_login: Mapped[str] = mapped_column(String(64), default="")
    venue_server: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    requested_at: Mapped[float] = mapped_column(Float, default=0.0)
    resolved_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    resolved_by: Mapped[str] = mapped_column(String(64), default="")


class Mt5LinkSyncRequestDB(Base):
    """Cloud -> device MT5 link-sync queue row (entry unification step 5).

    A link made on the cloud site lands ``stored_unverified`` (no
    terminal there) and enters this explicit device queue. The device
    polls on the grant-sync cadence, probe-verifies the credential,
    enrols it in the device vault through the unified entry, creates
    the Host managed-list entry, and reports back: ``verified``,
    ``refused`` (named reason, shown to the user), or deferred (the
    row stays ``pending`` with the attempt recorded). On a terminal
    outcome the cloud erases its copy of the credential -- the device
    vault is the only home, the cloud is a transit channel, never a
    secret store (design §8/§11).

    The password itself is NEVER a column here: it lives only in the
    cloud secrets vault until the device confirms, and travels only
    in the device-authenticated pending response over the bridge.
    ``owner_email`` is the cross-deployment owner key: cloud and
    device user ids are different namespaces, so the device resolves
    its own user by email (or by the existing device account's owner)
    and never trusts the cloud owner id as a device identity.
    """

    __tablename__ = "mt5_link_sync_requests"

    request_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(String(64), index=True)
    owner_user_id: Mapped[str] = mapped_column(String(64), default="")
    owner_email: Mapped[str] = mapped_column(String(255), default="")
    venue_login: Mapped[str] = mapped_column(String(64), default="")
    venue_server: Mapped[str] = mapped_column(String(128), default="")
    account_type: Mapped[str] = mapped_column(String(32), default="")
    program: Mapped[str] = mapped_column(String(128), default="")
    provider: Mapped[str] = mapped_column(String(128), default="")
    plan: Mapped[str] = mapped_column(String(32), default="")
    effective_from: Mapped[str] = mapped_column(String(64), default="")
    effective_until: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(
        String(16), default="pending", index=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    device_account_id: Mapped[str] = mapped_column(String(64), default="")
    credential_erased: Mapped[bool] = mapped_column(
        Boolean, default=False)
    requested_at: Mapped[float] = mapped_column(Float, default=0.0)
    resolved_at: Mapped[float | None] = mapped_column(
        Float, nullable=True)
    resolved_by: Mapped[str] = mapped_column(String(64), default="")


class EvaluatorRunDB(Base):
    """One durable row per evaluator-chain run -- the recorded
    loop turn that produced (or refused) recommendations.

    Integration-design step 10 (design §2/§3.3/§5/§6, joint م3):
    the evaluator turns cleared strategies + venue bars into
    recommendations. Every run writes one row, recommendations
    or not, so the loop can answer "what did the evaluator see,
    what did it refuse, and why?" -- the question the Dec 7
    manual XAUUSD trade (no cleared strategy, no evaluator in
    the loop, -$1,611) could never answer. `run_id` is a uuid;
    a re-run is a new row, never an overwrite, because a re-run
    is a second event. The per-strategy verdicts live in
    `evaluated_json` (one row per cleared entry: signal, refusal
    code, or recommendation key) and the issued recommendations
    live in `evaluator_recommendations`, keyed by `alert_id`.
    """

    __tablename__ = "evaluator_runs"
    __table_args__ = (
        PrimaryKeyConstraint("run_id", name="pk_evaluator_runs"),
    )

    run_id: Mapped[str] = mapped_column(String(64))
    account_id: Mapped[str] = mapped_column(String(64))
    profile_name: Mapped[str] = mapped_column(String(128))
    venue: Mapped[str] = mapped_column(String(64))
    server: Mapped[str] = mapped_column(String(128))
    mode: Mapped[str] = mapped_column(String(16))  # advisory / auto
    verdict: Mapped[str] = mapped_column(
        String(16))  # completed / auto / global_refusal
    cleared_seen: Mapped[int] = mapped_column(Integer, default=0)
    recommendations_count: Mapped[int] = mapped_column(
        Integer, default=0)
    evaluated_count: Mapped[int] = mapped_column(Integer, default=0)
    global_refusal: Mapped[str | None] = mapped_column(
        String(512), nullable=True)
    global_refusal_code: Mapped[str | None] = mapped_column(
        String(64), nullable=True)
    notes_json: Mapped[str] = mapped_column(Text, default="[]")
    evaluated_json: Mapped[str] = mapped_column(Text, default="[]")
    alert_events_json: Mapped[str] = mapped_column(Text, default="[]")
    generated_at: Mapped[float] = mapped_column(Float, default=0.0)
    source: Mapped[str] = mapped_column(
        String(64), default="evaluator_chain")


class EvaluatorRecommendationDB(Base):
    """One durable row per issued recommendation -- the alert
    itself, keyed by its `alert_id`.

    Integration-design step 10 (design §2/§3.3/§6 + chart-alerts
    design §10): the recommendation is the chart alert's
    identity. `alert_id` is the primary key: a re-issue of the
    same alert (same strategy, direction, entry bar) is the same
    recommendation, so it merges into the same row and the run
    link moves to the latest run that issued it. The full trade
    data lives in the row itself (entry range, SL/TP, lots, risk,
    commission, net EV, reason, invalidation, bar window) so the
    step-8 check, the chart layer, and the outcome job never need
    a later re-derivation. The outcome (won/lost/expired/
    indeterminate) is measured from the chart by step (c), not
    stored here.
    """

    __tablename__ = "evaluator_recommendations"
    __table_args__ = (
        PrimaryKeyConstraint(
            "alert_id", name="pk_evaluator_recommendations"),
    )

    alert_id: Mapped[str] = mapped_column(String(128))
    run_id: Mapped[str] = mapped_column(String(64))
    account_id: Mapped[str] = mapped_column(String(64))
    venue: Mapped[str] = mapped_column(String(64))
    server: Mapped[str] = mapped_column(String(128))
    strategy_id: Mapped[str] = mapped_column(String(128))
    symbol: Mapped[str] = mapped_column(String(32))
    direction: Mapped[str] = mapped_column(String(16))
    entry: Mapped[float] = mapped_column(Float)
    entry_range_json: Mapped[str] = mapped_column(Text, default="[]")
    entry_bar_time: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[str] = mapped_column(String(64))
    stop_loss: Mapped[float] = mapped_column(Float)
    sl_distance: Mapped[float] = mapped_column(Float)
    sl_distance_usd_per_lot: Mapped[float] = mapped_column(Float)
    risk_usd: Mapped[float] = mapped_column(Float)
    risk_pct_equity: Mapped[float] = mapped_column(Float)
    take_profit_1: Mapped[float | None] = mapped_column(
        Float, nullable=True)
    take_profit_2: Mapped[float | None] = mapped_column(
        Float, nullable=True)
    lots: Mapped[float] = mapped_column(Float)
    volume_min: Mapped[float] = mapped_column(Float)
    volume_max: Mapped[float] = mapped_column(Float)
    volume_step: Mapped[float] = mapped_column(Float)
    competition_max_lots: Mapped[float | None] = mapped_column(
        Float, nullable=True)
    commission_usd: Mapped[float] = mapped_column(Float)
    net_ev_usd: Mapped[float] = mapped_column(Float)
    reason_json: Mapped[str] = mapped_column(Text, default="{}")
    invalidation: Mapped[str | None] = mapped_column(
        String(512), nullable=True)
    condition: Mapped[str | None] = mapped_column(
        Text, nullable=True)
    issued_at: Mapped[str] = mapped_column(String(64))
    bar_window_ref_json: Mapped[str] = mapped_column(
        Text, default="{}")
    source: Mapped[str] = mapped_column(
        String(64), default="evaluator_chain")


class UtilityCreditEntryDB(Base):
    """One leg of a double-entry utility-credit transaction.

    Internal-economy design (adopted 2026-12-16): utility credits are
    a prepaid service balance inside the platform -- non-transferable,
    not redeemable for cash, no market price, no yield. Every movement
    is a transaction of exactly two legs (one debit, one credit, equal
    integer amounts) with a named reason, so the deferred service
    liability is auditable the way the execution truth chain is.

    ``account_key`` is ``user:<user_id>:granted`` for a user's granted
    balance or a ``system:*`` contra account (deferred service
    revenue, promotional expense, service consumption, expiry
    release). There is deliberately no purchased bucket yet: sale is
    a later gated phase, and no column here prices a credit in money.
    ``lot_id`` ties consumption/expiry legs back to the grant lot they
    drew from (FIFO by expiry); ``idempotency_key`` is unique and set
    on one leg only, so a retried posting is the same transaction.
    """

    __tablename__ = "utility_credit_entries"

    entry_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    transaction_id: Mapped[str] = mapped_column(
        String(64), index=True)
    account_key: Mapped[str] = mapped_column(String(160), index=True)
    user_id: Mapped[str] = mapped_column(
        String(64), default="", index=True)
    direction: Mapped[str] = mapped_column(String(8))  # debit/credit
    amount_credits: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(64), index=True)
    bucket: Mapped[str] = mapped_column(String(16), default="granted")
    lot_id: Mapped[str] = mapped_column(String(64), default="")
    expires_at: Mapped[float | None] = mapped_column(
        Float, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True)
    actor: Mapped[str] = mapped_column(String(64), default="")
    reference: Mapped[str] = mapped_column(Text, default="")
    allocations_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[float] = mapped_column(Float, default=0.0)


class ExecutionScorecardDB(Base):
    """One per-execution scorecard (per-execution learning, phase 1).

    Design adopted 2026-12-16: every settled trade is evaluated at
    execution over the seven truth-chain stages with named verdicts,
    instead of waiting for the weekly cycle to discover an error.
    This table is the evaluation register only -- it reads the truth
    chain and writes here, never the strategy registry, and nothing
    in it can change a parameter, a stage, a clearance, or a risk
    limit (learning proposes, governance alone decides; alerts are
    visibility only). Cards are per account and totals are never
    combined; ``mode`` records December monitor-only protection.
    Unique per (account_id, trade_ref): a re-derivation is the same
    card, not a second verdict on the same trade.
    """

    __tablename__ = "execution_scorecards"

    scorecard_id: Mapped[str] = mapped_column(
        String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(
        String(64), index=True)
    trade_ref: Mapped[str] = mapped_column(String(255), index=True)
    strategy_id: Mapped[str] = mapped_column(
        String(128), default="", index=True)
    symbol: Mapped[str] = mapped_column(String(64), default="")
    mode: Mapped[str] = mapped_column(
        String(32), default="monitor_only")
    stages_json: Mapped[str] = mapped_column(Text, default="{}")
    alerts_json: Mapped[str] = mapped_column(Text, default="[]")
    deviations_json: Mapped[str] = mapped_column(Text, default="[]")
    unmeasurable_json: Mapped[str] = mapped_column(
        Text, default="[]")
    created_at: Mapped[float] = mapped_column(Float, default=0.0)

    __table_args__ = (
        UniqueConstraint(
            "account_id", "trade_ref",
            name="uq_execution_scorecard_account_trade",
        ),
    )


class AgenticMessageDB(Base):
    """One documented shadow message/task (Agentic AI, shadow phase).

    Design adopted 2026-12-16: six teams with written bounded
    authority communicate through an audited log, never free chat.
    This table is the shadow audit register only -- it observes and
    records, trades nothing, governs nothing (the cloud never
    governs), and no row can grant consent, open a clearance,
    promote a strategy, raise a risk limit, publish, or promise a
    return; a decision is the owner's tap and is never self-recorded
    here. One account per message, totals never combined; ``mode``
    records December monitor-only protection. Unique per
    (team_id, message_ref) when a ref is supplied: a re-record is
    the same message, not a second voice.
    """

    __tablename__ = "agentic_messages"

    message_id: Mapped[str] = mapped_column(
        String(64), primary_key=True)
    message_ref: Mapped[str] = mapped_column(
        String(255), default="", index=True)
    team_id: Mapped[str] = mapped_column(String(32), index=True)
    kind: Mapped[str] = mapped_column(String(32), index=True)
    status: Mapped[str] = mapped_column(
        String(32), default="proposed", index=True)
    goal: Mapped[str] = mapped_column(String(255), default="")
    account_id: Mapped[str] = mapped_column(
        String(64), default="", index=True)
    evidence_ref: Mapped[str] = mapped_column(String(255))
    requested_action: Mapped[str] = mapped_column(
        String(64), default="")
    summary: Mapped[str] = mapped_column(Text, default="")
    mode: Mapped[str] = mapped_column(String(32), default="shadow")
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[float] = mapped_column(Float, default=0.0)

    __table_args__ = (
        UniqueConstraint(
            "team_id", "message_ref",
            name="uq_agentic_message_team_ref",
        ),
    )


class GenerationProposalDB(Base):
    """One evidence-triggered generation proposal (design phase 4).

    Design adopted 2026-12-16: per-execution scorecards trigger
    generation by pre-registered evidence threshold, not by the
    Sunday cycle alone (which remains the audit). This table is a
    proposal register only -- a row runs no lab cycle, writes no
    registry entry, promotes nothing, opens no clearance, and
    changes no risk limit; governance decides whether generation
    runs, and its output still passes validation, live-stream
    simulation, and a governance decision. One account per
    proposal, totals never combined; December accounts are
    monitor-only and never appear here. Unique per evidence key:
    the same evidence re-evaluated is the same proposal.
    """

    __tablename__ = "generation_proposals"

    proposal_id: Mapped[str] = mapped_column(
        String(64), primary_key=True)
    evidence_key: Mapped[str] = mapped_column(
        String(64), unique=True, index=True)
    family_key: Mapped[str] = mapped_column(
        String(255), index=True)
    account_id: Mapped[str] = mapped_column(
        String(64), index=True)
    strategy_id: Mapped[str] = mapped_column(
        String(128), default="", index=True)
    symbol: Mapped[str] = mapped_column(String(64), default="")
    triggers_json: Mapped[str] = mapped_column(Text, default="[]")
    evidence_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(
        String(32), default="proposed", index=True)
    compute_cap_variants: Mapped[int] = mapped_column(
        Integer, default=40)
    created_at: Mapped[float] = mapped_column(Float, default=0.0)


class EdgeBreadthSimulationProposalDB(Base):
    """One persisted edge-breadth simulation proposal.

    Wiring adopted 2026-12-16: parallel breadth cells measured
    by the real lab cycle (M15/H1, net of costs) that meet the
    pre-registered floor persist here as proposals for the
    live-stream simulation gate -- propose-only. A row promotes
    nothing, opens no clearance, and changes no risk limit; the
    simulation gate is unchanged and mandatory, then governance
    decides. December-protected symbols never appear here.
    Unique per evidence key: the same cell evidence re-measured
    is the same proposal. Ships behind TRADERAIG_EDGE_BREADTH
    (default off, no activation).
    """

    __tablename__ = "edge_breadth_simulation_proposals"

    proposal_id: Mapped[str] = mapped_column(
        String(64), primary_key=True)
    evidence_key: Mapped[str] = mapped_column(
        String(64), unique=True, index=True)
    cell_id: Mapped[str] = mapped_column(
        String(255), index=True)
    family: Mapped[str] = mapped_column(String(128), default="")
    symbol: Mapped[str] = mapped_column(
        String(64), default="", index=True)
    timeframe: Mapped[str] = mapped_column(
        String(16), default="")
    strategy_id: Mapped[str] = mapped_column(
        String(128), default="", index=True)
    trades: Mapped[int] = mapped_column(Integer, default=0)
    ev_r: Mapped[float] = mapped_column(Float, default=0.0)
    pf: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(
        String(32), default="proposed_for_simulation", index=True)
    next_gate: Mapped[str] = mapped_column(
        String(64), default="live_stream_simulation")
    evidence_json: Mapped[str] = mapped_column(
        Text, default="{}")
    created_at: Mapped[float] = mapped_column(Float, default=0.0)


class DeviceOwnerDB(Base):
    """One provisioned device owner (device identity provisioning).

    Design adopted 2026-12-16: identity is defined in the cloud and
    provisioned on the device by an explicit, measured step before
    linking; governance stays on the device. This row is an owner
    *definition* only -- cloud identity id, alias, plan snapshot,
    the standing risk template (1%/3%/10%, never looser) and the
    cloud-declared account cap. It deliberately carries NO
    credential, NO live consent, NO clearance and NO worker state:
    those live in the device vault, the per-account clearance
    file, the per-account consent register and the Host managed
    list. A provisioned owner starts monitoring-only; every
    account still passes its own gates. ``generation`` counts
    explicit re-provisionings after a revocation (a new request
    with new consent, audit-linked, never a silent revival).
    """

    __tablename__ = "device_owners"

    owner_id: Mapped[str] = mapped_column(
        String(64), primary_key=True)
    cloud_identity_id: Mapped[str] = mapped_column(
        String(128), unique=True, index=True)
    alias: Mapped[str] = mapped_column(String(128), default="")
    plan: Mapped[str] = mapped_column(String(32), default="")
    plan_status: Mapped[str] = mapped_column(
        String(32), default="")
    risk_template_json: Mapped[str] = mapped_column(
        Text, default="{}")
    # Cloud-declared cap; NULL = unmeasured, named at link time,
    # never invented on the device.
    account_cap: Mapped[int | None] = mapped_column(
        Integer, nullable=True)
    state: Mapped[str] = mapped_column(
        String(32), default="provisioned", index=True)
    generation: Mapped[int] = mapped_column(Integer, default=1)
    consent_ref: Mapped[str] = mapped_column(
        String(128), default="")
    invite_ref: Mapped[str] = mapped_column(
        String(128), default="")
    last_sync_ref: Mapped[str] = mapped_column(
        String(128), default="")
    last_sync_at: Mapped[float] = mapped_column(
        Float, default=0.0)
    created_at: Mapped[float] = mapped_column(Float, default=0.0)
    updated_at: Mapped[float] = mapped_column(Float, default=0.0)


class DeviceIdentitySyncRequestDB(Base):
    """One cloud -> device identity-provisioning queue row.

    The explicit provisioning step (design §2 option 3): invite
    accepted + confirmed cloud identity + active plan + separate
    provisioning consent enqueue a request; the device applies it
    on the sync cadence and reports applied / refused (named) /
    deferred (named, stays pending). Kinds: ``provision``,
    ``plan_update``, ``suspend``, ``revoke``. There is deliberately
    NO credential column and no live-consent or clearance field:
    provisioning transfers an owner definition, never a secret or
    an authorisation. ``request_id`` is the idempotency reference:
    a re-delivered request is the same request, never a second
    owner.
    """

    __tablename__ = "device_identity_sync_requests"

    request_id: Mapped[str] = mapped_column(
        String(128), primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), index=True)
    cloud_identity_id: Mapped[str] = mapped_column(
        String(128), index=True)
    alias: Mapped[str] = mapped_column(String(128), default="")
    plan: Mapped[str] = mapped_column(String(32), default="")
    plan_status: Mapped[str] = mapped_column(
        String(32), default="")
    account_cap: Mapped[int | None] = mapped_column(
        Integer, nullable=True)
    consent_given: Mapped[bool] = mapped_column(
        Boolean, default=False)
    consent_ref: Mapped[str] = mapped_column(
        String(128), default="")
    identity_confirmed: Mapped[bool] = mapped_column(
        Boolean, default=False)
    invite_ref: Mapped[str] = mapped_column(
        String(128), default="")
    accounts_detached: Mapped[bool] = mapped_column(
        Boolean, default=False)
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(
        String(16), default="pending", index=True)
    outcome_code: Mapped[str] = mapped_column(
        String(64), default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    requested_at: Mapped[float] = mapped_column(
        Float, default=0.0)
    resolved_at: Mapped[float | None] = mapped_column(
        Float, nullable=True)


class DeviceIdentityAuditDB(Base):
    """One audited identity-provisioning transition (design §7).

    Every request / applied / refused / deferred / plan update /
    suspend / revoke is recorded with its reference and named
    outcome -- cloud identity id and alias only, never an email
    and never a credential. The audit survives revocation.
    """

    __tablename__ = "device_identity_audit"

    audit_id: Mapped[str] = mapped_column(
        String(64), primary_key=True)
    cloud_identity_id: Mapped[str] = mapped_column(
        String(128), index=True)
    owner_id: Mapped[str] = mapped_column(
        String(64), default="", index=True)
    event: Mapped[str] = mapped_column(String(48), index=True)
    outcome_code: Mapped[str] = mapped_column(
        String(64), default="")
    request_ref: Mapped[str] = mapped_column(
        String(128), default="", index=True)
    detail_json: Mapped[str] = mapped_column(
        Text, default="{}")
    created_at: Mapped[float] = mapped_column(Float, default=0.0)


class GovernanceDecisionDB(Base):
    """One recorded governance decision on one proposal (2026-12-18).

    The approval board is a decision register only: a row records
    that governance approved / rejected / deferred a named proposal
    with a written reason, the gate state and the evidence snapshot
    seen at decision time. Recording an approval promotes nothing,
    opens no clearance, grants no live consent and executes
    nothing -- promotion, clearance, consent and execution each
    remain their own separate governed step. Approval is only
    recordable when the proposal's mandatory live-stream
    simulation gate evidence has passed; reject/defer are always
    recordable. Rows are append-only audit: a later decision on
    the same proposal supersedes the earlier one by time, never
    by rewriting it.
    """

    __tablename__ = "governance_decisions"

    decision_id: Mapped[str] = mapped_column(
        String(64), primary_key=True)
    proposal_source: Mapped[str] = mapped_column(
        String(48), index=True)
    proposal_id: Mapped[str] = mapped_column(
        String(64), index=True)
    decision: Mapped[str] = mapped_column(
        String(16), index=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    decided_by: Mapped[str] = mapped_column(
        String(128), default="")
    gate_state: Mapped[str] = mapped_column(
        String(48), default="")
    evidence_json: Mapped[str] = mapped_column(
        Text, default="{}")
    created_at: Mapped[float] = mapped_column(Float, default=0.0)


class ExecutionTelemetryRecordDB(Base):
    """One sanitized execution-telemetry measurement (2026-12-18).

    Prepared behind TRADERAIG_EXECUTION_TELEMETRY (default off).
    The store accepts only the sanitized export shape: account
    alias plus opaque canonical-identity and attempt hashes. It
    deliberately has no account_id, login, server, credential or
    venue-reference column, so the operator surface cannot leak
    what was never stored. Rows are immutable measurement records:
    re-recording the same attempt with the same payload is the
    same row, while a conflicting payload is refused by name and
    never overwrites the first measurement. Totals are read per
    account and never combined. A row changes no execution,
    risk, clearance, consent or strategy state.
    """

    __tablename__ = "execution_telemetry_records"

    record_id: Mapped[str] = mapped_column(
        String(64), primary_key=True)
    account_key: Mapped[str] = mapped_column(
        String(64), index=True)
    account_alias: Mapped[str] = mapped_column(
        String(64), index=True)
    attempt_ref: Mapped[str] = mapped_column(
        String(64), index=True)
    venue: Mapped[str] = mapped_column(String(32), index=True)
    symbol: Mapped[str] = mapped_column(String(64), index=True)
    side: Mapped[str] = mapped_column(String(8))
    strategy_id: Mapped[str] = mapped_column(
        String(128), default="", index=True)
    metrics_json: Mapped[str] = mapped_column(
        Text, default="{}")
    unmeasurable_json: Mapped[str] = mapped_column(
        Text, default="[]")
    payload_json: Mapped[str] = mapped_column(
        Text, default="{}")
    recorded_at: Mapped[float] = mapped_column(
        Float, default=0.0, index=True)

    __table_args__ = (
        UniqueConstraint(
            "account_key", "attempt_ref",
            name="uq_execution_telemetry_account_attempt",
        ),
    )


class ExecutionTelemetryPendingDB(Base):
    """One pending telemetry stamp bundle awaiting the Truth Chain.

    Internal device queue only (2026-12-19): unlike the sanitized
    measurement table above, a pending bundle carries the local
    join keys (account_id, order_id, candidate_id, venue ref) the
    writer needs, so it must never reach the cloud mirror or an
    operator surface. Bounded per account with a deferred-attempt
    cap in operations.execution_telemetry_pending; a row changes
    no execution, risk, clearance, consent or strategy state.
    """

    __tablename__ = "execution_telemetry_pending"

    pending_id: Mapped[str] = mapped_column(
        String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(
        String(128), index=True)
    order_id: Mapped[str] = mapped_column(
        String(128), index=True)
    bundle_json: Mapped[str] = mapped_column(Text, default="{}")
    terminal_reason: Mapped[str] = mapped_column(
        String(256), default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_code: Mapped[str] = mapped_column(
        String(128), default="")
    created_at: Mapped[float] = mapped_column(
        Float, default=0.0, index=True)
    updated_at: Mapped[float] = mapped_column(Float, default=0.0)

    __table_args__ = (
        UniqueConstraint(
            "account_id", "order_id",
            name="uq_execution_telemetry_pending_account_order",
        ),
    )
