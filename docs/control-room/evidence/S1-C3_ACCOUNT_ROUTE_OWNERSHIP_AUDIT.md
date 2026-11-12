# S1-C3 — Account route ownership audit

## Result

S1-C3 is closed as a route-inventory and evidence task, not as proof that all
account-related API data is isolated by owner. The current account registry
routes check the acting principal against the registry owner. The challenge
service has separate, shared login-keyed state and its account-specific routes
do not perform that check. The runtime isolation reports now list those two
classes separately so a session requirement is not mistaken for ownership.

## Route classes verified

| Route class | Current boundary | Evidence and limits |
|---|---|---|
| `GET /accounts` | Filters registry rows to the acting principal. | `operations.api.list_accounts()` uses `visible_accounts`; route tests verify filtering and no-principal behavior. |
| `GET /accounts/{account_id}`, bindings, credentials, delete, runtime read/start/stop | Uses `own_record_access()` before returning a row, reading credentials, deleting, or calling the supervisor. | Route tests cover owner/foreign/unknown account cases, bindings, and that foreign runtime access never calls the supervisor. Onboarding tests cover credential storage and refusal for an unowned account. |
| Account creation and onboarding discover/scan/approve | Resolves the owner from `owner_scope()` (then the configured principal fallback), never from a request-body owner. Scan rows are listed by owner. | API handlers pass the resolved principal to the onboarding service; onboarding route tests cover creation and persisted owner. These tests are primarily single-actor route tests, not a complete two-session matrix for every onboarding operation. |
| `GET /account`, `/account/positions`, `/account/orders` | Reads the canonical state selected by `_caller_state()` from `owner_scope()`. These are not registry rows and have no `AccountRecord.owner_user_id` to compare. | `test_per_tenant_enforcement.py` verifies session gating and the multi-tenant posture. The health report still says `data_isolated_per_user: false`: engine, ledger, and other process-wide surfaces remain outside this route-level guarantee. |
| `/challenge/status`, `/challenge/headroom`, `/challenge/programs`, `/challenge/window` | Reads the connected account through challenge live code and the process-wide challenge service. A session may be required by auth middleware, but the handlers do not resolve an account owner. | The handlers call `_challenge_snapshot()` / `tournament_status()` without a tenant/account owner. No cross-owner route test establishes isolation. |
| `/challenge/accounts/{account_id}/baseline` and its declare/withdraw/state/recover routes | The `account_id` is the challenge service's key (the MT5 broker login), not a registry account ID. Mutations check risk and challenge entitlements and validate challenge state, but do not check registry ownership. | `challenge/live.py::connected_account_id()` returns the login string; `accounts/adoption.py` documents that the persisted challenge rows carry the bare login without a server. Challenge route tests cover entitlement and domain refusals using synthetic IDs, not account ownership. |
| `POST /challenge/programs/bind` | Binds a supplied login/server in the process-wide challenge service; no registry-owner check is performed. | The route checks risk and challenge entitlements. Existing tests do not establish that the caller owns the supplied login. |

## Session and identity interpretation

When authentication enforcement is active, the API middleware applies
`AuthService.requires_session()` to routes except the explicitly open paths.
That authenticates or identifies the caller according to the configured auth
mechanism; it does not automatically connect a challenge login to the caller's
`AccountRecord.owner_user_id`. `owner_scope()` prefers the request's current
caller and falls back to the configured principal. In the explicit auth-opt-out
posture, that fallback is not proof of the human making the request. Service
tokens likewise identify a machine, not a user.

The challenge key cannot safely be treated as an opaque registry ID. It is
currently a bare login, and the same login can exist on more than one server.
`accounts/adoption.py` requires an operator-supplied server identity where
necessary and reports conflicting identities instead of choosing one. An
ownership fix therefore needs an explicit, validated mapping/migration contract;
guessing a server or silently mapping a login would risk authorizing the wrong
account.

## Gaps carried forward

- The challenge account surfaces are not owner-isolated. Entitlement checks and
  session middleware are not substitutes for ownership. The health and account
  isolation responses expose this distinction.
- Route tests for the challenge APIs do not include two registered accounts
  owned by different principals and do not assert cross-owner 403 responses.
- Onboarding has per-owner service calls and scan filtering, but no complete
  cross-session API test matrix for each discovery, scan, and approval route.
- `/account` is owner-selected canonical state, while challenge live reads and
  challenge storage are process-wide. The broader runtime/data isolation claim
  remains false; BL-03 remains `needs_revalidation`.
- No production authentication configuration, multi-tenant service, live
  account, or live trading operation was exercised.

S1-C4 found no explicit root-owner implementation in the inspected runtime
paths. S1-C5 consolidates that result with the route and data-isolation gaps.
No live-account or migration behavior is implied by this audit.
