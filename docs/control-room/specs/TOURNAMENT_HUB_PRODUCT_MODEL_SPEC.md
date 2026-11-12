# TOURNAMENT_HUB_PRODUCT_MODEL_SPEC

## Objective
Define the complete product model required to elevate the current ForTraders / challenge implementation into a first-class Tournament Hub subsystem inside TraderAIG.

## Why This Spec Exists
The repository already contains strong challenge/tournament policy logic.
What is still missing is a complete product representation that the rest of the system can reason about consistently:
- accounts
- provider families
- tournament cycles
- MT5 identity per cycle
- lifecycle states
- reporting
- operator surfaces

Without this model, the repository can still enforce parts of tournament behavior but cannot present Tournament Hub as a fully coherent platform subsystem.

---

## 1. Product Boundary
Tournament Hub is a **provider-linked challenge/tournament operating subsystem**.

It is not:
- a general account registry replacement
- a second risk governor
- a second execution authority
- a separate source of trading truth

It is:
- a structured product layer over provider-specific challenge/tournament programs
- integrated with accounts, risk, execution, reconciliation, and reporting

---

## 2. Product Hierarchy
The required hierarchy is:

- **Primary Owner User**
  - **Linked Provider**
    - **Account Family**
      - **Program Template**
        - **Program Instance**
          - **MT5 Account**
          - **Rule Profile**
          - **Lifecycle State**
          - **Reporting Scope**

---

## 3. Provider Model
### Provider
Represents the broker/prop/tournament operator itself.

### Required fields
- `provider_id`
- `provider_name`
- `provider_type`
- `supported_venues`
- `supported_account_families`
- `verification_model`
- `policy_adapter`

### ForTraders / ForTrades expected account families
- `real`
- `challenge`
- `tournament`

This family model must be explicit, not implied by strings or server names.

---

## 4. Program Template Model
Program Templates describe repeatable tournament formats.

### Required templates
- `monthly_clash`
- `wednesday_clash`
- `weekend_crypto_clash`

### Template fields
- `program_template_id`
- `provider_id`
- `name`
- `display_family_name`
- `recurrence_type`
- `market_scope`
- `default_rule_profile_pattern`
- `requires_dedicated_mt5_account`
- `default_lifecycle_pattern`

### Expected semantics
#### `monthly_clash`
- recurring monthly
- starts at month open
- ends at month close
- display names are month-specific

#### `wednesday_clash`
- recurring weekly
- one-day active window
- forex-focused by default unless provider says otherwise

#### `weekend_crypto_clash`
- recurring weekly
- weekend-only active window
- crypto-focused by default

---

## 5. Program Instance Model
Program Instances represent a concrete occurrence of a tournament cycle.

### Core principle
A template is not a live event.
An instance is the live event.

### Required fields
- `program_instance_id`
- `provider_id`
- `program_template_id`
- `display_name`
- `instance_key`
- `starts_at`
- `ends_at`
- `market_scope`
- `mt5_account_id`
- `rule_profile_id`
- `activation_state`
- `archive_state`
- `created_at`
- `closed_at`

### Naming conventions
#### Monthly Clash
Examples:
- `2026-11_november_clash`
- `2026-12_december_clash`

Display names:
- `November Clash`
- `December Clash`

#### Wednesday Clash
Examples:
- `2026-11-11_wednesday_clash`
- `2026-11-18_wednesday_clash`

#### Weekend Crypto Clash
Examples:
- `2026-11-14_weekend_crypto_clash`
- `2026-11-21_weekend_crypto_clash`

### Non-negotiable rule
A new week or month must create a **new Program Instance**.
Never reuse the previous one.

---

## 6. MT5 Account Mapping Model
Each Program Instance may map to a distinct MT5 account.

### Required fields
- `mt5_login`
- `mt5_server`
- `mt5_account_id`
- `provider_account_type`
- `connection_state`

### Rules
1. Monthly, Wednesday, and Weekend instances may all use different MT5 accounts.
2. One instance must map to one MT5 account scope.
3. Historical MT5 account links must remain preserved for past instances.
4. Reporting and reconciliation must use the instance-to-account mapping, not only provider name.

---

## 7. Rule Profile Model
Every instance must bind to one explicit rule profile.

### Rule Profile fields
- `rule_profile_id`
- `provider_id`
- `program_template_id`
- `program_instance_id` (nullable for template-level defaults, non-null for overrides)
- `effective_from`
- `effective_until`
- `policy_version`
- `account_size`
- `drawdown_type`
- `daily_loss_limit`
- `max_drawdown`
- `profit_target`
- `minimum_trading_days`
- `instrument_restrictions`
- `weekend_rules`
- `leverage_rules`
- `server_utc_offset_hours`

### Rule precedence
1. Instance-specific profile
2. Template default profile
3. No fallback to guessed values

Unknown or missing rules must still fail closed.

---

## 8. Lifecycle Model
Program Instances need product lifecycle states beyond raw policy-window semantics.

### Required states
- `scheduled`
- `active`
- `ended`
- `locked`
- `archived`

### Meaning
- `scheduled`: known future instance, not yet open
- `active`: live and currently tradable under its time window
- `ended`: time window ended; no new entries
- `locked`: no further operational mutation except reporting/review
- `archived`: historical reference object only

### Rules
- `ended` does not erase governance history
- `locked` prevents accidental resurrection
- `archived` keeps the cycle visible historically
- no instance returns from `archived` to `active`

---

## 9. Reporting Model
Each Program Instance must own its reporting scope.

### Required reporting slices
- instance PnL
- trade count
- violation count
- execution health
- reconciliation health
- lifecycle history
- MT5 account link
- rule profile version used

### Hard rule
No mixing between:
- one month and another month
- one Wednesday and another Wednesday
- one weekend event and another weekend event
- tournament and non-tournament accounts

---

## 10. Tournament Hub Console
The system needs a dedicated operational surface.

### Required sections
#### Active Tournaments
- all currently active instances
- live MT5 account mapping
- lifecycle state
- violations / alerts

#### Scheduled Tournaments
- upcoming month/week/weekend instances
- planned account and rule profile

#### Ended / Locked / Archived
- historical instance view
- immutable reporting trail
- lifecycle transition history

### Required fields per row
- display name
- template type
- market scope
- MT5 account
- rule profile
- start/end time
- lifecycle state
- PnL
- violations
- reconciliation status

---

## 11. Integration With Governed Core
Tournament Hub does not replace the core.
It integrates with it.

### It must use
- core identity
- account registry
- governed risk layer
- single execution authority
- audit ledger
- reconciliation layer
- operations/alerts

### It must not create
- a second execution authority
- a second risk governor
- a parallel audit trail
- a separate truth store for positions/orders

---

## 12. Required Acceptance for Product Completion
Tournament Hub is complete only when:
- provider family is explicit
- templates are explicit
- instances are explicit
- MT5 account mapping is per instance
- lifecycle states are explicit
- archive model exists
- reporting is instance-isolated
- operator console exists
- all behavior remains under governed execution/risk/audit/reconciliation

---

## 13. Strategic Conclusion
The current codebase already contains the **policy intelligence** required for Tournament Hub.
What this spec adds is the missing **product intelligence**:
- product hierarchy
- instance identity
- lifecycle semantics
- operator visibility
- historical continuity

This is the correct next step for P3A.
