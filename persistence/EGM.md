# Persistence

## Overview
Persistence maps domain records to SQLAlchemy models and implements repositories, session management, and durable event storage.

## Interface
- `persistence/db.py::Base`
- `persistence/db.py::init_db`
- `persistence/db.py::ensure_schema`
- `persistence/db.py::get_session`
- `persistence/db.py::session_scope`
- `persistence/db.py::bind_test_session`
- `persistence/db.py::make_live_session`
- `persistence/db.py::persistence_enabled`
- `persistence/events.py::EVENT_LOG_ENV`
- `persistence/events.py::RETENTION_CLASSES`
- `persistence/events.py::enabled_by_env`
- `persistence/events.py::content_hash`
- `persistence/events.py::build_event`
- `persistence/events.py::emit`
- `persistence/events.py::record_event`
- `persistence/events.py::attach`
- `persistence/models.py::UserRecord`
- `persistence/models.py::ExperienceRecordDB`
- `persistence/models.py::VetoRecordDB`
- `persistence/models.py::OpsRunRecordDB`
- `persistence/models.py::ChallengeBaselineDB`
- `persistence/models.py::ChallengeStateDB`
- `persistence/models.py::ChallengePolicyDB`
- `persistence/models.py::ChallengeProgramBindingDB`

## Invariants
- Database access uses the shared engine/session layer (`persistence/db.py::get_session`, `persistence/db.py::session_scope`).
- Account, trade, offer, and event rows have distinct model/repository boundaries (`persistence/models_accounts.py::AccountRecord`, `persistence/models_trades.py::TradeOrderRecord`, `persistence/models_events.py::EventLogRecord`).

## Side Effects
- Session and schema helpers initialize/access the configured database (`persistence/db.py::init_db`, `persistence/db.py::ensure_schema`).
- Event emission can write durable event records (`persistence/events.py::emit`, `persistence/events.py::record_event`).

## Verification
- Run from the repository root: `python -m pytest -q`.
