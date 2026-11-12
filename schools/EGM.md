# Schools

## Overview
Analytical schools implement the shared school/evidence contract; the registry declares available schools and the board gathers deliberations.

## Interface
- `schools/ai.py::correlated`
- `schools/ai.py::AISchool`
- `schools/base.py::SchoolTier`
- `schools/base.py::VerdictKind`
- `schools/base.py::PolicyStatus`
- `schools/base.py::SchoolStatus`
- `schools/base.py::SchoolSignal`
- `schools/base.py::SchoolZone`
- `schools/base.py::SchoolVerdict`
- `schools/base.py::SchoolEvidence`
- `schools/base.py::Suggestion`
- `schools/base.py::SchoolPolicy`
- `schools/base.py::School`
- `schools/board.py::Deliberation`
- `schools/board.py::SchoolBoard`
- `schools/htf.py::HtfContextFilter`
- `schools/ict.py::ICTSchool`
- `schools/institutional.py::InstitutionalSchool`
- `schools/macro.py::BLACKOUT_MINUTES`
- `schools/macro.py::EconomicEvent`
- `schools/macro.py::MacroContext`
- `schools/macro.py::MacroSchool`
- `schools/matrix.py::MATRIX_FAMILY`
- `schools/matrix.py::detect_displacement`

## Invariants
- School tier and verdict vocabularies are declared centrally (`schools/base.py::SchoolTier`, `schools/base.py::VerdictKind`).
- Deliberation is assembled by `SchoolBoard` (`schools/board.py::SchoolBoard`).

## Side Effects
- The board invokes school implementations to produce deliberations (`schools/board.py::SchoolBoard`, `schools/registry.py::all_policies`).

## Verification
- Run from the repository root: `python -m pytest -q`.
