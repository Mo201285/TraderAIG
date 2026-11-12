# DSPy Program Registry

## Overview
This package stores DSPy program-version metadata and resolves optional serialized-program artifacts. Its registry implementation is a best-effort JSON store (`registry/programs.py`).

## Interface
- `ai.dspy.registry`: `AIProgramVersion`, `ProgramRegistry`, `ProgramStatus`, `DEFAULT_PATH`, and `REGISTRY_DIR` (`registry/__init__.py`).
- `ProgramRegistry` provides `load`, `save`, `add`, `latest`, `set_status`, and `as_dict`; `resolve_artifact(raw)` resolves artifact references (`registry/programs.py`).
- `ProgramStatus` values are `research`, `candidate`, `validated`, `paper`, `production`, and `quarantined` (`registry/programs.py`).

## Invariants
- A missing or malformed registry file loads as an empty list (`ProgramRegistry.load`).
- Artifact references are resolved relative to `REGISTRY_DIR` when possible; stale absolute references may be recovered by filename under `PROGRAMS_DIR` (`resolve_artifact`).
- `add` replaces the same program/version pair before saving (`ProgramRegistry.add`).

## Side Effects
- `ProgramRegistry.save`, `add`, and a successful `set_status` create the parent directory as needed and write `ai/dspy/registry/data/programs.json` by default (`DEFAULT_PATH`, `ProgramRegistry`).
- The compiler may place serialized artifacts under `ai/dspy/registry/data/programs` (`compiler.py:AIProgramCompiler.optimize`).

## Verification
- Run: `python -m pytest -q tests/test_ai_dspy` from the repository root.
