# S1-D1 — Tournament Hub vocabulary map

## Scope and conclusion

This is a current-code mapping against
`docs/control-room/specs/TOURNAMENT_HUB_PRODUCT_MODEL_SPEC.md`, not an
implementation plan or a claim that the proposed product objects already exist.
The repository has provider catalog data, account identity/ownership, versioned
challenge policies, login/server program bindings, and an account-level
challenge state machine. It does not currently have the complete provider ->
account-family -> program-template -> program-instance hierarchy described by
the product spec.

The absent template, instance, archive, and reporting concepts are gaps relative
to the proposed product model, but this task does not classify them as defects
or authorize their implementation. Existing challenge policy and governance
remain the sources of rule evaluation and execution authority.

## Concept map

| Tournament Hub concept | Current code representation | Mapping and boundary |
|---|---|---|
| Provider | `ExternalProviderRecord`, `ExternalProviderRepository`, `providers.seed`, and `ForTradersProviderAdapter` | The provider catalog has `provider_id`, name, provider type, supported venues/accounts, verification method, and policy-adapter path. This is a read-only catalog/contract probe, not a trading authority. The model's field is `verification_method`, not the spec's broader `verification_model`. |
| Account family | Provider `supported_accounts`; onboarding `account_kind`; `AccountRecord` | ForTraders currently advertises `challenge`, `demo`, and `funded`. The product spec expects explicit `real`, `challenge`, and `tournament` families. No source-backed equivalence maps `funded` to `real` or `tournament` to `challenge`; preserve these vocabularies as distinct until a product decision defines a mapping. `AccountRecord` itself has venue identity and a free-text provider/program claim, not a canonical family field. |
| Program template | None as a first-class object | `ChallengePolicy.program` is a string and `challenge.programs.catalog()` groups policy versions by that string. It does not provide template identity, recurrence, market scope, display-family name, default profile pattern, dedicated-account requirement, or lifecycle pattern. The spec's `monthly_clash`, `wednesday_clash`, and `weekend_crypto_clash` identifiers are not implemented as canonical template IDs in runtime source. |
| Program instance | None as a first-class object | `effective_from` / `effective_until` on policies describe policy validity windows. A login/server program binding records a sourced provider/program claim. Neither gives a concrete cycle its own stable ID, display name, instance key, ownership, archive state, closure timestamp, or historical account link. A new cycle is not represented by an instance record in the inspected code. |
| MT5 account mapping | `AccountRecord` and `AccountIdentityRecord`; challenge program bindings | The registry has an opaque `account_id`, owner, venue login, and server. Challenge program bindings are instead keyed by bare login plus server and claim provider/program/source; challenge baseline/state tables are keyed by bare login. No instance-to-account mapping exists, and the separate challenge key must not be silently treated as the registry's opaque account ID. |
| Rule profile | `ChallengePolicy` and `PolicyRegistry` | This is the closest existing concept. A policy carries provider/program, version, account size, optional server scope, effective dates, sourced rule values, drawdown type, restrictions, and other risk inputs. The registry versions policies and resolves by provider/program/server/time. It is not keyed to a program instance, and the current behavior is not a template-default/instance-override precedence model. Unknown or unresolved terms retain restrictive behavior. |
| Lifecycle state | `ChallengeStateMachine` | This is account-level challenge/risk state (`onboarding`, `active`, `caution`, `restricted`, `protection`, `halted`, `passed`, `failed`, `funded`, `disconnected`, `policy_unknown`) with guarded transitions and history. It is not the spec's program-instance lifecycle (`scheduled`, `active`, `ended`, `locked`, `archived`). `passed`/`failed` describe an account outcome; they are not substitutes for instance archival or locking. |
| Reporting scope | Challenge verdict and account-level snapshots/headroom | The challenge service reports account snapshot, baseline, headroom, decision, and state. No `program_instance_id` scopes PnL, trade/violation counts, execution health, reconciliation health, or lifecycle reports. The source does not establish a tournament-instance-isolated reporting surface. |
| Governed-core integration | Existing risk/governance, account, execution, audit, and reconciliation components | The challenge policy/window logic feeds governed risk decisions; the provider adapter is read-only. This is aligned with the spec's boundary against a second governor, execution authority, audit trail, or positions/orders truth. This mapping does not certify complete operational integration or independent instance reporting. |

## Evidence notes

- Provider catalog shape: `persistence/models_accounts.py::ExternalProviderRecord`,
  `persistence/repositories_accounts.py::ExternalProviderRepository`,
  `providers/seed.py::_DEFAULT_PROVIDERS`, and
  `providers/fortraders.py::ForTradersProviderAdapter`.
- Account and binding shape: `persistence/models_accounts.py::AccountRecord`
  and `AccountIdentityRecord`; `challenge.service::bind_program`,
  `program_bindings`, and `resolve_account_program`; `challenge.programs`.
- Rule profile and versioning: `challenge.policy::ChallengePolicy` and
  `challenge.registry::PolicyRegistry`.
- Account state lifecycle: `challenge.state_machine::ChallengeStateMachine`
  and `ChallengeState`.
- Read-only provider-adapter intent: `providers/base.py::ExternalProviderAdapter`.
- Related tests: `tests/test_external_provider_registry.py`,
  `tests/test_challenge_programs.py`, `tests/test_challenge_policy.py`, and
  `tests/test_operations/test_challenge_routes.py`.

## D1 disposition

The existing code has substantial policy intelligence but only partial product
vocabulary. D1 closes the mapping task. It does not mark the Tournament Hub
product model complete, resolve BL-04, choose semantic aliases between account
families, or approve schema/runtime changes. Those questions belong to the
remaining D2-D5 work and require explicit evidence and product/architecture
decisions.
