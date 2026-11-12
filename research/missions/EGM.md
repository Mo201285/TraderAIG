# Research Missions

## Overview
Coordinates the durable research-mission lifecycle between the scored research queue, a deterministic four-role crew, and evidence-backed research packages.

## Interface
- `research.missions.service.ResearchMissionService`: `create`, `start`, `deliver`, `fail`, `get`, `list_all`, and `summary` operate on the mission repository, queue repository, and `ResearchKnowledgeFactory`.
- `research.missions.crew.compose_crew`: creates the `researcher`, `quant`, `data_analyst`, and `reviewer` task records for a non-empty brief; `CREW_ROLES` and `TASK_CLASS_BY_ROLE` define the order and task classes.
- `research.missions.intelligence.route` and `router_report`: map declared task classes to report-only local-model routes. `router_report` can use `ai.dspy.models.probe_local_models` and `ai.dspy.lm.LM_ENV`.

## Invariants
- `compose_crew` rejects an empty brief and deterministically creates the four roles; an unspecified model remains empty (`research/missions/crew.py`).
- `ResearchMissionService.start` refuses queue items already `completed` or `superseded`; a queued item is transitioned to `active`.
- `ResearchMissionService.deliver` requires a running mission and records its package before stamping the mission delivered; only then does it complete an active queue item. Package lineage validation is provided by `ResearchKnowledgeFactory.record_package`.
- `route` rejects task classes outside `TASK_CLASSES`; neither `route` nor `router_report` invokes a model (`research/missions/intelligence.py`).
- Payloads identify `is_authorisation: False` and `trade_authority: "risk/governor.py"`; this layer does not authorize or execute trades.

## Side Effects
- `ResearchMissionService.create`, `start`, `deliver`, and `fail` mutate the injected `ResearchMissionRepository` and/or `ResearchQueueRepository`; `deliver` also records a package through `ResearchKnowledgeFactory`.
- `router_report` may probe the configured local Ollama endpoint through `probe_local_models(timeout=1.5)` when no probe result is supplied. `route` itself is a deterministic report calculation.

## Verification
- From the repository root, run `python -m pytest -q` (test configuration is in `pyproject.toml`).
