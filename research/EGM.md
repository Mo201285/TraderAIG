# Research Blueprint

## Overview
The research subtree contains the Evidence Plane and Research Knowledge Factory alongside queueing, source/partner registries, mission orchestration, the Strategy Lab, REA investigation, and workforce proposal services. Durable domain records are delegated to repositories or explicitly configured local stores. These components report research state and proposals; they do not grant trade authority.

## Interface
- `research.evidence_plane.EvidencePlaneService`: `ingest`, `classify`, `advance_trust`, `get`, `list_all`, and `summary` provide evidence intake, classification, trust progression, and reads.
- `research.knowledge.ResearchKnowledgeFactory`: `record_package`, `get`, `list_all`, `summary`, and `growth` record/read packages with resolved evidence lineage.
- Child contracts: [Missions](./missions/EGM.md), [Queue](./queue/EGM.md), [REA](./rea/EGM.md), [Sources](./sources/EGM.md), [Strategy Lab](./strategy_lab/EGM.md), and [AI Workforce](./workforce/EGM.md).

## Invariants
- `EvidencePlaneService.ingest` delegates source-kind validation, content-hash de-duplication, and trust-level recording to `EvidenceRepository`; external items start at `EXTERNAL_START_LEVEL`, while `internal` items start at `INTERNAL_START_LEVEL`. `advance_trust` delegates the ladder transition to the repository.
- `ResearchKnowledgeFactory.record_package` delegates package recording to `ResearchPackageRepository`; package reads resolve cited IDs against `EvidencePlaneService.list_all` and expose missing IDs and `backed_trust` rather than asserting lineage.
- Evidence and package responses carry `is_authorisation: False` and name `risk/governor.py`; neither evidence trust nor package content is a trading authorization.

## Side Effects
- Evidence mutations (`ingest`, `classify`, `advance_trust`) write through `EvidenceRepository`; package recording writes through `ResearchPackageRepository`. Read methods query those repositories and may also read evidence rows to enrich package lineage.
- This subtree also contains the queue, mission, source, partner, REA, strategy-lab, and workforce side effects described in the linked contracts; integrations are initiated only by their explicit service methods.

## Verification
- From the repository root, run `python -m pytest -q` (the test suite is configured by `pyproject.toml`).
