# S1-B4 — Restart and disconnect recovery

## Snapshot

- Reviewed: 2026-11-12
- Method: source and focused-test inspection. Tests use fakes and isolated
  persistence; no live account, venue, or real backend restart was exercised.
- Result: MT5 account and open positions can be reconstructed from a successful
  terminal read after reconnect. The reconciliation ledger and canonical state
  are not restored from durable snapshots. Experience history is persisted and
  hydrated when persistence works, but the normal ledger hydration is bounded.

## Restart behavior

- `core.state.state` and `ReconciliationEngine` are module/process memory.
  Their account/position maps and mismatch rows, pass count, last verdict, and
  timestamp start empty in a new API process. No inspected startup path restores
  canonical positions or reconciliation comparisons from the trade SQL tables.
- `LiveEngine.start()` connects, requires a successful `sync_account()`, then
  calls `_reconcile()` before starting its background thread. That comparison
  sees the new process's empty canonical baseline and the terminal's open
  positions. Any venue position is therefore recorded as `missing_local`; the
  sync then imports those positions into canonical state. The readiness check
  runs after this comparison and requires `last_ok is True`, so a restart with
  open venue positions can refuse the first live start. A retry in the same API
  process can compare against the now-imported positions and pass if the venue
  remains unchanged. This is a startup-baseline gap, not evidence that the
  venue position is invalid or missing.
- The process-local comparison history is lost on restart. The operator route
  returns the honest initial state (`attempted: 0`, `last_ok: null`) until a new
  comparison runs; there is no durable incident history across process
  restarts.
- MT5 history is different: `sync_history()` calls
  `ExperienceLedger.load_from_db()` before replaying venue deals. With
  `TRADERAIG_PERSIST` enabled and successful database reads/writes, experience
  rows survive and replay is idempotent by record id. The generic hydration
  defaults to the latest 500 records; it is not a full historical reload.
  Persistence failures are logged and leave this process with memory-only
  records; `sync_history()` itself may still return venue-derived rows.
- The opt-in history-only service uses the configured initial history window on
  its first successful pass, then a recent seven-day window. Failed reads are
  surfaced in that service's status and retried. It does not restore canonical
  positions or reconciliation state.

## Disconnect and retry behavior

- A live or paper cycle attempts `connect()` when the adapter reports
  disconnected. A failed connect returns `-1` without proceeding to strategy
  evaluation; the background loop waits for its next interval and retries.
- After reconnect, each cycle must successfully refresh the account. Account
  sync failure now raises explicitly before reconciliation, positions, or
  decisions; paper mode also refreshes the account on every cycle instead of
  retaining the pre-disconnect snapshot.
- Reconciliation calls `sync_positions()` before decisions. MT5 returning
  `None` raises with `last_error()` and preserves canonical positions; an empty
  successful result is distinct and means no remote positions. The background
  loop logs/appends these cycle errors and retries on a later interval.
- `sync_history()` is a separate side path. The opt-in history-only service
  reports a failed read; the main trading cycle does not treat an unavailable
  closed-history query as a failed open-position comparison.

## Focused evidence

- `tests/test_execution/test_live_engine.py::test_cycle_refuses_to_continue_when_account_sync_fails`
  covers live and paper cycles refusing to proceed on an unsuccessful account
  read.
- `tests/test_execution/test_live_engine.py::test_live_cycle_refreshes_account_after_reconnect`
  covers account state being refreshed after a disconnect/reconnect.
- `tests/test_execution/test_live_engine.py::test_paper_cycle_refreshes_account_after_reconnect`
  covers the paper watch path refreshing its account after reconnect as well.
- `tests/test_execution/test_live_engine.py::test_live_cycle_detects_external_close_before_sync_mutates_state`
  covers comparison before canonical positions are rewritten.
- `tests/test_execution/test_mt5_adapter.py::test_positions_sync_preserves_canonical_rows_when_terminal_read_fails`
  covers position-state preservation on a failed terminal query.
- `tests/test_execution/test_mt5_adapter.py::test_sync_history_hydrates_the_ledger_before_replaying`
  covers hydration-before-replay ordering; `tests/test_persistence_roundtrip.py`
  covers the ledger's one-time hydration contract through a repository fake.
- `tests/test_operations/test_mt5_history_sync.py` covers initial/recent windows
  and explicit failed-read status for the history-only service.
- The key unresolved recovery limit is loss of the pre-restart canonical
  position baseline and reconciliation history. Do not equate imported venue
  state with a proven clean comparison.

## Verification

- Focused live-engine, MT5 adapter, history-only sync, persistence round-trip,
  reconciliation, live-arming, and launch-readiness regression: 105 passed.
- Ruff passed for the changed Python files.
- No live account or actual process restart was exercised.
