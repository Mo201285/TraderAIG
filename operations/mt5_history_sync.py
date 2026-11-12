"""Opt-in, history-only MT5 synchronization owned by the API process."""

from __future__ import annotations

import os
import threading
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from core.logging import get_logger
from execution.mt5_adapter import MT5Adapter, mt5_adapter

log = get_logger("operations.mt5_history_sync")

_TRUE_VALUES = {"1", "true", "yes", "on"}
_FALSE_VALUES = {"0", "false", "no", "off"}


class MT5HistorySyncError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def enabled_by_env() -> bool:
    value = os.getenv("TRADERAIG_MT5_HISTORY_SYNC_ENABLED", "0").strip().lower()
    if value in _TRUE_VALUES:
        return True
    if value in _FALSE_VALUES:
        return False
    raise ValueError("TRADERAIG_MT5_HISTORY_SYNC_ENABLED must be a boolean")


class MT5HistorySync:
    """Poll MT5 history without starting a market watcher or trading engine."""

    def __init__(
        self,
        adapter: Optional[MT5Adapter] = None,
        interval_seconds: int = 60,
        initial_days: int = 10000,
    ) -> None:
        if interval_seconds < 1:
            raise ValueError("interval_seconds must be positive")
        if initial_days < 1:
            raise ValueError("initial_days must be positive")
        self._adapter = adapter or mt5_adapter
        self._interval_seconds = interval_seconds
        self._initial_days = initial_days
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._status: Dict[str, Any] = {
            "enabled": False,
            "state": "disabled",
            "read_only": True,
            "interval_seconds": interval_seconds,
            "initial_history_days": initial_days,
            "last_attempt_at": None,
            "last_success_at": None,
            "last_cycle_records": 0,
            "total_history_records": 0,
            "latest_record_at": None,
            "last_error": None,
        }

    def status(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._status)

    def configure(self, interval_seconds: int, initial_days: int) -> None:
        if interval_seconds < 1:
            raise ValueError("interval_seconds must be positive")
        if initial_days < 1:
            raise ValueError("initial_days must be positive")
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise RuntimeError("cannot reconfigure a running history sync")
            self._interval_seconds = interval_seconds
            self._initial_days = initial_days
            self._status.update(
                interval_seconds=interval_seconds,
                initial_history_days=initial_days,
            )

    def report_start_error(self, error: Exception) -> None:
        with self._lock:
            self._status.update(
                enabled=False,
                state="error",
                last_error=type(error).__name__,
            )

    def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._status.update(enabled=True, state="connecting", last_error=None)
            self._thread = threading.Thread(
                target=self._run, name="mt5-history-sync", daemon=True)
            self._thread.start()
        log.info("MT5 history-only synchronization started")

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread:
            thread.join(timeout=timeout)
        with self._lock:
            self._status["enabled"] = False
            if self._status["state"] != "error":
                self._status["state"] = "disabled"

    def _run(self) -> None:
        first_cycle = True
        while not self._stop.is_set():
            self._sync_once(initial=first_cycle)
            if self.status()["last_error"] is None:
                first_cycle = False
            if self._stop.wait(self._interval_seconds):
                break

    def _sync_once(self, initial: bool) -> None:
        attempted_at = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._status.update(state="connecting", last_attempt_at=attempted_at)
        try:
            if not self._adapter.connected and not self._adapter.connect():
                raise MT5HistorySyncError("mt5_connection_failed")
            records = self._adapter.sync_history(
                days=self._initial_days if initial else 7)
            if getattr(self._adapter, "_last_error", None):
                raise MT5HistorySyncError("mt5_history_read_failed")
            total, latest = self._ledger_summary()
        except Exception as exc:  # noqa: BLE001
            log.exception("MT5 history-only synchronization failed")
            with self._lock:
                self._status.update(
                    state="error",
                    last_error=getattr(exc, "code", type(exc).__name__),
                    last_cycle_records=0,
                )
            return

        with self._lock:
            self._status.update(
                state="success",
                last_success_at=datetime.now(timezone.utc).isoformat(),
                last_cycle_records=len(records),
                total_history_records=total,
                latest_record_at=latest,
                last_error=None,
            )

    @staticmethod
    def _ledger_summary() -> tuple[int, Optional[str]]:
        from learning.experience import ledger

        rows = [
            row for row in ledger.all()
            if str(getattr(row, "record_id", "")).startswith("mt5:")
        ]
        timestamps = [
            int(row.timestamp) for row in rows
            if isinstance(getattr(row, "timestamp", None), (int, float))
        ]
        latest = (
            datetime.fromtimestamp(max(timestamps), timezone.utc).isoformat()
            if timestamps else None
        )
        return len(rows), latest


mt5_history_sync = MT5HistorySync()
