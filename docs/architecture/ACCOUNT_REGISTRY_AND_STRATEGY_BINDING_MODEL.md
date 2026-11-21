# Durable Multi-Account Registry, Runtime & Account↔Strategy Binding Model (P1)

> **Date:** 2026-11-19
> **Goal:** Define and consolidate the durable model for multi-account identity/ownership, connections/runtime processes, and account↔strategy bindings as governed, account-scoped primitives (no trade authority in bindings).

## 1. Current implementation (baseline)

### 1.1 Identity & ownership
- **`accounts` (`AccountRecord`)**: opaque `account_id` (system key) with unique `(venue, venue_login, venue_server)`, `owner_user_id`, status/provider/program metadata, per-account risk policy fields. Avoids login-only identity collisions across servers.
- **`account_identity` (`AccountIdentityRecord`)**: indirection for legacy login-keyed challenge records (baselines/states) without rewriting their PKs.
- **Ownership/tenancy:** isolation and ownership checks enforced in service/API layers; principals/users managed via identity/governance.

### 1.2 Connections & runtime
- **`account_connections` (`AccountConnectionRecord`)**: per-account connection kind, credential slot (vault reference, never secrets), status/heartbeat/errors, and engine process metadata (`pid`, `port`, `instance`) to support supervised per-account workers and restart reconciliation.
- **Runtime surfaces:** account runtime/worker and Decision Desk control/status endpoints exist; one MT5 terminal session is process-bound (supervised worker per account/port model).

### 1.3 Account↔strategy binding
- **`account_strategy_bindings` (`AccountStrategyBindingRecord`)**: unique `(account_id, strategy_id, variant_hash)` with status/governance state, risk/session overrides, audit fields (`bound_by_user_id/at`). Repository supports bind/get/list/set_status/unbind.
- **Invariant:** binding is **permission to be considered**, not execution authority. Live eligibility/trade permission is decided by Risk Governor + promotion/governance + challenge/policy/entitlements at decision time.

## 2. Target model properties

1. **Canonical identity:** all runtime, execution, challenge, and analytics records reference the opaque `account_id`; venue login/server remain attributes/refs.
2. **Strong ownership & isolation:** every account-scoped read/write/control path enforces owner/admin authorization and tenant isolation.
3. **Durable runtime state:** supervised process state (pid/port/instance/health) is persisted and reconcilable after restart; no orphaned/duplicate workers per account.
4. **Explicit binding lifecycle:** bindings capture which approved strategy variants an account may consider, under which governance/risk/session constraints; changes are audited.
5. **Strategy assets remain research-plane:** no per-account fork of strategy parameters/validation truth; binding references registry/version/hash.

## 3. Gaps & actions

| Area | Gap | Action | Priority |
|---|---|---|---|
| End-to-end `account_id` linkage | Some legacy/live paths may still key by login or in-memory state | Audit and propagate `account_id` across challenge, execution persistence, decision/desk, and analytics | P0/P1 |
| Runtime supervision & reconciliation | Process liveness vs recorded state can drift; multi-account scaling/limits need clarity | Harden supervisor reconciliation, single-worker-per-account guarantees, and status truthfulness | P1 |
| Binding enforcement path | Must be consistently consulted and combined with governor/governance gates | Verify decision/execution path checks binding status/governance/variant eligibility; fail closed on mismatch | P1 |
| Account registry UX/API parity | Operators need clear per-account identity/connection/binding/runtime view | Expose consolidated account profile (identity, connection, runtime, bindings, challenge/entitlements) via authorized APIs/UI | P1 |
| Migration of legacy keys | `challenge_baselines/states` remain login-keyed | Maintain/extend `account_identity` mapping and ensure conflict detection; plan additive evolution if/when safe | P2 |

## 4. Acceptance criteria
- Each account has a durable, unique canonical identity and owner-scoped access across control and data paths.
- At most one active supervised engine/worker context per account as designed; runtime state is reconcilable and truthful after restart.
- Strategy execution consideration requires a valid binding **and** passes all governance/risk/policy/entitlement gates at decision time.
- Lineage and analytics can attribute activity to `(account_id, strategy_id, variant_hash, decision_id)` without ambiguity.
