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

* **One worker per managed account (Option B).** The Host reads
  ``competitions.json`` in the repo root every cycle and supervises
  one worker per enabled account, each on its own terminal path
  (``terminal_path`` in the entry, else the env default). The
  configured account (settings.mt5) is always supervised even when
  the file is absent, so the single-account deployment is unchanged.
  Recovery is bounded per account (3 attempts / 15 min), the
  desired state and the command channel are per
  ``worker:<account_id>``, and the engine is supervised for the
  configured account and for every managed account with an
  explicit engine scope (a non-empty ``symbols`` list in its
  entry); a listed account without a scope gets worker
  supervision (monitoring) and never an engine auto-restart.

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

#: Memory-pressure guard (2026-12-13/14): with 50-88 MB free of 2 GB
#: the Host's probes timed out, live workers read as dead, and every
#: recovery cycle spawned a duplicate beside the orphan it could not
#: see -- worsening the pressure that caused the blindness. Below
#: this much free physical memory the Host defers *replacement*
#: spawns (named ``memory_pressure_spawn_deferred``), keeps probing
#: and adopting (both free), and escalates visibly instead of
#: compounding the pressure. A first-ever start is never blocked:
#: with nothing running there is no orphan to duplicate. An explicit
#: operator command is a human decision and bypasses the guard.
#: 150 MB is roughly three worker/backend processes of headroom on
#: the 2 GB device; overridable per deployment.
DEFAULT_MIN_FREE_MEMORY_MB = 150.0
MEMORY_PRESSURE_REASON = "memory_pressure_spawn_deferred"
#: Consecutive silent-probe cycles (pid/port still held) before the
#: state escalates: a timeout is not a death, but persistent silence
#: under pressure must be visible, not silently retried forever.
SILENT_PROBE_ESCALATION_CYCLES = 3


def free_memory_mb() -> Optional[float]:
    """Free physical memory in MB, or None when unreadable.

    Windows: GlobalMemoryStatusEx via ctypes (no subprocess -- the
    guard must work exactly when spawning processes is the problem).
    Linux: MemAvailable from /proc/meminfo. Unreadable means the
    guard stands down (None never defers): a broken probe must not
    stop supervision.
    """
    try:
        if os.name == "nt":
            import ctypes

            class _MemoryStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = _MemoryStatus()
            status.dwLength = ctypes.sizeof(_MemoryStatus)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(
                    ctypes.byref(status)):
                return None
            return status.ullAvailPhys / (1024.0 * 1024.0)
        with open("/proc/meminfo", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) / 1024.0
    except Exception:  # noqa: BLE001 - a probe, not a verdict
        return None
    return None


def _min_free_memory_mb() -> float:
    try:
        raw = float(os.getenv(
            "TRADERAIG_HOST_MIN_FREE_MEMORY_MB", "") or 0.0)
    except ValueError:
        raw = 0.0
    return raw if raw > 0 else DEFAULT_MIN_FREE_MEMORY_MB

STATE_FILENAME = "host_state.json"
EVENTS_FILENAME = "host_events.jsonl"
COMMANDS_FILENAME = "host_commands.jsonl"
DESIRED_FILENAME = "host_desired.json"
COMMAND_MAX_AGE_SECONDS = 180.0

#: The managed account list (Option B): one worker per listed
#: account, each on its own terminal. Lives in the repo root; the
#: registration script (``scripts/register_competition.py``) appends
#: to it, and the Host reads it every cycle. Absent or empty, the
#: Host falls back to the single configured account, so the current
#: live deployment is unchanged.
COMPETITIONS_FILENAME = "competitions.json"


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


def _engine_start_refusal(body: Any) -> str:
    """The backend's named engine-start refusal, in one short line.

    The backend names every refusal (owner gate, grant, rail, worker
    state); the Host used to throw that body away, so a 403 and a
    timeout looked identical in the Host log ("refused by the backend").
    Render the detail compactly -- at most one short line -- for the
    engine_restart_failed event.
    """
    detail = body.get("detail") if isinstance(body, dict) else body
    if isinstance(detail, dict):
        reason = str(detail.get("reason") or "").strip()
        text = str(detail.get("detail") or detail.get("message") or "").strip()
        rendered = f"{reason}: {text}" if reason and text else reason or text
    elif detail is None:
        rendered = ""
    else:
        rendered = str(detail).strip()
    return " ".join(rendered.split())[:200]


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
                 free_memory: Optional[Callable[[], Optional[float]]] = None,
                 min_free_memory_mb: Optional[float] = None,
                 backend_kill: Optional[Callable[[], bool]] = None,
                 sleep: Optional[Callable[[float], None]] = None,
                 clock: Optional[Callable[[], float]] = None,
                 state_dir: Optional[Path] = None,
                 competitions_file: Optional[Path] = None,
                 previous_host: Optional[Dict[str, Any]] = None) -> None:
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
        self._free_memory_fn = free_memory or free_memory_mb
        self._min_free_memory_mb = (
            float(min_free_memory_mb) if min_free_memory_mb
            else _min_free_memory_mb())
        self._silent_probe_cycles: Dict[str, int] = {}
        self._duplicate_scan_at: Dict[str, float] = {}
        self._backend_spawn_attempted = False
        self._last_kill_detail = ""
        self._last_engine_start_refusal = ""
        self._sleep = sleep or time.sleep
        self._clock = clock or time.time
        self._state_dir = Path(state_dir) if state_dir else _log_dir()
        self._competitions_file = (Path(competitions_file)
                                   if competitions_file else None)
        # The previous Host's death, when this Host is a restart. The
        # entry point hands the record in (it reads it BEFORE
        # acquire_host_lock() overwrites the lock file); when it is not
        # handed one, detect it here at construction -- which is only
        # correct while construction precedes the lock claim, as it
        # does in scripts/traderaig_host.py main(). Best-effort: a
        # failed detection is a first start as far as this Host knows.
        # (The module-level singleton below constructs before
        # detect_previous_host is defined; its detection quietly
        # yields None, which is fine -- it never supervises.)
        if previous_host is not None:
            self._previous_host = (dict(previous_host) if isinstance(
                previous_host, dict) else None)
        else:
            try:
                self._previous_host = detect_previous_host(
                    self._state_dir, now=self._clock())
            except Exception:  # noqa: BLE001 - never break construction
                self._previous_host = None
        self._restart_announced = False
        self._host_started_at: Optional[float] = None
        self._supervisors: Dict[str, Any] = {}
        self._managed_load_error = ""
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

        The configured account, plus every managed account that is
        explicitly enabled -- from ``settings.mt5.managed_accounts``
        (their scope derives from program/type, core/config.py)
        and from the managed list (``competitions.json``), where
        the entry must ALSO carry an explicit engine scope (a
        non-empty ``symbols`` list). The scope is the account's
        deployment record: without it the backend's engine build
        refuses (fail-closed), so the Host never even asks for
        it. A listed account without a scope -- a Forex-only
        Wednesday account has none -- is supervised for
        monitoring (its worker) and never gets an engine
        auto-restart (CI #278). The list is a supervision
        source, NOT activation: activation is the cloud-defined
        live authorization, checked by the launch gate
        (``would_start``) -- a scoped account without a grant
        is supervised but never started, and no device-only
        flag gates activation (bundle §9, cloud-defined
        services).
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
        for entry in self._load_managed_accounts():
            account_id = str(entry.get("account_id") or "").strip()
            if not account_id or not entry.get("enabled", True):
                continue
            if not entry.get("symbols"):
                continue
            if account_id in seen:
                continue
            seen.add(account_id)
            accounts.append({
                "account_id": account_id,
                "login": str(entry.get("login") or "").strip(),
                "server": str(entry.get("server") or "").strip(),
                "status": str(entry.get("status") or "active"),
                "symbols": list(entry.get("symbols") or []),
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
    # -- managed account list (Option B) --------------------------------
    #
    # The Host supervises one worker per listed account, each on its
    # own terminal. The list lives in competitions.json in the repo
    # root (written by scripts/register_competition.py --apply) and is
    # re-read every cycle, so a registration is picked up without a
    # restart. A missing, unreadable, or malformed file is not a Host
    # failure: the Host falls back to the single configured account,
    # so a bad config can never take the live desk down.

    def _competitions_path(self) -> Path:
        """Where the managed account list lives."""
        if self._competitions_file is not None:
            return Path(self._competitions_file)
        override = os.getenv("TRADERAIG_COMPETITIONS_FILE", "").strip()
        if override:
            return Path(override)
        repo_root = Path(__file__).resolve().parent.parent
        return repo_root / COMPETITIONS_FILENAME

    def _load_managed_accounts(self) -> List[Dict[str, Any]]:
        """The managed account list, validated, or [] when absent.

        A single bad entry is skipped, not fatal: the rest of the
        list still supervises, and the error is recorded for the
        snapshot so the operator sees it instead of wondering why an
        account never started. The entry's ``symbols`` (the
        account's explicit engine scope) is preserved, so the
        engine supervision can gate on it.
        """
        from operations.managed_accounts import symbols_from

        path = self._competitions_path()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except OSError:
            self._managed_load_error = ""
            return []
        except ValueError:
            self._managed_load_error = (
                f"competitions.json is not valid JSON ({path})")
            return []
        if not isinstance(raw, dict):
            self._managed_load_error = (
                f"competitions.json is not an object ({path})")
            return []
        entries = raw.get("accounts")
        if not isinstance(entries, list):
            self._managed_load_error = (
                "competitions.json has no 'accounts' list")
            return []
        self._managed_load_error = ""
        accounts: List[Dict[str, Any]] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            account_id = str(entry.get("account_id") or "").strip()
            login = str(entry.get("login") or "").strip()
            server = str(entry.get("server") or "").strip()
            if not account_id or not login or not server:
                continue
            accounts.append({
                "account_id": account_id, "login": login,
                "server": server,
                "status": str(entry.get("status") or "active"),
                "program": str(entry.get("program") or ""),
                "competition_type": str(
                    entry.get("competition_type") or ""),
                "terminal_path": str(
                    entry.get("terminal_path") or "").strip(),
                "enabled": bool(entry.get("enabled", True)),
                "verification": str(entry.get("verification") or ""),
                "symbols": symbols_from(entry.get("symbols")),
            })
        return accounts

    def _accounts_to_supervise(self) -> List[Dict[str, Any]]:
        """Every account this cycle supervises, in order.

        The managed list first, then the configured account when it
        is not already listed. The configured account is always
        supervised even when the file is absent, so the current live
        deployment is unchanged. Each entry carries ``configured``:
        True for the account settings.mt5 names, which is the one
        the backend's singleton engine is bound to.
        """
        managed = self._load_managed_accounts()
        seen = {a["account_id"] for a in managed}
        accounts = list(managed)
        configured = self._configured_account()
        configured_id = ""
        if configured and configured.get("account_id"):
            configured_id = str(configured["account_id"])
            if configured_id not in seen:
                accounts.append({
                    **configured,
                    "program": "", "competition_type": "",
                    "terminal_path": "", "enabled": True,
                })
        for account in accounts:
            account["configured"] = (
                bool(configured_id)
                and account["account_id"] == configured_id)
        return accounts

    def _account_by_id(self, account_id: str) -> Optional[Dict[str, Any]]:
        """A supervised account by its full id or its 8-char prefix."""
        wanted = str(account_id or "").strip()
        if not wanted:
            return None
        for account in self._accounts_to_supervise():
            full = str(account["account_id"])
            if wanted == full or wanted == full[:8]:
                return account
        return None
    def _probe_worker(self, account: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if self._probe is not None:
            return self._probe(account["account_id"], login=account["login"],
                               server=account["server"])
        from operations.worker_reconciliation import probe_worker_session

        return probe_worker_session(account["account_id"],
                                    login=account["login"],
                                    server=account["server"])

    def _supervisor(self) -> Any:
        """The supervisor for the configured account (the legacy seam).

        Preserved so existing callers keep working. The supervision
        loop uses ``_supervisor_for`` per account instead.
        """
        return self._supervisor_for(None)

    def _supervisor_for(self, account: Optional[Dict[str, Any]]) -> Any:
        """One AccountSupervisor per account, each with its own terminal.

        The supervisor is cached per account_id so a worker's recorded
        port and terminal survive across cycles. The terminal path is
        the account's own (from the managed list) when set, else the
        env default -- an empty path means "inherit the parent's
        path", the historical single-terminal behaviour. The factory
        seam is preserved for tests: when set, it is called once per
        account and the result cached the same way.
        """
        key = str((account or {}).get("account_id") or "") or "__default__"
        cached = self._supervisors.get(key)
        if cached is not None:
            return cached
        terminal_path = str((account or {}).get("terminal_path") or "").strip()
        if not terminal_path:
            terminal_path = self._worker_terminal_path()
        if self._supervisor_factory is not None:
            supervisor = self._supervisor_factory()
        else:
            from accounts.supervisor import AccountSupervisor

            # Mirror operations/api.py: the deployment may give workers
            # their own terminal (TRADERAIG_WORKER_MT5_TERMINAL_PATH) so a
            # worker never contends with the backend's adapter for the
            # configured terminal. Without this the Host -- the process
            # that actually starts workers -- silently reverts the
            # deployment to the shared-terminal shape.
            supervisor = AccountSupervisor.with_launcher(
                spawn=spawn_worker,
                worker_terminal_path=terminal_path)
        self._supervisors[key] = supervisor
        return supervisor

    def _worker_terminal_path(
            self, account: Optional[Dict[str, Any]] = None) -> str:
        """The terminal path for one account, or the env default.

        An account's own path (from the managed list) wins; an empty
        one falls back to TRADERAIG_WORKER_MT5_TERMINAL_PATH, the
        deployment's normal shape.
        """
        if account:
            path = str(account.get("terminal_path") or "").strip()
            if path:
                return path
        return str(os.getenv(
            "TRADERAIG_WORKER_MT5_TERMINAL_PATH", "") or "").strip()

    def _worker_shares_backend_terminal(
            self, account: Optional[Dict[str, Any]] = None) -> bool:
        """True when the worker targets the backend's own terminal.

        The lock handover exists for the shared-terminal shape only:
        with a dedicated worker terminal, the backend owning its lock
        is the designed steady state, not a contention to resolve.
        """
        worker_path = self._worker_terminal_path(account)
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

    def _published_lock_owner(
            self, account: Optional[Dict[str, Any]] = None
    ) -> Optional[Dict[str, Any]]:
        """The worker terminal's lock owner, compacted for the state file.

        The status surface shows who owns the terminal lock; the Host
        already reads it for the handover, it only has to publish it.
        With a dedicated worker terminal that terminal's lock is the
        one the worker's health turns on. The account's own terminal
        is described; without one, the env default's.
        """
        desc = None
        worker_path = self._worker_terminal_path(account)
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
        self._last_engine_start_refusal = ""
        if self._engine_start_fn is not None:
            return bool(self._engine_start_fn(account_id))
        ensure = self._ensure_module()
        http_post = getattr(ensure, "http_post", None)
        if not callable(http_post):
            return False
        try:
            status, body = http_post(
                "http://127.0.0.1:8000/mt5/engine/start",
                {"account_id": account_id})
        except Exception:  # noqa: BLE001
            return False
        if status not in (200, 201):
            self._last_engine_start_refusal = _engine_start_refusal(body)
            return False
        return True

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

    def _memory_pressure(self) -> Optional[float]:
        """Free MB when below the guard threshold, else None.

        None also when memory is unreadable: the guard stands down
        rather than blocking supervision on a broken probe.
        """
        try:
            free = self._free_memory_fn()
        except Exception:  # noqa: BLE001 - probe only
            return None
        if free is None:
            return None
        free = float(free)
        return free if free < self._min_free_memory_mb else None

    def _defer_for_memory(self, key: str, service: str, free_mb: float,
                          state: Dict[str, Any],
                          events: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Defer a replacement spawn under memory pressure, visibly.

        No recovery attempt is consumed: this is a refusal, not a
        failure, and the budget must still be there when memory
        recovers. The event fires once per pressure episode.
        """
        state["healthy"] = False
        state["escalated"] = True
        state["action"] = MEMORY_PRESSURE_REASON
        state["detail"] = (
            f"{MEMORY_PRESSURE_REASON}: {free_mb:.0f} MB free is below "
            f"the {self._min_free_memory_mb:.0f} MB guard; not spawning "
            "a replacement beside a worker/backend the probe may "
            "simply be unable to see under pressure")
        state["free_memory_mb"] = round(free_mb, 1)
        announce_key = f"memory:{key}"
        if announce_key not in self._escalated_announced:
            self._escalated_announced.add(announce_key)
            events.append(self._event(
                MEMORY_PRESSURE_REASON, service, state["detail"]))
        return state

    def _ensure_worker(self, account: Dict[str, Any], now: float,
                       events: List[Dict[str, Any]],
                       operator: bool = False) -> Dict[str, Any]:
        service = f"worker:{account['account_id'][:8]}"
        key = f"worker:{account['account_id']}"
        if str(account.get("verification") or "") == "stored_unverified":
            # Declared stored_unverified (entry unification step 2):
            # credentials were stored without probe verification, so
            # no worker starts until a device re-verification flips
            # the state -- even if enabled was hand-edited to True.
            probe = self._probe_worker(account)
            attached = bool(probe and probe.get("connected"))
            return {
                "service": service, "kind": "account_worker",
                "account_id": account["account_id"], "healthy": False,
                "desired": False, "held": True,
                "held_by": "stored_unverified",
                "verification": "stored_unverified",
                "identity": (probe or {}).get("identity"),
                "detail": ("held: credentials stored unverified; "
                           "re-verify the account identity before "
                           "worker start"
                           + ("; a session is still attached"
                              if attached else "")),
                "recovery_attempts": self._budget.attempts(key, now),
            }
        if account.get("enabled") is False:
            # The managed list holds this account down: never start
            # it, but keep measuring so the state stays truthful.
            probe = self._probe_worker(account)
            attached = bool(probe and probe.get("connected"))
            return {
                "service": service, "kind": "account_worker",
                "account_id": account["account_id"], "healthy": False,
                "desired": False, "held": True,
                "held_by": "competitions.json",
                "identity": (probe or {}).get("identity"),
                "detail": ("held down by the managed list; a session is "
                           "still attached" if attached else
                           "held down by the managed list"),
                "recovery_attempts": self._budget.attempts(key, now),
            }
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
            self._escalated_announced.discard(f"memory:{key}")
            self._silent_probe_cycles.pop(key, None)
            # A healthy recorded worker does not prove it is the only
            # one: on 2026-12-23 three attached engines claimed
            # 1556265 (:8100/:8101/:8103) while the record named only
            # :8103, and every Host cycle read "healthy". Scan for
            # duplicates (throttled) and record the probe-verified
            # heartbeat so account_connections stops lying by age.
            supervisor = self._supervisor_for(account)
            note_healthy = getattr(supervisor, "note_healthy", None)
            if callable(note_healthy):
                try:
                    note_healthy(account["account_id"])
                except Exception:  # noqa: BLE001 - bookkeeping only
                    pass
            last_scan = self._duplicate_scan_at.get(key, 0.0)
            find_live = getattr(supervisor, "find_live_workers", None)
            if callable(find_live) and now - last_scan >= 120.0:
                self._duplicate_scan_at[key] = now
                try:
                    live = find_live(account["account_id"]) or []
                except Exception:  # noqa: BLE001 - scan is evidence only
                    live = []
                if len(live) > 1:
                    ports = ", ".join(":%d" % w["port"] for w in live)
                    state["healthy"] = False
                    state["escalated"] = True
                    state["duplicate_worker_ports"] = [
                        int(w["port"]) for w in live]
                    state["detail"] = (
                        f"duplicate workers: {len(live)} attached engines "
                        f"claim this account ({ports}); the recorded "
                        "worker is healthy but the topology is not -- "
                        "retire the unrecorded duplicate(s), the Host "
                        "will not spawn or adopt beside them")
                    announce_key = f"duplicate:{key}:{ports}"
                    if announce_key not in self._escalated_announced:
                        self._escalated_announced.add(announce_key)
                        events.append(self._event(
                            "duplicate_worker", service, state["detail"]))
                else:
                    for announced in list(self._escalated_announced):
                        if announced.startswith(f"duplicate:{key}:"):
                            self._escalated_announced.discard(announced)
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
        if not (probe and probe.get("connected")):
            # The probe cannot see the worker. That is not a death: a
            # timeout on a slow-but-alive worker reads exactly the same
            # (2026-12-11: the supervision loop spawned a twin on the
            # still-held port right after the restart command had
            # refused for the same reason). Confirm with the pid/port
            # signal before starting a replacement beside a worker
            # that may still be alive. A blocked spawn consumes no
            # attempt: it is a refusal, not a failure.
            pid, port = self._recorded_worker_pid_port(account)
            if not self._worker_is_gone(pid, port):
                # Timeout is not death. Count consecutive silent
                # cycles and escalate visibly after a few, with the
                # memory reading that explains the silence -- but
                # never spawn beside a held pid/port.
                cycles = self._silent_probe_cycles.get(key, 0) + 1
                self._silent_probe_cycles[key] = cycles
                free_mb = self._memory_pressure()
                state["detail"] = (
                    "worker may still be attached: the probe is silent "
                    f"({cycles} consecutive cycle(s)) but the recorded "
                    "pid/port is still held; not starting a second "
                    "worker")
                if free_mb is not None:
                    state["detail"] += (
                        f"; {free_mb:.0f} MB free (memory pressure "
                        "makes probes time out on live workers)")
                    state["free_memory_mb"] = round(free_mb, 1)
                state["silent_probe_cycles"] = cycles
                if cycles >= SILENT_PROBE_ESCALATION_CYCLES:
                    state["escalated"] = True
                state["recovery_attempts"] = self._budget.attempts(key, now)
                return state
            self._silent_probe_cycles.pop(key, None)
            if pid is not None or port is not None:
                # A replacement spawn: first try adoption (free, and
                # the widened scan finds orphans on neighbouring
                # ports), then the memory guard. A first-ever start
                # (nothing recorded) is never deferred -- there is
                # no orphan to duplicate. Operator commands bypass.
                supervisor = self._supervisor_for(account)
                adopt_existing = getattr(supervisor, "adopt_existing", None)
                if callable(adopt_existing):
                    try:
                        adopted = adopt_existing(account["account_id"])
                    except Exception as exc:  # noqa: BLE001 - evidence
                        state["escalated"] = True
                        state["action"] = f"adoption refused: {exc}"
                        events.append(self._event(
                            "escalated", service, state["action"]))
                        state["recovery_attempts"] = \
                            self._budget.attempts(key, now)
                        return state
                    if adopted:
                        state["healthy"] = True
                        state["identity"] = adopted.get("identity")
                        state["detail"] = (
                            "adopted live worker pid="
                            f"{adopted.get('pid')} on port "
                            f"{adopted.get('port')}")
                        state["action"] = state["detail"]
                        events.append(self._event(
                            "adopted", service, state["detail"]))
                        self._escalated_announced.discard(f"memory:{key}")
                        return state
                if not operator:
                    free_mb = self._memory_pressure()
                    if free_mb is not None:
                        return self._defer_for_memory(
                            key, service, free_mb, state, events)
        self._budget.record(key, now)
        # A worker start is doomed when the backend owns the terminal:
        # it would refuse at attach and burn an attempt. Hand the lock
        # over first; the backend's own rail is refused by design while
        # the worker owns it, so nothing of value is lost. Shared
        # terminals only -- with a dedicated worker terminal there is
        # no contention to hand over.
        if self._worker_shares_backend_terminal(account) \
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
            result = self._supervisor_for(account).start(
                account["account_id"])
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
            probe_detail = (probe or {}).get("detail") or ""
            if probe_detail:
                # The probe is what said "not healthy" while the durable
                # row still named a live pid; without it the start error
                # ("already has a running engine") reads as a duplicate
                # instead of a probe/start race.
                state["action"] += f" (probe: {probe_detail})"
            events.append(self._event("start_failed", service,
                                      state["action"]))
        state["recovery_attempts"] = self._budget.attempts(key, now)
        return state

    def _ensure_backend(self, now: float,
                        events: List[Dict[str, Any]],
                        operator: bool = False) -> Dict[str, Any]:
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
            self._escalated_announced.discard(f"memory:{service}")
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
        if not operator and self._backend_spawn_attempted:
            # Replacement backend spawn under memory pressure: the
            # first attempt is never blocked (nothing answering and
            # no listener -- there is no duplicate to create), but
            # repeated spawns into a starved box compound the
            # pressure that made the backend unreadable.
            free_mb = self._memory_pressure()
            if free_mb is not None:
                return self._defer_for_memory(
                    service, service, free_mb, state, events)
        self._budget.record(service, now)
        self._backend_spawn_attempted = True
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
                # not a Host failure. The paper watch is NOT a rail:
                # auto-start resurrected it after the operator stopped
                # it, and its simulated fills leaked into a live
                # account's positions (Dec 9, 1556265). Start it
                # explicitly via POST /paper/engine/start when the
                # learning loop needs a paper feed.
                for rail in ("start_mt5_rail", "start_cex_paper"):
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
            detail = "live engine auto-restart refused by the backend"
            if self._last_engine_start_refusal:
                detail += f": {self._last_engine_start_refusal}"
            events.append(self._event(
                "engine_restart_failed", service, detail))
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
            outcome, detail = self._do_all(action, cmd, events)
        elif service == "backend":
            outcome, detail = self._do_backend(action, cmd, events)
        elif service == "worker" or service.startswith("worker:"):
            if service.startswith("worker:"):
                # A named worker: any supervised account, by full id
                # or its 8-char prefix -- not only the configured one.
                target = self._account_by_id(service[7:])
                if target is None:
                    outcome, detail = (
                        "refused",
                        f"no supervised account {service[7:]!r}")
                else:
                    outcome, detail = self._do_worker(action, cmd, target,
                                                      events)
            elif not account or not account["account_id"]:
                outcome, detail = "failed", "no configured account"
            else:
                outcome, detail = self._do_worker(action, cmd, account,
                                                  events)
        else:
            outcome, detail = "refused", f"unknown service {service!r}"
        self._command_event(cmd, outcome, detail, events)

    def _do_all(self, action: str, cmd: Dict[str, Any],
                events: List[Dict[str, Any]]):
        """Apply one action to every supervised worker and the backend.

        Ordering is the same as before, extended to the list: a
        restart stops the backend first, then every worker, and
        starts the workers first, then the backend. A start runs
        workers before the backend; a stop runs the backend first.
        """
        accounts = self._accounts_to_supervise()
        results: List[str] = []

        def _stop_workers() -> Optional[Tuple[str, str]]:
            for acct in accounts:
                outcome, detail = self._do_worker("stop", cmd, acct, events)
                results.append(
                    f"worker:{acct['account_id'][:8]} stop: {detail}")
                if outcome in ("refused", "failed"):
                    # A failed stop is not a green light: the worker is
                    # still attached, and starting over it would only
                    # re-adopt the old one and report "ok".
                    return outcome, "; ".join(results)
            return None

        def _start_workers() -> Optional[str]:
            for acct in accounts:
                outcome, detail = self._do_worker("start", cmd, acct, events)
                results.append(
                    f"worker:{acct['account_id'][:8]} start: {detail}")
                if outcome != "ok":
                    return "; ".join(results)
            return None

        if action == "restart":
            outcome, detail = self._do_backend("stop", cmd, events)
            results.append(f"backend stop: {detail}")
            if outcome == "refused":
                return "refused", "; ".join(results)
            stopped = _stop_workers()
            if stopped is not None:
                outcome, detail = stopped
                return outcome, detail
            failed = _start_workers()
            if failed is not None:
                return "failed", failed
            outcome, detail = self._do_backend("start", cmd, events)
            results.append(f"backend start: {detail}")
            if outcome != "ok":
                return "failed", "; ".join(results)
            return "ok", "; ".join(results)
        if action == "start":
            failed = _start_workers()
            if failed is not None:
                return "failed", failed
            outcome, detail = self._do_backend("start", cmd, events)
            results.append(f"backend start: {detail}")
            if outcome == "refused":
                return "refused", "; ".join(results)
            if outcome != "ok":
                return "failed", "; ".join(results)
            return "ok", "; ".join(results)
        # stop: backend first, then every worker.
        outcome, detail = self._do_backend("stop", cmd, events)
        results.append(f"backend stop: {detail}")
        if outcome == "refused":
            return "refused", "; ".join(results)
        if outcome != "ok":
            return "failed", "; ".join(results)
        stopped = _stop_workers()
        if stopped is not None:
            outcome, detail = stopped
            return outcome, detail
        return "ok", "; ".join(results)

    def _recorded_worker_pid_port(
            self, account: Dict[str, Any]) -> Tuple[Optional[int],
                                                    Optional[int]]:
        """(pid, port) recorded for the worker, or (None, None).

        Read BEFORE the stop clears the durable runtime: the pid/port
        are the second signal that confirms the worker is really gone.
        A supervisor without a runtime view yields nothing, and the
        caller then falls back to the probe alone (the legacy shape).
        """
        try:
            runtime = self._supervisor_for(account).runtime(
                account["account_id"])
        except Exception:  # noqa: BLE001 - no runtime view, probe only
            return None, None
        if not isinstance(runtime, dict):
            return None, None
        try:
            pid = runtime.get("pid")
            pid = int(pid) if pid is not None else None
        except (TypeError, ValueError):
            pid = None
        try:
            port = runtime.get("port")
            port = int(port) if port is not None else None
        except (TypeError, ValueError):
            port = None
        return pid, port

    def _worker_is_gone(self, pid: Optional[int],
                        port: Optional[int]) -> bool:
        """Second signal for stop confirmation: pid liveness, then port.

        A probe that cannot read the worker (a timeout on a slow worker
        reads exactly like a dead one: connected False) must never
        declare the worker stopped on its own. The worker is gone when
        its port is free -- a live worker holds its port, so a recorded
        pid that is still alive beside a free port is a recycled pid,
        not the worker. With no recorded port the pid alone decides,
        and with neither the probe stands (the legacy supervisor shape).
        """
        if port is not None:
            owner = self._port_owner(port)
            if owner is not None:
                # Someone holds the port: the old worker or a twin
                # that raced in. Either way it is not gone.
                return False
            # The port is free: no worker is serving on it. A recorded
            # pid that is still alive beside a free port is a recycled
            # pid, not the worker -- the worker is gone.
            return True
        if pid is not None and _pid_alive(pid):
            return False
        return True

    def _stop_worker_now(self, account: Dict[str, Any],
                         events: List[Dict[str, Any]]):
        # Capture the recorded pid/port BEFORE the stop clears the
        # runtime: they are the second signal that confirms the stop.
        pid, port = self._recorded_worker_pid_port(account)
        try:
            self._supervisor_for(account).stop(
                account["account_id"],
                reason="tradraig services operator command")
        except Exception as exc:  # noqa: BLE001 - a failed stop is evidence
            return "failed", f"worker stop failed: {exc}"
        for _ in range(15):
            probe = self._probe_worker(account)
            if probe and probe.get("connected"):
                self._sleep(2.0)
                continue
            # The probe no longer answers. That alone is not a death: a
            # timeout on a slow-but-alive worker reads exactly the same
            # (2026-12-11: a 5 s probe read timed out on a worker that
            # answers in 3-11 s, and the restart spawned a twin on the
            # still-held port). Confirm with the pid/port signal first.
            if self._worker_is_gone(pid, port):
                return "ok", "worker stopped"
            self._sleep(2.0)
        # The loop ran out. Distinguish the two ways it can end: the
        # probe still answers (the worker is definitely attached) from
        # the probe having gone silent while the pid/port is still held
        # (the stop is unconfirmed, not a success).
        probe = self._probe_worker(account)
        if probe and probe.get("connected"):
            return "failed", "worker session still attached after the stop"
        return ("failed",
                "worker stop could not be confirmed: the probe no longer "
                "answers but the worker process/port is still held")

    def _do_worker(self, action: str, cmd: Dict[str, Any],
                   account: Dict[str, Any],
                   events: List[Dict[str, Any]]):
        key = f"worker:{account['account_id']}"
        if action == "start":
            self._set_desired(key, True)
            self._budget.reset(key)
            self._escalated_announced.discard(key)
            state = self._ensure_worker(account, self._clock(), events,
                                        operator=True)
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
        pid, port = self._recorded_worker_pid_port(account)
        outcome, detail = self._stop_worker_now(account, events)
        if outcome != "ok":
            # The stop did not take effect. Re-probe once: a worker
            # that died after the probe loop gave up is gone and the
            # restart can proceed, but a worker still attached must
            # never be reported as restarted -- _ensure_worker would
            # only re-adopt it and return "ok" (2026-12-04: pid 5888
            # kept running pre-step-4 code after an "ok" restart).
            probe = self._probe_worker(account)
            if probe and probe.get("connected"):
                return ("failed",
                        f"worker restart failed at stop: {detail}; "
                        f"worker still attached: "
                        f"identity={probe.get('identity')}; "
                        f"{probe.get('detail', '')}")
            if not self._worker_is_gone(pid, port):
                # The probe cannot prove death either (a timeout on a
                # slow worker reads the same as a dead one): never
                # spawn a replacement beside a worker that may still
                # be alive.
                return ("failed",
                        f"worker restart failed at stop: {detail}; "
                        "worker could not be confirmed stopped")
        state = self._ensure_worker(account, self._clock(), events,
                                    operator=True)
        if state.get("healthy"):
            return "ok", f"worker restarted: {state.get('detail', '')}"
        if str(state.get("action", "")).startswith("started pid="):
            # A new worker was spawned but the attach grace expired
            # while it was still coming up: a timeout in that window
            # is not a failed restart. Re-probe once before judging
            # it (a slow attach -- the stale-identity case is not
            # fixed by a re-probe).
            self._sleep(2.0)
            probe = self._probe_worker(account)
            if (probe and probe.get("connected")
                    and probe.get("account_matches")
                    and probe.get("identity")):
                return ("ok",
                        f"worker restarted: {state.get('detail', '')} "
                        "(slow attach confirmed on re-probe)")
        return ("failed",
                f"worker not healthy after restart: "
                f"{state.get('detail', '')}")

    def _do_backend(self, action: str, cmd: Dict[str, Any],
                    events: List[Dict[str, Any]]):
        if action == "start":
            self._set_desired("backend", True)
            self._budget.reset("backend")
            self._escalated_announced.discard("backend")
            state = self._ensure_backend(self._clock(), events,
                                         operator=True)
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
        state = self._ensure_backend(self._clock(), events,
                                     operator=True)
        if state.get("healthy"):
            return "ok", "backend restarted on :8000" + (
                f"; {engine_note}" if engine_note else "")
        return ("failed",
                f"backend not healthy after restart: "
                f"{state.get('detail', '')}")

    def run_once(self) -> Dict[str, Any]:
        """One supervision pass: commands, workers, then the backend.

        Workers first, one per supervised account, each on its own
        terminal; then the backend; then the engine, for the
        configured account and every managed account with an
        explicit engine scope (a non-empty ``symbols`` list in its
        entry). A listed account without a scope -- a Forex-only
        Wednesday account has none -- is supervised for monitoring
        (its worker) and never gets a live engine start from the
        Host: the Host never even asks for it (CI #278).
        """
        now = self._clock()
        events: List[Dict[str, Any]] = []
        if self._host_started_at is None:
            self._host_started_at = now
        self._poll_commands(events)
        if self._previous_host is not None and not self._restart_announced:
            # First cycle of this Host's life only: the predecessor's
            # death is announced once, up front, so a restart is visible
            # in the state even when nothing else happens this cycle.
            self._restart_announced = True
            events.insert(0, self._event(
                "host_restart_detected", "",
                _restart_detail(self._previous_host)))
        services: List[Dict[str, Any]] = []
        accounts = self._accounts_to_supervise()
        for account in accounts:
            worker_state = self._ensure_worker(account, now, events)
            worker_state["lock_owner"] = self._published_lock_owner(account)
            services.append(worker_state)
        backend_state = self._ensure_backend(now, events)
        services.append(backend_state)
        if backend_state.get("healthy"):
            # A managed-list hold-down (enabled=False) also holds the
            # engine: the branch's held-down test requires no engine
            # auto-restart for a held-down configured account, and
            # main's multi-engine loop (Option A Phase 2) must not
            # override it.
            held_down = {str(a.get("account_id") or "")
                         for a in accounts
                         if a.get("enabled") is False
                         or str(a.get("verification") or "")
                         == "stored_unverified"}
            for engine_account in self._trading_accounts():
                if str(engine_account.get("account_id") or "") in held_down:
                    continue
                engine_state = self._ensure_engine(engine_account, now,
                                                   events)
                if engine_state is not None:
                    services.append(engine_state)
        self._cycles += 1
        snapshot = {
            "generated_at": now, "cycle": self._cycles,
            "host": {
                "pid": os.getpid(),
                "started_at": self._host_started_at,
                "previous_pid": (self._previous_host or {}).get("pid"),
                "previous_last_cycle": (self._previous_host or {}).get(
                    "last_cycle"),
                "previous_last_seen": (self._previous_host or {}).get(
                    "last_seen"),
            },
            "interpreter": sys.executable,
            "interpreter_is_venv": os.path.normcase(sys.prefix)
            != os.path.normcase(getattr(sys, "base_prefix", sys.prefix)),
            "services": services,
            "events": events,
        }
        if self._managed_load_error:
            snapshot["managed_accounts_error"] = self._managed_load_error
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


def detect_previous_host(
        state_dir: Optional[Path] = None, *,
        pid_alive: Optional[Callable[[int], bool]] = None,
        now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """The previous Host's last published record, or None.

    Read BEFORE acquire_host_lock() overwrites the lock file: the lock
    names the previous Host's pid and host_state.json its last cycle,
    and both are gone once the new Host claims the lock. A dead
    predecessor is a restart worth recording; a live one is not --
    this Host is not starting at all then -- and a first start has no
    predecessor. Best-effort and read-only: never raises, never writes.
    Returns {"pid", "last_cycle", "last_seen", "gap_seconds"} with None
    for any field the files do not carry.
    """
    try:
        directory = Path(state_dir) if state_dir else _log_dir()
        try:
            pid = int((directory / LOCK_FILENAME).read_text(
                encoding="utf-8").strip())
        except (OSError, ValueError):
            return None
        if not pid or pid == os.getpid():
            return None
        alive = (pid_alive(pid) if pid_alive is not None
                 else _pid_alive(pid))
        if alive:
            return None
        state = read_published_state(directory)
        last_cycle = state.get("cycle")
        try:
            last_cycle = (int(last_cycle) if last_cycle is not None
                          else None)
        except (TypeError, ValueError):
            last_cycle = None
        last_seen = state.get("generated_at")
        try:
            last_seen = (float(last_seen) if last_seen is not None
                         else None)
        except (TypeError, ValueError):
            last_seen = None
        current = float(now) if now is not None else time.time()
        gap = (current - last_seen) if last_seen is not None else None
        return {"pid": pid, "last_cycle": last_cycle,
                "last_seen": last_seen, "gap_seconds": gap}
    except Exception:  # noqa: BLE001 - detection must never break startup
        return None


def _restart_detail(record: Dict[str, Any]) -> str:
    """One line naming the dead predecessor: pid, last cycle,
    last-seen timestamp, and the gap in seconds."""
    pid = record.get("pid")
    cycle = record.get("last_cycle")
    last_seen = record.get("last_seen")
    gap = record.get("gap_seconds")
    cycle_text = f"cycle {cycle}" if cycle is not None else "cycle unknown"
    seen_text = (f"last seen at {last_seen}" if last_seen is not None
                 else "last seen unknown")
    gap_text = (f"gap {gap:.1f}s" if isinstance(gap, (int, float))
                else "gap unknown")
    return (f"previous Host pid {pid} died; {cycle_text}, {seen_text} "
            f"({gap_text})")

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
