# Execution

## Overview
Execution converts approved candidates into orders through venue adapters; its child `cex` package contains the CEX gateway and venue adapters.

## Interface
- `execution/bridge.py::terminal_common_files`
- `execution/bridge.py::MT5Bridge`
- `execution/engine.py::ExecutionStatus`
- `execution/engine.py::OrderTicket`
- `execution/engine.py::ExecutionEngine`
- `execution/execution_truth.py::VenueExecutionTruth`
- `execution/execution_truth.py::ExecutionTruthReport`
- `execution/mt5_adapter.py::MT5Adapter`
- `execution/mt5_adapter.py::LiveMT5Executor`
- `execution/normalize.py::canonical_side`
- `execution/normalize.py::canonical_order_type`
- `execution/normalize.py::canonical_order_status`
- `execution/normalize.py::canonical_position_status`
- `execution/normalize.py::canonical_mt5_order_type`
- `execution/normalize.py::canonical_mt5_order_state`
- `execution/normalize.py::canonical_mt5_deal_entry`
- `execution/normalize.py::normalize_order`
- `execution/normalize.py::normalize_deal`
- `execution/normalize.py::normalize_position`
- `execution/normalize.py::build_round_trip`
- `execution/normalize.py::unmapped_venue_fields`
- `execution/venue_score.py::MIN_SAMPLES`
- `execution/venue_score.py::MT5_VENUE`
- `execution/venue_score.py::DEFAULT_WEIGHTS`
- [cex](./cex/EGM.md) - CEX gateway and venue-specific adapters.

## Invariants
- Order execution is mediated by `ExecutionEngine` and the configured platform adapter (`execution/engine.py::ExecutionEngine`, `execution/mt5_adapter.py::MT5Adapter`).
- Venue status and side normalization use shared canonicalizers (`execution/normalize.py::canonical_order_status`, `execution/normalize.py::canonical_side`).

## Side Effects
- The MT5 bridge reads/writes the terminal common-files channel (`execution/bridge.py::MT5Bridge`).
- The execution engine routes orders through adapters and emits execution events (`execution/engine.py::ExecutionEngine`).

## Verification
- Run from the repository root: `python -m pytest -q`.
