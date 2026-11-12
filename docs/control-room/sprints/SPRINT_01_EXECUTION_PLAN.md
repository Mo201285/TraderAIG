# SPRINT_01_EXECUTION_PLAN

## Sprint Theme
**Stabilize the governed core before expanding product complexity.**

This sprint is not about adding broad new features.
It is about removing the highest structural ambiguity discovered during P0.

## Sprint Goal
By the end of Sprint 01, TraderAIG should have:
1. a clearer execution-authority map
2. a clearer reconciliation ownership map
3. a sharper account/isolation proof surface
4. a concrete starting point for Tournament Hub product formalization

---

## Sprint Scope
### Included
- execution authority clarification
- reconciliation ownership clarification
- account isolation proof mapping
- challenge/tournament model preparation
- documentation-to-code alignment updates

### Excluded
- large UI redesign
- digital economy implementation
- broad adaptive layer implementation
- non-critical growth features

---

## Work Package 1 â€” Execution Authority Clarification
### Objective
Resolve the highest-risk ambiguity in the current system: who really owns live execution.

### Tasks
1. Read and classify MT5 execution path modules.
2. Read and classify CEX execution path modules.
3. Map order-origin path from approved candidate to venue call.
4. Document whether EA is authority, peer, or transport endpoint.
5. Produce final execution authority role map.

### Output
- updated execution authority notes
- exact component-role table
- implementation changes backlog if ambiguity remains in code

### Acceptance
- one clear MT5 execution authority path documented
- one clear CEX execution authority path documented
- no component left unclassified

---

## Work Package 2 â€” Reconciliation Ownership Clarification
### Objective
Determine where reconciliation truly lives and what remains unproven.

### Tasks
1. identify reconciliation owner module(s)
2. identify mismatch detection logic
3. identify recovery/restart behavior
4. identify venue-truth vs canonical-state arbitration path
5. document unresolved gaps

### Output
- reconciliation ownership map
- mismatch state table
- restart recovery note

### Acceptance
- reconciliation owner named
- mismatch lifecycle described
- restart/recovery behavior documented

---

## Work Package 3 â€” Accounts / Ownership / Isolation Closure Prep
### Objective
Tighten the proof chain around account ownership and isolation.

### Tasks
1. map account registry ownership model
2. map account guard vs auth-enforced behavior
3. map visible account surface behavior
4. identify root-owner implications on ownership model
5. document remaining enforcement gaps

### Output
- ownership flow note
- isolation proof map
- root-owner implementation dependency note

### Acceptance
- ownership rules are explicit
- gaps are listed without ambiguity

---

## Work Package 4 â€” Tournament Hub Preparation
### Objective
Prepare the current challenge subsystem for P3A implementation work.

### Tasks
1. align current challenge code to product spec terminology
2. identify where template/instance structures should live
3. identify where MT5 account-per-cycle mapping belongs
4. identify where lifecycle states should be introduced
5. convert P3A spec into implementation slices

### Output
- tournament implementation slice map
- first code-target candidates for P3A

### Acceptance
- P3A can begin from code-aware slices, not abstract architecture only

---

## Sprint Deliverables
- `MT5_EXECUTION_PATH_ANALYSIS.md`
- `CEX_EXECUTION_PATH_ANALYSIS.md`
- `RECONCILIATION_OWNERSHIP_MAP.md`
- `ACCOUNT_OWNERSHIP_AND_ISOLATION_FLOW.md`
- `TOURNAMENT_HUB_IMPLEMENTATION_SLICE_MAP.md`
- updated backlog notes if new blockers appear

---

## Sprint Risks
1. historical docs may overstate current readiness
2. execution authority may still be spread across runtime seams
3. reconciliation may be partially implemented but not centrally owned
4. root-owner concept may exist only in architecture, not code
5. tournament subsystem may need schema work earlier than expected

---

## Sprint Success Definition
Sprint 01 is successful if it reduces ambiguity, not if it adds many features.

The correct outcome is:
- less uncertainty
- fewer hidden assumptions
- sharper next-step execution

That is the right institutional move at this stage of TraderAIG.
