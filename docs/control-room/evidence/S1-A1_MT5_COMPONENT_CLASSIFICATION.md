# S1-A1 — MT5 execution component classification

## Snapshot

- Reviewed: 2026-11-11
- Repository revision: `85aea07f16e4ce6a35431b98d6f829d93c4e5e6e`
- Worktree: dirty before this review; existing unrelated changes were not used
  as evidence.
- Method: source and test inspection only. No live MT5 order or terminal
  interaction was attempted.
- Review-baseline result: component roles are classifiable, but the live order
  path was not authority-certified. A potential second order emission was
  wired after a Python-side fill.

## Evidence-backed roles

| Component | Current role | Evidence and limits |
|---|---|---|
| `operations/live_engine.py::LiveEngine` | Live-loop orchestrator | Owns the feed/decision cycle, installs `LiveMT5Executor`, and performs account synchronization/reconciliation. It does not itself call the MT5 order API. |
| `core/pipeline.py::TradingLoop` | Decision and governed dispatch pipeline | Invokes the risk governor, dispatches approved candidates to its configured executor, and records outcomes. At the review baseline it also called the auxiliary bridge publisher after a filled ticket; that duplicate publication has since been removed. |
| `risk/governor.py::RiskGovernor` | Candidate risk decision gate | Its approved decision is checked by the pipeline and passed to the executor. The MT5 adapter also runs a local hard gate. This review does not certify every API or operator approval path. |
| `execution/engine.py::ExecutionEngine` | Simulation-only execution path | `_market_submit` creates a deterministic in-process fill and updates canonical state; it contains no venue call. The module docstring describes the bridge as a future production route, but the current live path uses `LiveMT5Executor` instead. |
| `execution/mt5_adapter.py::LiveMT5Executor` | Live MT5 order router / canonical order wrapper | Checks for an approved risk decision, creates canonical order state, then routes to the account worker or `MT5Adapter.place_position`. It mirrors fill/rejection state back into the core. |
| `execution/mt5_adapter.py::MT5Adapter` | MT5 venue adapter and order-emission boundary | `place_position` checks approval, connection, and local hard risk; `_dispatch` calls `mt5.order_send`. It also performs terminal sync and position management operations. |
| `execution/bridge.py::MT5Bridge` | File/WebSocket transport for terminal messages | `send_signal` writes a `"signal": "trade"` frame and relays it to the WebSocket signal topic. The bridge itself does not call the venue API, but the receiving EA treats the frame as an executable command. |
| `mt5/TraderAIG.mq5` | Terminal-side order executor and market publisher | Its signal handler reads the trade frame, applies a local risk check, then `SubmitOrder` calls `trade.PositionOpen`. It is therefore execution-capable, not merely a passive transport peer. |

## Material finding

At the review baseline, the Python-live path and the EA signal path were both
order-capable:

1. `LiveMT5Executor.execute` calls `MT5Adapter.place_position`.
2. `MT5Adapter.place_position` builds a market request and `_dispatch` sends it
   through `mt5.order_send`.
3. If the returned ticket is filled, `TradingLoop` called
   `_publish_mt5_signal`.
4. The live executor sets `BRIDGE_PUBLISH = True`; the pipeline then writes the
   same candidate to `MT5Bridge.send_signal`.
5. The EA accepts `"signal": "trade"` and calls `trade.PositionOpen`.

The source therefore wires a potential second venue order after the first path
reports a fill. This is more serious than an unclear label: if the bridge file
or WebSocket proxy is attached to the EA, the same candidate may be submitted
again. The inspected tests separately prove (a) the Python adapter can send an
approved order to `order_send`, and (b) a filled executor marked
`BRIDGE_PUBLISH=True` publishes a trade command. They do not prove that a
real terminal was attached during this review or measure the live duplicate
outcome.

This finding was tracked as `BL-05` in the Control Room blocker register. The
operator selected Python as the sole application-generated order path; the
resolution and test evidence are recorded below.

## Focused sources and tests

- `core/pipeline.py`: `_execute_approved_opportunities`,
  `_run_school_board`, `_run_full_pipeline`; the post-fill publisher was
  removed in the resolution below.
- `execution/mt5_adapter.py`: `MT5Adapter.place_position`, `_dispatch`,
  `LiveMT5Executor.execute`, `_execute_via_worker`.
- `execution/bridge.py`: `MT5Bridge.send_signal` and `send_signal_frame`.
- `mt5/TraderAIG.mq5`: bridge signal handler and `SubmitOrder`.
- `operations/live_engine.py`: `LiveEngine.__init__`, `cycle`, and `start`.
- `tests/test_execution/test_mt5_adapter.py`: mocked terminal order-send/fill
  coverage.
- `tests/test_execution/test_rejection_classification.py`:
  `test_a_python_fill_does_not_publish_a_second_ea_order`.
- `tests/test_core/test_pipeline.py`:
  `test_pipeline_does_not_republish_python_fills_to_mt5_ea`.
- `tests/test_operations/test_mt5_live_arming.py`: explicit arm and promotion
  gates for the live engine.

## Scope not certified

- No live terminal, broker, EA deployment, or worker endpoint was exercised.
- This task does not decide which order-entry route should be retained.
- CEX execution classification is separate (`S1-A2`).
- Order idempotency across Python, worker, bridge, EA, and broker boundaries
  remains to be proven.

## Resolution — Python is the sole application-generated MT5 order path

On 2026-11-11, the operator selected the Python `LiveMT5Executor` →
`MT5Adapter`/account-worker route. `TradingLoop` no longer republishes a Python
fill to the EA bridge; the generic post-fill bridge publisher and the
`BRIDGE_PUBLISH` opt-in were removed. The EA still contains a trade-command
handler, so an externally or manually supplied trade frame remains a separate
capability. This change only removes the application's duplicate post-fill
command; it does not exercise or modify a live terminal.

Focused regression coverage is in
`tests/test_core/test_pipeline.py::test_pipeline_does_not_republish_python_fills_to_mt5_ea`
and
`tests/test_execution/test_rejection_classification.py::test_a_python_fill_does_not_publish_a_second_ea_order`.
The targeted MT5 suite passed 112 tests. Blocker `BL-05` is resolved for the
duplicate post-fill publication; keep the broader single-authority decision
open until the candidate-to-order trace and worker/EA boundaries are reviewed.
