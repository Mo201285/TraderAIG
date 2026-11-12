# DSPy Signatures

## Overview
This package declares plain-data signature contracts and materializes them as DSPy signature classes only when requested (`signatures/contracts.py`).

## Interface
- `ai.dspy.signatures`: `SIGNATURE_SPECS`, `SignatureSpec`, and `make_signatures` (`signatures/__init__.py`).
- `SIGNATURE_SPECS_RAW` currently defines `analyze_liquidity`, `classify_market_structure`, `evaluate_session`, `score_confluence`, and `draft_review` (`contracts.py`).
- `make_signatures(program_ids=None)` returns a mapping from ids to generated signature classes (`contracts.py`).

## Invariants
- Signature specifications are inspectable Python data and importing the package does not import DSPy (`contracts.py`).
- `make_signatures` checks `runtime.disabled_reason()` before importing DSPy and raises `KeyError` for unknown ids (`contracts.py:make_signatures`).
- The generated class fields follow each spec's declared input and output names (`contracts.py:make_signatures`).

## Side Effects
- Calling `make_signatures` in an enabled environment imports DSPy and dynamically creates Python classes; no files or registry data are written.

## Verification
- Run: `python -m pytest -q tests/test_ai_dspy` from the repository root.
