# S1-C1 — Account registry ownership map

## Ownership flow

1. `governance.auth.AuthService` verifies a presented user session or developer
   token. API tokens are shaped as sessions for their owner; the request
   middleware confirms that the user still exists.
2. `operations.api._caller_bound()` binds that session's user id to a
   request-scoped context variable and resets it after the request.
3. `operations.api.owner_scope()` resolves that authenticated user first. If
   there is no user session, it falls back to
   `IdentityService.principal_user_id()`: `IDENTITY_PRIMARY_EMAIL` when it
   matches a known user, otherwise the first-created user. With no identity and
   no session, it returns no owner.
4. Account creation uses `owner_scope()` rather than a request-body
   `owner_user_id`: `POST /accounts` and
   `POST /accounts/onboarding/approve` write that owner into the registry.
   The API refuses direct registration when no owner can be resolved.
5. Account-specific reads and writes compare the resolved scope with the
   persisted `AccountRecord.owner_user_id`. Lists are filtered to that owner.
   Single-account access is denied for a foreign, unowned, or unreadable row.

The request-authentication policy defaults ON when `TRADERAIG_AUTH` is unset;
an explicit false-like value disables it unless the multi-tenant identity
provider forces it on. Service tokens are a separate machine identity: they do
not bind a user id to the request, and the owner resolver therefore falls back
to the configured principal. Service tokens may read any route by policy and
are restricted to designated machine paths for mutations. This is not proof
that the machine token belongs to the account owner. `own_record_access` reports
the effective enforcement setting as `caller_authenticated`; that field must
not be read as a per-request human identity claim for a service-token request.

## Ownership source and storage

- `persistence.models_accounts.AccountRecord.owner_user_id` is the recorded
  owner and is documented as the existing `users.user_id`; there is no separate
  tenant table.
- Account identity is unique by `(venue, venue_login, venue_server)`. Account
  IDs are opaque system-generated identifiers.
- `AccountRegistryRepository.register()` requires a non-empty owner and refuses
  to reassign an existing venue identity to a different owner. Its
  `list_for_owner()` is a data filter, not an authorization boundary.
- `AccountRecord.owner_user_id` has no database foreign key to `users`. Direct
  repository callers can therefore insert an unknown user id; the
  `AccountConsistencyChecker.unowned_accounts()` query detects such rows but
  does not prevent them.
- `AccountRegistry` is domain vocabulary over the repositories and does not
  authorize callers. API routes (or any other trust boundary) must establish
  the owner before invoking writes.
- Credentials are held in `SecretsVault` under account-id-derived slots.
  Registry connection rows retain slot names, not credential values.

## Enforcement points and correction

The `/accounts` list uses `visible_accounts()`. Single-account details,
strategy bindings, credential status/write, credential clearing plus account
deletion, and per-account runtime read/start/stop use
`own_record_access()`. The two create routes derive the owner from the request
scope instead of accepting it in the body.

During this trace, the runtime read/start/stop routes were found to check only
for an unknown account and then continue without testing `access["allowed"]`.
They therefore did not enforce the ownership decision they had computed. Each
route now returns 403 for a foreign account before reading or mutating runtime
state. The live health tenancy list and `/accounts/isolation` ownership list
were updated to include the checked account routes. API tests assert all three
foreign-owner requests are refused before the supervisor is called.

`accounts.isolation` previously claimed that an unset `TRADERAIG_AUTH` disabled
enforcement, while `governance.auth` defaults it to enabled. Its module
description now reflects the code policy and says that the effective deployment
posture must be read from its health report.

## Boundaries and unresolved questions

- This proves the request-to-owner resolution and registry-route checks in
  source/tests; it does not certify multi-tenant isolation of shared canonical
  trading state, engines, risk-veto state, or every account-adjacent surface.
- The repository has no FK for owner identity, and its consistency check is
  detection rather than write-time validation.
- The selected principal's first-created-user fallback is a single-operator
  compatibility rule, not a root-owner model. Root-owner implementation remains
  unproven.
- Service-token reads are authenticated as a machine but resolve ownership to
  the configured principal; this is a deliberate broad read policy and not
  user-level identity.
- The archived source audit
  `docs/control-room/audits/ACCOUNT_OWNERSHIP_AND_ISOLATION_FLOW.md` is an
  imported, checksum-protected snapshot and remains unchanged. This report is
  the current code evidence.
- BL-03 remains `needs_revalidation`; S1-C1 does not close the broader
  account-isolation or root-owner questions.

## Focused evidence

- `tests/test_account_registry.py`: owner-required/idempotent registration,
  refusal to re-home, owner-filtered reads, missing foreign keys, and
  consistency-check behavior.
- `tests/test_account_ownership.py`: own/foreign/unowned/unknown accounts,
  missing principal, unavailable store, and owner-filtered lists.
- `tests/test_operations/test_account_registry_routes.py`: API list and
  single-record ownership, runtime denial, and honest status reporting.
- `tests/test_operations/test_account_binding_routes.py`: binding route owner
  gate and isolation reporting.
- `tests/test_operations/test_owner_scope.py`: authenticated caller precedence
  and default-principal fallback.
- `tests/test_operations/test_account_onboarding_routes.py`: creation-time
  owner propagation through account onboarding.
- Focused run: **91 passed** across those six test modules.
- Ruff passed for the changed Python files. No live account, production
  database, or runtime supervisor was exercised.
