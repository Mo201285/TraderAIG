# PROJECT_REALITY_REPORT

## Scope
- Repository audited: `\\tsclient\F\TraderAIG`
- Audit focus in this pass: architecture surface, challenge/tournament subsystem, provider model, operations layer, and test evidence.
- Basis of findings: direct repository inspection only; no historical claim accepted without current code/test evidence.

## Executive Judgment
TraderAIG is not an empty prototype. It is an actively structured institutional trading platform with real backend domains for governance, challenge policy, execution, research, operations, provider registry, and MT5 connectivity.

The strongest currently evidenced subsystem is the **challenge / policy / tournament enforcement layer**. The weakest gap relative to the target architecture is **formal product modeling**: several ideas are implemented as policy logic but are not yet elevated into full product objects, lifecycle entities, and dashboard/operator surfaces.

## Verified Repository Surface
### Top-level domains confirmed
- `accounts/`
- `decision/`
- `execution/`
- `risk/`
- `mt5/`
- `providers/`
- `challenge/`
- `operations/`
- `research/`
- `schools/`
- `tests/`

### Core entrypoints and specs confirmed
- `main.py`
- `PROJECT_MAP.md`
- `AGENTS.md`
- `MASTER_ARCHITECTURE.md`
- `ENGINEERING MAST.md`
- `CURRENT_STATE_SUMMARY.md`
- `INTEGRATION_STATUS.md`
- `LIVE_REQUIREMENTS.md`

## Challenge / Tournament Subsystem Findings
### Verified as implemented in code
- Versioned challenge policy registry exists: `challenge/registry.py`
- Challenge service layer exists: `challenge/service.py`
- Account challenge lifecycle state machine exists: `challenge/state_machine.py`
- Tournament/live bridge exists: `challenge/live.py`
- MT5 session-derived weekend boundaries exist: `challenge/mt5_sessions.py`
- Weekend close/reduced-risk logic exists: `challenge/weekend.py`
- Program resolution per account exists: `challenge/programs.py`
- ForTraders provider adapter exists: `providers/fortraders.py`

### Verified by tests
- `tests/test_challenge_programs.py`
- `tests/test_challenge_tournament_window.py`
- `tests/test_external_provider_registry.py`
- Additional challenge-related tests visible in tree:
  - `tests/test_challenge_live_resolution.py`
  - `tests/test_challenge_policy.py`
  - `tests/test_challenge_server_offset.py`

## What the current code clearly supports
- Per-account program binding logic
- Time-window-sensitive challenge/tournament policy resolution
- Broker-clock-aware tournament enforcement
- Fail-closed behavior when policy or timing is unknown
- Distinction between known rules, unknown rules, and not-applicable rules
- Provider registry discipline with read-only provider adapters
- MT5-linked challenge operation model

## What is not yet proven as first-class product modeling
- Explicit `Tournament Hub` domain object
- Explicit `Program Template` vs `Program Instance` model
- Month-named monthly instances such as `November Clash` as formal entities
- Archived/locked lifecycle states for tournament instances as first-class product objects
- Operator/dashboard surface dedicated to tournament instance lifecycle
- Isolated tournament reporting model confirmed end-to-end
- Explicit provider-side `real | challenge | tournament` family model in provider contract layer

## Architectural Assessment
### Strongly aligned with target vision
- Governed core thinking is real, not rhetorical
- Risk/challenge logic is conservative by default
- System avoids permissive assumptions when policy is missing
- Execution, challenge, and governance concerns are separated more than in a typical retail bot project

### Gaps versus master architecture target
- Product modeling lags behind policy modeling
- Documentation and code naming are not yet fully harmonized
- Historical status documents appear ahead of what is currently re-proven in this audit pass
- Tournament provider modeling needs elevation from challenge semantics into user/account/program product architecture

## Immediate Recommendation
Do **not** rebuild challenge logic.

Instead:
1. Preserve current challenge core.
2. Formalize provider family model.
3. Add Tournament Hub program-template/program-instance architecture.
4. Add lifecycle surfaces and archival behavior.
5. Align naming and reporting with the master architecture blueprint.
