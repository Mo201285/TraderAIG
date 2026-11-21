# Durable Trade / Execution-Truth Schema, Lineage & Integration Plan (P0.1)

> **Status:** Spec + gap/integration plan (schema/models largely present; durable write-path wiring incomplete)
> **Scope:** Orders, deals/fills, positions, close intents, round-trips, trade cycles, and account↔strategy linkage with `decision_id` lineage and reconciliation integration.
> **Authority:** Kernel/SSOT (`MASTER_ARCHITECTURE.md`, `ARCHITECTURE_ALIGNMENT_AND_EXECUTION_PLAN.md`). This spec does **not** grant trade permission and does **not** replace the Risk Governor, policy/entitlement gates, or execution authority.

## 1. Current state (baseline)

### 1.1 Implemented (durable schema & repositories)
- **ORM/models:** `persistence/models_trades.py`
  - `orders` (`TradeOrderRecord`) — system order intent/state, venue-neutral with `venue_order_ref`, scoped uniqueness `(account_id, venue_order_ref)`.
  - `deals` (`TradeDealRecord`) — **append-only fills/balance movements**, idempotent per `(account_id, venue_deal_ref)`.
  - `positions` (`TradePositionRecord`) — open/closed positions with `realized_pnl`/`unrealized_pnl` split, scoped uniqueness `(account_id, venue_position_ref)`.
  - `trade_close_intents` (`TradeCloseIntentRecord`) — durable close requests with atomic reconciliation/apply semantics.
  - `round_trips` (`RoundTripRecord`) — completed entry/exit pairs (unit of strategy performance), derived outcome rules.
  - `trade_cycles` (`TradeCycleRecord`) — **derived, recomputable** rollups over `round_trips` (not a source of truth).
  - `account_strategy_bindings` (`AccountStrategyBindingRecord`) — permission-to-consider binding `(account_id, strategy_id, variant_hash)`; explicitly **not** trade authority.
- **Repositories:** `persistence/repositories_trades.py` (`save_order`, append-only `append_deal`, `save_position`, close-intent create/apply, `save/close/list_round_trips`, `cycle_from_round_trips` + `upsert_cycle`, binding CRUD). All account-scoped.
- **Account/connection registry:** `persistence/models_accounts.py` (`accounts`, `account_identity`, `account_connections`, providers, referrals, etc.) and repositories; runtime/supervisor/worker surfaces exist.
- **DB registration:** `persistence/db.py` registers trade/account models and performs `create_all` (SQLite additive patching for required columns; non-SQLite drift detection for specified required columns).
- **Runtime/decision surfaces:** account worker/runtime and Decision Desk endpoints and MT5 adapter/engine/worker execution paths exist; `execution/execution_truth.py` reports per-venue truth from canonical in-memory orders.

### 1.2 Observed gap (live, 2026-11-19 snapshot)
- Live SQLite shows trade tables present (`orders/deals/positions/trade_close_intents/round_trips/trade_cycles`) but **empty (0 rows)** for current activity, while `risk_vetoes` and `experiences` are populated and Decision Desk/runtime are active. This indicates **incomplete durable write-path integration/reconciliation** from the live execution path into the canonical trade records (i.e. schema exists, lineage/persistence wiring is not end-to-end).

### 1.3 Existing lineage fields (schema)
- `orders`: `candidate_id`, `thesis_id`, `strategy_id`, **`risk_decision_id`**, timestamps, venue refs/quantities/prices.
- `deals`: `venue_order_ref`, `venue_position_ref`, `symbol/side`, `deal_kind` (entry/exit/balance…), `executed_at`, `source`, P&L/fees as nullable measurements.
- `positions`: `order_id`, `strategy_id`, venue refs, realized/unrealized, open/close times.
- `round_trips`: `strategy_id`, `entry_deal_id`, `exit_deal_id`, prices/P&L/MAE/MFE/duration/outcome/status.
- `account_strategy_bindings`: `(account_id, strategy_id, variant_hash)` + status/governance/overrides (permission record).

## 2. Canonical lineage model (intent → truth → performance)

The durable truth must be reconstructable **after restart** without inferring authority from in-memory state.

| Stage | Canonical record | Key identifiers / links | Source of truth |
|---|---|---|---|
| **Signal / intent** | Candidate/thesis (decision plane) | `candidate_id`, `thesis_id`, `strategy_id` (+ variant/context as applicable) | Decision engine / candidate board (approved inputs) |
| **Governed decision** | Risk/governance decision (approval/refusal/veto) | **`risk_decision_id`** (a.k.a. decision id), `candidate_id`, checks/reason | `risk/governor.py` (and recorded decisions/vetoes) — **only authority** |
| **Order intent/state** | `orders` | `order_id` (system PK), `account_id`, `venue`, `venue_order_ref?`, `candidate_id`, `thesis_id`, `strategy_id`, **`risk_decision_id`**, status/qty/price/times | System order submission + venue acks/updates |
| **Fill / execution fact** | `deals` (append-only) | `deal_id`, `account_id`, `venue_deal_ref?`, `venue_order_ref?`, `venue_position_ref?`, `deal_kind`, qty/price/fee/swap/pnl, `executed_at`, `source` | Venue/broker history & execution reports (reconcilable) |
| **Position state** | `positions` | `position_id`, `account_id`, `venue_position_ref?`, `order_id`, `strategy_id`, side/volume/prices, realized/unrealized, status/times | Aggregated from fills/venue position state (partial closes accumulate realized P&L; never overwrite downward incorrectly) |
| **Round trip** | `round_trips` | `round_trip_id`, `entry_deal_id`, `exit_deal_id`, `strategy_id`, qty/prices/P&L/MAE/MFE, outcome/status/times | Derived from **deals/fills** (not positions alone) |
| **Performance cycle** | `trade_cycles` | `(account_id, strategy_id, period_start)` rollup | **Derived & recomputable only** from closed `round_trips` (`cycle_from_round_trips`) |
| **Binding** | `account_strategy_bindings` | `(account_id, strategy_id, variant_hash)` | Permission record; governor enforces live eligibility/policy |

### 2.1 Lineage invariants
1. **No order without governed context:** a live/real execution path must persist the governing `risk_decision_id` (and candidate/strategy linkage) on the `orders` row; manual/operator actions must be explicitly labeled (never masquerade as governed strategy decisions).
2. **Deals are the reconcilable fact:** broker/venue deal history is the source for fills; deals are append-only/idempotent by `(account_id, venue_deal_ref)` where available.
3. **Traceability:** `risk_decision_id` (order) + `venue_order_ref`/`venue_position_ref` (order↔deal↔position) + `strategy_id` must allow reconstructing decision→intent→fill→position→close→PnL per account.
4. **Nullable != zero:** unknown/unobserved numeric measurements remain `NULL`; `0.0` is a real value (see model contracts). Derived rollups must not fabricate values.
5. **Cycles non-authoritative:** `trade_cycles` can be deleted/rebuilt from `round_trips` at any time.
6. **Account scoping:** every read/write is scoped by `account_id`; cross-account leakage is forbidden.
7. **Bindings != authority:** bindings enable consideration; Risk Governor/policy/entitlements/challenge state decide permission.

### 2.2 Decision ID propagation (required behavior)
- **Approved execution:** propagate `RiskDecision.decision_id` → `orders.risk_decision_id`, and carry `candidate_id`/`thesis_id`/`strategy_id` unchanged.
- **Venue-originated/manual/history records:** if no governed decision exists, record explicit provenance (`source`, kind/manual marker) and leave `risk_decision_id` empty/null-equivalent per schema rules — never invent a decision id.
- **Downstream derivation:** `round_trips`/`trade_cycles` attribute performance via `strategy_id` and deal/position linkage; optional future extension may add explicit decision linkage to round-trips if required, but the canonical join today is `round_trips`↔`deals`↔`orders (risk_decision_id,candidate_id,strategy_id)` via refs and account scope.

## 3. Integration points (write/read path)

> Goal: move from in-memory-only execution truth to durable, reconcilable truth without creating parallel authorities.

1. **Decision & approval (gate):** `risk/governor.py` issues `RiskDecision` (persisted/recorded as applicable). On `APPROVED`, emit/persist order intent with `risk_decision_id`, `candidate_id`, `strategy_id`, `account_id`, venue, symbol/side/qty/prices.
2. **Order submission/ack/update:** `execution/engine.py`, `execution/mt5_adapter.py`, `execution/worker_client.py`, account worker paths must **upsert `orders`** on submit/ack/status/fill progress (idempotent by `order_id`; respect unique venue ref per account). Do not overwrite measured fields with absent values.
3. **Fills (deals):** ingest broker/venue executions into **append-only `deals`** (idempotent on venue deal ref). `execution/normalize.py`/reconciliation must map venue-native refs consistently.
4. **Positions & close intents:** persist `positions` from fills/venue snapshots (accumulate realized P&L on partials) and drive `trade_close_intents` apply/reconciliation atomically where used.
5. **Round trips & cycles:** build/close `round_trips` from entry/exit deals; compute `trade_cycles` via `cycle_from_round_trips` and `upsert_cycle` as a recomputable job (scheduled or on-demand), never as a manual source of truth.
6. **Reconciliation:** periodic/live reconciliation compares venue history/state to durable records, appends missing deals, corrects order/position state idempotently, and records discrepancies (never silently fabricating). `execution/execution_truth.py` should be able to source from durable records in addition to/alongside in-memory state as integration matures.
7. **Decision Desk / runtime:** ensure the per-account live path (worker/adapter/desk) writes through the same repositories with correct `account_id` scoping and strategy linkage.

## 4. Migration & deployment plan

### 4.1 SQLite (dev/default/live local)
- `Base.metadata.create_all` + `_patch_sqlite_schema`/`_required_schema` in `persistence/db.py` handle additive evolution. Trade tables are registered; ensure any future additive columns are added to `_required_schema` and patched idempotently.
- No destructive rewrites; preserve existing rows. Back up before structural changes in governed environments.

### 4.2 PostgreSQL
- Use explicit, **idempotent** migrations under `migrations/postgresql/` (e.g. `2026_11_19_trade_execution_truth.sql`) to create trade tables/constraints/indexes if missing, aligned with ORM semantics (NULLable measurements, unique constraints, indexes on account/venue/status/refs/strategy/decision linkage).
- `db.py` performs non-SQLite schema compatibility checks for declared required columns; extend checks/migrations together for any added columns.
- Apply migrations in controlled order; validate with application smoke + reconciliation checks.

### 4.3 Operational notes
- Durable persistence must not block the hot execution path in unsafe ways; prefer idempotent writes and retryable reconciliation for eventual consistency where venue truth is authoritative.
- Keep `risk_vetoes`/`experiences` and trade records consistent in linkage (shared ids) for audit/learning.

## 5. Gaps & required actions (concrete)

- **[P0] Wire durable writes:** persist orders/deals/positions/round-trips (and cycle jobs) from the live MT5/worker/adapter path with `account_id` and `risk_decision_id`/strategy linkage.
- **[P0] Reconciliation integration:** ingest venue deal/order/position history into durable tables idempotently; close the restart-reconstruction gap.
- **[P0] Verification:** add/extend tests for idempotent deal ingest, partial-close realized-P&L accumulation, round-trip/cycle derivation, and lineage trace (decision→deal→PnL).
- **[P1] Execution truth reporting:** extend `execution/execution_truth.py` (and APIs) to report from durable records and expose lineage/coverage.
- **[P1] Postgres migration parity:** maintain explicit migrations for trade schema evolution alongside ORM and `_required_schema` updates.

## 6. Acceptance criteria (this workstream)
- For a governed, executed trade: durable rows exist for order(s), deal(s), and resulting position/round-trip with consistent `account_id`, `strategy_id`, and `risk_decision_id` lineage traceable end-to-end.
- Re-running reconciliation does not duplicate deals/rows and does not corrupt realized P&L or derived cycles.
- A restart can reconstruct trade/execution state and performance inputs from durable records (within venue-available history).
- `trade_cycles` remain recomputable from `round_trips` only.

---

**References:** `persistence/models_trades.py`, `persistence/repositories_trades.py`, `persistence/models_accounts.py`, `persistence/db.py`, `execution/execution_truth.py`, `execution/engine.py`, `execution/mt5_adapter.py`, `execution/worker_client.py`, `risk/governor.py`, `scripts/account_worker.py`, `INTEGRATION_GAPS_REPORT.txt`, `ARCHITECTURE_ALIGNMENT_AND_EXECUTION_PLAN.md`.
