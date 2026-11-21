# Reverse Engineering Agent (REA)

## Overview
Provides a declared, bounded adapter to the external `rea-agents` Node CLI and records investigation outcomes as research jobs, with optional ingestion of successful summaries into the Evidence Plane.

## Interface
- `research.rea.registry.ReaRegistry`: `list`, `get`, and `summary` expose the declared `ReaCapability` roster.
- `research.rea.adapter.ReaAdapter`: `available`, `status`, and `run`; `KNOWN_COMMANDS` and `OUTCOMES` define accepted commands and the closed result vocabulary. `ReaEngineUnavailable` represents an optionally raised runtime-precondition failure.
- `research.rea.service.ReaService`: `health`, `capabilities`, `investigate`, `get`, `list_all`, `count`, `summary`, `job_evidence`, and `review_observation`.

## Invariants
- `ReaAdapter.run` accepts only `KNOWN_COMMANDS` and a valid target; it builds an argv list and calls `subprocess.Popen(..., shell=False)`. Temporary output files bound memory use; it enforces a timeout and `DEFAULT_MAX_OUTPUT_BYTES` ceiling and returns a value in `OUTCOMES`.
- `ReaService.investigate` checks `ReaRegistry` before creating a job, records the job before invoking the adapter, and closes unsuccessful outcomes as failed rather than leaving a running job.
- Only completed investigations can be fed by `ReaService._feed`; they enter as `REA_EVIDENCE_SOURCE_KIND == "internal"` through `EvidencePlaneService.ingest`. Job summaries are bounded and do not store the full engine graph.
- Completed summaries keep engine observations, inferences, and unknowns in separate bounded fields. Only observations can receive a human disposition; the append-only review ledger is separate from the terminal job record.
- Supported dispositions are `needs_verification`, `needs_external_research`, and `dismissed`. They are triage labels, not validation results; they do not enqueue external research or send data to a model.
- Results identify `is_authorisation: False` and `trade_authority: "risk/governor.py"`; REA capability declarations and findings do not grant action authority.

## Side Effects
- `ReaAdapter.run` launches the locally resolved Node executable and REA package against the specified target. It does not invoke a shell or use `npx`.
- `ReaService.investigate` mutates `ReaJobRepository`; with `feed_evidence=True` after a successful run it also writes to the Evidence Plane repository.
- `POST /rea/jobs/{job_id}/observations/{observation_id}/review` appends an authenticated operator disposition and rationale; it is not service-token enabled.
- Adapter discovery reads `REA_NODE_BIN`, `REA_RUNTIME_DIR`, the configured runtime locations, and `PATH`; an absent engine is reported as unavailable.

## Verification
- From the repository root, run `python -m pytest -q` (test configuration is in `pyproject.toml`).
