# S1-B3 — Reconciliation mismatch handling

## Snapshot

- Reviewed: 2026-11-12
- Method: source and focused-test inspection. No live venue or account was
  exercised.
- Result: the comparison records three position-level mismatch types and
  exposes the most recent pass verdict separately from a process-local,
  append-only mismatch history. The normal live cycle now compares before the
  position sync can erase external divergence.

## Comparison and mismatch states

`ReconciliationEngine.verify(remote_positions, baseline)` compares the supplied
remote position ids with the baseline (or, for direct callers that omit it,
current canonical open positions):

| State | Condition | Recorded fields |
|---|---|---|
| `missing_remote` | A baseline position id is absent from the venue response | Type, position id, symbol |
| `price_volume_mismatch` | Same id exists, but absolute volume delta exceeds `1e-6` or entry-price delta exceeds `1e-4` | Type, position id, local and remote volume/entry price |
| `missing_local` | Venue response contains an id absent from the baseline | Type and position id |

Any mismatch makes that pass return `False`; a zero-mismatch pass returns
`True`. Every completed pass increments `attempted` and replaces `last_ok` and
`last_at`. Mismatch rows are appended, not cleared or marked resolved by a clean
pass. Therefore, a later `last_ok: true` means the latest comparison was clean,
while `mismatch_count` and `mismatches` may still contain older discrepancies.
Rows carry no individual timestamp, account id, or resolution status.

## Live-cycle ordering and error behavior

`LiveEngine.cycle()` now captures the baseline and calls `sync_positions()` via
`_reconcile()` immediately after account sync and before market decisions. This
preserves the prior canonical snapshot long enough to detect an external close
or changed position; the venue sync then refreshes canonical state for the
decision cycle. Worker-account positions are mirrored later and are not part of
this local comparison.

If position synchronization fails (including MT5's `positions_get() is None`),
`_reconcile()` raises before `verify()` runs. The pass is not counted and no
partial mismatch result is presented as a completed comparison. In the
background loop the exception is logged and appended to engine errors; a direct
`cycle()` caller sees the exception. Initial live-engine startup also refuses
when its account read or initial reconciliation raises.

The comparator assumes well-shaped position dictionaries and required numeric
fields; it does not normalize or classify malformed payloads. Such input can
raise rather than produce a mismatch row.

## Reporting surface

`GET /execution/reconciliation` is registered as read-only and returns
`read_only: true`, `is_authorisation: false`, `attempted`, latest verdict/time,
total process-lifetime mismatch count, and the requested recent rows (minimum
one). With no completed pass, `last_ok` and `last_at` are null and the route
explicitly says “not yet checked.” The route does not mutate or resolve
mismatches. `/system/health` reads the latest reconciliation summary; neither
surface establishes durable history.

## Evidence and limits

- `tests/test_core/test_pipeline.py::test_reconciliation_detects_drift` covers
  a canonical position absent from the remote set.
- `tests/test_execution/test_live_engine.py::test_live_cycle_detects_external_close_before_sync_mutates_state`
  verifies full-cycle ordering for an external close.
- `tests/test_execution/test_live_engine.py::test_live_engine_reconcile_uses_presync_baseline`
  verifies the pre-sync baseline is passed into comparison.
- `tests/test_operations/test_reconciliation_route.py` covers read-only route
  behavior, not-yet-checked semantics, all three mismatch types, and a clean
  pass updating the latest verdict while preserving historical mismatch rows.
- Comparison is positions-only, local-terminal-only, process-local, and does
  not reconcile account balances, orders, deals, or worker-account positions.
- No live account or venue was exercised.

## Verification

- Focused pipeline, live-engine, and reconciliation-route regression: 25 passed.
- Ruff passed for the changed Python files.
- `python scripts\control_room.py validate` passed.
