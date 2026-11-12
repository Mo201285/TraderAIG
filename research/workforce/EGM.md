# AI Workforce

## Overview
Defines the canonical workforce roster, an explicit action gateway, and a proposal journal for bounded seat assignments.

## Interface
- `research.workforce.registry.WorkforceRegistry` and `WorkforceSeat`: read-only access to `SEATS`, `LAYER_ORDER`, and seat descriptions.
- `research.workforce.gateway.AIActionGateway.request` returns an `AIActionDecision`; `ALLOWED_ACTIONS`, `FORBIDDEN_ACTIONS`, and `_ACTION_ALIASES` define accepted, refused, and normalized action names.
- `research.workforce.service.WorkforceService`: roster and proposal reads, `propose`, and `request_action`; `WorkerProposalStore` allocates IDs and reads/writes proposal rows.

## Invariants
- `WorkforceRegistry` is a static, read-only roster; `SEATS` declares ten seats and does not infer a runtime agent exists.
- `AIActionGateway` allows only `propose`; forbidden governance, risk, production, and trade actions are refused, as are unknown actions.
- `WorkforceService.propose` requires a declared seat and non-empty brief, creates an advisory proposal, and sets `executed` false. It does not execute the task.
- Proposals contain no trade-permission field and carry `is_authorisation: False` and `trade_authority: "risk/governor.py"`.

## Side Effects
- `WorkerProposalStore.record` mutates its in-memory journal and writes JSON only when the store is configured with a path; `load` reads that file when present.
- `WorkforceService.propose` records a proposal after the gateway allows the `propose` action. `request_action` returns a gateway decision; this service does not call an AI model or place orders.

## Verification
- From the repository root, run `python -m pytest -q` (test configuration is in `pyproject.toml`).
