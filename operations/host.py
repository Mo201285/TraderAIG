"""TraderAIG Host: the single owner of child-process lifecycles.

Why this exists
===============

The platform's long-lived processes -- the backend (``main.py``) and one
account worker per MT5 account -- used to be started by whoever needed
them: a scheduled-task watchdog for the backend, the account supervisor
for workers, and manual launches in between. On 2026-11-21 a routine
restart showed what that costs: the backend's watcher grabbed the MT5
terminal-ownership lock and starved the worker, a worker died silently
with the session that had launched it and nothing restarted it, and the
supervisor recorded a venv redirector's pid for the worker, so health
checks reported a live worker as dead.

The Host is the one process that owns those lifecycles:

* **Sequence is law.** Workers are ensured before the backend. A
  worker with its own configured terminal
  (``TRADERAIG_WORKER_MT5_TERMINAL_PATH``, the deployment's normal
  shape) claims that terminal's lock and never contends with the
  backend, whose adapter owns the configured terminal for the live
  engine's read/execution rail. Only when worker and backend share
  one terminal does ownership matter: then, when the backend already
  owns the lock, the Host hands it over first -- it asks the backend
  to disconnect (``POST /mt5/disconnect``), waits for the lock to be
  free, and only then starts the worker. A worker that was just
  started is given an attach grace before it is judged -- a starting
  worker is not a dead one.
* **Health is identity, not pid.** A worker is healthy when its
  authenticated handshake proves the configured account, not when a
  recorded pid happens to be alive. Workers are also spawned through
  the *base* interpreter, never a venv redirector, so the recorded pid
  is the worker's own.
* **Recovery is bounded and announced.** A dead service is restarted
  with backoff; after the attempt budget inside the window is spent,
  the Host stops trying, escalates in its state file, and keeps the
  other services running. A live session attached to the *wrong*
  account is never killed -- it is escalated for a human.
* **No trade authority.** The Host starts and stops processes. It never
  arms ``MT5_LIVE_TRADING``, never grants account consent, and never
  starts a live engine.

State is published to ``<log dir>/host_state.json`` and every decision
to ``<log dir>/host_events.jsonl``, so an operator (or the dashboard)
reads one truth instead of five logs.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

DEFAULT_INTERVAL_SECONDS = 15.0
MAX_RECOVERY_ATTEMPTS = 3
RECOVERY_WINDOW_SECONDS = 900.0
BACKOFF_SECONDS = (0.0, 30.0, 120.0, 300.0)
ATTACH_GRACE_SECONDS = 30.0
ATTACH_POLL_SECONDS = 5.0
HANDOVER_WAIT_SECONDS = 20.0

STATE_FILENAME = "host_state.json"
EVENTS_FILENAME = "host_events.jsonl"


def real_python() -> str:
    """The base interpreter, resolving a venv redirector when present.

    On Windows a venv's ``python.exe`` is a small redirector that spawns
    the base interpreter and exits: a supervisor that records the
    redirector's pid records a process that is already gone, and the
    real child dies with the launching session. Spawning through the
    base interpreter makes the recorded pid the worker's own.
    """
    base = getattr(sys, "base_prefix", "") or sys.prefix
    if os.path.normcase(sys.prefix) != os.path.normcase(base):
        name = "python.exe" if os.name == "nt" else "python"
        candidate = os.path.join(base, name)
        if os.path.exists(candidate):
            return candidate
    return sys.executable


def spawn_worker(plan: Any) -> int:
    """The supervisor spawn seam: same launcher, real interpreter."""
    from tools.tradraig import _start_detached

    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    command = [real_python()] + [str(part) for part in plan.command[1:]]
    extra_env = dict(plan.env)
    extra_env.setdefault("PYTHONUNBUFFERED", "1")
    if sys.platform == "win32":
        extra_env.setdefault("PYTHONUTF8", "1")
    return _start_detached(
        command, cwd=here, log_name=f"account-{plan.account_id[:12]}",
        extra_env=extra_env)


def _log_dir() -> Path:
    try:
        from core.config import settings

        return Path(str(getattr(settings.logging, "directory", "logs")))
    except Exception:  # noqa: BLE001 - logging must never break supervision
        return Path("logs")


class _RecoveryBudget:
    """Bounded restart attempts per service, with backoff and a window."""

    def __init__(self, *, max_attempts: int = MAX_RECOVERY_ATTEMPTS,
                 window: float = RECOVERY_WINDOW_SECONDS,
                 backoff: Any = BACKOFF_SECONDS) -> None:
        self._max = max_attempts
        self._window = float(window)
        self._backoff = tuple(backoff)
        self._attempts: Dict[str, List[float]] = {}
        self._last_attempt: Dict[str, float] = {}

    def _recent(self, key: str, now: float) -> List[float]:
        recent = [t for t in self._attempts.get(key, [])
                  if now - t < self._window]
        self._attempts[key] = recent
        return recent

    def allowed(self, key: str, now: float) -> bool:
        recent = self._recent(key, now)
        if len(recent) >= self._max:
            return False
        if recent:
            step = self._backoff[min(len(recent), len(self._backoff) - 1)]
            if now - self._last_attempt.get(key, 0.0) < step:
                return False
        return True

    def exhausted(self, key: str, now: float) -> bool:
        return len(self._recent(key, now)) >= self._max

    def record(self, key: str, now: float) -> None:
        self._attempts.setdefault(key, []).append(now)
        self._last_attempt[key] = now

    def attempts(self, key: str, now: float) -> int:
        return len(self._recent(key, now))


class HostSupervisor:
    """One supervision loop over the platform's long-lived processes."""

    def __init__(self, *, interval: Optional[float] = None,
                 settings: Any = None, accounts: Any = None,
                 probe: Optional[Callable[..., Optional[Dict[str, Any]]]] = None,
                 supervisor_factory: Optional[Callable[[], Any]] = None,
                 ensure: Any = None,
                 disconnect: Optional[Callable[[], bool]] = None,
                 lock_owner: Optional[Callable[[], Optional[Dict[str, Any]]]] = None,
                 sleep: Optional[Callable[[float], None]] = None,
                 clock: Optional[Callable[[], float]] = None,
                 state_dir: Optional[Path] = None) -> None:
        if interval is None:
            try:
                interval = float(os.getenv(
                    "TRADERAIG_HOST_INTERVAL_SECONDS", "") or 0.0)
            except ValueError:
                interval = 0.0
        self._interval = min(max(interval or DEFAULT_INTERVAL_SECONDS, 5.0),
                             300.0)
        self._settings = settings
        self._accounts = accounts
        self._probe = probe
        self._supervisor_factory = supervisor_factory
        self._ensure = ensure
        self._disconnect = disconnect
        self._lock_owner_fn = lock_owner
        self._sleep = sleep or time.sleep
        self._clock = clock or time.time
        self._state_dir = Path(state_dir) if state_dir else _log_dir()
        self._budget = _RecoveryBudget()
        self._escalated_announced: set = set()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._snapshot: Dict[str, Any] = {}
        self._cycles = 0

    # -- seams -----------------------------------------------------------

    def _configured_account(self) -> Optional[Dict[str, Any]]:
        settings = self._settings
        if settings is None:
            from core.config import settings as settings  # noqa: PLW2901
        accounts = self._accounts
        if accounts is None:
            from persistence.repositories_accounts import (
                AccountRegistryRepository,
            )

            accounts = AccountRegistryRepository()
        login = str(getattr(settings.mt5, "login", 0) or "").strip()
        server = str(getattr(settings.mt5, "server", "") or "").strip()
        if not login or not server:
            return None
        account = accounts.get_by_identity("mt5", login, server)
        if not account:
            return None
        return {"account_id": str(account.get("account_id") or ""),
                "login": login, "server": server,
                "status": str(account.get("status") or "")}

    def _probe_worker(self, account: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if self._probe is not None:
            return self._probe(account["account_id"], login=account["login"],
                               server=account["server"])
        from operations.worker_reconciliation import probe_worker_session

        return probe_worker_session(account["account_id"],
                                    login=account["login"],
                                    server=account["server"])

    def _supervisor(self) -> Any:
        if self._supervisor_factory is not None:
            return self._supervisor_factory()
        from accounts.supervisor import AccountSupervisor

        # Mirror operations/api.py: the deployment may give workers
        # their own terminal (TRADERAIG_WORKER_MT5_TERMINAL_PATH) so a
        # worker never contends with the backend's adapter for the
        # configured terminal. Without this the Host -- the process
        # that actually starts workers -- silently reverts the
        # deployment to the shared-terminal shape.
        return AccountSupervisor.with_launcher(
            spawn=spawn_worker,
            worker_terminal_path=os.getenv(
                "TRADERAIG_WORKER_MT5_TERMINAL_PATH", ""))

    def _worker_terminal_path(self) -> str:
        return str(os.getenv(
            "TRADERAIG_WORKER_MT5_TERMINAL_PATH", "") or "").strip()

    def _worker_shares_backend_terminal(self) -> bool:
        """True when the worker targets the backend's own terminal.

        The lock handover exists for the shared-terminal shape only:
        with a dedicated worker terminal, the backend owning its lock
        is the designed steady state, not a contention to resolve.
        """
        worker_path = self._worker_terminal_path()
        if not worker_path:
            return True
        try:
            from core.config import settings as _settings

            backend_path = str(
                getattr(_settings.mt5, "terminal_path", "") or "")
        except Exception:  # noqa: BLE001 - unknown backend path: share
            return True
        return (worker_path.casefold().rstrip("\\/") ==
                backend_path.casefold().rstrip("\\/"))

    def _ensure_module(self) -> Any:
        if self._ensure is not None:
            return self._ensure
        from scripts import ensure_backend

        return ensure_backend

    def _lock_owner(self) -> Optional[Dict[str, Any]]:
        """The terminal lock's describe() record, or None when unreadable."""
        if self._lock_owner_fn is not None:
            return self._lock_owner_fn()
        try:
            from core.config import settings as _settings
            from execution import terminal_ownership

            return terminal_ownership.describe(
                str(getattr(_settings.mt5, "terminal_path", "") or ""))
        except Exception:  # noqa: BLE001 - an unreadable lock is not a free one
            return None

    def _lock_held_by_backend(self) -> bool:
        desc = self._lock_owner()
        if not desc:
            return False
        owner = desc.get("owner") or {}
        return bool(owner.get("kind") == "backend"
                    and desc.get("owner_alive"))

    def _disconnect_backend(self) -> bool:
        """Ask the backend to release the terminal (new /mt5/disconnect)."""
        if self._disconnect is not None:
            return bool(self._disconnect())
        ensure = self._ensure_module()
        http_post = getattr(ensure, "http_post", None)
        boot_headers = getattr(ensure, "mt5_boot_headers", None)
        if not callable(http_post) or not callable(boot_headers):
            return False
        try:
            status, _body = http_post(
                "http://127.0.0.1:8000/mt5/disconnect",
                credential_headers=boot_headers())
        except Exception:  # noqa: BLE001 - a failed release is evidence
            return False
        return status in (200, 201)

    def _handover_lock(self) -> bool:
        """Hand the terminal lock from the backend to the next worker."""
        if not self._disconnect_backend():
            return False
        for _ in range(int(HANDOVER_WAIT_SECONDS // 2)):
            if not self._lock_held_by_backend():
                return True
            self._sleep(2.0)
        return not self._lock_held_by_backend()

    def _wait_for_attach(self, account: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Give a just-started worker its attach grace before judging it."""
        polls = max(1, int(ATTACH_GRACE_SECONDS // ATTACH_POLL_SECONDS))
        for _ in range(polls):
            self._sleep(ATTACH_POLL_SECONDS)
            probe = self._probe_worker(account)
            if probe and probe.get("connected") \
                    and probe.get("account_matches") \
                    and probe.get("identity"):
                return probe
        return None

    # -- events and state --------------------------------------------------

    def _event(self, kind: str, service: str, detail: str) -> Dict[str, Any]:
        return {"at": self._clock(), "kind": kind, "service": service,
                "detail": detail}

    def _publish(self, snapshot: Dict[str, Any],
                 events: List[Dict[str, Any]]) -> None:
        try:
            self._state_dir.mkdir(parents=True, exist_ok=True)
            state_path = self._state_dir / STATE_FILENAME
            tmp = state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(snapshot, indent=1, default=str),
                           encoding="utf-8")
            tmp.replace(state_path)
            if events:
                with open(self._state_dir / EVENTS_FILENAME, "a",
                          encoding="utf-8") as handle:
                    for event in events:
                        handle.write(json.dumps(event, default=str) + "\n")
        except OSError:
            pass  # state publication must never break supervision

    # -- supervision passes --------------------------------------------------

    def _announce_escalation(self, key: str, service: str,
                             events: List[Dict[str, Any]]) -> None:
        if key in self._escalated_announced:
            return
        self._escalated_announced.add(key)
        events.append(self._event(
            "escalated", service,
            "recovery budget exhausted; the Host will not retry "
            "until the window passes"))

    def _ensure_worker(self, account: Dict[str, Any], now: float,
                       events: List[Dict[str, Any]]) -> Dict[str, Any]:
        service = f"worker:{account['account_id'][:8]}"
        key = f"worker:{account['account_id']}"
        probe = self._probe_worker(account)
        healthy = bool(probe and probe.get("connected")
                       and probe.get("account_matches")
                       and probe.get("identity"))
        state: Dict[str, Any] = {
            "service": service, "kind": "account_worker",
            "account_id": account["account_id"], "healthy": healthy,
            "identity": (probe or {}).get("identity"),
            "detail": (probe or {}).get(
                "detail", "no worker recorded for the account"),
            "recovery_attempts": self._budget.attempts(key, now),
        }
        if healthy:
            self._escalated_announced.discard(key)
            return state
        # A live session on the WRONG account is a human matter: never
        # kill it, never start a second worker beside it.
        if probe and probe.get("connected") and not probe.get(
                "account_matches"):
            state["escalated"] = True
            events.append(self._event(
                "escalated", service,
                "worker is attached to a different login/server; "
                "left running for a human decision"))
            return state
        if not self._budget.allowed(key, now):
            state["escalated"] = bool(self._budget.exhausted(key, now))
            if state["escalated"]:
                self._announce_escalation(key, service, events)
            return state
        self._budget.record(key, now)
        # A worker start is doomed when the backend owns the terminal:
        # it would refuse at attach and burn an attempt. Hand the lock
        # over first; the backend's own rail is refused by design while
        # the worker owns it, so nothing of value is lost. Shared
        # terminals only -- with a dedicated worker terminal there is
        # no contention to hand over.
        if self._worker_shares_backend_terminal() \
                and self._lock_held_by_backend():
            events.append(self._event(
                "handover", service,
                "backend owns the terminal lock; asking it to release "
                "before starting the worker"))
            if not self._handover_lock():
                state["escalated"] = True
                state["action"] = "handover failed: backend kept the lock"
                events.append(self._event("escalated", service,
                                          state["action"]))
                state["recovery_attempts"] = self._budget.attempts(key, now)
                return state
            events.append(self._event("handover", service,
                                      "terminal lock is free"))
        try:
            result = self._supervisor().start(account["account_id"])
            started_pid = result.get("pid")
            state["action"] = f"started pid={started_pid}"
            events.append(self._event("start", service, state["action"]))
            probe = self._wait_for_attach(account)
            if probe:
                state["healthy"] = True
                state["identity"] = probe.get("identity")
                state["detail"] = probe.get("detail", "")
                state["action"] = f"started pid={started_pid}; attached"
            else:
                state["action"] = (
                    f"started pid={started_pid}; not attached yet")
        except Exception as exc:  # noqa: BLE001 - a failed start is evidence
            state["action"] = f"start failed: {exc}"
            events.append(self._event("start_failed", service,
                                      state["action"]))
        state["recovery_attempts"] = self._budget.attempts(key, now)
        return state

    def _ensure_backend(self, now: float,
                        events: List[Dict[str, Any]]) -> Dict[str, Any]:
        service = "backend"
        ensure = self._ensure_module()
        healthy = bool(ensure.backend_healthy())
        state: Dict[str, Any] = {
            "service": service, "kind": "backend", "healthy": healthy,
            "detail": "healthy on :8000" if healthy else "not healthy",
            "recovery_attempts": self._budget.attempts(service, now),
        }
        if healthy:
            self._escalated_announced.discard(service)
            return state
        if not self._budget.allowed(service, now):
            state["escalated"] = bool(self._budget.exhausted(service, now))
            if state["escalated"]:
                self._announce_escalation(service, service, events)
            return state
        self._budget.record(service, now)
        try:
            pid = ensure.start_backend()
            ok = bool(ensure.wait_healthy())
            state["healthy"] = ok
            state["action"] = f"started pid={pid}; healthy={ok}"
            events.append(self._event(
                "start" if ok else "start_failed", service, state["action"]))
            if ok:
                # Rails are best-effort: the MT5 rail is refused by
                # design while a worker owns the terminal, and that is
                # not a Host failure.
                for rail in ("start_mt5_rail", "start_paper_watch",
                             "start_cex_paper"):
                    fn = getattr(ensure, rail, None)
                    if callable(fn):
                        try:
                            fn()
                        except Exception:  # noqa: BLE001 - reported, not fatal
                            events.append(self._event(
                                "rail_failed", service, rail))
        except Exception as exc:  # noqa: BLE001
            state["action"] = f"start failed: {exc}"
            events.append(self._event("start_failed", service,
                                      state["action"]))
        state["recovery_attempts"] = self._budget.attempts(service, now)
        return state

    def run_once(self) -> Dict[str, Any]:
        """One supervision pass: workers first, then the backend."""
        now = self._clock()
        events: List[Dict[str, Any]] = []
        services: List[Dict[str, Any]] = []
        account = self._configured_account()
        if account and account["account_id"]:
            services.append(self._ensure_worker(account, now, events))
        services.append(self._ensure_backend(now, events))
        self._cycles += 1
        snapshot = {
            "generated_at": now, "cycle": self._cycles,
            "interpreter": sys.executable,
            "interpreter_is_venv": os.path.normcase(sys.prefix)
            != os.path.normcase(getattr(sys, "base_prefix", sys.prefix)),
            "services": services,
            "events": events,
        }
        self._snapshot = snapshot
        self._publish(snapshot, events)
        return snapshot

    # -- loop --------------------------------------------------------------

    def start(self) -> bool:
        if self._thread and self._thread.is_alive():
            return False
        self._stop.clear()

        def _run() -> None:
            while not self._stop.is_set():
                try:
                    self.run_once()
                except Exception:  # noqa: BLE001 - the loop must survive
                    pass
                self._stop.wait(self._interval)

        self._thread = threading.Thread(target=_run, name="traderaig-host",
                                        daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()

    def status(self) -> Dict[str, Any]:
        return {"running": bool(self._thread and self._thread.is_alive()),
                "cycles": self._cycles, "interval": self._interval,
                "last": self._snapshot}


host_supervisor = HostSupervisor()


def read_published_state(state_dir: Optional[Path] = None) -> Dict[str, Any]:
    """The last snapshot the Host published, for operator surfaces."""
    path = (Path(state_dir) if state_dir else _log_dir()) / STATE_FILENAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


LOCK_FILENAME = ".traderaig_host.lock"


def acquire_host_lock(state_dir: Optional[Path] = None) -> bool:
    """Single-Host arbitration: True when this process owns the lock.

    Same pattern as the terminal-ownership lock: a live owner's lock is
    respected, a dead owner's lock is reclaimed once, and a lock that
    cannot be written fails closed (no second Host).
    """
    directory = Path(state_dir) if state_dir else _log_dir()
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False
    path = directory / LOCK_FILENAME
    for _attempt in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            try:
                holder = int(path.read_text(encoding="utf-8").strip())
            except (OSError, ValueError):
                holder = 0
            if holder == os.getpid():
                return True
            alive = False
            if holder:
                try:
                    if os.name == "nt":
                        import subprocess

                        out = subprocess.run(
                            ["tasklist", "/FI", f"PID eq {holder}", "/NH"],
                            capture_output=True, text=True, timeout=5)
                        alive = str(holder) in (out.stdout or "")
                    else:
                        os.kill(holder, 0)
                        alive = True
                except Exception:  # noqa: BLE001 - probe only
                    alive = False
            if alive:
                return False
            try:
                path.unlink()
            except OSError:
                return False
            continue
        except OSError:
            return False
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(str(os.getpid()))
        return True
    return False
