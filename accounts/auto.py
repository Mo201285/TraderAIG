"""Opt-in recovery for account-scoped decision desks.

This supervisor is intentionally conservative: it starts no account desk unless
the operator sets TRADERAIG_ACCOUNT_DESK_AUTO=1. Before start it verifies the
live launch readiness report, enabled production bindings, worker health and
symbol configuration. Failures remain visible in status and never grant trade
authority; the Risk Governor remains authoritative.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any, Dict, List, Optional

from accounts.desk import AccountDecisionDeskManager
from core.logging import get_logger
from persistence.repositories_accounts import AccountRegistryRepository

log = get_logger("accounts.auto")

ENV_FLAG = "TRADERAIG_ACCOUNT_DESK_AUTO"
ENV_SYMBOLS = "TRADERAIG_ACCOUNT_DESK_AUTO_SYMBOLS"
ENV_INTERVAL = "TRADERAIG_ACCOUNT_DESK_AUTO_INTERVAL"


def enabled_by_env() -> bool:
    return os.getenv(ENV_FLAG, "0") == "1"


def configured_symbols() -> List[str]:
    raw = str(os.getenv(ENV_SYMBOLS, "EURUSD,GBPUSD,ETHUSD,BTCUSD,XAUUSD"))
    return [value.strip().upper() for value in raw.split(",")
            if value.strip()]


class AccountDeskAutoRecovery:
    def __init__(
        self,
        *,
        accounts: Optional[AccountRegistryRepository] = None,
        desks: Optional[AccountDecisionDeskManager] = None,
    ) -> None:
        self._accounts = accounts or AccountRegistryRepository()
        self._desks = desks
        self._interval = 300.0
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._cycles = 0
        self._last: Optional[Dict[str, Any]] = None

    def _desk_manager(self) -> AccountDecisionDeskManager:
        if self._desks is None:
            from accounts.desk import account_decision_desks
            self._desks = account_decision_desks
        return self._desks

    def start(self, interval_seconds: float = 300.0) -> Dict[str, Any]:
        if not enabled_by_env():
            return self.status()
        with self._lock:
            self._interval = max(30.0, float(interval_seconds))
            if self._thread is not None and self._thread.is_alive():
                return self.status()
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="account-desk-auto-recovery",
                daemon=True,
            )
            self._thread.start()
        return self.status()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=2.0)

    def _run_loop(self) -> None:
        self.cycle()
        while not self._stop.wait(self._interval):
            self.cycle()

    def cycle(self) -> Dict[str, Any]:
        if not enabled_by_env():
            with self._lock:
                report = {
                    "enabled": False,
                    "running": False,
                    "interval_seconds": self._interval,
                    "cycles": self._cycles,
                    "last_at": self._last.get("last_at") if self._last else None,
                    "symbols": configured_symbols(),
                    "accounts": [],
                    "read_only": True,
                    "is_authorisation": False,
                    "trade_authority": "risk/governor.py",
                }
                self._last = report
            return report
        rows: List[Dict[str, Any]] = []
        manager = self._desk_manager()
        symbols = configured_symbols()
        try:
            interval = float(os.getenv(ENV_INTERVAL, "30"))
        except ValueError:
            interval = 30.0
        interval = interval if 1.0 <= interval <= 3600.0 else 30.0

        for account in self._accounts.list_all():
            if str(account.get("status") or "").lower() != "active":
                continue
            if str(account.get("venue") or "").lower() != "mt5":
                continue
            account_id = str(account.get("account_id") or "")
            if not account_id:
                continue
            try:
                status = manager.status(account_id)
                if status.get("running"):
                    rows.append({
                        "account_id": account_id,
                        "action": "already_running",
                        "ok": True,
                    })
                    continue
                readiness = status.get("execution_readiness") or {}
                if not readiness.get("ready"):
                    rows.append({
                        "account_id": account_id,
                        "action": "blocked",
                        "ok": False,
                        "blockers": readiness.get("blockers") or [],
                    })
                    continue
                started = manager.start(
                    account_id,
                    symbols=symbols,
                    timeframe="M15",
                    interval=interval,
                )
                rows.append({
                    "account_id": account_id,
                    "action": "started",
                    "ok": bool(started.get("running")),
                })
            except Exception as exc:  # noqa: BLE001 - isolation per account
                rows.append({
                    "account_id": account_id,
                    "action": "refused",
                    "ok": False,
                    "detail": str(exc),
                })

        with self._lock:
            self._cycles += 1
            report = {
                "enabled": enabled_by_env(),
                "running": enabled_by_env()
                and self._thread is not None
                and self._thread.is_alive(),
                "interval_seconds": self._interval,
                "cycles": self._cycles,
                "last_at": time.time(),
                "symbols": symbols,
                "accounts": rows,
                "read_only": True,
                "is_authorisation": False,
                "trade_authority": "risk/governor.py",
            }
            self._last = report
        return report

    def status(self) -> Dict[str, Any]:
        with self._lock:
            if self._last is not None:
                return dict(self._last)
            return {
                "enabled": enabled_by_env(),
                "running": self._thread is not None
                and self._thread.is_alive(),
                "interval_seconds": self._interval,
                "cycles": self._cycles,
                "last_at": None,
                "symbols": configured_symbols(),
                "accounts": [],
                "read_only": True,
                "is_authorisation": False,
                "trade_authority": "risk/governor.py",
            }


account_desk_auto_recovery = AccountDeskAutoRecovery()

__all__ = [
    "AccountDeskAutoRecovery",
    "account_desk_auto_recovery",
    "configured_symbols",
    "enabled_by_env",
]
