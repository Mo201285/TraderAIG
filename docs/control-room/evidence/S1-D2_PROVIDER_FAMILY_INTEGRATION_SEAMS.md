# S1-D2 — Provider-family integration seams

## Result

ForTraders currently enters through the durable External Provider catalog and a
read-only adapter contract. Challenge policy resolution is a separate path over
versioned `ChallengePolicy` records; the stored `policy_adapter` is not
dynamically invoked by that path in the inspected source. This separates
provider identity/referral metadata from rule evaluation and execution, and
preserves the Risk Governor as the trade authority.

This closes the seam-identification task only. It does not create new account
families, translate provider rules automatically, or implement Tournament Hub.

## Existing seams

1. **Provider identity and catalog**
   - `ExternalProviderRecord` and `ExternalProviderRepository` own durable
     provider metadata: provider ID/name/type, venues, supported account kinds,
     verification/tracking/referral fields, and a `policy_adapter` string.
   - `providers.seed::_DEFAULT_PROVIDERS` seeds ForTraders (`fortraders`,
     `funded-prop`, MT5, `challenge`/`demo`/`funded`) idempotently.
   - `GET /providers` and `GET /providers/{provider_id}` expose catalog data as
     read-only and `is_authorisation: false`; a failed catalog lookup returns
     `503 store_unavailable`, not a fabricated empty provider list.

2. **Read-only provider contract**
   - `providers.base.ExternalProviderAdapter` defines a probe-only descriptor,
     supported venues/accounts, and verification requirements.
   - `ForTradersProviderAdapter` implements those methods and explicitly says
     verification is performed by an operator adoption step. Its
     `verification_requirements()` describes required evidence; it does not
     report a verification result, contact the provider, hold credentials, or
     authorize trades.
   - Provider account kinds are presently `challenge`, `demo`, and `funded`.
     The P3A spec's `real`, `challenge`, and `tournament` family vocabulary has
     no implemented, evidence-backed translation. Do not equate `funded` with
     `real`, or `tournament` with `challenge`, by name alone.

3. **Policy and program selection**
   - `challenge.registry.PolicyRegistry` accepts `ChallengePolicy` objects and
     resolves versioned provider/program/server/time scopes. Policies carry
     rule provenance and missing rules remain restrictive.
   - `challenge.service` exposes program binding and provider catalog
     operations. A binding is a sourced `(account_login, server, provider,
     program)` claim. It is not a template or event instance.
   - `challenge.programs.resolve_program()` selects a recorded binding first,
     otherwise an unambiguous in-force policy window, then the deployment
     default; ambiguity/unresolved cases do not choose a guessed program.
   - `challenge.live.tournament_status()` connects the decision to the live
     account and policy. A resolution exception is treated as unknown and
     refuses entries. The provider adapter is not a second policy engine.

4. **Adapter metadata versus runtime dispatch**
   - The provider row stores `policy_adapter` as a dotted `module:ClassName`
     string. `_validate_provider()` checks that the value contains a colon; it
     does not import or instantiate the named class.
   - No adapter loader/dispatcher was found in the provider catalog, policy
     registry, or challenge resolution path. `challenge.registry` receives
     `ChallengePolicy` directly. Thus the current extension point is catalog
     metadata plus an adapter contract, not an active provider-to-policy
     translation hook.
   - This is a distinction in current implementation, not a defect assignment.
     Any future loader/translator needs an explicit contract, validation and
     failure behavior before the stored path is treated as executable wiring.

5. **Partner onboarding and verification are separate**
   - `PartnerNetworkService` records an operator's provider-integration
     attestation (`attested`, `suspended`, `retired`) and derives venue coverage
     from catalog and execution evidence.
   - This attestation means the integration was onboarded. It is not proof
     that a specific account belongs to a tournament, not a provider purchase
     verification result, and not trade authorization.

## Safe extension boundaries

- Keep provider catalog and adapters descriptive/read-only. Provider metadata,
  referral attribution, and partner attestation must not authorize orders.
- Keep policy rule provenance and unknown-rule behavior in
  `ChallengePolicy`/`PolicyRegistry`; a new provider integration must not invent
  missing rules or silently inherit another provider/server's terms.
- Preserve the current restrictive resolution behavior when a policy is
  absent, ambiguous, unresolved, or unreadable.
- Do not add a competing execution or risk authority. A later tournament
  product layer should refer to governed policy/risk and the existing execution,
  audit, and reconciliation paths.
- Do not add automatic family aliases or adapter dispatch without a separately
  reviewed schema/behavior contract and tests for success, missing adapters,
  invalid mappings, and restrictive failure.

## Evidence and validation

- Source: `providers/base.py`, `providers/fortraders.py`, `providers/seed.py`,
  `providers/network.py`, `persistence/models_accounts.py`,
  `persistence/repositories_accounts.py`, `challenge/registry.py`,
  `challenge/programs.py`, `challenge/service.py`, and `challenge/live.py`.
- Tests: `tests/test_external_provider_registry.py`,
  `tests/test_operations/test_external_provider_routes.py`,
  `tests/test_challenge_programs.py`, and `tests/test_challenge_policy.py`.
- No provider network, credentials, live account, adapter dispatch, or order
  path was exercised.
