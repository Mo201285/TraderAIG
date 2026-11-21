"""Automatic, read-only REA investigation scheduling.

The auto scanner is opt-in and never grants trading authority. It opens
bounded REA jobs over declared local targets and optionally feeds successful
results into the Evidence Plane at trust 0.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.logging import get_logger
from research.rea.service import ReaService

log = get_logger("research.rea.auto")

ENV_FLAG = "TRADERAIG_REA_AUTO"
ENV_INTERVAL = "TRADERAIG_REA_AUTO_INTERVAL"
ENV_TARGETS = "TRADERAIG_REA_AUTO_TARGETS"
ENV_FEED_EVIDENCE = "TRADERAIG_REA_AUTO_FEED_EVIDENCE"


def enabled_by_env() -> bool:
    return os.getenv(ENV_FLAG, "0") == "1"


def feed_evidence_by_env() -> bool:
    return os.getenv(ENV_FEED_EVIDENCE, "1") == "1"


def default_targets(root: Optional[Path] = None) -> List[Dict[str, str]]:
    root = (root or Path(__file__).resolve().parents[2])
    candidates = (
        ("analyze-javascript-application",
         root / "TAIG Dash" / "src" / "components" / "ui",
         "automatic dashboard shared UI scan"),
        ("inspect-sqlite-database",
         root / ".data" / "traderaig.db",
         "automatic canonical database snapshot scan"),
    )
    return [
        {"command": command, "target": str(target), "note": note}
        for command, target, note in candidates
        if (target.is_dir() if target.suffix != ".db" else target.is_file())
    ]


def configured_targets(root: Optional[Path] = None) -> List[Dict[str, str]]:
    raw = str(os.getenv(ENV_TARGETS, "")).strip()
    if not raw:
        return default_targets(root)
    try:
        value = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        log.warning("REA auto target JSON invalid; using default targets")
        return default_targets(root)
    if not isinstance(value, list):
        log.warning("REA auto targets must be a JSON list; using default targets")
        return default_targets(root)
    targets: List[Dict[str, str]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        command = str(item.get("command") or "").strip()
        target = str(item.get("target") or "").strip()
        if command and target:
            targets.append({
                "command": command,
                "target": target,
                "note": str(item.get("note") or "automatic REA scan"),
            })
    return targets


class ReaAutoScanner:
    def __init__(self, service: Optional[ReaService] = None,
                 root: Optional[Path] = None) -> None:
        self._service = service or ReaService()
        self._root = root
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._cycles = 0
        self._last: Optional[Dict[str, Any]] = None
        self._interval = 3600.0
        self._enabled = False
        self._targets: List[Dict[str, str]] = []
        self._feed_evidence = True

    def start(self, interval_seconds: float = 3600.0) -> Dict[str, Any]:
        if not enabled_by_env():
            return self.status()
        with self._lock:
            self._interval = max(60.0, float(interval_seconds))
            self._targets = configured_targets(self._root)
            self._feed_evidence = feed_evidence_by_env()
            self._enabled = True
            if self._thread is None or not self._thread.is_alive():
                self._stop.clear()
                self._thread = threading.Thread(
                    target=self._run_loop, name="rea-auto-scanner",
                    daemon=True)
                self._thread.start()
        return self.status()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=2.0)
        self._enabled = False

    def _run_loop(self) -> None:
        self.cycle()
        while not self._stop.wait(self._interval):
            self.cycle()

    def cycle(self) -> Dict[str, Any]:
        rows: List[Dict[str, Any]] = []
        for item in self._targets or configured_targets(self._root):
            try:
                job = self._service.investigate(
                    command=item["command"],
                    target=item["target"],
                    requested_by="automatic_rea",
                    note=item["note"],
                    feed_evidence=self._feed_evidence,
                )
                rows.append({
                    "command": item["command"],
                    "target": item["target"],
                    "job_id": job.get("job_id", ""),
                    "status": job.get("status", ""),
                    "outcome": job.get("outcome", ""),
                    "ok": bool(job.get("ok")),
                })
            except Exception as exc:  # noqa: BLE001 - one target never stops the batch
                rows.append({
                    "command": item["command"],
                    "target": item["target"],
                    "job_id": "",
                    "status": "failed",
                    "outcome": "engine_failed",
                    "ok": False,
                    "detail": str(exc),
                })
        with self._lock:
            self._cycles += 1
            summary = {
                "enabled": self._enabled,
                "running": self._thread is not None and self._thread.is_alive(),
                "interval_seconds": self._interval,
                "feed_evidence": self._feed_evidence,
                "targets": list(self._targets or configured_targets(self._root)),
                "cycles": self._cycles,
                "last_at": time.time(),
                "results": rows,
                "read_only": True,
                "is_authorisation": False,
                "trade_authority": "risk/governor.py",
            }
            self._last = summary
        return summary

    def status(self) -> Dict[str, Any]:
        with self._lock:
            if self._last is not None:
                return dict(self._last)
            return {
                "enabled": self._enabled,
                "running": self._thread is not None and self._thread.is_alive(),
                "interval_seconds": self._interval,
                "feed_evidence": self._feed_evidence,
                "targets": list(self._targets),
                "cycles": self._cycles,
                "last_at": None,
                "results": [],
                "read_only": True,
                "is_authorisation": False,
                "trade_authority": "risk/governor.py",
            }


rea_auto_scanner = ReaAutoScanner()
