# Research Queue

## Overview
Scores research problems deterministically, stores them as queue items, and enriches reads with any cited evidence lineage.

## Interface
- `research.queue.priority.ResearchPriorityScorer`: `score`, `label_for`, and `dimensions`; `WEIGHTS`, `LOW_SCORE`, and `HIGH_SCORE` define the scoring policy.
- `research.queue.research_queue.ResearchQueueService`: `enqueue`, `enqueue_batch`, `get`, `list_all`, `start`, `complete`, `supersede`, and `summary`.
- Queue reads use `EvidencePlaneService.list_all` to resolve cited evidence IDs and compute `backed_trust`.

## Invariants
- `ResearchPriorityScorer.score` validates each of its six named dimensions (`expected_value`, `data_availability`, `research_cost`, `risk`, `novelty`, `reproducibility`) as a number in 0..1 and returns a weighted 0..100 score. `research_cost` and `risk` are inverted; `WEIGHTS` are checked to sum to 1.0.
- `ResearchQueueService.enqueue_batch` returns a receipt for each candidate and catches per-item `ValueError` so one invalid candidate does not stop the rest of the batch.
- Evidence lineage and `backed_trust` are derived from rows returned by `EvidencePlaneService`; missing IDs are reported in `evidence_ids_not_found`.
- Returned queue payloads carry `is_authorisation: False` and `trade_authority: "risk/governor.py"`; queue state is not trade authority.

## Side Effects
- `enqueue`, `start`, `complete`, and `supersede` mutate the injected `ResearchQueueRepository`; read methods access it and the evidence plane.
- `enqueue_batch` may persist accepted candidates while returning refusal receipts for invalid ones; it does not make the entire batch transactional.

## Verification
- From the repository root, run `python -m pytest -q` (test configuration is in `pyproject.toml`).
