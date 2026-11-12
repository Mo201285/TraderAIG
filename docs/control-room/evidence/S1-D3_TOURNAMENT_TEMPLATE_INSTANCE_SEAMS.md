# S1-D3 — Tournament template and instance seams

## Result

The current challenge layer has versioned rules, a provider/program catalog,
per-login/server program claims, and per-account challenge state. It has no
first-class tournament template or cycle/instance, no tournament lifecycle
state machine, and no cycle-scoped report/archive. These adjacent records are
not interchangeable: policy validity windows are not event instances, and
challenge account outcomes are not tournament lifecycle states.

This closes the seam-identification task only. It does not authorize or
implement Tournament Hub storage, infer past cycles, or resolve BL-04.

## Existing concepts and their boundaries

| Proposed product concept | Current code/data | What it establishes | What it does not establish |
|---|---|---|---|
| Program template | None. `ChallengePolicy.program` is a string; `challenge.programs.catalog()` groups policy versions by provider/program. | Which provider/program terms have been registered, including policy version, account size, server, validity dates, and rule completeness. | Stable template identity, recurrence, display family, market scope, a default rule-profile pattern, or a lifecycle pattern. The three example template IDs in the product spec are not canonical runtime records. |
| Program instance / cycle | None. `effective_from` / `effective_until` are policy validity bounds. | A policy can be resolved for a given provider/program/server/time; `PolicyResolution` separately reports whether its window is open. `ignore_window` answers which terms govern an existing account without equating that answer with current event activity. | An occurrence with its own immutable ID/key, scheduled event dates, display name, closure/archive state, participation record, or cycle-specific report. A newly recurring week/month does not create an instance row. |
| Account-to-program claim | `ChallengeProgramBindingDB`, keyed by `(account_login, server)`; the API requires a source. `bind_program()` upserts that pair and `unbind_program()` removes it. | The current sourced claim used by `resolve_program()`, ahead of a single open policy window and deployment default. | A historical claim per cycle. Rebinding replaces the previous row; `provider`/`program` on `AccountRecord` are claims, not an instance foreign key. |
| Rule profile | `ChallengePolicy`, `PolicyRegistry`, persisted `ChallengePolicyDB` payloads. | Versioned provider/program rules, scoped by account size/server and validity. The service restores policy records on startup; unresolved rules remain restrictive. | An instance-specific immutable policy assignment, or spec-defined precedence between instance override and template default. Policy version alone does not prove which cycle or account used it. |
| Lifecycle | `ChallengeStateMachine` / `ChallengeState`. | Account-level states (`onboarding`, `active`, `caution`, `restricted`, `protection`, `halted`, `passed`, `failed`, `funded`, `disconnected`, `policy_unknown`) and guarded transitions. `PASSED`/`FAILED` are terminal account outcomes; leaving `HALTED` uses the named recovery path. | The tournament lifecycle (`scheduled`, `active`, `ended`, `locked`, `archived`), lock/archive semantics, or a transition for a tournament instance. |
| State and history persistence | `ChallengeStateDB` stores one current state per account and is restored by `ChallengeService`. `StateTransition` history is held in the machine's process-local list. The API also emits `challenge.state.changed` / `challenge.state.recovered` audit actions. | Current account challenge state survives restart; API state changes have a separate audit event path. | A durable, cycle-keyed lifecycle history. The `challenge_states` row is not a transition log, and the audit actions are account-scoped rather than linked to an instance. |
| Reporting/archive | No instance-scoped report/archive record was found in the inspected challenge/account surfaces. | Account-level challenge status, baseline, headroom, and policy resolution are available through existing services. | Instance-isolated PnL/trade/violation/execution/reconciliation reports, historical MT5 cycle links, or an archive object. |

## Source-of-truth and migration implications

- Keep each current fact with its existing authority: `ChallengePolicyDB` for
  versioned terms, `ChallengeProgramBindingDB` for the latest sourced
  login/server claim, `ChallengeStateDB` for current account state, and
  `AccountRecord` / `AccountIdentityRecord` for canonical account identity and
  legacy-login resolution. None is a substitute for an instance ledger.
- The product spec's instance-to-account relation should use canonical account
  identity, not silently equate an instance ID with an MT5 login. Existing
  challenge rows and bindings use login-based keys; the account registry uses
  opaque `account_id` and venue identity. The same bare login may occur on
  different servers, so a migration needs an explicit, unambiguous mapping.
- Existing bindings are mutable claims, not historical participation facts.
  Existing policy windows identify terms in force, not whether an account
  entered a particular recurring event. Do not synthesize prior instances or
  participation by grouping dates, bindings, or policy names.
- A future instance model needs explicit instance identity, a non-reuse rule
  for recurring cycles, an exact policy-version reference, and auditable
  lifecycle transitions. A backfill is safe only where source evidence
  identifies the actual cycle and account; ambiguous legacy rows must remain
  unmapped and visible rather than being assigned by guess.
- This distinction preserves the existing governance boundary: Tournament Hub
  may organize instances and reports, but risk decisions remain governed by the
  existing policy/risk path, and execution, reconciliation, and audit remain
  canonical rather than being duplicated by a new lifecycle service.

## Evidence and validation

- Source: `challenge/programs.py`, `challenge/policy.py`,
  `challenge/registry.py`, `challenge/state_machine.py`, `challenge/service.py`,
  `persistence/models.py`, `persistence/models_accounts.py`,
  `persistence/repositories.py`, and `operations/api.py`.
- Tests: `tests/test_challenge_programs.py`,
  `tests/test_challenge_policy.py`, and selected state/binding persistence tests
  in `tests/test_operations/test_challenge_durability.py`.
- No schema, runtime behavior, backfill, provider, or live-account path was
  changed or exercised.
