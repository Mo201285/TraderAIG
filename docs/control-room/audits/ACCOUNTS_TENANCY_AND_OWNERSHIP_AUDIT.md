# ACCOUNTS_TENANCY_AND_OWNERSHIP_AUDIT

## Audit Purpose
Determine whether TraderAIG currently behaves as a properly isolated institutional system for:
- user ownership
- account ownership
- subscription/entitlement boundaries
- account connection boundaries
- challenge/live separation
- acting principal enforcement

## Evidence Seen in This Pass
### Accounts domain exists
- `accounts/adoption.py`
- `accounts/connections.py`
- `accounts/isolation.py`
- `accounts/onboarding.py`
- `accounts/referral_attribution.py`
- `accounts/referral_rewards.py`
- `accounts/registry.py`
- `accounts/strategy_bindings.py`
- `accounts/supervisor.py`
- `accounts/worker_auth.py`

### Challenge and connection interaction exists
- `challenge/service.py`
- `accounts/connections.py`
- `operations/api.py`

### Strong signal from API layer
`operations/api.py` contains explicit ownership language and caller-ownership enforcement patterns. This is a positive sign.

## Positive Findings
- The codebase is clearly aware of the ownership problem.
- There is explicit effort to prevent path-parameter-based ownership violations.
- There is a visible distinction between account records and connection records.
- Challenge accounts appear to be treated as governed account types rather than loose labels.

## Unproven Areas in This Pass
- Hard proof of true multi-tenant isolation across all state domains
- Separation of canonical state by user/account where required
- Full entitlement propagation model
- Root owner model integration
- Isolation between real/challenge/tournament/live/paper at all execution and reporting layers

## Special Focus: Root Owner User
The architecture now requires one exceptional identity:
- `root_owner`
- permanent global full access
- billing exempt
- future-feature auto-enabled

This model exists in documents, but it has not yet been proven as a first-class implementation in the repository during this pass.

## Required P0 Follow-up
Deep-read required for:
- `accounts/registry.py`
- `accounts/isolation.py`
- `accounts/onboarding.py`
- `accounts/strategy_bindings.py`
- `accounts/supervisor.py`
- relevant identity/auth/governance files
- related tests for ownership and isolation

## Preliminary Judgment
The repository shows **ownership awareness** and likely meaningful implementation progress, but this audit pack does not yet certify full production-grade tenancy/isolation closure.
