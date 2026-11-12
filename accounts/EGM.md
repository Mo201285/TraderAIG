# Accounts

## Overview
Account-domain services centralize account records, connection state, account-scoped reads, onboarding/adoption, bindings, and reward attribution.

## Interface
- `accounts/adoption.py::plan`
- `accounts/adoption.py::apply`
- `accounts/connections.py::CONNECTION_KINDS`
- `accounts/connections.py::STATUS_DISCONNECTED`
- `accounts/connections.py::STATUS_CONNECTED`
- `accounts/connections.py::STATUS_DEGRADED`
- `accounts/connections.py::STATUS_FAILED`
- `accounts/connections.py::ConnectionRegistry`
- `accounts/isolation.py::enforced`
- `accounts/isolation.py::resolve_account`
- `accounts/isolation.py::owns_account`
- `accounts/isolation.py::guard_account`
- `accounts/isolation.py::scope_query`
- `accounts/isolation.py::own_record_access`
- `accounts/isolation.py::visible_accounts`
- `accounts/isolation.py::isolation_report`
- `accounts/onboarding.py::TRADE_AUTHORITY`
- `accounts/onboarding.py::IS_AUTHORISATION`
- `accounts/onboarding.py::SOURCES`
- `accounts/onboarding.py::ACCOUNT_KINDS`
- `accounts/onboarding.py::DEFAULT_SCAN_TTL_SECONDS`
- `accounts/onboarding.py::MT5_TRADE_MODE_DEMO`
- `accounts/onboarding.py::MT5_TRADE_MODE_CONTEST`
- `accounts/onboarding.py::MT5_TRADE_MODE_REAL`

## Invariants
- Account-scoped access fails closed when ownership cannot be established (`accounts/isolation.py::guard_account`, `accounts/isolation.py::owns_account`).
- Strategy bindings have explicit states and only the declared stages are bindable (`accounts/strategy_bindings.py::BINDING_STATES`, `accounts/strategy_bindings.py::BINDABLE_STAGES`).

## Side Effects
- Account registration and credential operations use the persistence-backed domain service (`accounts/registry.py::AccountRegistry`, `accounts/registry.py::CredentialService`).
- Adoption and referral/research reward services apply account or ledger changes (`accounts/adoption.py::apply`, `accounts/referral_rewards.py::RewardsService`, `accounts/research_rewards.py::ResearchRewardService`).

## Verification
- Run from the repository root: `python -m pytest -q`.
