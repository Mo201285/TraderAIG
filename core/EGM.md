# Core

## Overview
Core defines shared domain contracts and state, canonical market identifiers, runtime configuration, event delivery, logging, and pipeline/reconciliation helpers.

## Interface
- `core/config.py::ROOT_DIR`
- `core/config.py::DatabaseConfig`
- `core/config.py::RedisConfig`
- `core/config.py::MT5Config`
- `core/config.py::CexConfig`
- `core/config.py::PaymentsConfig`
- `core/config.py::APIConfig`
- `core/config.py::RiskDefaults`
- `core/config.py::LoggingConfig`
- `core/config.py::Settings`
- `core/config.py::load_settings`
- `core/contracts.py::TrendDirection`
- `core/contracts.py::MarketStructure`
- `core/contracts.py::VolatilityRegime`
- `core/contracts.py::TradingSession`
- `core/contracts.py::LiquidityState`
- `core/contracts.py::TradeDirection`
- `core/contracts.py::ThesisStatus`
- `core/contracts.py::OrderStatus`
- `core/contracts.py::OrderType`
- `core/contracts.py::PositionStatus`
- `core/contracts.py::VulnerabilityType`
- `core/contracts.py::SessionType`
- `core/contracts.py::RangeStatus`

## Invariants
- Canonical symbol and timeframe helpers are the normalization boundary (`core/market_plane.py::canonical_symbol`, `core/market_plane.py::canonical_timeframe`).
- Shared event messages use the common Event/EventType vocabulary (`core/events.py::Event`, `core/events.py::EventType`).

## Side Effects
- The event bus dispatches process events (`core/events.py::EventBus`).
- Optional Redis state synchronization is provided by `RedisStateSync` (`core/redis_state.py::RedisStateSync`).

## Verification
- Run from the repository root: `python -m pytest -q`.
