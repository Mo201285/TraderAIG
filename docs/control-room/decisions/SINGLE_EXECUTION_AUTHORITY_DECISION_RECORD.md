# SINGLE_EXECUTION_AUTHORITY_DECISION_RECORD

## Decision Objective
Define the architectural position TraderAIG must take regarding execution authority, based on the repository evidence audited so far.

## Why This Decision Matters
Institutional readiness fails immediately if more than one component can become the real order-origin authority for the same account/venue path without one governed owner.

In TraderAIG, the repository already contains:
- Python execution engine
- MT5 adapter
- MT5 bridge
- MT5 EA artifacts
- live engine orchestration
- CEX engine paths
- worker-related execution surfaces

This is not itself a defect.
The defect exists only if these remain **unclassified** or **independently live-capable** in overlapping authority scope.

---

## Current Repository Reading
### Components observed
| Component | Observed role | Current interpretation |
|---|---|---|
| `execution/engine.py` | order construction + simulated execution path | internal execution engine / simulation-capable |
| `execution/mt5_adapter.py` | live MT5 terminal facade | venue adapter with live execution capability |
| `execution/bridge.py` | file bridge to MT5 EA | transport layer / terminal communication seam |
| `mt5/TraderAIG.mq5` | EA-side terminal logic | terminal-side executor/bridge peer |
| `operations/live_engine.py` | orchestrates live loops and executors | orchestration layer |
| `execution/execution_truth.py` | per-venue execution truth reporting | reporting/measurement layer |
| `execution/cex/*` | CEX-side execution connectivity | venue adapter / gateway family |
| `execution/worker_client.py` | remote/local worker interaction | distributed execution support surface |

### Preliminary risk
Without a formal decision record, these components can be misread by future development as multiple acceptable places to originate execution.

---

## Required Classification Model
Every execution-related component in TraderAIG must be forced into one of these roles only:

1. **Execution Authority**
2. **Venue Adapter**
3. **Transport Bridge**
4. **Orchestrator**
5. **Observer / Reporter**
6. **Simulation-only path**

No component may remain semantically between two of them.

---

## Architectural Decision
### Decision 1
TraderAIG must operate with **exactly one execution authority per live venue path**.

This means:
- one authority for MT5 live execution path
- one authority for CEX live execution path
- no dual-origin live path for the same account/venue combination

### Decision 2
`operations/live_engine.py` should be treated as **orchestration**, not authority.
It may drive loops and call the execution path, but it should not become an alternative authority to the governed execution core.

### Decision 3
`execution/mt5_adapter.py` should be treated as the **MT5 venue adapter** unless proven otherwise by deeper runtime audit.
It should expose venue operations and live terminal interaction, but authority should remain conceptually above it.

### Decision 4
`execution/bridge.py` and the MT5 EA path should be treated as **transport / adapter-side delivery mechanisms**, not separate business authority layers.

### Decision 5
`execution/engine.py` in its current form should be treated as:
- simulation / internal order-flow engine
- or canonical execution-authority core

but **not both ambiguously**.
This must be resolved in the next proof pass.

### Decision 6
`execution/execution_truth.py` is explicitly **not execution authority**.
It is a truth/reporting layer and must remain read-only.

---

## Provisional Role Assignment
### MT5 path
| Layer | Provisional role |
|---|---|
| `operations/live_engine.py` | Orchestrator |
| `execution/engine.py` | Candidate authority core or simulation path (unresolved) |
| `execution/mt5_adapter.py` | Venue adapter |
| `execution/bridge.py` | Transport bridge |
| `mt5/TraderAIG.mq5` | Terminal-side execution peer |
| `execution/execution_truth.py` | Observer / reporter |

### CEX path
| Layer | Provisional role |
|---|---|
| `operations/cex_engine.py` | Orchestrator |
| `execution/cex/*` | Venue adapter / gateway family |
| central governed layer | must remain authority owner |

---

## Open Decision That Must Be Closed Next
The largest unresolved point is:

> Is `execution/engine.py` the canonical execution authority core, or is live authority already effectively embedded inside venue-specific adapters and engines?

This cannot remain implicit.

---

## Required Follow-up Work
To finalize this decision record, the next audit must directly prove:
1. how risk-approved candidates become live order intents
2. where final live order emission happens for MT5
3. where final live order emission happens for CEX
4. whether the EA can create business execution state independently
5. whether worker paths can originate live orders outside the canonical authority

---

## Acceptance Criteria for Closure
This decision record becomes closed only when:
- every execution-capable component has one role only
- one authority per live venue path is explicitly named
- no overlapping order-origin path remains undefined
- MT5 EA role is explicitly bounded
- CEX live path is explicitly bounded

---

## Interim Governance Rule
Until the next proof pass closes the open question, TraderAIG should be governed under this safety assumption:

> **No component other than the designated governed execution authority may be allowed to evolve into an independent live order-origin path.**

Any ambiguous component must be treated as restricted until explicitly classified.
