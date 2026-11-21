-- Durable trade / execution-truth schema (P0.1)
-- Idempotent, additive migration aligned with persistence/models_trades.py.
-- Creates orders, deals, positions, trade_close_intents, round_trips, trade_cycles,
-- account_strategy_bindings if missing. Safe to re-run.
-- Note: SQLite uses create_all + runtime patches (persistence/db.py). This file
-- targets PostgreSQL deployments that require explicit migrations.

BEGIN;

-- orders: system order intent/state, venue-neutral
CREATE TABLE IF NOT EXISTS orders (
    order_id            VARCHAR(64) PRIMARY KEY,
    account_id          VARCHAR(64) NOT NULL,
    venue               VARCHAR(32) NOT NULL DEFAULT '',
    venue_order_ref     VARCHAR(128),
    symbol              VARCHAR(64) NOT NULL DEFAULT '',
    side                VARCHAR(16) NOT NULL DEFAULT '',
    order_type          VARCHAR(16) NOT NULL DEFAULT '',
    status              VARCHAR(16) NOT NULL DEFAULT '',
    requested_qty       DOUBLE PRECISION,
    limit_price         DOUBLE PRECISION,
    stop_price          DOUBLE PRECISION,
    filled_qty          DOUBLE PRECISION,
    avg_fill_price      DOUBLE PRECISION,
    currency            VARCHAR(8)  NOT NULL DEFAULT 'USD',
    fee_amount          DOUBLE PRECISION,
    margin_used         DOUBLE PRECISION,
    candidate_id        VARCHAR(64) NOT NULL DEFAULT '',
    thesis_id           VARCHAR(64) NOT NULL DEFAULT '',
    strategy_id         VARCHAR(64) NOT NULL DEFAULT '',
    risk_decision_id    VARCHAR(64) NOT NULL DEFAULT '',
    submitted_at        DOUBLE PRECISION,
    filled_at           DOUBLE PRECISION,
    created_at          DOUBLE PRECISION NOT NULL,
    updated_at          DOUBLE PRECISION NOT NULL,
    CONSTRAINT uq_order_account_venue_ref UNIQUE (account_id, venue_order_ref)
);
CREATE INDEX IF NOT EXISTS ix_orders_account_id ON orders (account_id);
CREATE INDEX IF NOT EXISTS ix_orders_venue ON orders (venue);
CREATE INDEX IF NOT EXISTS ix_orders_symbol ON orders (symbol);
CREATE INDEX IF NOT EXISTS ix_orders_status ON orders (status);
CREATE INDEX IF NOT EXISTS ix_orders_candidate_id ON orders (candidate_id);
CREATE INDEX IF NOT EXISTS ix_orders_strategy_id ON orders (strategy_id);
CREATE INDEX IF NOT EXISTS ix_orders_risk_decision_id ON orders (risk_decision_id);

-- deals: append-only fills/balance movements (idempotent per account+venue_deal_ref)
CREATE TABLE IF NOT EXISTS deals (
    deal_id             VARCHAR(64) PRIMARY KEY,
    account_id          VARCHAR(64) NOT NULL,
    venue               VARCHAR(32) NOT NULL DEFAULT '',
    venue_deal_ref      VARCHAR(128),
    venue_order_ref     VARCHAR(128),
    venue_position_ref  VARCHAR(128),
    symbol              VARCHAR(64) NOT NULL DEFAULT '',
    side                VARCHAR(16) NOT NULL DEFAULT '',
    deal_kind           VARCHAR(16) NOT NULL DEFAULT '',
    qty                 DOUBLE PRECISION,
    price               DOUBLE PRECISION,
    fee                 DOUBLE PRECISION,
    swap                DOUBLE PRECISION,
    pnl                 DOUBLE PRECISION,
    currency            VARCHAR(8)  NOT NULL DEFAULT 'USD',
    executed_at         DOUBLE PRECISION,
    ingested_at         DOUBLE PRECISION NOT NULL,
    source              VARCHAR(32) NOT NULL DEFAULT '',
    CONSTRAINT uq_deal_account_venue_ref UNIQUE (account_id, venue_deal_ref)
);
CREATE INDEX IF NOT EXISTS ix_deals_account_id ON deals (account_id);
CREATE INDEX IF NOT EXISTS ix_deals_venue ON deals (venue);
CREATE INDEX IF NOT EXISTS ix_deals_symbol ON deals (symbol);
CREATE INDEX IF NOT EXISTS ix_deals_deal_kind ON deals (deal_kind);

-- positions: open/closed position state (realized/unrealized split)
CREATE TABLE IF NOT EXISTS positions (
    position_id         VARCHAR(64) PRIMARY KEY,
    account_id          VARCHAR(64) NOT NULL,
    venue               VARCHAR(32) NOT NULL DEFAULT '',
    venue_position_ref  VARCHAR(128),
    symbol              VARCHAR(64) NOT NULL DEFAULT '',
    side                VARCHAR(16) NOT NULL DEFAULT '',
    volume              DOUBLE PRECISION,
    entry_price         DOUBLE PRECISION,
    current_price       DOUBLE PRECISION,
    sl                  DOUBLE PRECISION,
    tp                  DOUBLE PRECISION,
    status              VARCHAR(16) NOT NULL DEFAULT '',
    order_id            VARCHAR(64) NOT NULL DEFAULT '',
    strategy_id         VARCHAR(64) NOT NULL DEFAULT '',
    unrealized_pnl      DOUBLE PRECISION,
    realized_pnl        DOUBLE PRECISION,
    swap                DOUBLE PRECISION,
    opened_at           DOUBLE PRECISION,
    closed_at           DOUBLE PRECISION,
    updated_at          DOUBLE PRECISION NOT NULL,
    CONSTRAINT uq_position_account_venue_ref UNIQUE (account_id, venue_position_ref)
);
CREATE INDEX IF NOT EXISTS ix_positions_account_id ON positions (account_id);
CREATE INDEX IF NOT EXISTS ix_positions_venue ON positions (venue);
CREATE INDEX IF NOT EXISTS ix_positions_symbol ON positions (symbol);
CREATE INDEX IF NOT EXISTS ix_positions_status ON positions (status);
CREATE INDEX IF NOT EXISTS ix_positions_strategy_id ON positions (strategy_id);

-- trade_close_intents: durable close requests
CREATE TABLE IF NOT EXISTS trade_close_intents (
    intent_id           VARCHAR(64) PRIMARY KEY,
    account_id          VARCHAR(64) NOT NULL,
    venue               VARCHAR(32) NOT NULL DEFAULT '',
    position_id         VARCHAR(64) NOT NULL,
    symbol              VARCHAR(64) NOT NULL DEFAULT '',
    side                VARCHAR(16) NOT NULL DEFAULT '',
    requested_qty       DOUBLE PRECISION NOT NULL,
    filled_qty          DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    avg_fill_price      DOUBLE PRECISION,
    venue_order_ref     VARCHAR(128),
    status              VARCHAR(16) NOT NULL DEFAULT '',
    last_error          TEXT NOT NULL DEFAULT '',
    created_at          DOUBLE PRECISION NOT NULL,
    updated_at          DOUBLE PRECISION NOT NULL,
    CONSTRAINT uq_close_intent_account_venue_ref UNIQUE (account_id, venue_order_ref)
);
CREATE INDEX IF NOT EXISTS ix_trade_close_intents_account_id ON trade_close_intents (account_id);
CREATE INDEX IF NOT EXISTS ix_trade_close_intents_venue ON trade_close_intents (venue);
CREATE INDEX IF NOT EXISTS ix_trade_close_intents_position_id ON trade_close_intents (position_id);
CREATE INDEX IF NOT EXISTS ix_trade_close_intents_symbol ON trade_close_intents (symbol);
CREATE INDEX IF NOT EXISTS ix_trade_close_intents_status ON trade_close_intents (status);
-- one active (submitted/partial) close intent per (account_id, position_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_close_active_position
    ON trade_close_intents (account_id, position_id)
    WHERE status IN ('submitted', 'partial');

-- round_trips: entry/exit pairs (unit of strategy performance)
CREATE TABLE IF NOT EXISTS round_trips (
    round_trip_id       VARCHAR(64) PRIMARY KEY,
    account_id          VARCHAR(64) NOT NULL,
    venue               VARCHAR(32) NOT NULL DEFAULT '',
    symbol              VARCHAR(64) NOT NULL DEFAULT '',
    side                VARCHAR(16) NOT NULL DEFAULT '',
    strategy_id         VARCHAR(64) NOT NULL DEFAULT '',
    entry_deal_id       VARCHAR(64),
    exit_deal_id        VARCHAR(64),
    opened_at           DOUBLE PRECISION,
    closed_at           DOUBLE PRECISION,
    quantity            DOUBLE PRECISION,
    entry_price         DOUBLE PRECISION,
    exit_price          DOUBLE PRECISION,
    gross_pnl           DOUBLE PRECISION,
    fees                DOUBLE PRECISION,
    swap                DOUBLE PRECISION,
    net_pnl             DOUBLE PRECISION,
    duration_seconds    DOUBLE PRECISION,
    mae                 DOUBLE PRECISION,
    mfe                 DOUBLE PRECISION,
    outcome             VARCHAR(16),
    status              VARCHAR(16) NOT NULL DEFAULT 'open'
);
CREATE INDEX IF NOT EXISTS ix_round_trips_account_id ON round_trips (account_id);
CREATE INDEX IF NOT EXISTS ix_round_trips_venue ON round_trips (venue);
CREATE INDEX IF NOT EXISTS ix_round_trips_symbol ON round_trips (symbol);
CREATE INDEX IF NOT EXISTS ix_round_trips_strategy_id ON round_trips (strategy_id);
CREATE INDEX IF NOT EXISTS ix_round_trips_status ON round_trips (status);

-- trade_cycles: derived, recomputable rollups over round_trips (not a source of truth)
CREATE TABLE IF NOT EXISTS trade_cycles (
    cycle_id                VARCHAR(64) PRIMARY KEY,
    account_id              VARCHAR(64) NOT NULL,
    strategy_id             VARCHAR(64) NOT NULL DEFAULT '',
    period_start            DOUBLE PRECISION NOT NULL,
    period_end              DOUBLE PRECISION NOT NULL,
    trades                  INTEGER NOT NULL DEFAULT 0,
    wins                    INTEGER NOT NULL DEFAULT 0,
    losses                  INTEGER NOT NULL DEFAULT 0,
    breakevens              INTEGER NOT NULL DEFAULT 0,
    gross_pnl               DOUBLE PRECISION,
    net_pnl                 DOUBLE PRECISION,
    win_rate                DOUBLE PRECISION,
    expectancy              DOUBLE PRECISION,
    profit_factor           DOUBLE PRECISION,
    max_drawdown            DOUBLE PRECISION,
    max_consecutive_losses  INTEGER,
    avg_duration_seconds    DOUBLE PRECISION,
    computed_at             DOUBLE PRECISION NOT NULL,
    CONSTRAINT uq_trade_cycle_account_strategy_period UNIQUE (account_id, strategy_id, period_start)
);
CREATE INDEX IF NOT EXISTS ix_trade_cycles_account_id ON trade_cycles (account_id);
CREATE INDEX IF NOT EXISTS ix_trade_cycles_strategy_id ON trade_cycles (strategy_id);

-- account_strategy_bindings: permission-to-consider (NOT trade authority)
CREATE TABLE IF NOT EXISTS account_strategy_bindings (
    binding_id              VARCHAR(64) PRIMARY KEY,
    account_id              VARCHAR(64) NOT NULL,
    strategy_id             VARCHAR(128) NOT NULL,
    variant_hash            VARCHAR(64) NOT NULL DEFAULT '',
    status                  VARCHAR(32) NOT NULL DEFAULT 'pending',
    governance_state        VARCHAR(32) NOT NULL DEFAULT '',
    risk_override_json      TEXT,
    allowed_sessions_json   TEXT,
    bound_by_user_id        VARCHAR(64),
    bound_at                DOUBLE PRECISION NOT NULL,
    updated_at              VARCHAR(64) NOT NULL DEFAULT '',
    CONSTRAINT uq_account_strategy_binding UNIQUE (account_id, strategy_id, variant_hash)
);
CREATE INDEX IF NOT EXISTS ix_account_strategy_bindings_account_id ON account_strategy_bindings (account_id);
CREATE INDEX IF NOT EXISTS ix_account_strategy_bindings_strategy_id ON account_strategy_bindings (strategy_id);
CREATE INDEX IF NOT EXISTS ix_account_strategy_bindings_variant_hash ON account_strategy_bindings (variant_hash);
CREATE INDEX IF NOT EXISTS ix_account_strategy_bindings_status ON account_strategy_bindings (status);
CREATE INDEX IF NOT EXISTS ix_account_strategy_bindings_governance_state ON account_strategy_bindings (governance_state);

COMMIT;
