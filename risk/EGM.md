# Risk

## Overview
Risk exposes the central risk decision model and governor used to evaluate trading decisions against configured policy.

## Interface
- `risk/governor.py::RiskDecisionKind`
- `risk/governor.py::RiskDecision`
- `risk/governor.py::RiskGovernor`
- `risk/governor.py::live_stage_resolver`

## Invariants
- Risk outcomes use the declared decision kind and decision object (`risk/governor.py::RiskDecisionKind`, `risk/governor.py::RiskDecision`).
- Risk evaluation is centralized in `RiskGovernor` (`risk/governor.py::RiskGovernor`).

## Side Effects
- The governor returns a risk decision to its caller; this package does not itself route venue orders (`risk/governor.py::RiskGovernor`, `risk/governor.py::RiskDecision`).

## Verification
- Run from the repository root: `python -m pytest -q`.
