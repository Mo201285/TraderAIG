# DSPy Programs

## Overview
This package defines the program catalogue and the ICT/SMC analysis implementation. The deterministic `ICTProgram.run` path composes market analyzers over structured market state (`programs/__init__.py`, `programs/ict.py`).

## Interface
- `ai.dspy.programs`: `PROGRAM_CATALOG`, `ProgramCatalogEntry`, `list_programs`, `resolve`, and `ICTProgram` (`programs/__init__.py`).
- `ICTProgram(symbol="XAUUSD", timeframe="M15")` exposes `run(market_state)` and `build()` (`programs/ict.py`).
- `MODULE_CHAIN` is ordered as `evaluate_session`, `classify_market_structure`, `analyze_liquidity`, `score_confluence` (`programs/ict.py`).

## Invariants
- The catalog currently registers `ict_scalping`; `resolve` raises `KeyError` for unknown ids (`programs/__init__.py`).
- `ICTProgram.run` uses structured state, computes a deterministic fused evidence result, and does not consume raw candles (`programs/ict.py`).
- DSPy construction is only attempted through `ICTProgram.build` and the gated `ICTProgramDSPy.build` path (`programs/ict.py`).

## Side Effects
- `ICTProgram.build` may import DSPy-backed modules after checking the runtime gate; it does not write program or registry state (`programs/ict.py:ICTProgramDSPy.build`).
- `ICTProgram.run` only allocates and returns in-memory `Evidence` values.

## Verification
- Run: `python -m pytest -q tests/test_ai_dspy` from the repository root.
