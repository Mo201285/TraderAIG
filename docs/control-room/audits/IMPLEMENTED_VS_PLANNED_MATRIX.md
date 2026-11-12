# IMPLEMENTED_VS_PLANNED_MATRIX

| Domain | Current Evidence | Status | Gap to Target |
|---|---|---|---|
| Governance Core | Present in architecture/docs and API/auth layers | Partial | Needs full source-of-truth reconciliation |
| Decision Layer | `decision/` domain present | Partial | Needs end-to-end proof against live execution path |
| Risk Governor | `risk/` + challenge enforcement logic present | Partial-Strong | Needs full integrated risk map across all account types |
| Execution Authority | `execution/` + MT5/CEX surfaces present | Partial | Must prove single authority with no EA/Python duplication |
| Reconciliation | Mentioned in docs/live requirements | Partial | Needs explicit current proof from code/tests/runtime |
| Accounts & Tenancy | `accounts/` domain present | Partial | Must prove hard isolation and ownership enforcement end-to-end |
| ForTraders Provider | `providers/fortraders.py` present | Implemented-Partial | Needs tournament family expansion |
| Challenge Logic | `challenge/` domain rich and tested | Implemented-Strong | Needs product formalization |
| Tournament Programs | `wednesday-clash`, `weekend-crypto-clash` evidenced | Implemented-Partial | Needs monthly named-instance model and hub lifecycle |
| Research Intelligence | `research/` wide domain present | Partial | Needs direct current-state capability mapping |
| Strategy Lab / Forge | Present in docs and research tree | Partial | Needs actual pipeline proof and acceptance mapping |
| Operations | `operations/` rich domain present | Implemented-Partial | Needs runtime verification by feature group |
| Dashboard / Control Center | `TAIG Dash` present | Partial | Needs tournament/operator experience integration |
| Commercial / Offers | `offers/`, referrals, eligibility pieces present | Partial | Needs product flow verification |
| Digital Economy | present in vision/docs/accounts files | Planned/Partial | Not production core; defer until core closure |
| Adaptive Dynamic Layer | architectural target only | Planned | Needs staged implementation after core proof |
