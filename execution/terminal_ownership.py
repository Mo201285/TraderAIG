"""Cross-process arbitration for the one process that owns the MT5 terminal.

Why this exists
===============

``MetaTrader5.initialize()`` binds the **whole process** to one terminal and one
login. The project has two kinds of long-lived process that both call it on the
same terminal profile: the backend/API process and each per-account worker. If
``terminal_info()`` drops for a moment, both can decide to re-initialize, and two
processes end up bound to one terminal -- the race that the silent-stop
investigation could not rule out (see acceptance report §§107-112).

This module is a narrow coordination primitive at that single seam. It does
not change trading, risk, routing, auth, flags or the database. Exactly one
process may hold the terminal lock for a given terminal path; contenders fail
closed with a clear reason instead of silently competing. A dead owner's lock is
reclaimable, so a crash cannot wedge the terminal permanently.

The lock lives in the configured log directory (the same one the suite redirects
to a temp dir, so tests never touch a live owner's lock).

Two-terminal support
====================

The lock key is the **terminal path itself**, so two terminals that run at the
same time own two independent locks and never contend: the in-repo pair is
``C:\\projac\\TraderAIG\\mt5-portable\\terminal64.exe`` and
``C:\\projac\\TraderAIG\\mt5-dev\\terminal64.exe`` (the second is the designated
development terminal used by ``scripts/promote_to_live.py``). This module only
namespaces the locks; it does not launch a terminal, pick which process uses
which path, or change any account/login bound to either terminal.
"""
from __future__ import annotations

import atexit
import datetime
import hashlib
import json
import os
import subprocess
import threading
from typing import Any, Dict, Optional

from core.config import settings

_LOCK_PREFIX = ".mt5_terminal_owner-"
_LOCK_SUFFIX = ".lock"
_GUARD = threading.Lock()
_HELD: set = set()  # terminal keys held by THIS process (one per key)


def _log_dir() -> str:
    return str(getattr(settings.logging, "directory", "logs"))


def key_for(terminal_path: str) -> str:
    """Stable identity for a terminal profile (never contains credentials)."""
    return (terminal_path or "").strip() or "default"


def lock_path(key: str) -> str:
    digest = hashlib.sha256(key.encode("utf-8", "replace")).hexdigest()[:12]
    return os.path.join(_log_dir(), f"{_LOCK_PREFIX}{digest}{_LOCK_SUFFIX}")


def process_kind() -> str:
    """Coarse, non-secret classification used only in the lock record/message."""
    if os.getenv("TRADERAIG_ACCOUNT_ID", ""):
        return "worker"
    argv = " ".join(str(a) for a in __import__("sys").argv)
    if "main.py" in argv:
        return "backend"
    return "script"


def _pid_alive(pid: Any) -> bool:
    try:
        pid_i = int(pid)
    except (TypeError, ValueError):
        return False
    try:
        if os.name == "nt":
            out = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid_i}", "/NH"],
                capture_output=True, text=True, timeout=5)
            return str(pid_i) in (out.stdout or "")
        os.kill(pid_i, 0)
        return True
    except Exception:  # noqa: BLE001 - probe only
        return False


def owner(key: str) -> Optional[Dict[str, Any]]:
    """Read-only view of the current lock record; None when absent/unreadable."""
    try:
        with open(lock_path(key), "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def acquire(terminal_path: str = "", *, kind: Optional[str] = None) -> Dict[str, Any]:
    """Try to own the terminal for this process.

    Returns ``{"ok": bool, "reason": str, "owner": dict|None}``. Never raises on
    filesystem errors -- a lock that cannot be written fails closed, it must not
    fall through to an unguarded ``initialize()``.
    """
    key = key_for(terminal_path)
    who = kind or process_kind()
    with _GUARD:
        if key in _HELD:
            return {"ok": True, "reason": "already-held-by-this-process",
                    "owner": owner(key)}
        try:
            os.makedirs(_log_dir(), exist_ok=True)
        except OSError as exc:  # noqa: BLE001
            return {"ok": False, "reason": f"log-dir-unavailable: {exc}",
                    "owner": None}
        path = lock_path(key)
        for _attempt in range(2):
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                current = owner(key)
                holder_pid = current.get("pid") if current else None
                if holder_pid == os.getpid():
                    _HELD.add(key)
                    return {"ok": True, "reason": "already-held-by-this-pid",
                            "owner": current}
                if _pid_alive(holder_pid):
                    return {
                        "ok": False,
                        "reason": (f"held-by-{current.get('kind', 'unknown')} "
                                   f"pid={holder_pid}"),
                        "owner": current,
                    }
                # Stale lock (owner process is gone): reclaim once. O_EXCL on
                # the retry keeps two reclaimers from both succeeding.
                try:
                    os.remove(path)
                except OSError as exc:  # noqa: BLE001
                    return {"ok": False, "reason": f"stale-lock-remove-failed: {exc}",
                            "owner": current}
                continue
            except OSError as exc:  # noqa: BLE001
                return {"ok": False, "reason": f"lock-open-failed: {exc}",
                        "owner": None}
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(_write_record_dict(key, terminal_path, who),
                              handle, ensure_ascii=False, sort_keys=True)
                    handle.flush()
                    os.fsync(handle.fileno())
            except OSError as exc:  # noqa: BLE001
                try:
                    os.remove(path)
                except OSError:
                    pass
                return {"ok": False, "reason": f"lock-write-failed: {exc}",
                        "owner": None}
            _HELD.add(key)
            atexit.register(release, key)
            return {"ok": True, "reason": "acquired", "owner": owner(key)}
        return {"ok": False, "reason": "lock-contended", "owner": owner(key)}


def _write_record_dict(key: str, terminal_path: str, kind: str) -> Dict[str, Any]:
    return {
        "pid": os.getpid(),
        "kind": kind,
        "terminal_key": key,
        "terminal_path": terminal_path,
        "acquired_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }


def release(key: str) -> bool:
    """Release this process's lock. Returns True when a lock was held and freed."""
    target = key_for(key)
    with _GUARD:
        if target not in _HELD:
            return False
        path = lock_path(target)
        try:
            current = owner(target)
            if current and current.get("pid") == os.getpid():
                os.remove(path)
        except OSError:  # noqa: BLE001 - best effort on shutdown
            pass
        _HELD.discard(target)
        return True


def release_all() -> None:
    for key in list(_HELD):
        release(key)


def describe(terminal_path: str = "") -> Dict[str, Any]:
    """Read-only diagnostic: who owns the lock for a terminal path, if anyone."""
    key = key_for(terminal_path)
    current = owner(key)
    return {
        "key": key,
        "lock_path": lock_path(key),
        "held_by_this_process": key in _HELD,
        "owner": current,
        "owner_alive": _pid_alive(current.get("pid")) if current else False,
    }
