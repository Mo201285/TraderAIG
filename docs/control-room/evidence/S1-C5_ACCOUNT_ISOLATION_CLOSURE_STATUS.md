# S1-C5 — Account isolation closure status

## Status

The current source and focused tests establish ownership checks for account
registry records and identify material gaps in the wider multi-tenant boundary.
They do **not** certify full account-data isolation, a root-owner feature, or
production readiness. The strategic status remains **BL-03
`needs_revalidation`**.

The historical `docs/control-room/audits/ACCOUNTS_TENANCY_AND_OWNERSHIP_AUDIT.md`
is retained as a read-only audit snapshot. This evidence records the current
source state without rewriting historical claims or their checksum.

## Verified properties

- `AccountRecord.owner_user_id` is the recorded owner. Registration requires an
  owner and refuses re-homing an existing `(venue, venue_login, venue_server)`
  identity. The owner column has no FK to `users`; consistency checking detects
  unknown owners but does not prevent direct repository/database writes.
- Account registry API list reads filter to the resolved principal. Individual
  account reads, bindings, credentials, deletion, and runtime access check
  registry ownership. Runtime reads/start/stop now deny foreign accounts before
  invoking the supervisor.
- Account creation and onboarding derive the owner from `owner_scope()` rather
  than trusting a request-body owner. Account-specific scan listing is filtered
  by owner.
- The authentication policy defaults on. An explicit false-like
  `TRADERAIG_AUTH` can disable it on a single-tenant host, but more than one
  identity forces it on; failure to read the multi-tenant count also forces it
  on. `guard_account()` itself denies when auth enforcement is off. API registry
  routes use `own_record_access()` for the narrower owner comparison.
- `owner_scope()` prefers the request's caller identity and otherwise resolves
  to the configured principal (or first-created user). This fallback preserves
  single-operator behavior but does not prove which human made a request when
  session authentication is absent. Service tokens are machine identities and
  do not bind a user to the request.
- `GET /account`, `/account/positions`, and `/account/orders` select canonical
  state through the resolved owner. This is not equivalent to isolation of the
  ledger, engine, or every subsystem. The live tenancy report correctly keeps
  `data_isolated_per_user: false`.

## Known gaps and unsupported guarantees

- Challenge live views and account-specific baseline/state routes use a
  process-wide challenge service. Baseline/state identifiers are bare MT5
  logins; account-specific challenge routes have session/entitlement behavior
  but no registry-owner check. Program binding likewise does not verify that
  the caller owns the supplied login. The health and account isolation reports
  identify these surfaces separately.
- A bare login is not a safe account identity: it can exist on multiple broker
  servers, while challenge baseline/state rows do not store the server.
  Correct owner enforcement needs an explicit validated identity/migration
  contract; an inferred server or arbitrary login-to-account join could assign
  access to the wrong account.
- Challenge route tests cover entitlement and domain behavior, but do not
  establish cross-owner 403s for two registered tenants. Onboarding has
  per-owner service calls and scan filtering, but does not yet have a complete
  cross-session API test matrix for every operation.
- Shared engine surfaces and risk-veto state remain process-wide. The current
  work does not establish independent execution engines, per-tenant durable
  ledgers, or comprehensive account-data partitioning.
- No explicit root-owner role, permanent global-access mode, future-feature
  auto-grant, or billing-exemption branch exists in the inspected identity,
  persistence, or product-entitlement paths. `IDENTITY_PRIMARY_EMAIL` and
  first-user fallback select a principal; they do not implement a root owner.
- No production authentication configuration, multi-tenant service, live
  account, migration, or order path was exercised.

## Evidence and validation

- S1-C1 registry ownership: 91 focused ownership/registry/API/onboarding tests
  passed.
- S1-C2 guard and fail-closed behavior: 133 focused tests passed.
- S1-C3 route inventory and ownership reporting: 142 focused route/ownership
  tests passed; Ruff and Control Room validation passed.
- S1-C4 root-owner runtime check: 72 focused identity/challenge-entitlement
  tests passed; Ruff and Control Room validation passed.
- The C1-C4 test totals come from their separately recorded focused runs and
  are not additive unique-test counts.

## Closure decision

S1-C5 closes the evidence and status-recording task only. It does not resolve
BL-03 or authorize an owner-model, challenge-state migration, or root-owner
implementation. Keep BL-03 at `needs_revalidation` until the challenge identity
mapping, shared runtime/data boundaries, and deployment authentication posture
have evidence-backed resolution.
