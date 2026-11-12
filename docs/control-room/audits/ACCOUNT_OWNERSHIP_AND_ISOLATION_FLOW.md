# ACCOUNT_OWNERSHIP_AND_ISOLATION_FLOW

## Objective
Describe the current ownership and isolation flow based on actual repository evidence.

## Strong Evidence Seen
- `accounts/isolation.py` explicitly defines deny-by-default semantics.
- `accounts/registry.py` separates registry vocabulary from authorization.
- `operations/api.py` contains ownership-related route thinking.
- connection and account lifecycles are already treated as separate concepts.

## Current Flow Interpretation
### 1. Account identity
An account is represented by venue identity plus server scope where relevant.

### 2. Registry layer
`accounts/registry.py` appears to centralize account vocabulary and account/connection distinctions.

### 3. Isolation layer
`accounts/isolation.py` appears to:
- distinguish auth-enforced from non-auth-enforced environments
- deny when ownership cannot be proven
- separate "own record" logic from hard account-guard logic

### 4. API layer
`operations/api.py` appears to consume ownership/isolation semantics rather than blindly trusting user-supplied account/user identifiers.

## Positive Architectural Signal
This codebase is not naive about ownership.
It explicitly recognizes that:
- authenticated enforcement and ownership filtering are different things
- account-scoped access must not be guessed
- unknown owner is not safe

## Remaining Gaps
- full production proof that all high-risk routes use the right guard
- proof that all execution/reporting/account views respect ownership boundaries
- proof of root owner model interaction with ordinary ownership checks

## Interim Conclusion
Ownership/isolation architecture is **substantially aware and directionally strong**, but final certification still requires route-by-route proof.
