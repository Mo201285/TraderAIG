# Governance

## Overview

Governance is the control-plane authority for identity, sessions, entitlements, billing, developer credentials, and audited change approval. It answers who a caller is, what that caller may do, what a user has paid for, and whether a production-affecting change has been approved. Billing and products are deliberately separate from subscription plans so a paid service can never become a trade permission.

## Interface

- `__init__.py` — package marker only; no runtime symbols.

### Identity and entitlements — `governance/identity.py`
- `identity.py::SubscriptionPlan` (`free`, `starter`, `pro`, `institutional`) and `identity.py::SubscriptionStatus`.
- `identity.py::Entitlement` — `can_trade`, `can_copy`, `can_manage_risk`, `read_only`, `multi_account`, `api_access`, `challenge_management`.
- `identity.py::PLAN_ENTITLEMENTS` — the single plan → entitlement mapping.
- `identity.py::RiskPolicy`, `identity.py::User`, `identity.py::Subscription`, `identity.py::AuditEntry` — value models.
- `identity.py::IdentityService` — `create_user`, `get_user`, `get_subscription`, `get_user_by_email`, `list_users`, `principal_user_id`, `rehydrate`, `set_risk_policy`, `activate_subscription`, `effective_entitlements`, `has_password`, `set_password`, `verify_password`, `entitlements_lost_by_plan`, `revoke_subscription`, `delete_user`, `expire_subscription`, `check_expirations`, `can`, `record_audit`, `audit_log`.
- `identity.py::set_governance_drawdown` and `identity.py::drawdown_policy` — sync the process-wide default drawdown policy.
- `identity.py::identity` — module-level `IdentityService` singleton.

### Sessions and request gates — `governance/auth.py`
- `auth.py::TOKEN_TTL_SECONDS` (12 h), `auth.py::TOKEN_VERSION` (`v1`).
- `auth.py::OPEN_PATHS`, `auth.py::WEBHOOK_PREFIX`, `auth.py::WEBHOOK_OPEN_EXCLUDES`, `auth.py::SERVICE_TOKEN_PATHS`, `auth.py::SERVICE_TOKEN_PREFIXES`, `auth.py::SERVICE_TOKEN_PREFIX_EXCLUDES`, `auth.py::SERVICE_TOKEN_SEGMENT_PATTERNS`, `auth.py::REFERENCE_PATHS` — the declared gate exceptions.
- `auth.py::hash_password`, `auth.py::verify_password`, `auth.py::password_is_set` — scrypt digests (`scrypt$n$r$p$salt$hash`).
- `auth.py::Session`, `auth.py::AuthError`, `auth.py::AuthService` — `issue`, `verify`, `revoke`, `service_token_configured`, `check_service_token`, `enforcement_enabled`, `set_multi_tenant_provider`, `is_reference`, `requires_session`, `service_token_allowed`, `auth_policy`, `status`, `revocation_is_durable`.
- `auth.py::set_multi_tenant_provider`, `auth.py::vault_will_persist`.
- `auth.py::set_current_caller`, `auth.py::reset_current_caller`, `auth.py::current_caller` — per-request caller context.

### Developer API tokens — `governance/api_tokens.py`
- `api_tokens.py::TOKEN_PREFIX` (`taigdev_`), `api_tokens.py::DEFAULT_TTL_SECONDS` (90 days).
- `api_tokens.py::TOKEN_SCOPES` (`read`, `trade`, `manage_risk`) and `api_tokens.py::WRITE_SCOPES`.
- `api_tokens.py::looks_like_api_token`, `api_tokens.py::ApiTokenError`.
- `api_tokens.py::ApiToken` — `token_id`, `user_id`, `label`, `scopes`, `prefix`, timestamps; `can_write`, `is_active`, `as_dict`.
- `api_tokens.py::ApiTokenService` — `mint`, `verify`, `record_use`, `get`, `list_all`, `revoke`, `summary`, `policy`, `durable`.

### Firebase sign-in — `governance/firebase_auth.py`
- `firebase_auth.py::CERTIFICATES_URL`, `ISSUER_PREFIX`, `ALGORITHM` (`RS256`), `CLOCK_LEEWAY_SECONDS`, `MAX_TOKEN_LENGTH`, `DEFAULT_CERT_TTL_SECONDS`.
- `firebase_auth.py::FirebaseAuthError`, `firebase_auth.py::FirebaseIdentity` — verified claims (`uid`, `email`, `email_verified`, `sign_in_provider`, …), never the raw token.
- `firebase_auth.py::project_id`, `allow_unverified_email`, `link_by_email`, `verifier_available`.
- `firebase_auth.py::signing_certificates`, `reset_certificate_cache`, `verify_id_token`, `policy`.

### Firebase account linking — `governance/firebase_login.py`
- `firebase_login.py::FirebaseLoginError`, `firebase_login.py::FirebaseLoginResult` — resolved `user`, `created`, `linked_by_email`, and the UID mapping; `as_dict`.
- `firebase_login.py::login(claims, *, repository)` — resolve a verified identity to a local user.

### Payments and wallet — `governance/payments.py`
- `payments.py::PaymentProviderKind` (`sandbox`, `stripe`, `pi`), `payments.py::PaymentStatus` (`pending`, `succeeded`, `failed`, `refunded`).
- `payments.py::PaymentLockedError`, `payments.py::WalletEntry`, `payments.py::ChargeResult`.
- `payments.py::PaymentProvider`, `SandboxPaymentProvider`, `StripePaymentProvider`, `PiPaymentProvider` — `configured`, `charge`, `refund`, `verify_webhook`.
- `payments.py::build_provider`, `payments.py::build_payment_service`.
- `payments.py::PaymentService` — `mode`, `provider`, `live_armed`, `locked`, `charge`, `charge_product`, `charge_owner`, `credit`, `transfer`, `refund`, `handle_webhook`, `wallet`, `refresh_provider`, `status`, `providers`.

### Products and service entitlements — `governance/products.py`
- `products.py::ProductState` (`active`, `grace_period`, `expired`, `cancelled`, `suspended`), `products.py::EFFECTIVE_STATES` (`active`, `grace_period`).
- `products.py::Product`, `products.py::PRODUCTS`, `products.py::get_product`.
- `products.py::ProductEntitlement` — `is_effective`, `from_row`, `as_dict`.
- `products.py::ProductService` — `catalog`, `get`, `entitlements_for`, `has`, `status`, `grant`, `revoke`, `suspend`, `reinstate`, `check_expirations`.

### Change approval — `governance/change_requests.py`
- `change_requests.py::ALLOWED_KINDS` (`promote`, `quarantine`, `demote`, `config`), `change_requests.py::TRANSITIONS` (`approved`, `denied`, `cancelled`).
- `change_requests.py::ChangeRequest` — `id`, `kind`, `target`, `reason`, `status`, `payload`, `requested_by`, `decided_by`, `created_at`, `decided_at`, `history`; `as_dict`.
- `change_requests.py::ChangeRequestStore` — `submit`, `get`, `list`, `approve`, `deny`, `cancel`.

### Child contracts
- [`./attribution/EGM.md`](./attribution/EGM.md) — provider referral attribution, Skro webhook integration, and offer-entitlement conversion.

## Invariants

- **Firebase verification fails closed.** There is no unverified mode; without `FIREBASE_PROJECT_ID` every token is refused as `firebase_not_configured`, and signature, audience, issuer, and lifetime are all checked (`firebase_auth.py::project_id`, `firebase_auth.py::verify_id_token`).
- **Linking never trusts the browser.** A new Firebase subject creates a `free`/`pending` user with no entitlement; an existing UID mapping is reused only while the local user exists and its email is unchanged (`linked_account_missing`, `email_changed`). If no UID mapping exists but the local email matches, `firebase_login.login` links that user. Verification requires `email_verified` by default (`FIREBASE_ALLOW_UNVERIFIED_EMAIL=1` relaxes it). Note: `firebase_auth.policy()` reports `link_by_email`, but `firebase_login.login` does not consult it, so `FIREBASE_LINK_BY_EMAIL=0` is currently advisory rather than enforced (`firebase_login.py::login`, `firebase_auth.py::verify_id_token`, `firebase_auth.py::policy`).
- **Developer tokens are hashed, scoped, and revocable.** Only a SHA-256 digest is stored; scopes come from the allowlist; a token is a ceiling over the owner's entitlements, never a trade permission; revocation survives restart (`api_tokens.py::ApiTokenService::mint`, `api_tokens.py::ApiTokenService::verify`, `api_tokens.py::TOKEN_SCOPES`).
- **Session enforcement is opt-in and observable.** `TRADERAIG_AUTH=1` enables the gate; enforcement state is reported by `auth.py::AuthService::enforcement_enabled` and `auth_policy`, not assumed. Service-token routes are an explicit allowlist so the supervisor can still reach the API (`auth.py::SERVICE_TOKEN_PATHS`, `auth.py::AuthService::service_token_allowed`).
- **Plans replace entitlements; products do not.** Activating a plan recomputes the whole plan entitlement set, so `CHALLENGE_MANAGEMENT` is excluded from every plan and is granted only by `products.py::ProductService::grant` (`identity.py::PLAN_ENTITLEMENTS`, `identity.py::User::grant_plan_entitlements`).
- **A product is server-priced and never grants trade authority.** The caller supplies only a `product_id`; `PRODUCTS` carries the price and sets `grants_trade_permission=False`, and `ProductService::grant` refuses any product that claims trade permission (`products.py::PRODUCTS`, `products.py::ProductService::grant`, `payments.py::PaymentService::charge_product`).
- **Money is sandbox-first.** Sandbox is the default and performs no network I/O; live providers are locked unless `PAYMENTS_MODE=live`, `PAYMENTS_LIVE_ALLOWED=1`, and the provider is configured. Live charges stay `pending` until a verified webhook confirms (`payments.py::PaymentService::live_armed`, `payments.py::PaymentService::locked`, `payments.py::PaymentService::handle_webhook`).
- **Changes mutate only on explicit approval.** Reports and queue reads may propose, but `ChangeRequestStore::approve` is the only transition that applies a registry/config change, and every transition emits an audit line (`change_requests.py::ChangeRequestStore::approve`, `change_requests.py::ChangeRequestStore::_emit_audit`).
- **Audit is append-only.** `IdentityService::record_audit` appends and best-effort persists; `audit_log` reads persisted rows first and falls back to the in-memory list (`identity.py::IdentityService::record_audit`, `identity.py::IdentityService::audit_log`).
- **Identity state is mirrored, not authoritative in memory.** `IdentityService::rehydrate` rebuilds users from `persistence.repositories.UserRepository`; `IDENTITY_PRIMARY_EMAIL` selects the acting principal deterministically after rehydration (`identity.py::IdentityService::principal_user_id`, `identity.py::IdentityService::rehydrate`).
- **Revocations outlive the process.** Revoked sessions and developer tokens are written to durable stores so a restart cannot resurrect a credential (`auth.py::AuthService::revocation_is_durable`, `api_tokens.py::ApiTokenService::revoke`).

## Side Effects

- **Durable files.** Developer tokens are written to `.data/api_tokens.json` (override `TRADERAIG_API_TOKENS_FILE`); session revocations to `.data/session_revocations.json` (override `TRADERAIG_REVOCATION_FILE`) (`api_tokens.py::ApiTokenService::_persist`, `auth.py::AuthService::_persist_revocations`).
- **Secrets vault.** The session signing secret is read from, or generated into, the DPAPI vault; persistence status is exposed as `signing_secret_persistent` (`auth.py::AuthService::_signing_secret`, `auth.py::vault_will_persist`).
- **Database writes.** User create/update/delete and audit entries are best-effort persisted through `persistence` repositories and never block the main path (`identity.py::_persist_user`, `identity.py::_persist_user_delete`, `identity.py::IdentityService::_persist_audit`).
- **Network calls.** `firebase_auth.py::signing_certificates` fetches Google's X.509 certificates from `CERTIFICATES_URL` and caches them until `max-age`; cloud payment providers issue outbound HTTP requests, while the sandbox provider performs none (`firebase_auth.py::_fetch_certificates`, `payments.py::StripePaymentProvider::charge`, `payments.py::SandboxPaymentProvider::charge`).
- **Global risk policy.** `set_governance_drawdown` mutates the module-level `_default_risk_policy`, affecting subsequent drawdown policy construction process-wide (`identity.py::set_governance_drawdown`, `identity.py::drawdown_policy`).
- **Provider and engine mutation.** An approved `promote`/`quarantine` change request calls the injected registry and engine-safety guard; the store itself is in-memory and immutable to the trading loop (`change_requests.py::ChangeRequestStore::approve`).

## Verification

- Run from the repository root: `python -m pytest -q tests/test_governance tests/test_governance_identity.py tests/test_governance_audit.py tests/test_operations/test_change_governance.py`.
- Firebase verifier specifically: `python -m pytest -q tests -k firebase`.
- Import smoke test: `python -c "import governance.identity, governance.auth, governance.firebase_auth, governance.payments, governance.products"`.
