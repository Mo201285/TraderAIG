# S1-A3 — MT5 candidate-to-order trace

## Snapshot

- Reviewed: 2026-11-11
- Method: source review and mocked regression tests. No live terminal, account,
  broker, or order was exercised.
- Result: the governed application path ends at one Python MT5 order boundary.
  The account worker is a terminal-hosting transport, not a second decision
  authority. Runtime lookup failures and stale recorded workers now fail closed
  instead of falling through to the local terminal.

## Authority hand-offs

1. `operations/live_engine.py::LiveEngine` connects the MT5 adapter, reads
   market data, and wires each symbol's `TradingLoop` to one
   `LiveMT5Executor`. Paper mode instead supplies `PaperExecutor`.
2. `core/pipeline.py::TradingLoop` has three live dispatch routes: approved
   opportunities awaiting confirmation, the school-board path, and the normal
   evidence/thesis/candidate path. Each obtains an APPROVED result from the Risk
   Governor before calling the configured executor. The confirmation route
   obtains a fresh decision before dispatch.
3. `execution/mt5_adapter.py::LiveMT5Executor.execute` independently refuses a
   non-APPROVED decision, records canonical `ORDER_SUBMITTED` state, then
   resolves the candidate account's worker runtime.
4. If a worker endpoint is recorded and routable, the executor sends the
   candidate frame through `WorkerClient` to `POST /worker/order`. A transport,
   authentication, runtime-lookup, or stale-worker failure becomes an explicit
   order error; it is not retried on the local terminal. If no worker process
   runtime is recorded, the executor uses the local adapter path.
5. `scripts/account_worker.py::WorkerState.place` validates the frame and
   account, deduplicates successful sends by `candidate_id`, and calls its
   account-bound `MT5Adapter.place_position` with the already-approved decision.
   The worker does not approve or size a trade. The adapter still applies its
   local hard gate.
6. `MT5Adapter.place_position` checks approval, connection, local risk,
   symbol, and tick; it constructs the market request. The exact venue emission
   is `MT5Adapter._dispatch` calling `mt5.order_send(request)`. The worker and
   local routes converge at this same Python adapter boundary.
7. A successful worker response is mirrored into the main process's canonical
   position/order state by `LiveMT5Executor`; the pipeline records the ticket
   and outcome. Worker state itself is not canonical.

## Worker-routing correction

`endpoint_for` previously treated a dead or non-routable recorded worker like
an absent worker. Since `LiveMT5Executor` uses the local adapter when the
resolver returns `None`, an unavailable recorded worker could be routed to a
different terminal. It now distinguishes no recorded runtime (local route) from
a recorded-but-unusable worker (raise `WorkerError`). Runtime-store exceptions
also raise. The executor maps either failure to an error and does not connect or
send through the local adapter.

This closes the worker lookup/fallback gap tracked as `BL-09`. It does not claim
that every account can be safely attached in the live environment: the report
does not inspect runtime credentials, worker processes, or broker state.

## Python versus EA order capability

The application no longer publishes a Python fill as a second EA trade command;
that duplicate path is resolved under `BL-05` and documented in
`S1-A1_MT5_COMPONENT_CLASSIFICATION.md`. `mt5/TraderAIG.mq5` still contains an
order-capable handler for externally supplied trade frames. This trace does not
certify that an EA deployment or external producer cannot submit a separate
order.

## Focused evidence

- `tests/test_core/test_pipeline.py::test_pipeline_does_not_republish_python_fills_to_mt5_ea`
- `tests/test_execution/test_rejection_classification.py::test_a_python_fill_does_not_publish_a_second_ea_order`
- `tests/test_execution/test_mt5_adapter.py`: mocked approval, local gate,
  `order_send`, fill and rejection paths.
- `tests/test_worker_bridge.py`: worker HTTP auth/idempotency, account routing,
  worker failure, dead-worker failure, and no-local-fallback behavior.
- `tests/test_operations/test_mt5_live_arming.py`: live-engine arming and
  promotion gates.
- Combined focused MT5/pipeline/worker/arming regression: **98 passed**.
  After the final missing-process-id guard, the worker bridge regression passed
  **19 tests**; Ruff, Control Room validation, and changed-file whitespace
  checks passed.
- No live or testnet order, account, terminal, or service was exercised.

## Remaining limits

- Source and mocked tests establish code paths, not current live configuration
  or a live broker's response.
- Worker-side idempotency is keyed by candidate id; this trace does not certify
  broker-side idempotency or restart persistence of the worker's in-memory
  idempotency book.
- External EA trade frames remain executable and must be excluded before a live
  attachment if the Python-only application path is required.
- The broader single-execution-authority decision remains open under `S1-A5`;
  CEX close confirmation remains open under `BL-08`.
