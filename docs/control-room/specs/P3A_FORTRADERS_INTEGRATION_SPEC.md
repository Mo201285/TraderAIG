# P3A_FORTRADERS_INTEGRATION_SPEC

## Objective
Upgrade the current ForTraders / ForTrades integration from a strong challenge-policy subsystem into a complete institutional product subsystem aligned with TraderAIG architecture.

## Business Reality to Model
The provider should support three major account/program families:

1. **Real Account**
2. **Challenge Account**
3. **Tournament Hub**
   - **Monthly Clash**
   - **Wednesday Clash**
   - **Weekend Crypto Clash**

## Core Principle
Each tournament cycle is a separate operating instance.

This means:
- each monthâ€™s monthly clash is a separate instance
- each Wednesday clash is a separate instance
- each weekend crypto clash is a separate instance
- each instance can map to a different MT5 account

## Required Domain Model
### Provider
- `provider_id`
- `provider_name`
- `provider_type`
- `supported_venues`
- `supported_account_families`

### Account Family
- `real`
- `challenge`
- `tournament`

### Program Template
- `monthly_clash`
- `wednesday_clash`
- `weekend_crypto_clash`

### Program Instance
- `program_instance_id`
- `program_template`
- `display_name`
- `starts_at`
- `ends_at`
- `market_scope`
- `mt5_account_id`
- `rule_profile_id`
- `lifecycle_state`

### Lifecycle State
- `scheduled`
- `active`
- `ended`
- `locked`
- `archived`

## Mapping Rules
### Monthly Clash
- recurring monthly
- starts at beginning of month
- ends at end of month
- display name follows month naming convention:
  - `November Clash`
  - `December Clash`
  - etc.
- each month may use a different MT5 account

### Wednesday Clash
- recurring weekly
- active only on Wednesday window
- forex-only or provider-defined forex scope
- each weekly event may use a different MT5 account

### Weekend Crypto Clash
- recurring weekly
- starts after market closure on Saturday
- ends on Monday
- crypto-only or provider-defined crypto scope
- each weekly event may use a different MT5 account

## Integration Rules
1. Program instance identity must not be inferred loosely from account labels alone.
2. One ended instance must never be reused as the next instance.
3. Rule profiles are bound per instance, not assumed globally.
4. Tournament PnL/reporting must be isolated per instance.
5. Tournament accounts must still route through single execution authority.
6. Closed tournament windows must block new entries but preserve governed auditability.

## UI / Operations Surface Required
### Tournament Hub Console
Must display:
- current active tournament instances
- scheduled upcoming instances
- ended/archived instances
- MT5 account per instance
- rule profile per instance
- lifecycle state
- PnL / violations / trade count / reconciliation state

## Acceptance Criteria
- provider can represent tournament family explicitly
- monthly, Wednesday, and weekend crypto all exist as templates
- each real event exists as its own instance
- instance lifecycle transitions are explicit
- MT5 account mapping is per instance
- archive/history survives new cycles
- reports do not mix across cycles
