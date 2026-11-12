# RECONCILIATION_OWNERSHIP_MAP

## Objective
Establish the provisional ownership structure of reconciliation responsibilities pending deeper code proof.

## Repository Signals Already Seen
- execution truth reporting exists
- MT5 adapter performs sync duties
- live engine references reconciliation behavior
- architecture documents treat reconciliation as a core layer

## Provisional Ownership Hypothesis
### Likely layers
1. **Venue sync layer**
   - account sync
   - position sync
   - history sync
   - market sync

2. **Canonical state update layer**
   - internal truth state updates

3. **Execution truth / reporting layer**
   - measured reporting of actual execution vs intent

4. **Mismatch handling / policy layer**
   - not fully proven yet in this audit set

## Strong Current Signal
The repository clearly distinguishes:
- intent
- venue truth
- canonical state
- execution truth reporting

This is a strong architectural sign.

## Unclosed Questions
- which module definitively owns mismatch arbitration?
- where is the canonical "final say" after divergence?
- how are orphan positions or out-of-band fills handled?
- how is restart recovery reconciled against venue state?

## Provisional Map
| Responsibility | Likely owner | Confidence |
|---|---|---|
| venue sync | `execution/mt5_adapter.py` | medium-high |
| internal state mutation | core/canonical state layer | medium |
| execution truth reporting | `execution/execution_truth.py` | high |
| mismatch arbitration | unresolved | low |
| restart recovery | unresolved/partial | low |

## Interim Decision
Reconciliation should be treated as **partially implemented and not yet ownership-closed** until mismatch arbitration and restart truth recovery are directly proven.
