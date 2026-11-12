# Challenge

## Overview
Challenge modules model program policy and state, calculate account headroom and leverage limits, and resolve live trading eligibility and broker-session windows.

## Interface
- `challenge/entitlement.py::CHALLENGE_ENTITLEMENT`
- `challenge/entitlement.py::acting_principal`
- `challenge/entitlement.py::owns_challenge_management`
- `challenge/entitlement.py::challenge_gate`
- `challenge/entitlement.py::status`
- `challenge/headroom.py::Permission`
- `challenge/headroom.py::Headroom`
- `challenge/headroom.py::AccountSnapshot`
- `challenge/headroom.py::daily_loss_headroom`
- `challenge/headroom.py::max_drawdown_headroom`
- `challenge/headroom.py::profit_target_distance`
- `challenge/headroom.py::margin_level_headroom`
- `challenge/headroom.py::trading_days_headroom`
- `challenge/headroom.py::permission_for`
- `challenge/headroom.py::headroom_report`
- `challenge/leverage.py::DEFAULT_INTERNAL_MARGIN_FLOOR_PCT`
- `challenge/leverage.py::SymbolLeverage`
- `challenge/leverage.py::measure_symbol`
- `challenge/leverage.py::LeverageCache`
- `challenge/leverage.py::symbol_leverage`
- `challenge/leverage.py::max_lots_by_margin`
- `challenge/leverage.py::size_for_candidate`
- `challenge/live.py::TournamentStatus`
- `challenge/live.py::connected_account_id`

## Invariants
- Unknown or conditional restrictions map to the protective permission rung; denied restrictions map to halt (`challenge/headroom.py::_RESTRICTION_RUNG`, `challenge/headroom.py::_restriction_rung`).
- Challenge state changes are mediated by the state machine (`challenge/state_machine.py::ChallengeStateMachine`).

## Side Effects
- Schedule loading reads the local sessions document (`challenge/mt5_sessions.py::load_schedules`).
- Leverage measurement obtains current instrument data through the terminal seam (`challenge/leverage.py::measure_symbol`).

## Verification
- Run from the repository root: `python -m pytest -q`.
