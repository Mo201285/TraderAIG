# DSPy Datasets

## Overview
This package adapts Strategy Lab observation JSONL records into structured examples for DSPy programs and optimizers. The implementation is `ai/dspy/datasets/strategy_lab.py`.

## Interface
- `ai.dspy.datasets`: `LAB_DIR`, `_LAB_DATA`, `corpus_summary`, `examples_for_program`, and `load_records` (`datasets/__init__.py`).
- `ASSETS`: supported default asset names `xauusd` and `btcusd`; `_rows_for_asset` reads one asset's observation file (`strategy_lab.py`).

## Invariants
- Reads are best-effort: a missing/unreadable file yields no rows, and malformed JSONL lines are skipped (`_rows_for_asset`).
- `load_records` preserves file append order and returns at most `limit` records; `examples_for_program` returns no examples for an unknown signature id (`load_records`, `examples_for_program`).
- This adapter does not mutate the Strategy Lab corpus (`strategy_lab.py` module contract).

## Side Effects
- Reads `research/strategy_lab/data/observations_{asset}.jsonl` relative to the repository root (`_LAB_DATA`, `_rows_for_asset`).
- No writes or network calls.

## Verification
- Run: `python -m pytest -q tests/test_ai_dspy` from the repository root.
