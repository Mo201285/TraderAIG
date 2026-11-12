# P3A_TOURNAMENT_HUB_BACKLOG

## Objective
Elevate the existing challenge/program subsystem into a complete ForTraders / Tournament Hub product architecture.

## Epic 1 â€” Provider Family Formalization
### Tasks
1. Extend ForTraders provider model to support:
   - real
   - challenge
   - tournament
2. document supported program families.
3. align provider descriptor with target architecture.

### Acceptance Criteria
- provider contract explicitly represents tournament family
- account-family ambiguity removed

## Epic 2 â€” Program Template Model
### Tasks
1. Add explicit templates for:
   - monthly_clash
   - wednesday_clash
   - weekend_crypto_clash
2. map market scope per template.
3. define default lifecycle and rule-binding behavior per template.

### Acceptance Criteria
- all three tournament families exist as formal templates

## Epic 3 â€” Program Instance Model
### Tasks
1. Add explicit program instance entity.
2. add instance ID, display name, start/end timestamps.
3. support month-named monthly display names:
   - November Clash
   - December Clash
   - etc.
4. bind MT5 account per instance.
5. bind rule profile per instance.

### Acceptance Criteria
- each real event cycle is represented as a separate instance
- historical cycles remain distinguishable

## Epic 4 â€” Lifecycle Automation
### Tasks
1. implement states:
   - scheduled
   - active
   - ended
   - locked
   - archived
2. automate transitions by time window.
3. preserve governance after window close.
4. archive completed cycles.

### Acceptance Criteria
- ended tournaments do not become unmanaged accounts
- closed cycles remain auditable and visible historically

## Epic 5 â€” Tournament Reporting and Console
### Tasks
1. add Tournament Hub Console surface.
2. show active, scheduled, ended, archived instances.
3. isolate PnL per instance.
4. isolate violations and trade counts per instance.
5. show MT5 account, rule profile, and lifecycle state.

### Acceptance Criteria
- operator can understand tournament state without reading raw bindings or policies

## Epic 6 â€” Governance and Execution Integration
### Tasks
1. confirm tournaments still route through single execution authority.
2. confirm risk mode is instance-specific.
3. confirm reconciliation/reporting isolate by instance.
4. confirm no cross-instance contamination.

### Exit Gate
P3A is complete when Tournament Hub becomes a first-class governed product subsystem, not just a hidden challenge-policy implementation.
