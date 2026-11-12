# FORTRADERS_TOURNAMENT_SUBSYSTEM_AUDIT

## Objective
Assess the repositoryâ€™s current ability to model and operate the ForTraders / ForTrades challenge and tournament ecosystem in a way that matches the target TraderAIG architecture.

## Target Model Required by Project Vision
The target operating model requires one provider with multiple trading-program families:
- Real Account
- Challenge Account
- Tournament Hub
  - Monthly Clash
  - Wednesday Clash
  - Weekend Crypto Clash

Each tournament cycle should be represented as a separate operating instance with:
- its own MT5 account
- its own rule profile
- its own time window
- its own reporting scope
- its own lifecycle state

## Current Code Evidence
### Provider Layer
- `providers/fortraders.py` exists
- provider type is modeled as funded-prop
- supported venue is MT5
- supported account families currently exposed: challenge, demo, funded

### Challenge Layer
- `challenge/programs.py` resolves program assignment per account
- `challenge/registry.py` maintains versioned policies with effective windows
- `challenge/live.py` separates tournament applicability from window openness
- `challenge/mt5_sessions.py` derives timing boundaries from terminal-published sessions
- `challenge/weekend.py` applies weekend restrictions per symbol class
- `challenge/service.py` binds challenge policy logic to canonical account facts
- `challenge/state_machine.py` enforces lifecycle transitions conservatively

### Test Evidence
- `tests/test_challenge_programs.py` proves program selection and ambiguity handling
- `tests/test_challenge_tournament_window.py` proves broker-clock-aware tournament window behavior
- `tests/test_external_provider_registry.py` proves provider registry discipline and read-only adapter semantics

## Explicitly Verified Program Names
Verified in current visible code/tests:
- `wednesday-clash`
- `weekend-crypto-clash`
- generic `monthly` references in some bindings/tests

## Missing or Not Yet Proven
- month-named instances like `november-clash`
- explicit template/instance split
- tournament hub object model
- archive model for ended tournaments
- dashboard/operator console for tournament cycles
- provider contract exposing `tournament` as first-class family

## Compliance Against Target Architecture
| Requirement | Current State | Judgment |
|---|---|---|
| ForTraders provider exists | Yes | Strong |
| MT5 basis exists | Yes | Strong |
| Challenge logic exists | Yes | Strong |
| Tournament time-window logic exists | Yes | Strong |
| Wednesday Clash support concept exists | Yes | Strong |
| Weekend Crypto Clash support concept exists | Yes | Strong |
| Monthly named instance support | Not yet proven | Gap |
| Tournament Hub family model | Not explicit | Gap |
| Program Template / Program Instance separation | Not explicit | Gap |
| Tournament lifecycle archiving | Not proven | Gap |
| Operator/UI tournament lifecycle surface | Not proven | Gap |

## Recommendation
Do not replace the subsystem.

Instead implement P3A as:
1. Extend provider contract to expose tournament family semantics.
2. Introduce Program Template registry.
3. Introduce Program Instance registry.
4. Map month/week/weekend cycles to independent MT5-linked instances.
5. Add lifecycle automation and archive behavior.
6. Expose tournament hub views in operations/admin surfaces.
