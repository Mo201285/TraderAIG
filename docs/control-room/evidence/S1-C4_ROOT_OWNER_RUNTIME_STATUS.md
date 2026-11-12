# S1-C4 — Root-owner runtime status

## Finding

No explicit root-owner implementation is present in the inspected identity,
subscription, product-entitlement, or persistence code. There is no root-owner
role/flag, permanent global-access mode, future-feature auto-grant, or explicit
billing-exemption branch in `User`, `UserRecord`, `IdentityService`, or
`ProductService`. The historical root-owner audit's judgment that this is a
target-architecture concept rather than a certified runtime feature remains
accurate for this source state.

This closes the verification task only. It does not approve or reject adding a
root-owner feature, and it does not turn the historical audit's proposed
capabilities into requirements.

## What exists instead

- `IdentityService.principal_user_id()` resolves the configured
  `IDENTITY_PRIMARY_EMAIL` to a user when it matches. Without that setting, it
  selects the first user; if the configured email is unknown, it warns and
  falls back to the first user. This selects the deployment's acting principal,
  not a privileged root-owner role.
- `User` carries plan, subscription status, an entitlement set, risk policy,
  account IDs, and optional credential fields; it has no role or root-owner
  field. `UserRecord` persists plan/status/entitlements and related user data,
  also without a role or root-owner field.
- `IdentityService.can()` grants an entitlement only when the user exists and
  the user's active subscription entitlement set contains it. The institutional
  plan excludes `challenge_management`; that product entitlement is handled by
  `ProductService`, separately from trading permission.
- `ProductService` keys product entitlements by `(user_id, product_id)`.
  `grant()` requires a known user and a product that does not grant trading
  permission. No special principal/root bypass appears in its grant, status, or
  revocation paths.

## Test evidence and limits

- `tests/test_governance_identity.py` verifies first-created-user selection,
  explicit-primary-email selection (including case-insensitive matching), and
  fallback when the configured email is unknown. These tests establish
  principal resolution, not exceptional root privileges.
- `tests/test_operations/test_challenge_routes.py` and
  `tests/test_risk/test_challenge_execution_gate.py` exercise the separate
  per-user challenge-management product entitlement and its gate. They do not
  test a root-owner exemption; the current behavior requires the normal
  entitlement path.
- Source search found no root-owner role or bypass terms under `governance/`.
  This bounded search plus the inspected model/service paths is evidence of no
  implementation in those surfaces, not proof that no unrelated subsystem
  uses a different privilege concept.
- No billing provider, production identity store, live authentication
  configuration, or live trading path was exercised.

The root-owner feature remains a product/architecture decision for a future
approved task. Any implementation would need an explicit source of the owner
identity, a defined lifecycle and billing policy, audited privilege changes,
and must not bypass risk or execution governance.
