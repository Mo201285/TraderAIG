# ARCHITECTURE_GAP_ANALYSIS

## Critical Gap 1 â€” Product model lags policy model
The repository contains sophisticated challenge/tournament policy reasoning, but the target architecture requires explicit product objects:
- provider family
- program template
- program instance
- lifecycle status
- archive/reporting semantics

Current state: mostly policy-centric.
Target state: policy + product + operations aligned.

## Critical Gap 2 â€” ForTraders adapter under-specifies tournament families
`providers/fortraders.py` currently exposes a valid read-only provider contract, but it does not yet clearly express:
- tournament hub
- monthly clash
- wednesday clash
- weekend crypto clash
- rotating MT5 account per event cycle

## Critical Gap 3 â€” Monthly tournament instance model not yet evidenced
The user-defined production model requires month-named instances such as:
- November Clash
- December Clash
- January Clash

Current audit evidence proves weekly and weekend tournament naming more directly than month-named monthly instances.

## Critical Gap 4 â€” Instance lifecycle not formalized at product layer
Target lifecycle:
- scheduled
- active
- ended
- locked
- archived

Current code strongly reasons about open/closed windows, but this is not yet the same as a first-class lifecycle entity exposed across account/provider/dashboard/reporting domains.

## Critical Gap 5 â€” P0 evidence chain is still incomplete for non-challenge domains
The challenge subsystem is ahead of many other areas in proof strength. Other domains still require deeper pass-level validation, especially:
- reconciliation path
- execution singularity
- tenancy isolation
- strategy promotion lifecycle
- commercial entitlements

## Strategic Implication
The correct path is **architecture consolidation**, not subsystem replacement.
