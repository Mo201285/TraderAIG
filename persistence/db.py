"""Persistence layer: SQLAlchemy engine/session management.

Uses SQLite by default for zero-dependency local development and testing;
switches to PostgreSQL automatically when POSTGRES_* env vars are set.
All business logic goes through repositories, never raw sessions.
"""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Generator

from sqlalchemy import Connection, create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


def _engine_url() -> str:
    host = os.getenv("POSTGRES_HOST")
    if host:
        user = os.getenv("POSTGRES_USER", "traderaig")
        password = os.getenv("POSTGRES_PASSWORD", "")
        name = os.getenv("POSTGRES_DB", "traderaig")
        port = os.getenv("POSTGRES_PORT", "5432")
        return (f"postgresql+psycopg://{user}:{password}@{host}:{port}/{name}"
                f"?connect_timeout=5")

    # An explicit SQLite file, if one was named.
    #
    # Honoured *before* the `.data` default rather than after it, because the
    # default is the live backend's own database on this host. A knob that is
    # set but ignored is worse than an absent one: a test harness that sets
    # `TRADERAIG_DB_PATH` to a temp file and is silently ignored will write its
    # rows into the running system's tables, and every assertion it makes about
    # isolation is measuring nothing.
    explicit = os.getenv("TRADERAIG_DB_PATH")
    if explicit:
        path = Path(explicit)
        path.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{path}"

    # SQLite fallback for local dev / tests (kept in project data dir).
    data_dir = Path(__file__).resolve().parent.parent / ".data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{data_dir / 'traderaig.db'}"


engine = create_engine(
    _engine_url(),
    poolclass=None if _engine_url().startswith("sqlite") else None,
    connect_args={"check_same_thread": False} if _engine_url().startswith("sqlite") else {},
)


if (engine.url.get_backend_name() == "sqlite"
        and engine.url.database not in (None, "", ":memory:")):

    @event.listens_for(engine, "connect")
    def _sqlite_connection_pragmas(dbapi_connection, connection_record):
        """WAL plus a busy timeout on every file-backed connection.

        The rollback journal is single-writer *and* writer-blocks-readers: one
        commit waiting for a reader to drain leaves every new reader unable to
        take a SHARED lock, so reads fail with `database is locked` too. That
        was not theoretical -- the learning ledger dropped 66 experience rows
        in 26 minutes on the live desk, each `SELECT ... WHERE record_id = ?`
        giving up after the default five-second wait.

        WAL lets readers run against the last committed snapshot while one
        writer commits, which is exactly the shape of this workload (three
        engines writing experiences and audits, the API reading throughout).
        The timeout is explicit rather than inherited from pysqlite's default
        so the wait is visible here, next to the mode that makes it useful.

        `operations/dr.py` checkpoints the WAL before it byte-copies `.data`,
        because a copy of the main file alone is a database missing its most
        recent commits.
        """
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=5000")
        finally:
            cursor.close()

# SQLite in-memory pooling for tests.
_test_engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def init_db() -> None:
    """Create all tables (call once at startup)."""
    ensure_schema()


_schema_ready = False
_schema_lock = threading.Lock()


def _is_sqlite_engine() -> bool:
    return engine.url.get_backend_name() == "sqlite"


def _required_schema() -> dict[str, dict[str, str]]:
    """Columns this build needs that an older database may lack, and the DDL
    type to add them as.

    Was a `set[str]` with one hard-coded `ALTER` for `experiences`; it is now
    column -> type so adding a column is one line instead of a special case.
    `experiences.metadata_json` keeps its original default, because a data
    migration and a schema migration are different jobs.
    """
    return {
        "experiences": {"metadata_json": "TEXT DEFAULT '{}'", "owner_user_id": "TEXT"},
        "challenge_policies": {"payload_hash": "VARCHAR(64) DEFAULT ''"},
        "users": {"password_hash": "TEXT", "password_set_at": "FLOAT",
                  "banned_at": "FLOAT", "banned_reason": "TEXT",
                  "pre_ban_status": "VARCHAR(32)"},
        # Per-account risk overrides; an empty object means the account inherits
        # its owner's policy. Additive so existing account ownership is intact.
        "accounts": {
            "risk_policy_json": "TEXT DEFAULT '{}'",
            "trading_windows_json": "TEXT DEFAULT '{}'",
            "provider_product_type": "TEXT DEFAULT ''",
            "tournament_template_id": "TEXT DEFAULT ''",
            "live_authorization_json": "TEXT DEFAULT '{}'",
            "verification_json": "TEXT DEFAULT '{}'",
        },
        # The trailing high-water mark. Nullable so the ALTER is additive and no
        # existing row is rewritten: a row written before trailing existed has
        # no peak, and inventing one here would be a fabricated limit wearing a
        # column name.
        "challenge_baselines": {"equity_peak": "FLOAT"},
        # Account-scoped audit trail. Nullable and additive so existing rows are
        # untouched; a row written before accounts existed has no account to name,
        # and inventing one from `object_type` would attribute a historical
        # decision to a login it never touched.
        "audit": {"account_id": "TEXT"},
        # Partner attribution (S9 ecosystem). Additive and nullable: evidence or
        # a source written before partners existed has no partner to name, and
        # inventing one would attribute external matter to a provider that never
        # supplied it -- an unattributed row stays unattributed.
        "source_registry": {"partner_id": "TEXT"},
        "evidence_items": {"partner_id": "TEXT", "market_data_json": "TEXT"},
        # Research queue market context (FX/crypto). Existing generic research
        # items have no such classification; leave those fields empty rather than
        # infer an asset class or timeframe from their free-text problem.
        "research_queue_items": {
            "market_type": "TEXT DEFAULT ''",
            "candidate_type": "TEXT DEFAULT ''",
            "symbol": "TEXT DEFAULT ''",
            "timeframe": "TEXT DEFAULT ''",
            "origin_ref": "TEXT",
        },
        # The referral reward contract: the commercial product a referral
        # program pays out in, added to the ExternalProviderRecord model
        # without a migration entry, so databases created before it existed
        # never gained the column on their old external_providers table (a
        # fresh CREATE still has it). Additive and nullable; a provider
        # registered before the contract existed has no product to name, and
        # inventing one would fabricate a commercial term.
        "external_providers": {"referral_reward_product": "TEXT",
                               # The provider's public tracking coordinates (G4):
                               # the affiliate code a referral link is built from
                               # and the URL it resolves against. Additive and
                               # nullable -- a provider registered before these
                               # were recorded has neither, and inventing a code
                               # would fabricate a commercial identifier. These
                               # are public marketing facts; the webhook signing
                               # secret lives in the vault, never here (28.18).
                               "affiliate_code": "TEXT",
                               "tracking_url": "TEXT"},
        # P1.4 Phase B: event identity is nullable for historical entitlements;
        # old rows are not assigned a fabricated source event.
        "product_entitlements": {"source_event_key": "VARCHAR(128)"},
        # The engine process serving a connection (Phase F5): pid, port and an
        # instance label, so the AccountSupervisor can reconcile an orphan after
        # a restart. Additive and nullable -- a connection declared before any
        # engine ran has no process to name, and a fresh CREATE still has them.
        "account_connections": {"pid": "INTEGER", "port": "INTEGER",
                                "instance": "TEXT"},
        # Close-reason raw code + clock provenance (2026-12-23 fix for
        # the inverted ENUM_DEAL_REASON map and silent offset fallback).
        # Additive and nullable: pre-fix rows keep NULL raw/provenance,
        # which is exactly how readers tell the inverted-label era
        # from the correct one. PostgreSQL deployments need these as
        # explicit ALTERs before restart (the drift assert below
        # refuses to guess); SQLite patches itself.
        "deals": {"close_reason_raw": "INTEGER",
                  "venue_time_raw": "FLOAT",
                  "executed_at_clock_source": "VARCHAR(64)",
                  "server_utc_offset_seconds": "FLOAT",
                  "offset_source": "VARCHAR(64)"},
        "positions": {"venue_open_time_raw": "FLOAT",
                      "opened_at_clock_source": "VARCHAR(64)",
                      "server_utc_offset_seconds": "FLOAT",
                      "offset_source": "VARCHAR(64)"},
        # Phase 4 tenant isolation: risk_vetoes is partitioned by the state
        # that recorded the veto ("" = default/operator state). Nullable +
        # DEFAULT '' so the ALTER is additive and no existing row is
        # rewritten; rows written before the partition read back as "".
        # Complete veto rows (veto-row fix, 2026-12-07): strategy, account,
        # symbol, signal, reason code, proposed size, guard values. All
        # nullable/additive: pre-fix rows stay unattributed rather than
        # gaining a fabricated strategy or account.
        "risk_vetoes": {
            "owner_user_id": "VARCHAR(64) DEFAULT ''",
            "strategy_id": "VARCHAR(128)",
            "strategy_stage": "VARCHAR(32)",
            "account_id": "VARCHAR(64)",
            "symbol": "VARCHAR(32)",
            "thesis_id": "VARCHAR(64)",
            "reason_code": "VARCHAR(64)",
            "proposed_size": "FLOAT",
            "guard_values_json": "TEXT DEFAULT '{}'",
        },
    }


def _assert_product_entitlement_data_unique(conn: Connection) -> None:
    """Refuse entitlement ALTER/INDEX DDL if existing rows conflict."""
    table = "product_entitlements"
    inspector = inspect(conn)
    if not inspector.has_table(table):
        return
    columns_present = {
        column["name"] for column in inspector.get_columns(table)
    }
    definitions = (
        ("uq_product_entitlement_source_event_key", ("source_event_key",),
         "source_event_key IS NOT NULL"),
        ("uq_product_entitlement_user_product", ("user_id", "product_id"),
         "user_id IS NOT NULL AND product_id IS NOT NULL"),
    )
    for name, columns, where in definitions:
        if not set(columns) <= columns_present:
            continue
        grouped_columns = ", ".join(columns)
        duplicate = conn.execute(text(
            f"SELECT 1 FROM {table} WHERE {where} "
            f"GROUP BY {grouped_columns} HAVING COUNT(*) > 1 LIMIT 1"
        )).first()
        if duplicate:
            raise RuntimeError(
                f"cannot create {name}: duplicate product entitlement rows exist")


def _patch_sqlite_schema() -> None:
    """Additive, non-destructive: SQLite cannot ADD COLUMN with a NOT NULL
    constraint or a default that backfills a non-constant, and every column
    added here is nullable, so no data is rewritten and no row is lost."""
    inspector = inspect(engine)
    with engine.begin() as conn:
        _assert_product_entitlement_data_unique(conn)
        for table_name, required_columns in _required_schema().items():
            if not inspector.has_table(table_name):
                continue
            existing = {col["name"] for col in inspector.get_columns(table_name)}
            for column, ddl_type in required_columns.items():
                if column in existing:
                    continue
                conn.execute(text(
                    f"ALTER TABLE {table_name} ADD COLUMN {column} {ddl_type}"))
                print(f"schema: added {table_name}.{column}")
        if inspector.has_table("challenge_policies"):
            # Backfill the payload fingerprint for rows written before
            # the column existed, so the uniqueness constraint that is
            # expressed over the hash sees the same identities the old
            # payload-text constraint saw.
            import hashlib as _hashlib
            rows = conn.execute(text(
                "SELECT id, payload FROM challenge_policies "
                "WHERE payload_hash IS NULL OR payload_hash = ''")).all()
            for row_id, payload_text in rows:
                conn.execute(
                    text("UPDATE challenge_policies SET payload_hash = :h "
                         "WHERE id = :i"),
                    {"h": _hashlib.sha256(
                        (payload_text or "").encode("utf-8")).hexdigest(),
                     "i": row_id})
            if rows:
                print(f"schema: backfilled payload_hash on {len(rows)} "
                      "challenge_policies rows")
        if inspector.has_table("research_queue_items"):
            conn.execute(text(
                "CREATE UNIQUE INDEX IF NOT EXISTS "
                "uq_research_queue_origin_ref "
                "ON research_queue_items (origin_ref)"))
        if inspector.has_table("mirror_venue_candles"):
            conn.execute(text(
                "CREATE INDEX IF NOT EXISTS "
                "ix_mirror_venue_candles_stream "
                "ON mirror_venue_candles (venue, symbol, timeframe, id)"))
        _ensure_sqlite_product_entitlement_indexes(conn)


def _ensure_sqlite_product_entitlement_indexes(conn: Connection) -> None:
    """Install P1.4's durable uniqueness after checking legacy data first."""
    table = "product_entitlements"
    inspector = inspect(conn)
    if not inspector.has_table(table):
        return
    _assert_product_entitlement_data_unique(conn)

    indexes = inspector.get_indexes(table)
    constraints = inspector.get_unique_constraints(table)
    unique_column_sets = {
        tuple(constraint["column_names"]) for constraint in constraints
    }
    unique_column_sets.update(
        tuple(index.get("column_names") or ())
        for index in indexes
        if index.get("unique")
    )

    definitions = (
        ("uq_product_entitlement_source_event_key", ("source_event_key",)),
        ("uq_product_entitlement_user_product", ("user_id", "product_id")),
    )
    for name, columns in definitions:
        existing_named = next(
            (index for index in indexes if index["name"] == name), None)
        if existing_named is not None:
            if (not existing_named.get("unique")
                    or tuple(existing_named.get("column_names") or ()) != columns):
                raise RuntimeError(
                    f"schema index {name} exists with an incompatible definition")
            continue
        if columns in unique_column_sets:
            continue

        index_columns = ", ".join(columns)
        conn.execute(text(
            f'CREATE UNIQUE INDEX IF NOT EXISTS "{name}" '
            f'ON "{table}" ({index_columns})'))


def _assert_non_sqlite_schema_compatible() -> None:
    inspector = inspect(engine)
    missing_by_table: dict[str, list[str]] = {}
    for table_name, required_columns in _required_schema().items():
        if not inspector.has_table(table_name):
            continue
        existing = {col["name"] for col in inspector.get_columns(table_name)}
        missing = sorted(set(required_columns) - existing)
        if table_name == "product_entitlements":
            unique_column_sets = {
                tuple(constraint["column_names"])
                for constraint in inspector.get_unique_constraints(table_name)
            }
            unique_column_sets.update(
                tuple(index.get("column_names") or ())
                for index in inspector.get_indexes(table_name)
                if index.get("unique")
                and not index.get("dialect_options", {}).get("postgresql_where")
            )
            for columns in (("source_event_key",), ("user_id", "product_id")):
                if columns not in unique_column_sets:
                    missing.append(f"unique({', '.join(columns)})")
        if missing:
            missing_by_table[table_name] = missing
    if missing_by_table:
        raise RuntimeError(
            "Database schema drift detected; explicit migration required: "
            f"{missing_by_table}"
        )


def _register_models() -> None:
    """Import every model module so `Base.metadata` knows about its tables.

    `create_all` only creates tables whose classes have been imported, so a model
    module that nobody imports at startup is a table that does not exist in the
    live database while every repository still queries it -- a repository that
    raises `no such table` on first call and looks like a wiring bug rather than
    a missing registration.

    Account and trade models live in their own modules rather than in `models.py`
    so this list is the single place that says which schema modules exist.
    """
    from . import models  # noqa: F401  (register models)
    from . import models_accounts  # noqa: F401  (register models)
    from . import models_attribution  # noqa: F401  (register models)
    from . import models_auth  # noqa: F401  (register models)
    from . import models_events  # noqa: F401  (register models)
    from . import models_offers  # noqa: F401  (register models)
    from . import models_onboarding  # noqa: F401  (register models)
    from . import models_trades  # noqa: F401  (register models)
    from . import models_site_phase2  # noqa: F401  (register models)


def ensure_schema() -> None:
    """Idempotent create-if-missing for the live engine.

    Guarantees any process using a live session has tables ready, so
    hooks (identity / ledger / adapter) never block or fail on a fresh
    database file.
    """
    global _schema_ready
    if _schema_ready:
        return
    with _schema_lock:
        if _schema_ready:
            return
        _register_models()

        Base.metadata.create_all(bind=engine)
        if _is_sqlite_engine():
            _patch_sqlite_schema()
        else:
            _assert_non_sqlite_schema_compatible()
        _schema_ready = True


def get_session() -> Generator[Session, None, None]:
    """FastAPI dependency: yields a scoped session."""
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def session_scope() -> Session:
    """Convenience factory for non-request contexts (workers, CLI)."""
    session = SessionLocal()
    return session


def bind_test_session() -> Session:
    """Return a session bound to an in-memory SQLite DB (for tests)."""
    _register_models()

    Base.metadata.create_all(bind=_test_engine)
    s = sessionmaker(bind=_test_engine, autoflush=False, expire_on_commit=False)()
    return s


def make_live_session() -> Session:
    """Return a session bound to the configured engine (SQLite/Postgres)."""
    ensure_schema()
    return SessionLocal()


def persistence_enabled() -> bool:
    """True when the persist-to-DB hook is on (default: on for live runs)."""
    return os.getenv("TRADERAIG_PERSIST", "1") not in ("0", "false", "no")


def persistence_backend_name() -> str:
    """Backend name of the live store, from the bound engine.

    The label /system/health reports must name the store that is
    actually live: PostgreSQL on the device (cut over 2026-12-01),
    SQLite on the cloud. The bound engine's URL is the one signal both
    deployments already share -- `_engine_url()` builds it from
    POSTGRES_HOST -- so the name comes from the engine, never from a
    deployment flag or a new env var.
    """
    return engine.url.get_backend_name()
