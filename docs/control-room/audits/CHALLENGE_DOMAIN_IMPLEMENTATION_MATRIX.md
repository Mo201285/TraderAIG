# CHALLENGE_DOMAIN_IMPLEMENTATION_MATRIX

## Scope
Repository-backed implementation matrix for the current challenge / tournament / ForTraders-related domain.

| Capability | Evidence in Repository | Current Judgment | Gap |
|---|---|---|---|
| Versioned challenge policy registry | `challenge/registry.py` | Implemented | Needs mapping into master product model |
| Fail-closed unknown-policy behavior | `challenge/policy.py`, `challenge/registry.py`, `challenge/live.py` | Implemented-Strong | None at policy layer |
| Program resolution per account | `challenge/programs.py` | Implemented | Needs template/instance expansion |
| Binding priority over inference | `challenge/programs.py`, tests | Implemented-Strong | None at rule layer |
| Ambiguous program detection | `tests/test_challenge_programs.py` | Implemented-Strong | None at rule layer |
| Broker-clock-aware window evaluation | `challenge/registry.py`, `tests/test_challenge_tournament_window.py` | Implemented-Strong | Needs operator/product surfacing |
| Closed tournament still governs account | `challenge/live.py`, tournament window tests | Implemented-Strong | None at governance semantics layer |
| MT5 session-derived weekend boundaries | `challenge/mt5_sessions.py`, `challenge/weekend.py` | Implemented-Strong | Needs wider product integration |
| Challenge account state machine | `challenge/state_machine.py` | Implemented | Needs alignment with product lifecycle states |
| Durable challenge baseline memory | `challenge/service.py` | Implemented-Partial | Needs explicit audit proof under full runtime |
| ForTraders provider adapter | `providers/fortraders.py` | Implemented-Partial | Needs tournament family enrichment |
| Tournament family explicit in provider | not explicit in adapter | Gap | Add `tournament` family and program taxonomy |
| Wednesday Clash explicit support | tests and program naming | Implemented-Strong | Needs product object model |
| Weekend Crypto Clash explicit support | tests and program naming | Implemented-Strong | Needs product object model |
| Monthly named clash instances | not yet proven as named month instances | Gap | Add month-instance modeling |
| Program template registry | not explicit | Gap | Add formal template model |
| Program instance registry | not explicit | Gap | Add formal instance model |
| Tournament lifecycle states | windows/policy semantics exist | Partial | Add scheduled/active/ended/locked/archived as explicit product states |
| Tournament archive/history | not yet proven | Gap | Add archive/reporting layer |
| Tournament-specific console/surface | target docs only | Gap | Add operations/UI surface |
| Isolated tournament reporting | target docs only | Gap | Add per-instance reporting |
| Single execution authority for tournament accounts | architecturally required; not fully proven in this matrix | Partial | Must confirm through execution deep audit |
