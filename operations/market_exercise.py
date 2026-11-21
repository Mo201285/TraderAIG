"""Opt-in scheduled market exercise using the repository's synthetic demo path.

The exercise calls the existing in-process run_demo pipeline. It replaces no
live data and creates no venue order path. It is fail-open only for observation;
execution remains outside the exercise and under the Risk Governor.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any, Dict, Optional

from core.logging import get_logger

log = get_logger("operations.market_exercise")

ENV_FLAG = "TRADERAIG_MARKET_EXERCISE_AUTO"
ENV_INTERVAL = "TRADERAIG_MARKET_EXERCISE_AUTO_INTERVAL"
ENV_DURATION = "TRADERAIG_MARKET_EXERCISE_AUTO_DURATION"


def enabled_by_env() -> bool:
    return os.getenv(ENV_FLAG, "0") == "1"


class MarketExerciseAuto:
    def __init__(self) -> None:
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._cycles = 0
        self._interval = 900.0
        self._duration = 15.0
        self._last: Optional[Dict[str, Any]] = None

    def start(self, interval_seconds: float = 900.0,
              duration_seconds: float = 15.0) -> Dict[str, Any]:
        if not enabled_by_env():
            return self.status()
        with self._lock:
            self._interval = max(30.0, float(interval_seconds))
            self._duration = max(1.0, min(float(duration_seconds), 60.0))
            if self._thread is not None and self._thread.is_alive():
                return self.status()
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="market-exercise-auto",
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
            return self.status()
        try:
            from operations.api import start_exercise
            started = start_exercise(seconds=self._duration)
            result = {
                "ok": True,
                "action": "started",
                "started": bool(started.get("started")),
                "approx_duration_s": started.get("approx_duration_s"),
            }
        except Exception as exc:  # noqa: BLE001 - exercise never blocks operations
            result = {"ok": False, "action": "refused", "detail": str(exc)}

        with self._lock:
            self._cycles += 1
            report = {
                "enabled": True,
                "running": self._thread is not None
                and self._thread.is_alive(),
                "interval_seconds": self._interval,
                "duration_seconds": self._duration,
                "cycles": self._cycles,
                "last_at": time.time(),
                "result": result,
                "synthetic_data": True,
                "live_authority": False,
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
                "duration_seconds": self._duration,
                "cycles": self._cycles,
                "last_at": None,
                "result": None,
                "synthetic_data": True,
                "live_authority": False,
                "is_authorisation": False,
                "trade_authority": "risk/governor.py",
            }


market_exercise_auto = MarketExerciseAuto()

__all__ = [
    "MarketExerciseAuto",
    "enabled_by_env",
    "market_exercise_auto",
]
