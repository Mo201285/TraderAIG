# OPERATIONS_API_AND_DASHBOARD_AUDIT

## Current Evidence
The operations surface is large and meaningful:
- `operations/api.py`
- `operations/live_engine.py`
- `operations/backtest.py`
- `operations/event_feed.py`
- `operations/verification.py`
- `operations/roadmap.py`
- `operations/quality.py`
- `operations/autonomous.py`
- `operations/drift.py`
- `operations/product_layer.py`
- `TAIG Dash/`

## Strong Signals
- FastAPI is clearly central to the control plane.
- app lifespan hooks exist.
- event feed / archive / autonomous ops hooks exist.
- ownership language is present in API layer.
- dashboard honesty tests are present in repository tree.

## Key Architectural Question
Does the API/dashboard act only as a surface of the control plane, or are there areas where it still behaves like an informal second authority?

## What Needs Deep Proof
- account-scoped reads/writes
- entitlement-gated routes
- research and strategy read/write boundaries
- dashboard truthfulness versus hard-coded or stale summaries
- operations surfaces for challenge/tournament lifecycle

## Current Judgment
Operations/API/dashboard layer is broad and serious, but needs deeper route-level and dashboard-surface validation before readiness claims.
