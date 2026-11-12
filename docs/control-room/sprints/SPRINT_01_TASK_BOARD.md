# SPRINT_01_TASK_BOARD

## Sprint Objective
Reduce architectural ambiguity in the governed core before product expansion.

## Status Legend
- `pending`
- `in_progress`
- `blocked`
- `ready_for_review`
- `done`

---

## Workstream A â€” Execution Authority
| ID | Task | Status | Depends On | Output |
|---|---|---|---|---|
| S1-A1 | classify MT5 execution components | pending | none | component role map |
| S1-A2 | classify CEX execution components | pending | none | component role map |
| S1-A3 | trace candidate-to-order MT5 path | pending | S1-A1 | authority path note |
| S1-A4 | trace candidate-to-order CEX path | pending | S1-A2 | authority path note |
| S1-A5 | define single authority conclusion | pending | S1-A3, S1-A4 | decision update |

## Workstream B â€” Reconciliation
| ID | Task | Status | Depends On | Output |
|---|---|---|---|---|
| S1-B1 | identify reconciliation owner modules | pending | none | owner map |
| S1-B2 | trace venue sync responsibilities | pending | S1-B1 | sync responsibility note |
| S1-B3 | trace mismatch handling path | pending | S1-B1 | mismatch table |
| S1-B4 | trace restart recovery path | pending | S1-B2, S1-B3 | recovery note |
| S1-B5 | define reconciliation closure status | pending | S1-B4 | closure summary |

## Workstream C â€” Accounts / Isolation
| ID | Task | Status | Depends On | Output |
|---|---|---|---|---|
| S1-C1 | map account registry ownership flow | pending | none | ownership map |
| S1-C2 | map isolation guard behavior | pending | S1-C1 | guard behavior note |
| S1-C3 | identify route-level ownership assumptions | pending | S1-C1, S1-C2 | API ownership note |
| S1-C4 | map root-owner dependency points | pending | S1-C1 | owner dependency note |
| S1-C5 | define isolation closure gap list | pending | S1-C3, S1-C4 | gap summary |

## Workstream D â€” Tournament Hub Preparation
| ID | Task | Status | Depends On | Output |
|---|---|---|---|---|
| S1-D1 | align challenge code to product vocabulary | pending | none | vocabulary map |
| S1-D2 | identify provider family change points | pending | S1-D1 | provider delta note |
| S1-D3 | identify template/instance insertion points | pending | S1-D1 | model insertion note |
| S1-D4 | identify MT5-per-cycle mapping seam | pending | S1-D2, S1-D3 | mapping note |
| S1-D5 | define P3A code slices | pending | S1-D4 | implementation slice closure |

---

## Blockers Register
| Blocker ID | Description | Impact | Owner | Status |
|---|---|---|---|---|
| BL-01 | exact live execution authority not yet proven | P1/P2 | architecture | open |
| BL-02 | reconciliation owner not fully certified | P2 | architecture | open |
| BL-03 | root owner code implementation not yet proven | P3/commercial | architecture | open |
| BL-04 | tournament product model not yet implemented as first-class runtime objects | P3A | product/architecture | open |

---

## Daily Use Guidance
For each task moved to `in_progress`, record:
- files inspected
- tests inspected or run
- risks discovered
- conclusion reached
- whether new blockers were created
