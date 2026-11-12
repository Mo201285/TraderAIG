# P1_CORE_GOVERNANCE_BACKLOG

## Objective
Consolidate TraderAIG into one governed institutional core with unambiguous authority boundaries.

## Epic 1 â€” Authority Map Consolidation
### Goal
Prove and formalize one source for:
- decision authority
- risk authority
- execution authority
- audit authority
- reconciliation authority

### Tasks
1. Identify all code paths that can create execution intent.
2. Identify all code paths that can mutate order/position state.
3. Identify all code paths that can approve/reject trade candidates.
4. Map current audit/event logging surfaces.
5. Produce authority map with owner module per responsibility.

### Acceptance Criteria
- no duplicated authority roles remain undefined
- every critical action has one named owning module
- authority map is documented and reviewable

## Epic 2 â€” Governed Core Contracts
### Goal
Make core contracts explicit and stable.

### Tasks
1. Formalize candidate contract.
2. Formalize risk decision contract.
3. Formalize execution intent contract.
4. Formalize reconciliation result contract.
5. Formalize entitlement/ownership contract boundaries.

### Acceptance Criteria
- contract fields documented
- contract producers and consumers identified
- conflicting shapes removed or deprecated

## Epic 3 â€” Source-of-Truth Harmonization
### Goal
Remove ambiguity between documented source-of-truth layers.

### Tasks
1. Confirm canonical state owners.
2. Confirm venue truth owners.
3. Confirm persistence truth owners.
4. Confirm identity/entitlement truth owners.
5. Document override and conflict-resolution rules.

### Acceptance Criteria
- each critical data category has one named primary truth source
- no silent cross-domain fallback remains undocumented

## Exit Gate
P1 is complete when TraderAIG can be described as one governed core with explicit authorities, explicit contracts, and explicit source-of-truth rules.
