# Company

## Overview
The company package contains the company-level PnL attribution implementation.

## Interface
- `company/pnl_attribution.py::MIN_SAMPLES`
- `company/pnl_attribution.py::UNATTRIBUTED`
- `company/pnl_attribution.py::PnLAttribution`

## Invariants
- Attribution output is represented by the package domain type (`company/pnl_attribution.py::PnLAttribution`).

## Side Effects
- None explicitly exposed beyond producing attribution data (`company/pnl_attribution.py::PnLAttribution`).

## Verification
- Run from the repository root: `python -m pytest -q`.
