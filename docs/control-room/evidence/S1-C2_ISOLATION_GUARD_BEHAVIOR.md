# S1-C2 — Isolation guard behavior

## Guard contract

- `governance.auth.AuthService.enforcement_enabled()` defaults to enabled.
  Explicit false-like `TRADERAIG_AUTH` values disable the session gate unless
  the configured multi-tenant provider reports multiple users.
- `accounts.isolation.guard_account()` refuses all access while enforcement is
  off, even if the supplied principal matches the account owner. With
  enforcement on, it allows only a matching recorded owner.
- The guard now preserves denial reasons from `own_record_access()`:
  `no_principal`, `unknown_account`, `unowned_account`, `store_unavailable`, and
  `not_owner`. All are denied. A successful owner comparison returns `owner`.
- `own_record_access()` is a narrower ownership comparison, not caller
  authentication. It is allowed to match an account against the resolved
  principal when the session gate is explicitly off. In that case the resolver
  can fall back to the server-selected principal, so this is not proof of which
  human reached the API.
- The compatibility response field `caller_authenticated` mirrors effective
  enforcement only on an allowed result. It is not proof that this request used
  a user session: service tokens authenticate a machine, and no user is bound
  to the request by that credential. The new `auth_enforced` field names the
  policy state explicitly.
- Registry read errors in `own_record_access()` are denied and surfaced as
  `store_unavailable`; unknown or ownerless accounts are not treated as
  accessible. `owns_account()` remains a boolean helper and returns false when
  it cannot prove ownership.

## Multi-tenant fail-closed correction

The multi-tenant provider is a process-wide callback wired by
`operations.api` to the identity store's user count. Before this slice, if that
callback raised while `TRADERAIG_AUTH` was explicitly disabled,
`_multi_tenant()` returned false and silently left the session gate off despite
not being able to establish that there was only one tenant. It now logs the
provider failure and returns true, preserving authentication enforcement until
the tenant count can be read. A focused regression test covers this case.

## State and guarantee boundaries

- The authenticated caller is held in a request-scoped `ContextVar` and reset
  after each request. The multi-tenant provider is process-wide. The identity
  service's user/subscription maps are in-process state rehydrated from
  persistence during the main application startup; a standalone API import
  can have a different bootstrap state.
- The guard protects a registry row only when the caller uses it. Account API
  routes use `own_record_access()`; they do not call `guard_account()`.
- Effective authentication does not certify tenant isolation of every data
  domain. Health reports still mark `data_isolated_per_user` false and identify
  shared risk/engine surfaces. Authentication and registry ownership checks do
  not establish separate execution engines, canonical ledgers, risk vetoes, or
  complete per-user state.
- The `owner_user_id` column has no FK to `users`; consistency checks detect
  unknown owners but direct repository/database writes can still create them.
- Service-token reads are allowed by policy and service-token mutations are
  scoped to machine rails. Since a service token has no user id, owner-scoped
  route resolution falls back to the configured principal. This is a machine
  authorization contract, not a per-user session.
- No production database, live account, or live authentication configuration
  was exercised. The source audit remains a historical snapshot.

## Focused evidence

- `tests/test_account_ownership.py`: guard and ownership behavior for owner,
  foreign, missing-principal, unknown, ownerless, and unavailable-store cases.
- `tests/test_account_registry.py`: repository ownership and consistency
  contracts, including the guard's auth-off denial.
- `tests/test_operations/test_auth.py`: enforcement opt-out and multi-tenant
  provider failure.
- `tests/test_operations/test_owner_scope.py` and
  `tests/test_operations/test_per_tenant_enforcement.py`: caller resolution and
  enforcement policy by tenant count.
- `tests/test_operations/test_account_registry_routes.py`: route-level owner
  refusals, including runtime access.
- Focused run: **133 passed** across six test modules; Ruff passed for the
  changed Python files. Control Room validator passed.
