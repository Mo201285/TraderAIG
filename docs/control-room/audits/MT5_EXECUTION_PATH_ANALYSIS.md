# MT5_EXECUTION_PATH_ANALYSIS

## Objective
Analyze the MT5 live execution path as currently represented in the repository and determine the most likely authority structure.

## Confirmed Components in the MT5 Path
- `operations/live_engine.py`
- `execution/mt5_adapter.py`
- `execution/bridge.py`
- `mt5/TraderAIG.mq5`
- `operations/position_manager.py`
- `challenge/live.py`
- `risk/governor.py` (architecturally relevant even where not yet fully re-read in this pack)

## Provisional Layering
### 1. Orchestration Layer
`operations/live_engine.py`
- runs decision loops
- refreshes market/account context
- wires executor usage
- appears to coordinate, not own business authority by itself

### 2. Venue Adapter Layer
`execution/mt5_adapter.py`
- owns connection to MT5 terminal
- manages attach/credential modes
- syncs account, positions, history, market
- appears to be the strongest live venue interaction seam

### 3. Transport / Delivery Layer
`execution/bridge.py`
- writes bridge payloads / market frames
- appears to support file-based handoff and terminal communication
- should not be treated as policy authority

### 4. Terminal-Side Execution Peer
`mt5/TraderAIG.mq5`
- exists as EA artifact
- likely terminal-side operational peer
- must be bounded so it is not treated as a second business authority

### 5. Post-Execution Management Layer
`operations/position_manager.py`
- deterministic management logic for open positions
- not a primary execution-origin owner, but a lifecycle modifier

## Current Ambiguity
The unresolved point is whether:
- Python-side `execution/engine.py` is the canonical order-origin authority
or
- `mt5_adapter.py` / EA path already effectively serves as the true authority in live routing.

## Risk Statement
If live order authority is split between:
- pipeline/orchestrator-side intent
- adapter-side emission
- EA-side execution state mutation
then TraderAIG may appear architecturally governed while still containing practical dual authority.

## Provisional Interpretation
The safest current interpretation is:
- `live_engine.py` = orchestration
- `mt5_adapter.py` = venue adapter with live capability
- `bridge.py` = transport
- `TraderAIG.mq5` = terminal-side execution peer
- final business execution authority = **not fully certified yet**

## Required Next Proof
To close the MT5 path, the next pass must prove:
1. exactly where the final send-to-venue decision occurs
2. whether EA can originate or materially mutate execution state without governed approval
3. whether file-bridge and adapter path are two modes of one authority or two authorities
4. whether position manager changes remain bounded to post-entry deterministic rules

## Interim Governance Rule
Treat MT5 path as **sensitive / not fully authority-certified** until the exact live send path is proven end-to-end.
