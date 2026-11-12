# Operations

## Overview
Operations exposes the FastAPI control-plane routes and runtime operations services, including engines, event/evidence feeds, launch checks, verification reporting, and disaster-recovery tools.

## Interface
- `operations/alerts.py::ConsoleSender`
- `operations/alerts.py::TelegramSender`
- `operations/alerts.py::DiscordSender`
- `operations/alerts.py::DEFAULT_CHAIN`
- `operations/alerts.py::AlertRouter`
- `operations/api.py::APP_VERSION`
- `operations/api.py::owner_scope`
- `operations/api.py::health`
- `operations/api.py::system_health`
- `operations/api.py::system_routes`
- `operations/api.py::system_verification`
- `operations/api.py::system_launch_readiness`
- `operations/api.py::public_site`
- `operations/api.py::roadmap_status`
- `operations/api.py::get_account`
- `operations/api.py::get_positions`
- `operations/api.py::get_orders`
- `operations/api.py::accounts_isolation`
- `operations/api.py::list_accounts`
- `operations/api.py::get_account_record`
- `operations/api.py::get_account_bindings`
- `operations/api.py::register_account`
- `operations/api.py::onboarding_discover`
- `operations/api.py::onboarding_scan`

## Invariants
- Live MT5 readiness/arming is checked explicitly (`operations/launch.py::mt5_armed`, `operations/live_engine.py::mt5_live_armed`).
- Evidence intake is mediated by its batch/receipt bus (`operations/bus.py::EvidenceIntakeBus`).

## Side Effects
- Backup and restore operate on durable state archives (`operations/dr.py::backup`, `operations/dr.py::restore`).
- Live engines and bridge services interact with venue/runtime channels (`operations/live_engine.py::LiveEngine`, `operations/market_bridge.py::MarketBridge`, `operations/ws_bridge.py::BridgeHub`).

## Verification
- Run from the repository root: `python -m pytest -q`.
