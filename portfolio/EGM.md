# Portfolio

## Overview
Portfolio modules assemble portfolio intelligence, estimate cross-strategy correlation, and produce capital-allocation decisions/proposals.

## Interface
- `portfolio/allocation.py::METHODS`
- `portfolio/allocation.py::AllocationProposal`
- `portfolio/allocation.py::PortfolioAllocationEngine`
- `portfolio/correlation.py::MIN_SAMPLES`
- `portfolio/correlation.py::strategy_correlation`
- `portfolio/investment.py::DEFAULT_DATA_DIR`
- `portfolio/investment.py::DEFAULT_ALLOCATION_FILE`
- `portfolio/investment.py::INSTITUTIONAL_STRATEGY_CAP`
- `portfolio/investment.py::MIN_CAP`
- `portfolio/investment.py::MAX_CAP`
- `portfolio/investment.py::PortfolioSnapshot`
- `portfolio/investment.py::PortfolioIntelligence`
- `portfolio/investment.py::AllocationDecision`
- `portfolio/investment.py::CapitalAllocationBoard`
- `portfolio/investment.py::AllocationGate`

## Invariants
- Allocation output is represented as a proposal/decision rather than an execution order (`portfolio/allocation.py::AllocationProposal`, `portfolio/investment.py::AllocationDecision`).
- Strategy correlation has a dedicated calculation entry point (`portfolio/correlation.py::strategy_correlation`).

## Side Effects
- The allocation and intelligence components return portfolio proposals/snapshots (`portfolio/allocation.py::PortfolioAllocationEngine`, `portfolio/investment.py::PortfolioIntelligence`).

## Verification
- Run from the repository root: `python -m pytest -q`.
