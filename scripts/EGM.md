# Scripts

## Overview
This package contains standalone operator/deployment entry points; behavior and safety are specific to each script, so inspect the selected script before running it.

## Interface
- `scripts/account_worker.py::ACCOUNT_ID_ENV`
- `scripts/account_worker.py::ACCOUNT_PORT_ENV`
- `scripts/account_worker.py::apply_account_env`
- `scripts/account_worker.py::WorkerState`
- `scripts/account_worker.py::build_handler`
- `scripts/account_worker.py::run`
- `scripts/account_worker.py::main`
- `scripts/backtest.py::ROOT`
- `scripts/backtest.py::load_candles_csv`
- `scripts/backtest.py::load_candles_source`
- `scripts/backtest.py::write_candles_csv`
- `scripts/backtest.py::main`
- `scripts/cex_okx_demo_probe.py::main`
- `scripts/cex_okx_probe.py::main`
- `scripts/debug_board_confluence.py::ROOT`
- `scripts/debug_board_confluence.py::main`
- `scripts/ensure_backend.py::ROOT_CANDIDATES`
- `scripts/ensure_backend.py::DEFAULT_WAIT`
- `scripts/ensure_backend.py::DEFAULT_LOG`
- `scripts/ensure_backend.py::DEFAULT_INTERVAL`
- `scripts/ensure_backend.py::service_headers`
- `scripts/ensure_backend.py::http_get`
- `scripts/ensure_backend.py::http_post`
- `scripts/ensure_backend.py::HEALTH_TIMEOUT`

## Invariants
- Live session, bridge, and promotion tooling have separate entry points (`scripts/mt5_live_session.py::main`, `scripts/mt5_bridge_live_proof.py::main`, `scripts/promote_to_live.py::live_probe`).
- The backend/dashboard watchdog helpers expose separate health/readiness functions (`scripts/ensure_backend.py::backend_healthy`, `scripts/ensure_dashboard.py::build_ready`).

## Side Effects
- Some scripts probe external services or terminal state (`scripts/cex_okx_probe.py::main`, `scripts/mt5_account_probe.py::main`).
- Service helpers can start or supervise local processes (`scripts/ensure_backend.py::http_post`, `scripts/ensure_dashboard.py::start_dashboard`).

## Verification
- Run from the repository root: `python -m pytest -q`.
