# DSPy Program Evolution

## Overview
`ai.dspy` provides the gated research/evolution layer: status and model inspection, structured program signatures, deterministic evaluation and fallback programs, optimization through a subprocess harness, and candidate-version reporting. Its import surface is assembled in `ai/dspy/__init__.py`.

## Interface
- Package exports in `ai/dspy/__init__.py`: `GATE_ENV`, `disabled_reason`, `enabled`, `status`, `SIGNATURE_SPECS`, `SignatureSpec`, `make_signatures`, `AIProgramCompiler`, `AIProgramsDisabled`, `run_optimization`, `run_worker`, `score_trade`, `trading_metric`, `optimize_program`, `configure_lm`, `lm_spec`, `AIProgramVersion`, `ProgramRegistry`, `governance_report`, `dspy_metric`, `pipeline_refine`, `score_results`, and `pipeline_enabled`.
- [Datasets](./datasets/EGM.md): Strategy Lab observation readers and signature-shaped examples.
- [Evaluators](./evaluators/EGM.md): deterministic trade metrics and callable-program evaluation.
- [Modules](./modules/EGM.md): evidence structures and lazy DSPy module construction.
- [Optimizers](./optimizers/EGM.md): trainset preparation, optimizer selection, and compilation.
- [Programs](./programs/EGM.md): program catalogue and ICT/SMC program.
- [Registry](./registry/EGM.md): JSON-backed program-version metadata and artifact references.
- [Signatures](./signatures/EGM.md): serializable signature specifications and lazy DSPy signatures.

## Invariants
- `runtime.py` reports availability from `TRADERAIG_DSPY_ENABLED=1`, an installed `dspy` package, and a configured provider key. DSPy imports are lazy; runtime-backed factories and optimization check the gate before importing it, while `lm.py:configure_lm` checks provider configuration and is intended for worker use.
- `harness.py` runs worker operations in a child Python process with a timeout. `optimizers/run.py` checks the gate, corpus, and provider configuration before importing DSPy.
- The default evaluation and program paths are deterministic Python paths; they do not require importing DSPy (`evaluators/metrics.py`, `programs/ict.py`).
- `governance.py:governance_report` is read-only and report-only. Successful `AIProgramCompiler.optimize()` records a candidate; this layer does not perform approval or live execution.

## Side Effects
- `models.py:probe_local_models` makes a bounded HTTP request to the local Ollama tags endpoint `http://127.0.0.1:11434/api/tags`.
- `harness.py:run_worker` starts `ai/dspy/worker.py` as a subprocess; optimization may contact the configured language-model provider.
- `compiler.py:AIProgramCompiler.optimize` can write compiled artifacts and registry metadata beneath `ai/dspy/registry/data`; `registry/programs.py:ProgramRegistry` reads and writes its JSON registry there.
- `intake.py:save_proposal` writes a JSON dossier under the registry's `proposals` directory (or a caller-supplied directory).
- `connect.py:pipeline_refine` is opt-in via `TRADERAIG_DSPY_PIPELINE=1` and an enabled runtime; on success it can mutate an `Evidence` instance in memory or add `dspy_refined` to a dictionary.
- Dataset adapters read Strategy Lab observation JSONL files under `research/strategy_lab/data`; they do not write those files.

## Verification
- Run: `python -m pytest -q tests/test_ai_dspy` from the repository root.
