# Intelligence

## Overview
Intelligence modules classify market context and structure, assemble market timelines, and aggregate regime/SMC evidence into analysis outputs.

## Interface
- `intelligence/context.py::ContextSnapshot`
- `intelligence/context.py::ContextClassifier`
- `intelligence/evidence.py::Signal`
- `intelligence/evidence.py::EvidenceSet`
- `intelligence/evidence.py::EvidenceAggregator`
- `intelligence/institutional.py::MIN_BARS`
- `intelligence/institutional.py::POOL_LOOKBACK`
- `intelligence/institutional.py::POOL_TOL_RATIO`
- `intelligence/institutional.py::ABSORPTION_EFFORT`
- `intelligence/institutional.py::VACUUM_EFFORT`
- `intelligence/institutional.py::MAX_BODY_RATIO`
- `intelligence/institutional.py::PoolCluster`
- `intelligence/institutional.py::InstitutionalEvent`
- `intelligence/institutional.py::InstitutionalRead`
- `intelligence/institutional.py::InstitutionalFlow`
- `intelligence/market_reader.py::PriceZone`
- `intelligence/market_reader.py::LiquidityLevel`
- `intelligence/market_reader.py::MarketContext`
- `intelligence/market_reader.py::build_market_context`
- `intelligence/market_timeline.py::SWEEP_LOOKBACK`
- `intelligence/market_timeline.py::DISPLACEMENT_ATR_MULT`
- `intelligence/market_timeline.py::DISPLACEMENT_BODY_RATIO`
- `intelligence/market_timeline.py::ATR_PERIOD`
- `intelligence/market_timeline.py::MAX_EVENTS`

## Invariants
- Evidence aggregation combines regime and SMC signals into a scored evidence set (`intelligence/evidence.py::EvidenceAggregator`).
- Timeline construction is exposed as a read-oriented projection (`intelligence/market_timeline.py::build_timeline`).

## Side Effects
- Analysis functions produce context/evidence objects from supplied inputs; this package declares no persistence or execution writer (`intelligence/context.py::ContextClassifier`, `intelligence/evidence.py::EvidenceAggregator`).

## Verification
- Run from the repository root: `python -m pytest -q`.
