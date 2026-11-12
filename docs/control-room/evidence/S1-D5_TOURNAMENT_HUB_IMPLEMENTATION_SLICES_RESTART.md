# S1-D5 — Tournament Hub implementation slices (restart)

## Status and scope

This is a fresh planning pass based on the product-model spec and the verified
S1-D1 through S1-D4 evidence. It is a proposed sequence, not product approval,
architecture approval, or permission to change runtime behavior. BL-04 remains
open. No provider mapping, schema, API, lifecycle, reporting, dashboard, or
trading behavior is implemented by this document.

The Control Room snapshot gate is also unresolved: the recorded SHA-256 for
`docs/control-room/specs/TOURNAMENT_HUB_IMPLEMENTATION_SLICE_MAP.md` is
`75c10dbd18229569b1f33e3c6d40b0904bb9275d1734041d686d7c1d9fc3006a`, while
the current reconstructed file hashes to
`9737f30ac2856e088cc9121ca68c3224a816c3324e8317f900b674a61bfd30df`.
The imported file and recorded digest are left unchanged by this restart.

## Verified starting point

- Provider metadata and adapters are descriptive/read-only. ForTraders lists
  `challenge`, `demo`, and `funded`; no verified mapping equates `funded` with
  `real` or `tournament` with `challenge`.
- `ChallengePolicy` and `PolicyRegistry` hold sourced, versioned rules. A
  policy's validity window is not a recurring event instance, and the stored
  provider `policy_adapter` is not dynamically dispatched by the inspected
  policy path.
- The current program binding is a mutable sourced `(login, server)` claim.
  `ChallengeStateMachine` and its persisted current state describe an account,
  not a tournament cycle or durable cycle history.
- The account registry's canonical scope is `AccountRecord.account_id`, with
  venue identity `(venue, venue_login, venue_server)`. No current instance to
  account participation ledger or instance-scoped report was found.
- These boundaries are documented in
  `S1-D1_TOURNAMENT_VOCABULARY_MAP.md`,
  `S1-D2_PROVIDER_FAMILY_INTEGRATION_SEAMS.md`,
  `S1-D3_TOURNAMENT_TEMPLATE_INSTANCE_SEAMS.md`, and
  `S1-D4_TOURNAMENT_ACCOUNT_BINDING_SEAMS.md`.

## Decisions required before runtime work

Record an explicit product and architecture decision for each item. A decision
may be deferred, but every dependent slice must then remain blocked.

1. **Domain and authority:** approve or reject a bounded Tournament Hub domain.
   Define its relationship to the provider catalog, account registry,
   challenge-policy service, governance, risk, execution, reconciliation, and
   audit. It must not replace any of those authorities.
2. **Provider and account families:** define each supported family and its
   source. Do not infer aliases from provider names or marketing terminology.
3. **Calendar and identity:** define recurrence, time zone, daylight-saving
   rules, market scope, holidays, late/missed generation, and a stable,
   idempotent key for every occurrence.
4. **Participation cardinality:** settle one-account-per-instance, account
   reuse across instances, overlap, replacement, withdrawal, re-entry, and
   correction semantics. Preserve history.
5. **Rule provenance:** define the exact policy-version reference for each
   instance and any template-default/instance-override precedence. Missing,
   ambiguous, or unreadable terms must remain restrictive.
6. **Lifecycle authority:** define the transition graph, clock-derived versus
   operator-authorized transitions, actor/reason requirements, and irreversible
   meanings of `locked` and `archived`.
7. **Legacy data:** approve a source-backed backfill rule. Mutable bindings,
   policy dates, and names do not prove historical participation; ambiguous
   rows remain unmapped.
8. **Reporting and console:** identify canonical sources and time boundaries
   for each metric, ownership rules, freshness/error/empty states, and which
   views or mutations the operator surface may expose.

## Proposed gated sequence

The paths below are proposed scope, not claims that the files already exist.
Each stage requires its listed decisions and acceptance evidence before the
next stage begins.

### Slice 0 — Product and architecture contract (documentation only)

**Scope:** resolve or explicitly defer decisions 1–8; record alternatives,
ownership, identifiers, migration policy, error/empty-state behavior, and
approval in the product spec and `PROJECT_MAP.md`.

**Acceptance:** every deferred decision has its dependent slices blocked; no
runtime work is inferred from this plan.

### Slice 1 — Provider and account-family contract

**Scope:** `providers/fortraders.py`, `providers/base.py`,
`persistence/models_accounts.py`, `persistence/repositories_accounts.py`,
`providers/seed.py`, `tests/test_external_provider_registry.py`, and
`tests/test_operations/test_external_provider_routes.py`.

**Acceptance:** approved family meanings and validation are explicit; existing
provider rows remain readable; additive schema changes pass old-schema
compatibility tests; unknown mappings fail explicitly; catalog/adapters remain
read-only with no credentials, provider network calls, dynamic policy dispatch,
or trade authority.

**Prerequisites:** Slice 0 decisions 1–2.

### Slice 2 — Explicit template catalog (no instance generation)

**Scope:** proposed `tournaments/templates.py` and
`tests/test_tournament_templates.py`; read-only provider-catalog integration
only if approved and necessary.

**Acceptance:** template identity is stable within its provider; approved
calendar rules are deterministic across time-zone and daylight-saving
boundaries; invalid or incomplete terms are refused; no policy program string
is silently promoted to a template and no illustrative template is fabricated.

**Prerequisites:** Slice 0 decisions 1–3 and Slice 1.

### Slice 3 — Persisted program instances

**Scope:** proposed `tournaments/instances.py`,
`persistence/models_tournaments.py`, and
`persistence/repositories_tournaments.py`; `persistence/db.py`;
`tests/test_tournament_instances.py`; `tests/test_persistence_schema.py`.

**Acceptance:** each occurrence has a non-reused stable ID; generation is
idempotent for the same approved key and rejects conflicting payloads; records
round-trip across repository restart; old databases receive additive changes
without altering existing account, challenge, policy, or trade rows; no
historical occurrence is inferred from policy windows or mutable bindings.
This slice does not assign accounts or automate lifecycle transitions.

**Prerequisites:** Slice 0 decisions 3, 6, 7 and Slice 2.

### Slice 4 — Participation and canonical account link

**Scope:** proposed participation records in
`persistence/models_tournaments.py` and
`persistence/repositories_tournaments.py`; `tournaments/instances.py`;
reuse-only integration with `accounts/registry.py`; onboarding changes only if
separately approved; `tests/test_tournament_participation.py` plus relevant
account ownership and onboarding tests.

**Acceptance:** participation links to canonical `AccountRecord.account_id`;
approved cardinality and overlap rules are enforced; foreign, absent,
ambiguous, or unreadable identity is refused; rebinding, correction, and
withdrawal preserve an auditable history; participation stores no credentials,
grants no entitlement, and never arms trading. Existing challenge binding
semantics remain unchanged unless separately approved.

**Prerequisites:** Slice 0 decisions 4, 7 and Slice 3.

### Slice 5 — Exact policy pin and separate instance lifecycle

**Scope:** `tournaments/instances.py`, proposed
`tournaments/lifecycle.py`, tournament persistence, read/resolve integration
with `challenge/service.py`, and `challenge/registry.py` only if required for
exact-version lookup; focused lifecycle, policy, and durability tests.

**Acceptance:** every participating instance pins a sourced policy version;
missing/ambiguous/unreadable terms fail restrictively; instance transitions
have an approved state graph and actor/reason requirements and survive restart;
`ended` does not stop account risk enforcement; lock/archive cannot be silently
reversed; no transition places, modifies, or cancels an order. Do not reuse
account `ChallengeState` as instance lifecycle.

**Prerequisites:** Slice 0 decisions 5–6 and Slices 3–4.

### Slice 6 — Instance-scoped reporting and read API

**Scope:** proposed `tournaments/reporting.py`, read-only registered routes in
`operations/api.py`, and approved canonical account, execution, and
reconciliation query services; focused reporting and route tests.

**Acceptance:** each metric defines source, instance/account/time scope,
freshness, and unavailable/empty behavior; values equal fresh derivations from
canonical sources; cross-owner reads are refused; no parallel PnL, order,
position, fill, or reconciliation store is introduced.

**Prerequisites:** Slice 0 decisions 4 and 8 and Slices 3–5.

### Slice 7 — Operator surface

**Scope:** proposed `TAIG Dash/src/components/pages/TournamentHubPage.tsx`,
`TAIG Dash/src/lib/api.ts`, `TAIG Dash/src/types/index.ts`,
`TAIG Dash/src/components/AppShell.tsx`, the existing localization catalogues,
and dashboard-honesty tests.

**Acceptance:** every displayed value comes through the registered service
layer; loading, error, and empty states are explicit and bilingual; no inline
mock instances, dates, counts, or PnL are presented as live; UI cannot bypass
ownership, governance, risk, or execution gates; `tsc --noEmit` and production
build pass. Mutation controls require separate approval.

**Prerequisites:** Slices 3–6 and separate UI-scope approval.

### Slice 8 — Integration and release gate

**Scope:** focused tests and repository lint/build checks for implemented
slices; update `PROJECT_MAP.md`, `UPDATE.md`, `OPERATOR_RUNBOOK.md`, and
`README.md` only for behavior that actually ships.

**Acceptance:** focused and schema-compatibility tests pass; negative tests
prove restrictive behavior for missing policy, ambiguous identity, ownership
denial, stale lifecycle actions, and unavailable reporting sources; operational
docs match shipped behavior; any full-gate caveat is reported accurately; an
explicit release approval is recorded.

**Prerequisites:** implemented slices and explicit release approval.

## Deferred until separately approved

- Backfilling cycles or participation from policy dates, names, current
  bindings, or broker schedules.
- Automatic recurrence generation before calendar and missed-run rules are
  settled.
- Family aliases or executable provider-adapter dispatch without an approved
  semantic and failure contract.
- Tournament-owned credentials, balances, orders, fills, positions, PnL,
  execution workers, risk verdicts, or audit truth.
- Automatic account arming, trading, risk-limit mutation, or strategy promotion
  as a side effect of instance creation, assignment, or lifecycle changes.
- Production-readiness claims based only on this plan or unit tests.

## Disposition

The proposed order is **contract → family semantics → templates → instances →
participation → policy/lifecycle → reporting/API → operator surface → release**.
The current task is planning only. Product completion, BL-04 closure, snapshot
validation, and all runtime slices remain pending; this document is not
authorization to implement them.
