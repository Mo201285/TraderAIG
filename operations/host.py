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

Operator commands (slice H3) arrive through one local channel only:
``tradraig services start|stop|restart`` appends a record to
``<log dir>/host_commands.jsonl`` and this loop -- the single lifecycle
owner -- executes it through the same ensure paths, holding a service
down only when an operator command says so (the desired state is
persisted in ``<log dir>/host_desired.json``). Commands found already
waiting when the Host starts are never executed blind: they are
skipped as stale, as is any command older than
``COMMAND_MAX_AGE_SECONDS`` when read. A backend stop/restart refuses
while the live engine runs inside that process unless the operator
forced it -- and even then the Host stops the engine gracefully and
never restarts it: starting an engine stays a human API action.
"""
from __future__ import annotations

import inspect
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

DEFAULT_INTERVAL_SECONDS = 15.0
MAX_RECOVERY_ATTEMPTS = 3
RECOVERY_WINDOW_SECONDS = 900.0
BACKOFF_SECONDS = (0.0, 30.0, 120.0, 300.0)
ATTACH_GRACE_SECONDS = 30.0
ATTACH_POLL_SECONDS = 5.0
HANDOVER_WAIT_SECONDS = 20.0

STATE_FILENAME = "host_state.json"
EVENTS_FILENAME = "host_events.jsonl"
COMMANDS_FILENAME = "host_commands.jsonl"
DESIRED_FILENAME = "host_desired.json"
COMMAND_MAX_AGE_SECONDS = 180.0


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


def _pid_alive(pid: int) -> bool:
    """Best-effort liveness of one pid (the lock file's own pattern)."""
    if not pid:
        return False
    try:
        if os.name == "nt":
            import subprocess

            out = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                capture_output=True, text=True, timeout=5)
            # Exact-field match: a substring match would mistake pid 722
            # for 7228 (or 72280) -- the pid-reuse confusion this lock
            # exists to prevent.
            return any(
                part == str(pid)
                for line in (out.stdout or "").splitlines()
                for part in line.split())
        os.kill(pid, 0)
        return True
    except Exception:  # noqa: BLE001 - a probe, not a verdict
        return False


#: How many 0.5 s polls _kill_backend waits for the target pid to die
#: (20 s). The first live drill (2026-11-23) outlasted the old 5 s
#: window while a manual taskkill succeeded instantly, so the window
#: is generous now and the kill's own output is kept as evidence.
BACKEND_KILL_POLLS = 40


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


def _callable_takes_argument(fn: Any) -> bool:
    """True when a callable accepts at least one positional argument.

    The engine probe seam predates per-account supervision: existing
    probes (and tests) take no argument. A probe that accepts one is
    called with the account id; a legacy no-arg probe is called without
    one. Uninspectable callables are treated as no-arg.
    """
    try:
        params = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):
        return False
    for param in params:
        if param.kind in (inspect.Parameter.POSITIONAL_ONLY,
                          inspect.Parameter.POSITIONAL_OR_KEYWORD,
                          inspect.Parameter.VAR_POSITIONAL):
            return True
    return False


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

    def reset(self, key: str) -> None:
        """Forget a service's attempts (an operator command arrived).

        The budget bounds AUTOMATED recovery; an explicit operator
        start/restart is a human decision and is never refused by it.
        """
        self._attempts.pop(key, None)
        self._last_attempt.pop(key, None)


class HostSupervisor:
    """One supervision loop over the platform's long-lived processes."""

    def __init__(self, *, interval: Optional[float] = None,
                 settings: Any = None, accounts: Any = None,
                 probe: Optional[Callable[..., Optional[Dict[str, Any]]]] = None,
                 supervisor_factory: Optional[Callable[[], Any]] = None,
                 ensure: Any = None,
                 disconnect: Optional[Callable[[], bool]] = None,
                 lock_owner: Optional[Callable[[], Optional[Dict[str, Any]]]] = None,
                 engine_probe: Optional[Callable[[], Optional[Dict[str, Any]]]] = None,
                 engine_stop: Optional[Callable[[], bool]] = None,
                 engine_start: Optional[Callable[[str], bool]] = None,
                 port_owner: Optional[Callable[[int], Optional[int]]] = None,
                 backend_kill: Optional[Callable[[], bool]] = None,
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
        self._engine_probe_fn = engine_probe
        self._engine_stop_fn = engine_stop
        self._engine_start_fn = engine_start
        self._port_owner_fn = port_owner
        # One recovery budget per engine account (Option A). The dict is
        # keyed by account id and created lazily; the configured account's
        # budget is the only one that exists in a single-account
        # deployment, so the bounded-restart behaviour is unchanged.
        self._engine_budgets: Dict[str, _RecoveryBudget] = {}
        self._engine_last_auto_restart: Dict[str, float] = {}
        self._engine_probe_takes_account = _callable_takes_argument(
            engine_probe) if engine_probe is not None else False
        self._backend_kill_fn = backend_kill
        self._last_kill_detail = ""
        self._sleep = sleep or time.sleep
        self._clock = clock or time.time
        self._state_dir = Path(state_dir) if state_dir else _log_dir()
        self._desired: Dict[str, bool] = self._load_desired()
        self._cmd_offset: Optional[int] = None
        self._cmd_seen: set = set()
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

    def _engine_budget_for(self, account_id: str) -> _RecoveryBudget:
        """This account's engine recovery budget (created lazily).

        One budget per engine account: a restart storm on one account
        never spends another account's budget, and the configured
        account's 3-per-hour bound is unchanged.
        """
        budget = self._engine_budgets.get(account_id)
        if budget is None:
            budget = _RecoveryBudget(max_attempts=3, window=3600.0)
            self._engine_budgets[account_id] = budget
        return budget

    def _trading_accounts(self) -> List[Dict[str, Any]]:
        """Accounts whose live engines this Host supervises (Option A).

        Phase 2: the configured account only. A managed account joins
        this list only when it is explicitly enabled for trading
        (``settings.mt5.managed_accounts``, ``enabled=True``) -- Phase 3.
        Until then the Host supervises exactly one engine, as before,
        and no second engine is ever started.
        """
        accounts: List[Dict[str, Any]] = []
        configured = self._configured_account()
        if configured and configured.get("account_id"):
            accounts.append(configured)
        settings = self._settings
        if settings is None:
            from core.config import settings as settings  # noqa: PLW2901
        managed = getattr(settings.mt5, "managed_accounts", ()) or ()
        seen = {str(a.get("account_id") or "") for a in accounts}
        for entry in managed:
            account_id = str(getattr(entry, "account_id", "") or "").strip()
            if not account_id or not getattr(entry, "enabled", False):
                continue
            if account_id in seen:
                continue
            seen.add(account_id)
            accounts.append({
                "account_id": account_id,
                "login": str(getattr(entry, "login", "") or "").strip(),
                "server": str(getattr(entry, "server", "") or "").strip(),
                "status": "active",
            })
        return accounts

    def _is_configured_account(self, account: Dict[str, Any]) -> bool:
        """True when this account is the configured (primary) account.

        The configured account keeps the legacy ``engine`` service name
        in the published state; additional engines are named
        ``engine:<account_id>``. Identity is the (login, server) pair,
        so no registry read is needed here.
        """
        settings = self._settings
        if settings is None:
            from core.config import settings as settings  # noqa: PLW2901
        login = str(getattr(settings.mt5, "login", 0) or "").strip()
        server = str(getattr(settings.mt5, "server", "") or "").strip()
        return (str(account.get("login") or "").strip() == login
                and str(account.get("server") or "").strip() == server)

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

    def _published_lock_owner(self) -> Optional[Dict[str, Any]]:
        """The worker terminal's lock owner, compacted for the state file.

        The status surface shows who owns the terminal lock; the Host
        already reads it for the handover, it only has to publish it.
        With a dedicated worker terminal that terminal's lock is the
        one the worker's health turns on.
        """
        desc = None
        worker_path = self._worker_terminal_path()
        if worker_path and self._lock_owner_fn is None:
            try:
                from execution import terminal_ownership

                desc = terminal_ownership.describe(worker_path)
            except Exception:  # noqa: BLE001 - display only
                desc = None
        if desc is None:
            desc = self._lock_owner()
        if not desc:
            return None
        owner = desc.get("owner") or {}
        return {"kind": owner.get("kind"), "pid": owner.get("pid"),
                "alive": bool(desc.get("owner_alive"))}

    # -- operator desired state -------------------------------------------

    def _load_desired(self) -> Dict[str, bool]:
        try:
            data = json.loads(
                (self._state_dir / DESIRED_FILENAME).read_text(
                    encoding="utf-8"))
            if isinstance(data, dict):
                return {str(k): bool(v) for k, v in data.items()}
        except (OSError, ValueError):
            pass
        return {}

    def _set_desired(self, key: str, on: bool) -> None:
        self._desired[key] = bool(on)
        try:
            self._state_dir.mkdir(parents=True, exist_ok=True)
            path = self._state_dir / DESIRED_FILENAME
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._desired, indent=1),
                           encoding="utf-8")
            tmp.replace(path)
        except OSError:
            pass  # the in-memory state still governs this Host's life

    def _desired_on(self, key: str) -> bool:
        return self._desired.get(key, True)

    # -- engine / backend process seams (command execution only) ---------

    def _engine_state(
            self, account_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """One live engine's state as the backend reports it, or None.

        GET /mt5/engine nests the engine's own fields under "status"
        (``status.running``); the top level carries the gate view
        (``would_start``, ``armed``). Normalize to {"running",
        "would_start", "last_stop"}. ``account_id`` names the engine
        (Option A); without it the configured account's engine is
        probed, exactly as before.
        """
        if self._engine_probe_fn is not None:
            if self._engine_probe_takes_account:
                return self._engine_probe_fn(account_id)
            return self._engine_probe_fn()
        ensure = self._ensure_module()
        http_get = getattr(ensure, "http_get", None)
        if not callable(http_get):
            return None
        url = "http://127.0.0.1:8000/mt5/engine"
        if account_id:
            url += f"?account_id={account_id}"
        try:
            body = http_get(url)
        except Exception:  # noqa: BLE001 - unreadable is not "stopped"
            return None
        if not isinstance(body, dict):
            return None
        status = body.get("status")
        running = body.get("running")
        last_stop = None
        if isinstance(status, dict):
            if running is None:
                running = status.get("running")
            stop = status.get("last_stop")
            if isinstance(stop, dict):
                last_stop = stop
        return {"running": bool(running),
                "would_start": body.get("would_start"),
                "last_stop": last_stop}

    def _stop_engine(self) -> bool:
        """Gracefully stop the live engine through the backend API."""
        if self._engine_stop_fn is not None:
            return bool(self._engine_stop_fn())
        ensure = self._ensure_module()
        http_post = getattr(ensure, "http_post", None)
        if not callable(http_post):
            return False
        try:
            status, _body = http_post("http://127.0.0.1:8000/mt5/engine/stop",
                                      {})
        except Exception:  # noqa: BLE001
            return False
        return status in (200, 201)

    def _port_owner(self, port: int) -> Optional[int]:
        """The pid listening on a port, or None (test seam included)."""
        if self._port_owner_fn is not None:
            return self._port_owner_fn(port)
        try:
            from tools.tradraig import pid_on_port

            return pid_on_port(port)
        except Exception:  # noqa: BLE001 - unknown owner is not "free"
            return None

    def _start_engine(self, account_id: str) -> bool:
        """Start the live engine through the backend API (gate decides)."""
        if self._engine_start_fn is not None:
            return bool(self._engine_start_fn(account_id))
        ensure = self._ensure_module()
        http_post = getattr(ensure, "http_post", None)
        if not callable(http_post):
            return False
        try:
            status, _body = http_post(
                "http://127.0.0.1:8000/mt5/engine/start",
                {"account_id": account_id})
        except Exception:  # noqa: BLE001
            return False
        return status in (200, 201)

    def _kill_backend(self) -> bool:
        """End the backend process on :8000; True when THAT pid is dead.

        Judged by the pid, not the port: until slice H4 retires it,
        the legacy watchdog can re-listen on :8000 within seconds, and
        a new listener must not make a successful kill read as failed.
        The kill's own output is kept in ``_last_kill_detail`` so a
        failure names its cause instead of reporting a bare timeout:
        the first live drill outlasted the old 5 s window for a
        reason nothing had recorded.
        """
        self._last_kill_detail = ""
        if self._backend_kill_fn is not None:
            return bool(self._backend_kill_fn())
        try:
            from tools.tradraig import pid_on_port

            pid = pid_on_port(8000)
            if pid is None:
                return True
            if os.name == "nt":
                import subprocess

                proc = subprocess.run(
                    ["taskkill", "/PID", str(pid), "/F"],
                    capture_output=True, text=True, timeout=15)
                output = " ".join(
                    (proc.stdout or proc.stderr or "").split())
                self._last_kill_detail = (
                    f"taskkill pid={pid} rc={proc.returncode}"
                    + (f" out={output[:200]}" if output else ""))
            else:
                import signal

                os.kill(pid, signal.SIGTERM)
                self._last_kill_detail = f"sigterm pid={pid}"
            for _ in range(BACKEND_KILL_POLLS):
                if not _pid_alive(pid):
                    return True
                self._sleep(0.5)
            alive = _pid_alive(pid)
            if alive:
                self._last_kill_detail += (
                    f"; pid still alive after {BACKEND_KILL_POLLS} polls")
            return not alive
        except Exception as exc:  # noqa: BLE001 - a failed kill is evidence
            self._last_kill_detail = (
                f"{self._last_kill_detail} exception={exc}".strip())
            return False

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
        if not self._desired_on(key):
            # An operator command holds this worker down: never start
            # it, but keep measuring so the state stays truthful.
            probe = self._probe_worker(account)
            attached = bool(probe and probe.get("connected"))
            return {
                "service": service, "kind": "account_worker",
                "account_id": account["account_id"], "healthy": False,
                "desired": False, "held": True,
                "identity": (probe or {}).get("identity"),
                "detail": ("held down by operator command; a session is "
                           "still attached" if attached else
                           "held down by operator command"),
                "recovery_attempts": self._budget.attempts(key, now),
            }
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
        if not self._desired_on(service):
            answering = bool(self._ensure_module().backend_healthy())
            return {
                "service": service, "kind": "backend", "healthy": False,
                "desired": False, "held": True,
                "detail": ("held down by operator command; still "
                           "answering on :8000" if answering else
                           "held down by operator command"),
                "recovery_attempts": self._budget.attempts(service, now),
            }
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
        # A slow health endpoint under load is not a dead backend:
        # re-probe once, and never spawn a second backend while :8000
        # still has a listener. (2026-11-24: phantom restarts on
        # transiently-slow checks ran the rails, whose paper start
        # stopped the live engine.)
        self._sleep(2.0)
        healthy = bool(ensure.backend_healthy())
        if healthy:
            self._escalated_announced.discard(service)
            state["healthy"] = True
            state["detail"] = "healthy on :8000 (slow first probe)"
            return state
        owner = self._port_owner(8000)
        if owner is not None:
            state["healthy"] = False
            state["detail"] = ("backend not answering but :8000 is owned "
                               f"by pid {owner}; not restarting")
            state["action"] = "slow backend held, no spawn"
            events.append(self._event("slow_backend", service,
                                      state["detail"]))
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
            owner = self._port_owner(8000)
            if ok and owner is not None and owner != pid:
                # Phantom: the new process never bound :8000; the old
                # backend is still answering. Never run the rails.
                state["healthy"] = True
                state["detail"] = ("restart was phantom: :8000 still owned "
                                   f"by pid {owner}, not pid {pid}")
                state["action"] = f"phantom start pid={pid}; rails skipped"
                events.append(self._event("start_phantom", service,
                                          state["action"]))
                state["recovery_attempts"] = self._budget.attempts(
                    service, now)
                return state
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

    def _ensure_engine(self, account: Optional[Dict[str, Any]], now: float,
                       events: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Keep one live engine running when it stops unexpectedly.

        Only the launch gate may arm a start: the engine restarts only
        while ``would_start`` is true, and only three times per hour --
        then it escalates and waits for an operator. A stop the operator
        asked for (the API stop route) is respected, never overridden.
        Returns None when the engine cannot be read (no supervision).

        Per account (Option A): each engine has its own recovery budget
        and its own escalation key, so a restart storm on one account
        never spends another's budget. The configured account keeps the
        legacy ``engine`` service name; additional engines are named
        ``engine:<account_id>``.
        """
        if account is None or not account.get("account_id"):
            return None
        if not self._desired_on("backend"):
            return None
        account_id = str(account["account_id"])
        budget_key = f"engine:{account_id}"
        service = ("engine" if self._is_configured_account(account)
                   else f"engine:{account_id}")
        budget = self._engine_budget_for(account_id)
        engine = self._engine_state(account_id)
        if engine is None:
            return None
        state: Dict[str, Any] = {
            "service": service, "kind": "live_engine",
            "account_id": account_id,
            "healthy": bool(engine.get("running")),
            "running": bool(engine.get("running")),
            "would_start": engine.get("would_start"),
            "last_stop": engine.get("last_stop"),
            "auto_restarts": budget.attempts(budget_key, now),
            "escalated": budget_key in self._escalated_announced,
        }
        if state["running"]:
            self._escalated_announced.discard(budget_key)
            state["detail"] = "live engine running"
            return state
        last_stop = engine.get("last_stop") or {}
        if str(last_stop.get("caller") or "") == "api:/mt5/engine/stop":
            state["detail"] = ("engine stopped by an operator API stop; "
                               "not auto-restarted")
            return state
        if engine.get("would_start") is not True:
            state["detail"] = "engine stopped; launch gate is not green"
            return state
        if not budget.allowed(budget_key, now):
            state["escalated"] = True
            if budget_key not in self._escalated_announced:
                self._announce_escalation(budget_key, service, events)
            state["detail"] = ("engine stopped; auto-restart budget "
                               "exhausted (3/hour)")
            return state
        budget.record(budget_key, now)
        self._engine_last_auto_restart[account_id] = now
        started = self._start_engine(account_id)
        state["auto_restarts"] = budget.attempts(budget_key, now)
        if started:
            events.append(self._event(
                "engine_restart", service,
                "live engine auto-restarted (gate green)"))
            state["detail"] = "live engine auto-restarted"
        else:
            events.append(self._event(
                "engine_restart_failed", service,
                "live engine auto-restart refused by the backend"))
            state["detail"] = "live engine auto-restart refused"
        return state

    # -- operator commands (H3) -------------------------------------------

    def _command_event(self, cmd: Dict[str, Any], outcome: str,
                       detail: str, events: List[Dict[str, Any]]) -> None:
        event = self._event("command", str(cmd.get("service") or ""),
                            detail)
        event.update({
            "command_id": str(cmd.get("id") or ""),
            "action": str(cmd.get("action") or ""),
            "outcome": outcome,
            "actor": str(cmd.get("actor") or ""),
            "reason": str(cmd.get("reason") or ""),
        })
        events.append(event)

    def _poll_commands(self, events: List[Dict[str, Any]]) -> None:
        """Execute new operator commands; never act on stale ones.

        The intake is a plain append-only file the operator surface
        writes; this loop is its only reader, so every command is
        executed exactly once, by the lifecycle owner, in order.
        """
        path = self._state_dir / COMMANDS_FILENAME
        if self._cmd_offset is None:
            # First poll of this Host's life: anything already in the
            # file predates it and is never executed blind.
            try:
                size = path.stat().st_size
            except OSError:
                self._cmd_offset = 0
                return
            skipped = 0
            try:
                with open(path, "rb") as handle:
                    skipped = sum(1 for line in handle if line.strip())
            except OSError:
                skipped = 0
            self._cmd_offset = size
            if skipped:
                event = self._event(
                    "command", "",
                    f"skipped {skipped} command(s) written before this "
                    "Host started; not executed")
                event.update({"command_id": "", "action": "",
                              "outcome": "skipped_stale", "actor": "",
                              "reason": ""})
                events.append(event)
            return
        try:
            size = path.stat().st_size
        except OSError:
            return
        if size < self._cmd_offset:  # truncated/rotated: start over
            self._cmd_offset = 0
        if size == self._cmd_offset:
            return
        try:
            with open(path, "rb") as handle:
                handle.seek(self._cmd_offset)
                chunk = handle.read()
        except OSError:
            return
        raw_lines = chunk.split(b"\n")
        if chunk.endswith(b"\n"):
            complete, consumed = raw_lines[:-1], len(chunk)
        else:  # the tail may be a line still being written
            complete = raw_lines[:-1]
            consumed = len(chunk) - len(raw_lines[-1])
        self._cmd_offset += consumed
        now = self._clock()
        for raw in complete:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                cmd = json.loads(line)
            except ValueError:
                continue
            if not isinstance(cmd, dict):
                continue
            cmd_id = str(cmd.get("id") or "")
            if not cmd_id or cmd_id in self._cmd_seen:
                continue
            self._cmd_seen.add(cmd_id)
            try:
                ts = float(cmd.get("ts") or 0.0)
            except (TypeError, ValueError):
                ts = 0.0
            if now - ts > COMMAND_MAX_AGE_SECONDS:
                self._command_event(
                    cmd, "refused_stale",
                    f"{cmd.get('action')} {cmd.get('service')} refused: "
                    f"the command is {int(now - ts)}s old "
                    f"(limit {int(COMMAND_MAX_AGE_SECONDS)}s)", events)
                continue
            try:
                self._execute_command(cmd, events)
            except Exception as exc:  # noqa: BLE001 - report, never crash
                self._command_event(cmd, "failed",
                                    f"command failed: {exc}", events)

    def _execute_command(self, cmd: Dict[str, Any],
                         events: List[Dict[str, Any]]) -> None:
        action = str(cmd.get("action") or "")
        service = str(cmd.get("service") or "")
        if action not in ("start", "stop", "restart"):
            self._command_event(cmd, "refused",
                                f"unknown action {action!r}", events)
            return
        account = self._configured_account()
        if service == "all":
            outcome, detail = self._do_all(action, cmd, account, events)
        elif service == "backend":
            outcome, detail = self._do_backend(action, cmd, events)
        elif service == "worker" or service.startswith("worker:"):
            if not account or not account["account_id"]:
                outcome, detail = "failed", "no configured account"
            elif service.startswith("worker:") and service[7:] not in (
                    account["account_id"], account["account_id"][:8]):
                outcome, detail = (
                    "refused",
                    "the Host manages the configured account's worker only")
            else:
                outcome, detail = self._do_worker(action, cmd, account,
                                                  events)
        else:
            outcome, detail = "refused", f"unknown service {service!r}"
        self._command_event(cmd, outcome, detail, events)

    def _do_one(self, action: str, target: str, cmd: Dict[str, Any],
                account: Optional[Dict[str, Any]],
                events: List[Dict[str, Any]]):
        if target == "backend":
            return self._do_backend(action, cmd, events)
        if not account or not account["account_id"]:
            return "failed", "no configured account for the worker"
        return self._do_worker(action, cmd, account, events)

    def _do_all(self, action: str, cmd: Dict[str, Any],
                account: Optional[Dict[str, Any]],
                events: List[Dict[str, Any]]):
        results: List[str] = []
        if action == "restart":
            for target in ("backend", "worker"):  # stop: backend first
                outcome, detail = self._do_one("stop", target, cmd,
                                               account, events)
                results.append(f"{target} stop: {detail}")
                if outcome == "refused":
                    return "refused", "; ".join(results)
            for target in ("worker", "backend"):  # start: worker first
                outcome, detail = self._do_one("start", target, cmd,
                                               account, events)
                results.append(f"{target} start: {detail}")
                if outcome != "ok":
                    return "failed", "; ".join(results)
            return "ok", "; ".join(results)
        order = ("worker", "backend") if action == "start" \
            else ("backend", "worker")
        for target in order:
            outcome, detail = self._do_one(action, target, cmd, account,
                                           events)
            results.append(f"{target}: {detail}")
            if outcome == "refused":
                return "refused", "; ".join(results)
            if outcome != "ok":
                return "failed", "; ".join(results)
        return "ok", "; ".join(results)

    def _stop_worker_now(self, account: Dict[str, Any],
                         events: List[Dict[str, Any]]):
        try:
            self._supervisor().stop(
                account["account_id"],
                reason="tradraig services operator command")
        except Exception as exc:  # noqa: BLE001 - a failed stop is evidence
            return "failed", f"worker stop failed: {exc}"
        for _ in range(15):
            probe = self._probe_worker(account)
            if not probe or not probe.get("connected"):
                return "ok", "worker stopped"
            self._sleep(2.0)
        return "failed", "worker session still attached after the stop"

    def _do_worker(self, action: str, cmd: Dict[str, Any],
                   account: Dict[str, Any],
                   events: List[Dict[str, Any]]):
        key = f"worker:{account['account_id']}"
        if action == "start":
            self._set_desired(key, True)
            self._budget.reset(key)
            self._escalated_announced.discard(key)
            state = self._ensure_worker(account, self._clock(), events)
            if state.get("healthy"):
                return "ok", f"worker running: {state.get('detail', '')}"
            return ("failed",
                    f"worker not healthy after start: "
                    f"{state.get('detail', '')}")
        if action == "stop":
            self._set_desired(key, False)
            return self._stop_worker_now(account, events)
        self._set_desired(key, True)
        self._budget.reset(key)
        self._escalated_announced.discard(key)
        _outcome, _detail = self._stop_worker_now(account, events)
        state = self._ensure_worker(account, self._clock(), events)
        if state.get("healthy"):
            return "ok", f"worker restarted: {state.get('detail', '')}"
        return ("failed",
                f"worker not healthy after restart: "
                f"{state.get('detail', '')}")

    def _do_backend(self, action: str, cmd: Dict[str, Any],
                    events: List[Dict[str, Any]]):
        if action == "start":
            self._set_desired("backend", True)
            self._budget.reset("backend")
            self._escalated_announced.discard("backend")
            state = self._ensure_backend(self._clock(), events)
            if state.get("healthy"):
                return "ok", "backend running on :8000"
            return ("failed",
                    f"backend not healthy after start: "
                    f"{state.get('detail', '')}")
        engine = self._engine_state()
        engine_note = ""
        if engine and engine.get("running"):
            if not cmd.get("force"):
                return ("refused",
                        "the live engine is running inside the backend "
                        "process; re-run with --force to stop it too")
            if not self._stop_engine():
                return ("failed",
                        "the engine stop was not confirmed by the backend")
            if action == "stop":
                engine_note = ("the engine was stopped by this command "
                               "and not restarted")
            else:
                engine_note = ("the engine was stopped by this command; "
                               "supervision restarts it when the launch "
                               "gate is green")
        if action == "stop":
            self._set_desired("backend", False)
        else:
            self._set_desired("backend", True)
            self._budget.reset("backend")
            self._escalated_announced.discard("backend")
        if not self._kill_backend():
            detail = "the backend process did not end"
            if self._last_kill_detail:
                detail += f" ({self._last_kill_detail})"
            return "failed", detail
        if action == "stop":
            return "ok", "backend stopped" + (
                f"; {engine_note}" if engine_note else "")
        state = self._ensure_backend(self._clock(), events)
        if state.get("healthy"):
            return "ok", "backend restarted on :8000" + (
                f"; {engine_note}" if engine_note else "")
        return ("failed",
                f"backend not healthy after restart: "
                f"{state.get('detail', '')}")

    def run_once(self) -> Dict[str, Any]:
        """One supervision pass: commands, workers, then the backend."""
        now = self._clock()
        events: List[Dict[str, Any]] = []
        self._poll_commands(events)
        services: List[Dict[str, Any]] = []
        account = self._configured_account()
        if account and account["account_id"]:
            worker_state = self._ensure_worker(account, now, events)
            worker_state["lock_owner"] = self._published_lock_owner()
            services.append(worker_state)
        backend_state = self._ensure_backend(now, events)
        services.append(backend_state)
        if backend_state.get("healthy"):
            for engine_account in self._trading_accounts():
                engine_state = self._ensure_engine(engine_account, now,
                                                   events)
                if engine_state is not None:
                    services.append(engine_state)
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

# Substrings that identify a Host process in a command line. The Host is
# always started as the traderaig_host.py script (the scheduled-task
# action: ``python.exe ...\\scripts\\traderaig_host.py run``) or as the
# module (``python -m scripts.traderaig_host run``, the documented usage).
_HOST_COMMAND_MARKERS = (
    "traderaig_host.py",
    "scripts/traderaig_host",
    "scripts.traderaig_host",
)


def _is_host_command_line(command_line: str) -> bool:
    """True when a process command line identifies a Host process."""
    norm = (command_line or "").lower().replace("\\", "/")
    return any(marker in norm for marker in _HOST_COMMAND_MARKERS)


def _process_command_line(pid: int) -> Optional[str]:
    """Command line of another process, or None when it cannot be read.

    Windows: WMIC first (fast on this box, ~0.3 s), PowerShell CIM as
    the fallback (WMIC is deprecated and absent on newer Windows).
    POSIX: /proc/<pid>/cmdline. None means the process is gone,
    protected, another user's, or the probe failed -- never proof the
    holder is (or is not) the Host.
    """
    if os.name == "nt":
        import subprocess

        try:
            out = subprocess.run(
                ["wmic", "process", "where", f"processid={pid}",
                 "get", "commandline", "/value"],
                capture_output=True, text=True, timeout=5)
            for line in (out.stdout or "").splitlines():
                if line.strip().lower().startswith("commandline="):
                    return line.split("=", 1)[1].strip() or None
        except Exception:  # noqa: BLE001 - probe only, CIM fallback below
            pass
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 f"Get-CimInstance Win32_Process -Filter 'ProcessId={pid}' | "
                 "Select-Object -ExpandProperty CommandLine"],
                capture_output=True, text=True, timeout=10)
            return (out.stdout or "").strip() or None
        except Exception:  # noqa: BLE001 - probe only
            return None
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as handle:
            raw = handle.read()
        return raw.replace(b"\x00", b" ").decode("utf-8", "replace").strip() or None
    except (OSError, ValueError):
        return None


def _holder_identity(pid: int) -> Tuple[Optional[bool], str]:
    """Holder identity: (is_host, command_line).

    is_host is True for the Host, False for a live non-Host process, and
    None when the command line is unreadable (retried once, which covers
    a transient probe failure -- WMIC and CIM go through the same WMI
    service, so a second attempt after a short sleep is the only cheap
    tolerance for a hiccup there). command_line is "" when unreadable.
    """
    command_line = _process_command_line(pid)
    if command_line is None:
        time.sleep(1.0)
        command_line = _process_command_line(pid)
    if command_line is None:
        return None, ""
    return _is_host_command_line(command_line), command_line


def _record_lock_reclaim(directory: Path, holder: int, detail: str) -> None:
    """Best-effort durable record of a lock reclaim (event file + stdout).

    The reclaim happens before any supervisor exists, so there is no
    event channel yet; the event file is the operator-visible record
    (same {"at", "kind", "service", "detail"} shape the supervisor
    writes) and the print is the console record. A failure here must
    never break the lock decision.
    """
    try:
        event = {"at": time.time(), "kind": "lock_reclaimed",
                 "service": "host", "detail": detail}
        with open(directory / EVENTS_FILENAME, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, default=str) + "\n")
    except OSError:
        pass
    print(f"traderaig_host: lock reclaimed from pid {holder} ({detail})")


def acquire_host_lock(state_dir: Optional[Path] = None) -> bool:
    """Single-Host arbitration: True when this process owns the lock.

    Same pattern as the terminal-ownership lock: a live owner's lock is
    respected, a dead owner's lock is reclaimed once, and a lock that
    cannot be written fails closed (no second Host).

    Liveness is identity, not pid. The lock file holds a pid, and a pid
    can be reused after the Host dies -- a Chrome crashpad-handler once
    inherited pid 6516 and blocked the Host for ~5 h, and a dead pid
    4872 did the same for ~26 h. So a live holder refuses a second Host
    only when its command line identifies it as the Host
    (``traderaig_host.py`` / ``scripts.traderaig_host``); a live holder
    that is not the Host is a stale lock from pid reuse and is reclaimed,
    with the intruding process logged plainly. A holder whose command
    line cannot be read is reclaimed too: same-user Administrator reads
    succeed normally on this box (WMIC ~0.3 s, CIM ~0.7 s warm, verified
    2026-11-28 for the live worker and backend), so an unreadable holder
    is not a readable Host process, and the lock's established posture on
    probe failure is fail-open (the tasklist probe already does this) --
    while a fail-closed refusal on a transient probe failure would leave
    supervision down with no automatic retry until the next logon. The
    lock file itself stays pid-only (the format the old code wrote), so
    a new Host reads an old Host's lock without any migration.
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
            if holder and _pid_alive(holder):
                identity, command_line = _holder_identity(holder)
                if identity is True:
                    return False
                if identity is False:
                    _record_lock_reclaim(
                        directory, holder,
                        f"live pid {holder} is not the Host; "
                        f"command line: {command_line[:200]}")
                else:
                    _record_lock_reclaim(
                        directory, holder,
                        f"live pid {holder} command line unreadable; "
                        "reclaiming (fail-open, see acquire_host_lock)")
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
