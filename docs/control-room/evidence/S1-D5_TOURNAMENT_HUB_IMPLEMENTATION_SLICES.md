# Superseded: Tournament Hub implementation slice map

This earlier planning draft is superseded by
`S1-D5_TOURNAMENT_HUB_IMPLEMENTATION_SLICES_RESTART.md`, which was prepared
from the D1-D4 evidence and product-model spec after restarting S1-D5. Do not
use this draft as the current implementation plan.

## Status and boundary

**Status: proposed sequence; no runtime implementation is approved.**

This map translates the product model into evidence-backed implementation
slices. It is not approval to add tables, routes, provider mappings, automation,
or dashboard surfaces. The product/architecture decisions listed below must be
resolved and explicitly approved before the first runtime slice starts. Material
scope expansions require a separate approval.

The verified starting point is documented in:

- `docs/control-room/evidence/S1-D1_TOURNAMENT_VOCABULARY_MAP.md`
- `docs/control-room/evidence/S1-D2_PROVIDER_FAMILY_INTEGRATION_SEAMS.md`
- `docs/control-room/evidence/S1-D3_TOURNAMENT_TEMPLATE_INSTANCE_SEAMS.md`
- `docs/control-room/evidence/S1-D4_TOURNAMENT_ACCOUNT_BINDING_SEAMS.md`

The existing canonical sources remain authoritative: provider catalog for
provider identity, `AccountRegistry` for account identity/ownership and
connections, `ChallengePolicy` / `PolicyRegistry` for sourced challenge rules,
and the governed risk, execution, reconciliation, and audit paths for their
respective decisions and facts. Tournament Hub must not become a parallel
account, risk, order, position, reconciliation, or audit authority.

## Decisions required before runtime work

Record explicit product and architecture approval for these contracts:

1. **Domain ownership:** approve a bounded `tournaments/` product domain for
   templates, instances, participation, and lifecycle, integrated through the
   existing account/challenge/governance services. Do not overload
   `ChallengeStateMachine`, whose states and persistence are account-level.
2. **Provider/account-family vocabulary:** define the meaning and source of
   `real`, `demo`, `challenge`, `funded`, and `tournament`; do not infer aliases
   from names or provider marketing.
3. **Template calendar:** specify recurrence, time zone, daylight-saving
   behavior, market scope, holidays, missed/late generation, and idempotent
   instance keys for each template.
4. **Account participation cardinality:** confirm that one instance has at
   most one canonical MT5 account scope; decide whether the same account may
   participate in multiple instances and how overlap, replacement, withdrawal,
   and re-entry are represented. Do not impose global account uniqueness across
   instances without that decision.
5. **Rule provenance:** define how an instance pins an exact policy version
   and what happens if no verified policy is available. Preserve restrictive
   behavior; do not invent template-default or instance-override precedence.
6. **Lifecycle authority:** choose which transitions are clock-derived and
   which require an authorized operator, including the irreversible meaning of
   `locked` and `archived`.
7. **Legacy treatment:** approve a source-backed backfill rule. Existing
   mutable login/server bindings and policy windows alone do not prove historical
   cycle participation; ambiguous legacy rows remain unmapped.
8. **Reporting contract:** name the canonical sources and time boundaries for
   each metric before creating instance-scoped reports. Do not duplicate PnL,
   positions, orders, fills, or reconciliation truth.

## Recommended implementation sequence

Each slice is independently gated. A slice may begin only after its
prerequisites and acceptance contract are approved. Paths under `tournaments/`
and `persistence/*tournament*` below are proposed new files, not statements
that these modules already exist.

### Slice 0 — Contract and architecture approval (documentation only)

**Scope**

- Resolve the decisions above in the product spec and this map.
- Record accepted/rejected alternatives and the explicit approval in
  `PROJECT_MAP.md`.
- Define table keys, ownership checks, transition authority, source provenance,
  migration/backfill behavior, and error/absent-state contracts before coding.

**Acceptance**

- Every decision above has an unambiguous answer or is explicitly deferred with
  the dependent runtime slice blocked.
- Product and architecture approval is recorded; no implementation is inferred
  from this planning document.

### Slice 1 — Provider and account-family contract

**Scope**

- `providers/fortraders.py`
- `providers/base.py`
- `persistence/models_accounts.py`
- `persistence/repositories_accounts.py`
- `providers/seed.py`
- `tests/test_external_provider_registry.py`
- `tests/test_operations/test_external_provider_routes.py`

Extend provider/account-family descriptions only to the approved vocabulary.
Keep catalog and adapter behavior descriptive/read-only. Do not add adapter
dispatch, network calls, credentials, referral-based verification, or trade
authorization in this slice.

**Acceptance**

- Each family has a documented, source-backed meaning and validation behavior.
- Existing provider rows remain readable; any schema evolution is additive and
   tested against an old-schema database.
- Unknown or unsupported mappings are explicit and cannot silently become a
  different family.
- Provider tests and provider-route tests pass; no execution path changes.

**Prerequisites:** Slice 0 decisions 1–2.

### Slice 2 — Explicit template catalog (no cycle generation)

**Scope**

- New `tournaments/templates.py`
- New `tests/test_tournament_templates.py`
- Provider catalog read integration only if approved and needed

Represent approved template identity and calendar/market metadata. Do not
silently convert `ChallengePolicy.program` strings into template IDs. Do not
generate instances or use a template as a rule profile.

**Acceptance**

- Template IDs are stable and unique within the approved provider scope.
- Recurrence/calendar parsing is deterministic for approved time-zone and
  daylight-saving cases.
- Invalid or incomplete template terms are rejected explicitly.
- Catalog reads contain no fabricated templates or inferred provider-family
  aliases.

**Prerequisites:** Slice 0 decisions 1–3 and Slice 1.

### Slice 3 — Persisted program instances

**Scope**

- New `tournaments/instances.py`
- New `persistence/models_tournaments.py`
- New `persistence/repositories_tournaments.py`
- `persistence/db.py`
- New `tests/test_tournament_instances.py`
- `tests/test_persistence_schema.py`

Create explicit, non-reused event-cycle identity and store its approved
template, event window, and initial status. This slice does not attach an
account or automate lifecycle transitions.

**Acceptance**

- Two recurrences produce distinct stable instance IDs; duplicate generation
  for the same approved key is idempotent and conflicting payloads are refused.
- Instance records survive repository restart/round-trip.
- A database created before the new schema receives only additive changes;
  existing account, challenge, policy, and trade rows are unchanged.
- No historical instances are fabricated from policy windows or mutable
  bindings.

**Prerequisites:** Slice 0 decisions 3, 6, 7 and Slice 2.

### Slice 4 — Instance participation and canonical account mapping

**Scope**

- New `persistence/models_tournaments.py` participation relation (or an
  additive field only if Slice 0 approves that model)
- `persistence/repositories_tournaments.py`
- `tournaments/instances.py`
- `accounts/registry.py` only for reuse of canonical lookup/ownership APIs
- `accounts/onboarding.py` only for an explicitly approved participation step
- New `tests/test_tournament_participation.py`
- Relevant `tests/test_account_registry.py`,
  `tests/test_onboarding.py`, and route ownership tests

Link an instance to canonical `AccountRecord.account_id`; retain venue login
and server only as identity evidence/snapshots needed for reconciliation, not as
a substitute key. Leave the existing challenge binding API unchanged unless a
separately approved compatibility migration is included.

**Acceptance**

- The instance/account cardinality and overlap rules match the approved
  contract and are enforced in the domain and persistence layer.
- Foreign, missing, ambiguous, or unreadable account identities are refused;
  no bare-login owner inference occurs.
- Corrections and withdrawal preserve an auditable history rather than
  overwriting the past.
- Participation never stores credentials, grants entitlements, or arms trading.

**Prerequisites:** Slice 0 decisions 4, 7 and Slice 3.

### Slice 5 — Exact policy pin and governed lifecycle

**Scope**

- `tournaments/instances.py`
- New `tournaments/lifecycle.py`
- `persistence/models_tournaments.py`
- `persistence/repositories_tournaments.py`
- `challenge/service.py` for read/resolve integration only
- `challenge/registry.py` for exact policy-version resolution only if current
  interfaces cannot provide the approved reference
- New `tests/test_tournament_lifecycle.py`
- Relevant `tests/test_challenge_policy.py` and
  `tests/test_operations/test_challenge_durability.py`

Add a distinct instance lifecycle and auditable transition history. Do not
reuse account `ChallengeState`, and do not let an instance lifecycle replace
challenge/risk enforcement. Clock-driven status may describe event eligibility;
permission to trade remains the governed risk path's decision.

**Acceptance**

- Every participating instance identifies an exact sourced policy version;
  missing, ambiguous, or unreadable policy remains restrictive.
- Lifecycle transitions enforce the approved state graph, actor/reason rules,
  and irreversible lock/archive semantics across restart.
- The event window ending does not disable ongoing account-risk enforcement.
- No lifecycle transition places, modifies, or cancels an order.

**Prerequisites:** Slice 0 decisions 5–6 and Slices 3–4.

### Slice 6 — Instance-scoped reporting and read API

**Scope**

- New `tournaments/reporting.py`
- `operations/api.py` for read-only registered routes
- Existing canonical execution/reconciliation/account query services selected
  by the approved reporting contract
- New `tests/test_tournament_reporting.py`
- New `tests/test_operations/test_tournament_routes.py`

Derive reports by instance-to-account mapping and approved time boundaries.
This slice creates no parallel trading or reconciliation data store.

**Acceptance**

- Every reported metric identifies its source, time scope, freshness, and
  absent/unavailable state.
- Metrics equal a fresh derivation from canonical sources; empty sources remain
  empty rather than being replaced by illustrative values.
- Cross-owner reads are refused using the existing ownership boundary.
- Routes are read-only and registered; no payload claims trade authority.

**Prerequisites:** Slice 0 decisions 4, 8 and Slices 3–5.

### Slice 7 — Operator surface

**Scope**

- New `TAIG Dash/src/components/pages/TournamentHubPage.tsx`
- `TAIG Dash/src/lib/api.ts`
- `TAIG Dash/src/types/index.ts`
- `TAIG Dash/src/components/AppShell.tsx`
- Existing localization catalogue files discovered by the approved UI scope
- `tests/test_operations/test_dashboard_honesty.py`
- Frontend type-check and production build

Expose only the approved API and its authoritative status. Creation or state
mutation controls are out of scope unless separately approved and protected by
the canonical API.

**Acceptance**

- Every displayed row/metric derives from the registered service-layer API;
  absent, loading, and error states are explicit and bilingual.
- No inline mock instances, dates, counts, or PnL appear in production paths.
- UI cannot bypass ownership, governance, risk, or execution gates.
- `tsc --noEmit` and `vite build` pass.

**Prerequisites:** Slices 3–6 and a separate UI-scope approval.

### Slice 8 — Integration and release gate

**Scope**

- Existing backend and dashboard verification commands in `AGENTS.md`
- New/affected focused tests from Slices 1–7
- `PROJECT_MAP.md`, `UPDATE.md`, `OPERATOR_RUNBOOK.md`, and `README.md` only
  for behavior actually shipped

**Acceptance**

- Focused tests, Ruff, schema compatibility tests, and approved end-to-end
  checks pass; any full-gate caveat is reported rather than reclassified.
- Mutation/negative tests demonstrate fail-closed behavior for missing policy,
  ambiguous account identity, ownership denial, stale lifecycle action, and
  unavailable reporting source.
- Documentation and operational procedures describe only shipped behavior.
- No production/live trading claim is made without its independent verification.

**Prerequisites:** All implemented slices and an explicit release approval.

## Deferred and prohibited until separately approved

- Automatic historical cycle or account-link backfill from policy dates,
  current bindings, names, or broker schedules.
- Automatic recurrence generation before calendar, time-zone, and missed-run
  semantics are approved.
- Provider adapter dynamic loading or provider-network verification.
- Account-family aliases based only on labels.
- Tournament-owned balances, orders, fills, positions, PnL, risk verdicts,
  credentials, or execution workers.
- Automatic account arming, trading, risk-limit mutation, or strategy promotion
  as a side effect of instance creation, assignment, or lifecycle changes.
- Any production/deployment claim based solely on unit tests or this plan.

## D5 disposition

The order is **contract approval → provider semantics → templates → instances
→ account participation → policy/lifecycle → reports/API → operator surface →
release gate**. Later slices depend on earlier identity and provenance
contracts; they must not be collapsed into one schema/API/UI change.

This map closes the D5 planning task only. The product model remains incomplete,
BL-04 remains open, and every runtime slice remains blocked until its required
decisions and explicit approval are recorded.
