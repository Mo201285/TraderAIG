# S1-B5 — Reconciliation closure status

## Decision

The repository evidence closes the S1-B5 documentation task, but it does not
operationally certify reconciliation. Keep BL-02
(`Revalidate reconciliation ownership and recovery claims`) at
`needs_revalidation`. The imported `RECONCILIATION_RUNTIME_AUDIT.md` remains an
unchanged historical snapshot; this report records the current evidence
alongside it.

## Proven in source and focused tests

- The local MT5 live cycle compares the pre-sync canonical position baseline
  with a successful terminal position read before refreshing canonical
  positions. An external close is therefore detectable before the refresh
  removes that local row.
- A failed MT5 position read (`positions_get() is None`) is not treated as an
  empty venue position set. It raises and preserves canonical rows. A
  successful empty response remains distinct.
- The comparator reports `missing_remote`, `missing_local`, and
  `price_volume_mismatch`. `last_ok` describes the latest completed check;
  later clean checks do not erase older mismatch rows.
- Failed account reads stop live and paper cycles before decisions; successful
  reconnects refresh the account snapshot.
- Experience Ledger hydration is separate from reconciliation state and is
  conditional on persistence being enabled and available.

These are source-level and isolated-test conclusions. They do not prove
venue-side behavior beyond the tested contracts.

## Still open

- Canonical positions and the reconciliation pass/mismatch ledger are
  process-local. There is no durable pre-restart baseline or mismatch history.
  At startup, venue positions can be reported as `missing_local` against an
  empty baseline, imported by the subsequent sync, and cause the initial
  readiness check to refuse that attempt.
- The comparator covers local-terminal positions only. It does not reconcile
  account balances, orders, deals, worker-account positions, or CEX private
  positions/orders.
- Historical mismatch rows have no per-row timestamp, account identifier, or
  resolution state. A clean `last_ok` is not proof that older discrepancies
  were resolved.
- No real backend restart, live account read, or live/testnet venue
  reconciliation was exercised. The test evidence uses fakes and isolated
  persistence.

## Evidence references

- Ownership and persistence boundary:
  `docs/control-room/evidence/S1-B1_RECONCILIATION_OWNERSHIP.md`
- Venue synchronization and its limits:
  `docs/control-room/evidence/S1-B2_VENUE_SYNC_RESPONSIBILITIES.md`
- Mismatch handling, ordering, and reporting:
  `docs/control-room/evidence/S1-B3_RECONCILIATION_MISMATCH_HANDLING.md`
- Restart and disconnect behavior:
  `docs/control-room/evidence/S1-B4_RESTART_AND_DISCONNECT_RECOVERY.md`
- Historical audit, preserved unchanged:
  `docs/control-room/audits/RECONCILIATION_RUNTIME_AUDIT.md`
- Focused tests:
  `tests/test_core/test_pipeline.py`,
  `tests/test_execution/test_live_engine.py`,
  `tests/test_execution/test_mt5_adapter.py`,
  `tests/test_operations/test_reconciliation_route.py`, and
  `tests/test_persistence_roundtrip.py`.

The focused S1-B4 regression reported 105 passing tests, and Ruff plus
`python scripts\control_room.py validate` passed at that point. This task adds
no runtime code or new test claim. No strategic roadmap status is changed;
BL-02 remains a revalidation item.
