# Decision

## Overview
Decision modules represent candidate and opportunity states, apply the opportunity gate-mode selector, and build/manage thesis objects.

## Interface
- `decision/candidate.py::CandidateStatus`
- `decision/candidate.py::CandidateBoard`
- `decision/opportunity.py::BOARD_PATH`
- `decision/opportunity.py::OpportunityStatus`
- `decision/opportunity.py::opportunity_gate_mode`
- `decision/opportunity.py::Opportunity`
- `decision/opportunity.py::OpportunityBoard`
- `decision/opportunity.py::OpportunityEngine`
- `decision/opportunity.py::rebuild_candidate`
- `decision/thesis.py::Thesis`
- `decision/thesis.py::TradeCandidate`
- `decision/thesis.py::ThesisEngine`

## Invariants
- Candidate and opportunity lifecycle values are represented by their respective status types (`decision/candidate.py::CandidateStatus`, `decision/opportunity.py::OpportunityStatus`).
- Opportunity gating is selected through the package gate-mode function (`decision/opportunity.py::opportunity_gate_mode`).

## Side Effects
- Candidate and opportunity board objects manage their in-process board state (`decision/candidate.py::CandidateBoard`, `decision/opportunity.py::OpportunityBoard`).

## Verification
- Run from the repository root: `python -m pytest -q`.
