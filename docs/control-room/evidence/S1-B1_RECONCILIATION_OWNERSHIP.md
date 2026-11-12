# S1-B1 — Reconciliation ownership map

## Snapshot

- Reviewed: 2026-11-11
- Method: source and focused-test inspection. No live venue, account, or
  reconciliation pass was exercised.
- Result: ownership is split between venue sync, canonical in-memory state,
  comparison, and read-only reporting. The comparison ledger is process-local;
  no durable reconciliation inputs or outputs are wired into this path.

## Current ownership

| Responsibility | Current owner | Source of truth / behavior |
|---|---|---|
| MT5 venue positions | `execution/mt5_adapter.py::MT5Adapter.sync_positions` | Reads `mt5.positions_get()`, maps the rows to `PositionState`, tags account/venue references, updates canonical state, and closes locally open positions missing from that terminal when they belong to the same account. |
| Worker-account positions | `execution/worker_client.py::WorkerClient.positions` and `LiveMT5Executor.sync_remote_accounts` | Reads the worker terminal's positions and mirrors them into the main process. The worker is venue access, not canonical state. This sync is invoked after `LiveEngine._reconcile`; it does not call `ReconciliationEngine.verify`. |
| Canonical positions and orders | `core/state.py::CanonicalState` | Process-wide dictionaries keyed by position/order id. Adapter and executor calls update them directly; these maps are not restored from the trade SQL repositories on process start. |
| Comparison and mismatch ledger | `core/pipeline.py::ReconciliationEngine` | `verify(remote_positions, baseline)` compares canonical/pre-sync positions with venue rows and records `missing_remote`, `missing_local`, and `price_volume_mismatch`. It tracks process-lifetime counters, last result/time, and mismatch rows in memory. |
| Live-cycle orchestration | `operations/live_engine.py::LiveEngine` | Syncs the account, then `_reconcile()` captures the baseline, reads venue positions, verifies them, and refreshes canonical positions before history/market decisions; worker positions are mirrored later. |
| Operator reporting | `operations/api.py::GET /execution/reconciliation` | Read-only overlay of `recon_engine.summary()`. An untouched engine reports `attempted=0` and `last_ok=null`, not a clean result. `/system/health` reads the last reconciliation summary; `tools/tradraig.py recon` reads the API route. |

## Persistence boundary

`ReconciliationEngine._mismatches`, `_checks`, `_last_ok`, and `_last_at` are
ordinary in-memory fields. `summary()` reads them directly; there is no
repository, database table, file write, startup hydration, or restart recovery
for this ledger. A process restart therefore resets its pass count, last result,
and recorded mismatch history.

The venue-neutral SQL trade models and
`TradeOrderRepository`/`TradeDealRepository`/`TradePositionRepository` exist,
but the inspected live reconciliation path does not instantiate or call those
repositories. The MT5 `sync_history()` path reads venue deals/orders and
hydrates the separate learning ledger; those history rows are not inputs to
`ReconciliationEngine.verify`. `PositionManager`'s JSON file stores management
metadata, not canonical position snapshots or mismatch history.

## Important sequencing limits and follow-up

- The original cycle ordering synchronized positions before `_reconcile()`
  captured its baseline, which could hide an external close. S1-B3 moved the
  pre-sync comparison ahead of the cycle's first position refresh and added a
  full-cycle regression test. The comparison still covers only the local MT5
  account's positions, not complete account/order/deal state.
- Worker positions are mirrored after the main-account comparison and are not
  included in the global reconciliation ledger. Account-worker reconciliation
  ownership needs separate proof.
- The comparison checks position id, volume, and entry price; it is not a full
  order/deal/account statement reconciliation.

These are scope findings, not claims that venue truth or restart recovery has
been certified. Keep the broader reconciliation closure open.

## Focused evidence

- `tests/test_core/test_pipeline.py::test_reconciliation_detects_drift`
- `tests/test_core/test_pipeline.py::test_reconciliation_with_presync_baseline_catches_external_close`
- `tests/test_execution/test_live_engine.py::test_live_engine_reconcile_uses_presync_baseline`
- `tests/test_operations/test_reconciliation_route.py`: read-only route,
  not-yet-checked semantics, and mismatch reporting.
- No live account or venue was exercised.
