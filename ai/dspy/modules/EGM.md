# DSPy Modules

## Overview
This package provides the `Evidence` result structure, deterministic per-school `MarketAnalyzer`, and a factory for lazily materialized DSPy predictors (`modules/market.py`, `modules/__init__.py`).

## Interface
- `ai.dspy.modules`: `MarketAnalyzer`, `MODULES`, and `build_module(program_id)` (`modules/__init__.py`); `Evidence` is defined in `modules/market.py`.
- `Evidence.as_dict()` returns the evidence fields and a generated `evidence_id`; `MarketAnalyzer.run(market_state)` returns deterministic `Evidence` (`modules/market.py`).

## Invariants
- The deterministic analyzer consumes a structured market-state mapping and does not require DSPy; predictor construction is separate (`MarketAnalyzer.run`, `build_module`).
- `build_module` rejects unknown program ids and checks `runtime.disabled_reason()` before importing DSPy (`modules/__init__.py:build_module`).
- `Evidence.as_dict()` copies its evidence and invalidation lists into the returned mapping (`modules/market.py:Evidence.as_dict`).

## Side Effects
- `Evidence` uses the system clock for its default `created_at` and generates a UUID-based `evidence_id` when `as_dict()` is called (`modules/market.py`).
- `build_module` imports DSPy and constructs a predictor when explicitly invoked in an enabled environment (`modules/__init__.py`).
- No durable writes or direct trade/execution calls.

## Verification
- Run: `python -m pytest -q tests/test_ai_dspy` from the repository root.
