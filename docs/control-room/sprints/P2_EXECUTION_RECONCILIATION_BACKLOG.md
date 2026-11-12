# P2_EXECUTION_RECONCILIATION_BACKLOG

## Objective
Prove and harden one production-safe execution and reconciliation path.

## Epic 1 â€” Single Execution Authority Proof
### Tasks
1. Trace all execution entrypoints in Python runtime.
2. Trace MT5 EA / bridge responsibilities.
3. Trace CEX route responsibilities.
4. Classify each component as:
   - authority
   - adapter
   - transport
   - observer
   - reporting only
5. Remove or constrain any ambiguous execution-origin path.

### Acceptance Criteria
- exactly one live execution authority per venue path
- no uncontrolled parallel order-origin path
- bridge/EA roles documented unambiguously

## Epic 2 â€” Order Lifecycle Integrity
### Tasks
1. Map intent -> order -> ack -> fill -> position -> close path.
2. Confirm idempotency mechanism ownership.
3. Confirm duplicate-order prevention.
4. Confirm partial-fill behavior.
5. Confirm rejection-class reporting path.

### Acceptance Criteria
- order lifecycle stages are explicit
- duplicate prevention is documented and tested
- rejection semantics are machine-readable and consistent

## Epic 3 â€” Reconciliation Runtime Closure
### Tasks
1. Identify reconciliation owner module.
2. Confirm venue/internal state comparison logic.
3. Confirm mismatch state handling.
4. Confirm restart/disconnect recovery behavior.
5. Confirm execution truth reporting relation to reconciliation.

### Acceptance Criteria
- mismatches have explicit states and handling
- restart recovery does not silently reset live truth
- reconciliation is not merely documented; it is operationally attributable

## Epic 4 â€” Production Gate
### Tasks
1. Define production execution gate checks.
2. Define live-arming preconditions.
3. Define emergency stop / lock conditions.
4. Define proof required before live production approval.

### Exit Gate
P2 is complete when a portfolio manager or operator can trace every live order back to one governed authority and one reconciliation path.
