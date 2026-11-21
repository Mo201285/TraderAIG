"""Observability-only lifecycle evidence for per-account MT5 workers.

A detached worker's ``stderr`` is not a reliable place for shutdown evidence:
the launcher's log handles may outlive the launching process, and a native MT5
crash produces no Python traceback at all. This module appends one JSON line per
lifecycle event to ``logs/account-<id>.lifecycle.log`` so the reason survives on
disk, and reports workers that the durable runtime still advertises but the OS
no longer runs.

This module is read-only with respect to accounts: it never edits the runtime
row, never starts or stops a process, and never makes a trading decision.
"""
from __future__ import annotations

import datetime
import json
import os
import socket
import sys
from typing import Any, Dict, Optional

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG_DIR = os.path.join(_ROOT, "logs")


def lifecycle_path(account_id: str) -> str:
    """The one sidecar log for one account worker (short id, never a credential)."""
    short = str(account_id or "")[:12]
    return os.path.join(LOG_DIR, f"account-{short}.lifecycle.log")


def record(account_id: str, event: str, **fields: Any) -> Dict[str, Any]:
    """Append one JSON line. Never raises; a logging failure must not stop a worker."""
    entry: Dict[str, Any] = {
        "utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "pid": os.getpid(),
        "account_id": str(account_id or ""),
        "event": str(event),
    }
    for key, value in fields.items():
        entry[str(key)] = value
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        with open(lifecycle_path(account_id), "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    except OSError as exc:  # pragma: no cover - disk full / read-only logs
        entry["write_error"] = f"{type(exc).__name__}: {exc}"
    return entry


def _port_listening(port: Any) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=0.5):
            return True
    except (OSError, TypeError, ValueError):
        return False


def watchdog_report(account_id: str,
                    supervisor: Optional[Any] = None) -> Dict[str, Any]:
    """Read-only check of a recorded worker.

    Uses the supervisor's existing ``runtime()`` view (durable row + best-effort
    liveness), then probes the recorded loopback port. A line is written only
    when the answer is not ``ok``; the runtime row is never cleared or changed,
    because reconciliation remains the supervisor's existing responsibility.
    """
    if supervisor is None:
        from accounts.supervisor import AccountSupervisor

        supervisor = AccountSupervisor()
    view = dict(supervisor.runtime(account_id))
    pid, port = view.get("pid"), view.get("port")

    if not view.get("known_connection"):
        status = "no_connection"
    elif not pid:
        status = "no_pid"
    elif view.get("process_alive") is False:
        status = "process_dead"
    elif port is None:
        status = "no_port"
    elif not _port_listening(port):
        status = "port_not_listening"
    else:
        status = "ok"

    result: Dict[str, Any] = {
        "account_id": str(account_id or ""),
        "event": "watchdog",
        "status": status,
        "pid": pid,
        "port": port,
        "recorded_status": view.get("status"),
        "last_heartbeat_at": view.get("last_heartbeat_at"),
        "last_error": view.get("last_error"),
    }
    if status != "ok":
        result["logged"] = record(
            account_id, "watchdog",
            worker_pid=pid,
            port=port,
            status=status,
            recorded_status=view.get("status"),
            last_heartbeat_at=view.get("last_heartbeat_at"),
            last_error=view.get("last_error"),
        )
    return result


def main(argv: Optional[list] = None) -> int:
    """Read-only watchdog entrypoint: report a recorded worker's liveness.

    Exit 0 when the worker is reachable, 1 when it is dead or not listening.
    Nothing is started, stopped or edited; a non-ok verdict is only written to
    the account's sidecar log so the reason survives for the next diagnosis.
    """
    import argparse

    parser = argparse.ArgumentParser(
        description="Read-only liveness check for a recorded account worker.")
    parser.add_argument(
        "--account-id",
        default=os.getenv("TRADERAIG_ACCOUNT_ID", ""),
        help="account id whose recorded worker to check")
    args = parser.parse_args(argv)
    if not args.account_id:
        print("worker_lifecycle: --account-id is required", file=sys.stderr)
        return 2

    report = watchdog_report(args.account_id)
    print(json.dumps(report, ensure_ascii=False, default=str))
    return 0 if report["status"] == "ok" else 1


if __name__ == "__main__":  # pragma: no cover - entrypoint
    raise SystemExit(main())
