# Research Sources

## Overview
Defines domain services for the durable source registry and evidence-partner roster used to describe research inputs and their attribution.

## Interface
- `research.sources.registry.SourceRegistryService`: `register`, `get`, `list_all`, `update`, `set_status`, `mark_synced`, and `summary`.
- `research.sources.partners.PartnerService`: `register`, `get`, `list_all`, `set_status`, and `summary`.
- The services delegate persistence and field validation to `SourceRegistryRepository` and `EvidencePartnerRepository` in `persistence.repositories_accounts`.

## Invariants
- Source and partner records describe knowledge inputs; returned service payloads carry `is_authorisation: False` and `trade_authority: "risk/governor.py"`.
- `SourceRegistryService.summary` derives totals, per-type/per-kind counts, active count, and synced count from repository rows rather than fixed values.
- `PartnerService` delegates partner lifecycle and attribution validation to `EvidencePartnerRepository`; evidence acceptance by partner is enforced by `EvidencePlaneService.ingest`, not by the roster read methods.

## Side Effects
- `register`, `update`, `set_status`, and `mark_synced` mutate the injected repository. `get`, `list_all`, and `summary` read repository state.
- These services do not fetch external source content or execute trades.

## Verification
- From the repository root, run `python -m pytest -q` (test configuration is in `pyproject.toml`).
