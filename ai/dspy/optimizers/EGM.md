# DSPy Optimizers

## Overview
This package prepares examples from the Strategy Lab corpus, resolves an available DSPy optimizer, and compiles a signature-backed module (`optimizers/run.py`, `optimizers/registry.py`).

## Interface
- `ai.dspy.optimizers`: `OPTIMIZER_PRIORITY`, `optimizer_names`, `resolve_optimizer`, `optimize_program`, `build_trainset`, and `default_signature` (`optimizers/__init__.py`).
- `optimize_program(program_id="ict_scalping", trials=6, bootstrap=None, max_examples=50, metric=None)` returns a report dictionary (`optimizers/run.py`).

## Invariants
- `optimize_program` checks the runtime gate, builds a non-empty corpus, and validates provider configuration before importing DSPy (`optimizers/run.py:optimize_program`).
- Default optimizer preference is `GEPA`, `MIPROv2`, then `BootstrapFewShot`; local provider preference is `BootstrapFewShot`, `MIPROv2`, then `GEPA` (`optimizers/registry.py`).
- The runner returns failure reports for gate, corpus, provider, or optimizer problems instead of presenting them as successful optimization (`optimizers/run.py:optimize_program`).

## Side Effects
- An enabled compilation imports/configures DSPy and may invoke the configured language-model provider (`optimizers/run.py:optimize_program`, `lm.py:configure_lm`).
- The optimizer runner itself returns a report and does not persist registry entries; `AIProgramCompiler.optimize()` owns candidate persistence (`compiler.py`).

## Verification
- Run: `python -m pytest -q tests/test_ai_dspy` from the repository root.
