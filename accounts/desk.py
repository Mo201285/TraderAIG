"""In-process, account-scoped decision desks over account worker rails."""
from __future__ import annotations

import hashlib
import os
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Sequence

from accounts.strategy_bindings import (
    BINDING_ENABLED,
    AccountStrategyBindings,
    registry_variant,
)
from core.config import settings
from core.logging import get_logger
from core.market_plane import is_known_timeframe, market_plane
from core.pipeline import ReconciliationEngine
from core.state import CanonicalState
from decision.candidate import CandidateBoard
from decision.opportunity import OpportunityBoard, OpportunityEngine
from execution.remote_account import RemoteAccountAdapter
from governance.identity import RiskPolicy, identity
from learning.experience import ExperienceLedger
from operations.launch import collect_mt5_runtime_checks
from operations.live_engine import LiveEngine, ORDER_ELIGIBLE_STAGES
from operations.trading_windows_shadow import (
    make_trading_windows_shadow_resolver,
    make_trading_windows_shadow_sink,
)
from risk.evaluation import EvaluationHaltStore, resolve_account_is_real
from risk.governor import RiskGovernor, live_stage_resolver
from schools.board import SchoolBoard

log = get_logger("accounts.desk")


class AccountDeskError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class AccountDecisionDeskManager:
    """Owns one in-process decision loop and canonical state per MT5 account."""

    def __init__(self, *, account_repo=None, endpoint_resolver=None,
                 engine_factory=LiveEngine, data_dir: Optional[Path] = None) -> None:
        if account_repo is None:
            from persistence.repositories_accounts import AccountRegistryRepository

            account_repo = AccountRegistryRepository()
        self._accounts = account_repo
        self._endpoint_resolver = endpoint_resolver
        self._engine_factory = engine_factory
        self._data_dir = Path(data_dir or settings.logging.directory) / "account_desks"
        self._lock = threading.RLock()
        self._desks: Dict[str, Dict[str, Any]] = {}
        self._last_errors: Dict[str, str] = {}
        self._history_initial_synced: set[str] = set()

    def _account(self, account_id: str) -> Dict[str, Any]:
        account = self._accounts.get(str(account_id or ""))
        if account is None:
            raise AccountDeskError("unknown_account", "unknown account", 404)
        if str(account.get("status") or "").lower() != "active":
            raise AccountDeskError(
                "account_not_active", "only an active account can run a decision desk")
        if str(account.get("venue") or "").lower() != "mt5":
            raise AccountDeskError(
                "unsupported_venue", "decision desks currently support MT5 only")
        if not str(account.get("owner_user_id") or "").strip():
            raise AccountDeskError(
                "account_owner_missing", "the account has no registered owner")
        return account

    @staticmethod
    def _safe_symbols(symbols: Sequence[str]) -> List[str]:
        if not isinstance(symbols, (list, tuple)) or not symbols:
            raise AccountDeskError(
                "symbols_required", "provide at least one account symbol", 400)
        result: List[str] = []
        for value in symbols:
            symbol = str(value or "").strip().upper()
            if not symbol or len(symbol) > 32 or not symbol.replace(
                    ".", "").replace("_", "").replace("-", "").isalnum():
                raise AccountDeskError(
                    "invalid_symbol", f"invalid symbol {value!r}", 400)
            if symbol not in result:
                result.append(symbol)
        if len(result) > 50:
            raise AccountDeskError(
                "too_many_symbols", "at most 50 symbols may be started", 400)
        return result

    def _board_path(self, account_id: str) -> Path:
        digest = hashlib.sha256(account_id.encode("utf-8")).hexdigest()[:20]
        return self._data_dir / f"{digest}.json"

    def eligible_strategies(self, account_id: str) -> List[str]:
        bindings = AccountStrategyBindings()
        rows = bindings.for_account(account_id, status=BINDING_ENABLED)
        eligible = []
        for row in rows:
            strategy_id = str(row.get("strategy_id") or "").strip()
            entry = registry_variant(strategy_id)
            if not strategy_id or entry is None:
                continue
            instrument_type = str(entry.get("instrument_type") or "").strip().lower()
            if instrument_type in ("", "unknown", "tokenized_equity"):
                continue
            stage = str(entry.get("stage") or "").strip().lower()
            current_variant = str(entry.get("variant_hash") or "").strip()
            bound_variant = str(row.get("variant_hash") or "").strip()
            if (stage in ORDER_ELIGIBLE_STAGES and current_variant
                    and bound_variant == current_variant):
                eligible.append(strategy_id)
        return sorted(set(eligible))

    def _prior_resolver(self, account_id: str):
        def resolve(symbol: str, *, regime=None, session=None):
            eligible = set(self.eligible_strategies(account_id))
            if not eligible:
                return None
            from research.strategy_lab.priors import default_provider

            priors = default_provider().lookup(
                asset=symbol, regime=regime, session=session, live_only=True)
            return next((prior for prior in priors
                         if prior.strategy_id in eligible
                         and prior.edge_for(regime, session) >= 0.0), None)

        return resolve

    def _stage_resolver(self, account_id: str):
        def resolve(candidate):
            try:
                strategy_id = str(getattr(candidate, "strategy_id", "") or "")
                if strategy_id not in self.eligible_strategies(account_id):
                    return "unbound"
                return str(live_stage_resolver(candidate) or "unknown")
            except Exception as exc:  # noqa: BLE001 - a binding read failure vetoes live
                log.error("account strategy binding check failed for %s: %s",
                          account_id, exc)
                return "unbound"

        return resolve

    def _governor(self, account_id: str, state_ref: CanonicalState,
                  *, is_real: bool) -> RiskGovernor:
        """Per-account governor with the shadow window guard wired.

        News/weekend measurement only (approved 2026-12-21): the
        resolver reads this account's حساباتي toggles and the sealed
        BLS calendar, the sink appends would_block records tagged
        ``desk``; the check always passes and never vetoes.
        """
        return RiskGovernor(
            state_ref,
            stage_resolver=self._stage_resolver(account_id),
            require_strategy_linkage=True,
            live_execution=True,
            evaluation_scope_resolver=lambda: {
                "account_id": account_id, "is_real": is_real},
            evaluation_halt_store=EvaluationHaltStore(),
            trading_windows_shadow_resolver=(
                make_trading_windows_shadow_resolver()),
            trading_windows_shadow_sink=(
                make_trading_windows_shadow_sink(source="desk")),
        )

    def start(self, account_id: str, *, symbols: Sequence[str],
              timeframe: str = "M15", interval: float = 30.0,
              paper: bool = False) -> Dict[str, Any]:
        account = self._account(account_id)
        if not paper:
            from accounts.live_authorization import (
                AccountLiveAuthorizationService,
                LiveAuthorizationError,
            )

            try:
                AccountLiveAuthorizationService().require_for_account(
                    account_id, str(account["owner_user_id"]))
            except LiveAuthorizationError as exc:
                raise AccountDeskError(
                    exc.code, str(exc), exc.status_code) from exc
        symbols = self._safe_symbols(symbols)
        timeframe = str(timeframe or "M15").strip().upper()
        if not is_known_timeframe(timeframe):
            raise AccountDeskError(
                "invalid_timeframe", f"unknown timeframe {timeframe!r}", 400)
        try:
            interval = float(interval)
        except (TypeError, ValueError):
            raise AccountDeskError(
                "invalid_interval", "interval must be a positive number", 400) \
                from None
        if not 1.0 <= interval <= 3600.0:
            raise AccountDeskError(
                "invalid_interval", "interval must be between 1 and 3600 seconds",
                400)

        with self._lock:
            current = self._desks.get(account_id)
            if current and current["engine"].status().get("running"):
                raise AccountDeskError(
                    "already_running", "this account's decision desk is already running")
            if not self.eligible_strategies(account_id):
                raise AccountDeskError(
                    "no_bound_strategy",
                    "bind an enabled paper/production strategy version to this "
                    "account before starting its live decision desk")

            state_ref = CanonicalState()
            plane = market_plane.scope(account_id)
            experience = ExperienceLedger()
            adapter = RemoteAccountAdapter(
                account_id,
                login=str(account.get("venue_login") or ""),
                server=str(account.get("venue_server") or ""),
                state_ref=state_ref,
                plane=plane,
                owner_user_id=str(account["owner_user_id"]),
                ledger_ref=experience,
                endpoint_resolver=self._endpoint_resolver
                or _default_endpoint_resolver,
            )
            candidates = CandidateBoard()
            board = OpportunityBoard(path=self._board_path(account_id))
            opportunity_engine = OpportunityEngine(board=board)
            schools = SchoolBoard(timeframe=timeframe)
            reconciliation = ReconciliationEngine(state_ref)
            # Real-account evaluation cycle: resolve once at desk
            # start from the stored live-authorization record
            # (verified at grant time), so the governor's halt
            # scope never depends on a per-candidate lookup. A
            # demo/competition account gets is_real=False and the
            # halt check stays inert for it.
            is_real = resolve_account_is_real(account_id)
            governor = self._governor(account_id, state_ref, is_real=is_real)

            def launch_checks(engine, include_operational: bool):
                from persistence.repositories_accounts import AccountRegistryRepository
                from governance.auth import auth
                from accounts.risk_profiles import policy_for_account
                from challenge.service import challenge_service

                account_settings = SimpleNamespace(mt5=SimpleNamespace(
                    login=account.get("venue_login"),
                    server=account.get("venue_server"),
                ))
                return collect_mt5_runtime_checks(
                    settings=account_settings,
                    engine=engine,
                    accounts=AccountRegistryRepository(),
                    identity_service=identity,
                    challenge=challenge_service,
                    reconciliation=reconciliation,
                    canonical_state=state_ref,
                    enforcement=auth.enforcement_enabled(),
                    risk_policy=policy_for_account(account_id),
                    eligible_strategies=self.eligible_strategies(account_id),
                    include_operational=include_operational,
                )

            engine = self._engine_factory(
                symbols=symbols,
                timeframe=timeframe,
                paper=bool(paper),
                adapter=adapter,
                plane=plane,
                risk_policy_resolver=_account_policy,
                state_ref=state_ref,
                candidate_board_ref=candidates,
                opportunity_board_ref=board,
                opportunity_engine_ref=opportunity_engine,
                school_board_ref=schools,
                governor_ref=governor,
                ledger_ref=experience,
                reconciliation_ref=reconciliation,
                strategy_prior_resolver=self._prior_resolver(account_id),
                eligible_strategies_provider=lambda:
                    self.eligible_strategies(account_id),
                launch_checks_provider=launch_checks,
                require_worker=True,
                history_sync_enabled=self._history_sync_enabled(),
                history_sync_interval=self._history_sync_interval(),
                history_initial_days=self._history_initial_days(),
                stop_paper_engine_on_live=False,
                ledger_name=f"position_manager_{hashlib.sha256(account_id.encode()).hexdigest()[:20]}.json",
            )
            runtime = {
                "account": account,
                "engine": engine,
                "state": state_ref,
                "plane": plane,
                "adapter": adapter,
                "ledger": experience,
                "candidates": candidates,
                "opportunities": board,
                "launch_checks": launch_checks,
            }
            try:
                started = engine.start(interval=interval)
            except Exception as exc:
                self._last_errors[account_id] = (
                    f"{type(exc).__name__}: {exc}")
                plane.unregister_feed("mt5")
                raise
            if not started:
                status = engine.status()
                errors = status.get("errors") or []
                detail = str(errors[-1] if errors else
                             status.get("last_error") or "decision desk refused to start")
                self._last_errors[account_id] = detail
                plane.unregister_feed("mt5")
                raise AccountDeskError("start_refused", detail)
            self._desks[account_id] = runtime
            self._last_errors.pop(account_id, None)
            return self.status(account_id)

    @staticmethod
    def _history_sync_enabled() -> bool:
        from operations.mt5_history_sync import enabled_by_env

        return enabled_by_env()

    @staticmethod
    def _history_sync_interval() -> int:
        try:
            value = int(os.getenv("TRADERAIG_MT5_HISTORY_SYNC_INTERVAL", "60"))
        except ValueError:
            raise AccountDeskError(
                "invalid_history_sync_interval",
                "history sync interval must be an integer", 400) from None
        if value < 1:
            raise AccountDeskError(
                "invalid_history_sync_interval",
                "history sync interval must be positive", 400)
        return value

    @staticmethod
    def _history_initial_days() -> int:
        try:
            value = int(os.getenv("TRADERAIG_MT5_HISTORY_INITIAL_DAYS", "10000"))
        except ValueError:
            raise AccountDeskError(
                "invalid_history_initial_days",
                "initial history days must be an integer", 400) from None
        if not 1 <= value <= 10000:
            raise AccountDeskError(
                "invalid_history_initial_days",
                "initial history days must be between 1 and 10000", 400)
        return value

    def stop(self, account_id: str) -> Dict[str, Any]:
        with self._lock:
            runtime = self._desks.get(account_id)
            if runtime is None:
                raise AccountDeskError(
                    "not_started", "this account's decision desk is not started")
            runtime["engine"].stop()
            runtime["plane"].unregister_feed("mt5")
            return self.status(account_id)

    def status(self, account_id: str) -> Dict[str, Any]:
        self._account(account_id)
        from accounts.strategy_bindings import AccountStrategyBindings
        from accounts.supervisor import AccountSupervisor

        runtime = self._desks.get(account_id)
        if runtime:
            worker = runtime["adapter"].status()
        else:
            worker = AccountSupervisor().runtime(account_id)
            if worker.get("process_alive") is True and worker.get("port"):
                from execution.worker_client import (
                    WorkerClient,
                    WorkerError,
                    endpoint_for,
                )

                try:
                    endpoint = endpoint_for(account_id)
                    if endpoint is None:
                        raise WorkerError("worker endpoint is unavailable")
                    health = WorkerClient(endpoint, timeout=1.0).health()
                except WorkerError as exc:
                    worker["health_error"] = str(exc)
                else:
                    if (not isinstance(health, dict)
                            or health.get("account_id") != account_id
                            or health.get("ok") is not True
                            or not isinstance(health.get("attached"), bool)):
                        worker["health_error"] = (
                            "worker health did not confirm this account")
                    else:
                        worker["connected"] = health["attached"]
                        worker["cycles"] = health.get("cycles")
                        if health.get("last_error"):
                            worker["worker_error"] = str(health["last_error"])
        engine_status = runtime["engine"].status() if runtime else None
        bindings = AccountStrategyBindings.summary(account_id)
        errors = (engine_status or {}).get("errors") or []
        eligible = self.eligible_strategies(account_id)
        blockers: List[Dict[str, Any]] = []

        if not eligible:
            bound_rows = bindings.get("bindings") or []
            enabled_count = sum(
                1 for row in bound_rows
                if str(row.get("status") or "").strip().lower() == "enabled"
            )
            paper_count = sum(
                1 for row in bound_rows
                if str(row.get("registry_stage") or "").strip().lower() == "paper"
            )
            blockers.append({
                "code": "production_strategy_missing",
                "status": "blocked",
                "detail": "no enabled account binding matches a paper/production "
                           "strategy variant with a known instrument type",
                "enabled_binding_count": enabled_count,
                "paper_stage_count": paper_count,
            })

        if runtime and not bool(getattr(runtime["engine"], "_paper", False)):
            try:
                from accounts.live_authorization import (
                    AccountLiveAuthorizationService,
                )

                authorization = AccountLiveAuthorizationService().status(
                    account_id,
                    owner_user_id=str(runtime["account"]["owner_user_id"]),
                )
                if not authorization["authorized"]:
                    blockers.append({
                        "code": "account_live_authorization_missing",
                        "status": "blocked",
                        "detail": "explicit per-account live authorization is required",
                    })
            except Exception as exc:  # noqa: BLE001 - readiness fails closed
                log.error("account live authorization status failed for %s: %s",
                          account_id, exc)
                blockers.append({
                    "code": "account_live_authorization_unavailable",
                    "status": "blocked",
                    "detail": "account live authorization could not be verified",
                })

        if runtime is None and not worker.get("process_alive"):
            blockers.append({
                "code": "account_worker_unavailable",
                "status": "blocked",
                "detail": "no live account worker is currently recorded as running",
            })
        elif worker.get("process_alive") is True and not worker.get("connected"):
            blockers.append({
                "code": "account_worker_disconnected",
                "status": "blocked",
                "detail": "the account worker is running but not attached",
            })

        from operations.live_engine import mt5_live_armed
        if not mt5_live_armed():
            blockers.append({
                "code": "mt5_live_consent_off",
                "status": "blocked",
                "detail": "MT5_LIVE_TRADING is off",
            })

        account = self._account(account_id)
        login = str(account.get("venue_login") or "").strip()
        server = str(account.get("venue_server") or "").strip()
        try:
            from challenge.service import challenge_service
            from challenge.programs import find_binding

            binding = find_binding(
                challenge_service.program_bindings(),
                login,
                server,
            )
            if binding is not None:
                provider = str(binding.get("provider") or "").strip()
                program = str(binding.get("program") or "").strip()
                baseline = challenge_service.baseline_status(login)
                policy = (
                    challenge_service.resolve_provider_policy(
                        provider,
                        program,
                        server=server,
                    )
                    if provider and program
                    else None
                )
                if policy is None:
                    blockers.append({
                        "code": "challenge_policy_missing",
                        "status": "blocked",
                        "detail": "no in-force challenge policy matches this binding",
                    })
                if not baseline.get("gradeable"):
                    blockers.append({
                        "code": "challenge_baseline_not_gradeable",
                        "status": "blocked",
                        "detail": str(baseline.get("reason") or ""),
                        "origin": baseline.get("origin"),
                    })
        except Exception:  # noqa: BLE001 - readiness is fail closed
            blockers.append({
                "code": "challenge_readiness_unavailable",
                "status": "blocked",
                "detail": "challenge readiness could not be verified",
            })

        return {
            "ok": True,
            "account_id": account_id,
            "status": ("running" if engine_status and engine_status.get("running")
                       else "stopped" if engine_status else "not_started"),
            "running": bool(engine_status and engine_status.get("running")),
            "symbols": engine_status.get("symbols", []) if engine_status else [],
            "timeframe": engine_status.get("timeframe") if engine_status else None,
            "cycles": engine_status.get("cycles", 0) if engine_status else 0,
            "worker": worker,
            "bindings": bindings,
            "execution_readiness": {
                "ready": not blockers,
                "status": "LIVE" if not blockers else "BLOCKED",
                "blockers": blockers,
                "eligible_strategies": eligible,
                "is_authorisation": False,
            },
            "positions_open": (
                len(runtime["state"].open_positions()) if runtime else None),
            "market": runtime["plane"].snapshot() if runtime else None,
            "last_error": (
                self._last_errors.get(account_id)
                or (errors[-1] if errors else None)
                or (worker.get("worker_error") if isinstance(worker, dict)
                    else None)
                or (worker.get("health_error") if isinstance(worker, dict)
                    else None)
                or (worker.get("last_error") if isinstance(worker, dict) else None)),
            "is_authorisation": False,
            "trade_authority": "risk/governor.py",
        }

    def positions(self, account_id: str) -> List[Dict[str, Any]]:
        account = self._account(account_id)
        runtime = self._desks.get(account_id)
        if runtime is not None:
            return [position.as_dict()
                    for position in runtime["state"].open_positions()]
        state_ref = CanonicalState()
        adapter = RemoteAccountAdapter(
            account_id,
            login=str(account.get("venue_login") or ""),
            server=str(account.get("venue_server") or ""),
            state_ref=state_ref,
            plane=market_plane.scope(account_id),
            endpoint_resolver=self._endpoint_resolver or _default_endpoint_resolver,
        )
        if not adapter.connect():
            raise AccountDeskError(
                "worker_unavailable",
                adapter.status().get("last_error") or "account worker is unavailable",
                503)
        adapter.sync_account()
        return [position.as_dict() for position in adapter.sync_positions()]

    def learning(self, account_id: str, *, owner_user_id: str,
                 limit: int = 50) -> Dict[str, Any]:
        account = self._account(account_id)
        if str(account.get("owner_user_id") or "") != str(owner_user_id):
            raise AccountDeskError("ownership_mismatch", "account owner mismatch", 403)
        if not 1 <= int(limit) <= 500:
            raise AccountDeskError(
                "invalid_limit", "limit must be between 1 and 500", 400)

        from execution.worker_client import WorkerError
        from learning.experience import ledger
        from persistence.db import persistence_enabled

        runtime = self._desks.get(account_id)
        target_ledger = runtime["ledger"] if runtime else ledger
        if runtime is None:
            target_ledger.load_from_db(
                limit=10000, owner_user_id=str(owner_user_id))
        sync_error = None
        if runtime:
            adapter = runtime["adapter"]
        else:
            adapter = RemoteAccountAdapter(
                account_id,
                login=str(account.get("venue_login") or ""),
                server=str(account.get("venue_server") or ""),
                state_ref=CanonicalState(),
                plane=market_plane.scope(account_id),
                owner_user_id=owner_user_id,
                ledger_ref=target_ledger,
                endpoint_resolver=self._endpoint_resolver
                or _default_endpoint_resolver,
            )
        initial_days = self._history_initial_days()
        days = (7 if account_id in self._history_initial_synced
                and persistence_enabled() else initial_days)
        try:
            adapter.sync_history(days=days)
            # A refused sync (e.g. identity quarantine on a foreign
            # terminal session) returns [] with last_error set instead
            # of raising: surface it and do not mark the initial
            # window synced, or the next read would shrink to 7 days
            # and the un-ingested history would never be pulled.
            sync_error = getattr(adapter, "_last_error", None) or None
            if sync_error is None:
                self._history_initial_synced.add(account_id)
        except WorkerError as exc:
            sync_error = str(exc)

        records = [
            record for record in target_ledger.list(owner_user_id=owner_user_id)
            if record.metadata.get("account_id") == account_id
        ]
        records.sort(key=lambda record: record.timestamp, reverse=True)
        return {
            "account_id": account_id,
            "count": len(records),
            "records": [
                {**record.as_dict(), "metadata": dict(record.metadata)}
                for record in records[:limit]
            ],
            "history_sync_error": sync_error,
            "storage_enabled": persistence_enabled(),
            "is_authorisation": False,
            "trade_authority": "risk/governor.py",
        }

    def opportunities(self, account_id: str, *,
                      statuses: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        self._account(account_id)
        runtime = self._desks.get(account_id)
        board = (runtime["opportunities"] if runtime else
                 OpportunityBoard(path=self._board_path(account_id)))
        return [item.as_dict() for item in board.list(statuses=statuses)]

    def opportunity_board(self, account_id: str) -> OpportunityBoard:
        self._account(account_id)
        runtime = self._desks.get(account_id)
        return (runtime["opportunities"] if runtime else
                OpportunityBoard(path=self._board_path(account_id)))


def _account_policy(account_id: str) -> RiskPolicy:
    from accounts.risk_profiles import policy_for_account

    return policy_for_account(account_id)


def _default_endpoint_resolver(account_id: str):
    from execution.worker_client import endpoint_for

    return endpoint_for(account_id)


account_decision_desks = AccountDecisionDeskManager()
