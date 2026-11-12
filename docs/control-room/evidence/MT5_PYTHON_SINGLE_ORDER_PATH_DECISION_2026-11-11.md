# MT5 Python single-order-path decision

## Decision

The operator selected Python as the sole application-generated MT5 order path:

`LiveEngine` → `TradingLoop` → `LiveMT5Executor` → `MT5Adapter` or the
account's Python worker.

After a successful Python-side venue fill, the application must not send the
same candidate to the EA's trade-command bridge. The EA path remains capable of
submitting a command it receives, but it is not a second application-generated
order path.

## Implementation

- Removed all post-fill calls from `TradingLoop` to the MT5 signal bridge.
- Removed the helper that performed that publication and the live executor's
  `BRIDGE_PUBLISH` marker.
- Kept the bridge's terminal-to-API market/status transport and its standalone
  message handling; this decision does not remove the EA's command handler.
- Did not alter any live service, terminal, bridge file, account, or position.

The code change closes the observed duplicate path, not every possible source
of an EA command. Before attaching the EA to a live account, an operator must
ensure no stale or externally injected `"signal": "trade"` frame is available.

## Verification

- `tests/test_core/test_pipeline.py::test_pipeline_does_not_republish_python_fills_to_mt5_ea`
- `tests/test_execution/test_rejection_classification.py::test_a_python_fill_does_not_publish_a_second_ea_order`
- Focused MT5 regression: 112 passed.
- `python scripts/control_room.py validate`: passed.
- Ruff and `git diff --check`: passed for the changed code and documentation.
- No live terminal, broker, or account was exercised.

## Remaining work

`BL-05` is resolved for the application's Python-fill-to-EA replay. The EA
remains technically able to execute an externally supplied trade frame.
Continue `S1-A3` to verify every candidate-to-order hand-off, including worker
and EA boundaries; keep the broader single-execution-authority decision open
until that trace is complete.
