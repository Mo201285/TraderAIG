# S1-D4 — Tournament-to-account binding seams

## Result

The existing canonical account registry can represent distinct MT5 accounts
using an opaque `account_id` and the unique venue identity
`(venue, venue_login, venue_server)`. Challenge program resolution separately
uses a sourced, mutable `(account_login, server) -> (provider, program)` claim.
Neither record carries a tournament-instance ID, and the current claim is
upserted rather than retained per cycle. The code can represent multiple
accounts, but does not enforce one account per tournament instance, require
different accounts across cycles, or preserve historical cycle-to-account
links.

Timing has separate meanings: policy validity bounds are evaluated on a
broker-local clock; the terminal-published `mt5_sessions` data supplies
per-symbol market-week schedules used for weekend risk behavior. Neither is a
record of a tournament cycle or participation.

This closes the seam-identification task only. No account/cycle model,
backfill, route, or runtime behavior is approved or implemented here.

## Account identity and current binding paths

1. **Canonical registry account**
   - `AccountRecord.account_id` is an opaque system ID. The database enforces
     uniqueness on `(venue, venue_login, venue_server)`, so the same MT5 login
     on different servers is represented by distinct account rows.
   - `AccountRegistry.register()` adds an MT5 terminal connection, while
     credentials are stored in account-ID-scoped vault slots. This is the
     existing account and connection authority; it must remain the source for
     ownership, identity, and connection access.
   - Same-owner registration of the same identity is idempotent and can correct
     display/provider/program claims. A different owner cannot silently claim
     that same identity.

2. **Challenge program binding**
   - `ChallengeProgramBindingDB` has uniqueness on `(account_login, server)`;
     it stores provider, program, source, and bind time. `ChallengeService`
     persists the binding and restores it on restart.
   - `bind_program()` requires non-empty login, provider, program, and source.
     Rebinding the same login/server replaces the previous claim; another
     server can hold a separate claim for the same login. `unbind_program()`
     deletes the claim, after which resolution may use its documented inference
     path.
   - `POST /challenge/programs/bind` addresses login/server directly and
     invokes the challenge service. It does not carry an `account_id` or
     `program_instance_id`.
   - Account onboarding consults a matching binding and in-force policy when
     classifying a challenge account, then writes provider/program/source claims
     onto `AccountRecord`. It does not create an instance mapping or cycle
     history. The onboarding flow does not turn a verified login/server pair
     into an instance assignment.

3. **Current records do not form cycle history**
   - `AccountRecord.provider`, `program`, and `binding_source` are sourced
     claims on the current account row. They do not have a tournament-instance
     foreign key, and correcting them updates that same account record.
   - The separate challenge binding row is also mutable and keyed without a
     cycle. Policy versions are durable rule records, not proof which specific
     cycle an account entered.
   - `AccountIdentityRecord` is an indirection for legacy login-keyed challenge
     data and requires an unambiguous login/server pair. It is not a
     participation ledger and does not add historical cycle identity.
   - The existing tests prove different-server identities, idempotent
     registration, ownership refusal, sourced binding persistence, rebinding
     replacement, and server-scoped binding. They do not assert account-per-
     cycle policy or an instance-to-account history.

## Timing and execution boundaries

- `PolicyRegistry` evaluates `effective_from` / `effective_until` against the
  broker-local clock and refuses to call a bounded policy in force when that
  clock is unknown. A policy window identifies rule applicability; it does not
  create a scheduled or active instance.
- `challenge.live.tournament_status()` keeps known terms governing the account
  when the entry window closes; the window decides whether a new entry is
  allowed. That is account/risk enforcement, not a lifecycle transition to
  `ended`, `locked`, or `archived`.
- `challenge.mt5_sessions` consumes the EA-published weekly trading schedule
  for individual symbols. The schedule and weekend rules determine market
  close/reopen and risk behavior, not event recurrence, account assignment, or
  tournament-instance identity.
- Any Tournament Hub slice must remain an orchestration/reporting layer over
  canonical account identity and existing governed policy, risk, execution,
  reconciliation, and audit paths. It must not mint a second account store,
  risk authority, order path, or position/PnL truth.

## Future migration constraints (not implementation approval)

- Instance-to-account history needs a stable `program_instance_id` and a
  reference to canonical `AccountRecord.account_id`; a raw login or provider
  name is insufficient because logins collide across servers and providers run
  multiple programs.
- Existing mutable bindings cannot be backfilled into historical instance
  mappings unless an independent source identifies both the actual cycle and
  the exact account identity. Ambiguous or missing evidence must remain
  unmapped and visible; policy dates and display names are not enough to infer
  participation.
- The product spec's per-instance cardinality (one account scope per instance)
  is not currently enforced. Before adding a constraint, the approved product
  contract must say whether an account may participate in more than one
  non-overlapping instance and how corrections, withdrawal, and re-entry are
  recorded without erasing history.
- Enrollment and live arming remain separate. Instance assignment must not
  arm an account or bypass owner checks, credentials gates, the Risk Governor,
  governance, or execution safety controls.

## Evidence and validation

- Source: `accounts/registry.py`, `accounts/onboarding.py`,
  `accounts/adoption.py`, `persistence/models_accounts.py`,
  `persistence/repositories_accounts.py`, `persistence/models.py`,
  `persistence/repositories.py`, `challenge/service.py`,
  `challenge/programs.py`, `challenge/registry.py`,
  `challenge/live.py`, `challenge/mt5_sessions.py`, and `risk/governor.py`.
- Tests: `tests/test_account_registry.py`,
  `tests/test_account_ownership.py`,
  `tests/test_operations/test_challenge_durability.py`,
  `tests/test_challenge_programs.py`, `tests/test_challenge_policy.py`,
  `tests/test_challenge_tournament_window.py`, and relevant challenge-onboarding
  tests.
- No live account, provider, order, schema migration, or cycle backfill was
  exercised.
