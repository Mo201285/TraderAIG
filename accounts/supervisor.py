"""Per-account engine processes: port planning and runtime bookkeeping.

An MT5 terminal session lives inside the `MetaTrader5` package *in one process*.
`execution/mt5_adapter.py` shows the consequence: it reads `settings.mt5` -- one
login, one server -- and a second account cannot be served by a second adapter in
the same process, because `MetaTrader5.initialize()` binds the process to one
terminal. Serving several accounts therefore means **one engine process per
account**, each on its own port.

This module is the *planning and bookkeeping* half of that model; the process
that actually runs is launched by `scripts/account_worker.py` (F5b). Keeping the
two apart is deliberate:

* `plan_engine()` is pure -- given an account and a set of ports already spoken
  for, it returns the port and the launch command and touches nothing. It is the
  part worth testing exhaustively, and testing it must not spawn a process.
* `AccountSupervisor` records which process serves which account, in
  `account_connections` (`pid`/`port`/`instance`, F5's additive columns), so a
  restart can reconcile an orphan rather than leak it. `start()` adopts a
  live worker already serving the account on its recorded port -- or on a
  neighbouring candidate port when the recorded port went stale under
  memory pressure (2026-12-13/14: live workers sat on :8102/:8104 while
  the record named dead pids on :8100/:8101, and every replacement spawn
  collided with the orphan) -- instead of
  spawning a replacement that would die at attach on the terminal the
  orphan already owns.

The supervisor refuses to start an account whose credentials are incomplete. A
half-set MT5 account connects by *attach* to whatever terminal is already
running and can then trade on the wrong login, which is worse than one that
never starts -- so `start()` is fail-closed on `CredentialService.status()`.

Nothing here authorises trading. The Risk Governor remains the only trade
authority (`is_authorisation: False` is stated on every report).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple
import json
import os
import socket
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from accounts.registry import (
    MT5_TERMINAL,
    AccountRegistry,
    CredentialService,
)
from persistence.repositories_accounts import AccountConnectionRepository


#: First port the supervisor hands to an account worker. Chosen above the API
#: default (8000) and the dashboard (8443) so a worker can never collide with
#: either, and hard-coded rather than derived because the operator needs one
#: stable number to open in a firewall. Overridable by env for a host that
#: already uses the range.
DEFAULT_PORT_BASE = 8100

#: How many ports the supervisor may hand out. It does not limit how many
#: accounts exist, only how many can run at once -- an operator with more than
#: this many live accounts raises the ceiling deliberately.
DEFAULT_PORT_COUNT = 100
WORKER_STOP_TIMEOUT_SECONDS = 5.0

#: The connection kinds that name a runnable engine process. CEX routes are a
#: different shape (no terminal, no port) and are not supervised here yet.
SUPERVISABLE_KINDS = (MT5_TERMINAL,)

#: Status vocabulary, mirroring `accounts/connections.py`. `starting` is added
#: for the moment between "a pid was recorded" and "the worker reported
#: connected", which is a real state and not a rounding of the other two.
STATUS_STARTING = "starting"


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return int(str(raw).strip())
    except ValueError:
        return default


def port_range() -> Tuple[int, int]:
    """(base, count) for account-worker ports, from the environment.

    Read per call, never cached at import, so a test can set the range without
    reloading the module and an operator's `TRADERAIG_ACCOUNT_PORT_BASE` is
    honoured on the running process.
    """
    base = _env_int("TRADERAIG_ACCOUNT_PORT_BASE", DEFAULT_PORT_BASE)
    count = _env_int("TRADERAIG_ACCOUNT_PORT_COUNT", DEFAULT_PORT_COUNT)
    if count < 1:
        count = 1
    return base, count


def port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    """Is `port` already held on `host`?

    A connect probe first, then a bind probe: on Windows a bind with
    `SO_REUSEADDR` succeeds against a live listener, so a bind-only
    probe reports a held port as free (2026-12-02: both December
    workers were allocated :8100, one shadowing the other). A listener
    answers a connect, and that answer is the authoritative signal;
    the bind probe only catches a socket that is bound but not
    listening, and it keeps `SO_REUSEADDR` so a dead worker's TIME_WAIT
    does not read as "in use" and fool `stop()` into retaining the
    runtime. It is not a reservation -- two callers can probe free
    and both then bind -- so the supervisor allocates under a lock;
    this only stops it handing out a port something *already* holds.
    """
    try:
        with socket.create_connection((host, int(port)), timeout=0.25):
            return True
    except OSError:
        pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, int(port)))
        except OSError:
            return True
        return False


@dataclass(frozen=True)
class LaunchPlan:
    """How to run one account's engine. Pure data, no side effect.

    `command` is the argv the supervisor would exec; `env` is the environment
    overlay (the account's *credentials*) that must be merged for the child and
    must never be logged. `plan_engine` returns this and nothing else happens --
    the caller decides whether to launch.
    """

    account_id: str
    venue: str
    port: int
    instance: str
    command: List[str]
    env: Dict[str, str] = field(default_factory=dict)

    def as_public(self) -> Dict[str, Any]:
        """The plan with the credential overlay redacted, for a log or a report.

        The env holds the login, password and server for the account. A plan
        that is written to a log or returned from an endpoint must never carry
        those, so this is the only shape that may leave the process.
        """
        return {
            "account_id": self.account_id,
            "venue": self.venue,
            "port": self.port,
            "instance": self.instance,
            "command": list(self.command),
            "env_keys": sorted(self.env.keys()),
        }


class SupervisorError(RuntimeError):
    """A start/stop that could not be carried out, with a stated reason."""


class AccountSupervisor:
    """Plans, records and reconciles the engine process for one account.

    The supervisor does not itself spawn a process in this slice (F5a): `start()`
    records the runtime and returns the plan, and the actual launch is performed
    by the injected `spawn` callable (F5b supplies a real one; tests inject a
    fake). When no launcher is configured, `start()` refuses rather than
    reporting a worker that was never started -- the failure mode this whole
    module exists to avoid.
    """

    def __init__(self, *,
                 registry: Optional[AccountRegistry] = None,
                 connections: Optional[AccountConnectionRepository] = None,
                 credentials: Optional[CredentialService] = None,
                 spawn: Optional[Callable[[LaunchPlan], int]] = None,
                 worker_module: str = "scripts.account_worker",
                 worker_terminal_path: str = "",
                 worker_stop_timeout: float = WORKER_STOP_TIMEOUT_SECONDS) -> None:
        self._registry = registry or AccountRegistry()
        self._connections = connections or AccountConnectionRepository()
        self._credentials = credentials or CredentialService()
        self._spawn = spawn
        self._worker_module = worker_module
        # Per-worker terminal path. Empty means "inherit the parent's path",
        # i.e. the historical single-terminal behaviour. When set, only the
        # child worker's environment carries MT5_TERMINAL_PATH; the global
        # .env, the backend and argv are untouched. It takes effect when the
        # worker next imports core.config, never by launching a terminal here.
        self._worker_terminal_path = str(worker_terminal_path or "").strip()
        self._worker_stop_timeout = max(0.0, float(worker_stop_timeout))

    @classmethod
    def with_launcher(cls, **kwargs: Any) -> "AccountSupervisor":
        """A supervisor whose `start()` really launches a worker process.

        Wires the one launcher this project already uses,
        `tools.tradraig._start_detached`, so an account worker is started the
        same way the backend is -- same detached flags, same cwd, same
        `logs/<name>.{out,err}.log` convention. A second launcher would be a
        second process model, and the two would drift.
        """
        kwargs.setdefault("spawn", default_spawn)
        return cls(**kwargs)

    # -- planning --------------------------------------------------------

    def plan(self, account_id: str, *, instance: str = "") -> LaunchPlan:
        """Build the launch plan for one account. Refuses an unusable account.

        Raises `SupervisorError` (never returns a half-plan) when:
        * the account does not exist,
        * its venue is not a supervisable family (only MT5 today),
        * its credentials are incomplete, or
        * its recorded port is already held and no other port is free.
        """
        account = self._registry.by_id(account_id)
        if account is None:
            raise SupervisorError(f"no account {account_id!r} in the registry")
        venue = str(account.get("venue") or "").strip().lower()
        if venue != "mt5":
            raise SupervisorError(
                f"{venue!r} accounts are not supervised as engine processes yet; "
                f"only 'mt5'")

        status = self._credentials.status(venue, account_id)
        if not status["complete"]:
            raise SupervisorError(
                f"account {account_id!r} cannot start: credentials are missing "
                f"{', '.join(status['missing'])}")

        port = self.allocate_port(account_id)
        values = self._credentials.resolve_for_account(venue, account_id)
        inst = str(instance or "").strip() or f"mt5-{account_id[:8]}"
        command = self.build_command(port)
        env = {
            "TRADERAIG_ACCOUNT_ID": account_id,
            "TRADERAIG_ACCOUNT_PORT": str(port),
            "MT5_LOGIN": values.get("login", ""),
            "MT5_PASSWORD": values.get("password", ""),
            "MT5_SERVER": values.get("server", ""),
        }
        if self._worker_terminal_path:
            # Distinct path -> distinct terminal-ownership lock key, so a
            # second terminal can be owned concurrently instead of contending.
            env["MT5_TERMINAL_PATH"] = self._worker_terminal_path
        # The worker's order route is a machine rail. Gating it with a
        # per-account derived bearer means a leaked token for one worker cannot
        # drive another, without introducing a second secret store. Empty when
        # no secret is resolvable, which leaves the documented loopback-only
        # default in place.
        from accounts.worker_auth import worker_token

        token = worker_token(account_id)
        if token:
            env["TRADERAIG_WORKER_TOKEN"] = token
        return LaunchPlan(account_id=account_id, venue=venue, port=port,
                          instance=inst, command=command, env=env)

    def build_command(self, port: int) -> List[str]:
        """The argv for one account worker, as a module invocation.

        A module (`-m scripts.account_worker`) rather than a script path, so the
        child resolves the same package the parent did and does not depend on
        the current directory.
        """
        import sys

        return [sys.executable, "-m", self._worker_module,
                "--port", str(port)]

    def allocate_port(self, account_id: str) -> int:
        """Pick a free port for an account, reusing its recorded one if free.

        Reusing the recorded port when it is still free means a restart does not
        move an account to a new port and invalidate the operator's firewall
        rule -- stability matters more than packing ports densely. A recorded
        port that is now held by something else is abandoned for a fresh free
        port in the range.
        """
        taken = self.taken_ports(account_id)
        recorded = self._recorded_port(account_id)
        if recorded is not None and recorded not in taken and not port_in_use(recorded):
            return recorded
        base, count = port_range()
        for candidate in range(base, base + count):
            if candidate in taken or port_in_use(candidate):
                continue
            return candidate
        raise SupervisorError(
            f"no free port in {base}..{base + count - 1}; raise "
            f"TRADERAIG_ACCOUNT_PORT_COUNT or stop an account")

    def taken_ports(self, exclude_account: str = "") -> set:
        """Ports recorded by other running connections. Excludes the account's
        own recorded port so it can be reused."""
        ports = set()
        for conn in self._connections.list_running(connection_kind=MT5_TERMINAL):
            if conn.get("account_id") == exclude_account:
                continue
            port = conn.get("port")
            if port:
                ports.add(int(port))
        return ports

    def _recorded_port(self, account_id: str) -> Optional[int]:
        conn = self._connections.get(account_id, MT5_TERMINAL)
        if conn and conn.get("port"):
            return int(conn["port"])
        return None

    # -- runtime ---------------------------------------------------------

    def runtime(self, account_id: str) -> Dict[str, Any]:
        """The recorded runtime for one account, honestly reported.

        Reports the durable row's view: pid, port, instance, status and the last
        heartbeat. `process_alive` is a best-effort liveness probe for a local
        pid (see `pid_alive`); None fields mean "no engine recorded", which is a
        different fact from "engine stopped" and is reported as such.
        """
        conn = self._connections.get(account_id, MT5_TERMINAL)
        if conn is None:
            return {"known_connection": False, "account_id": account_id,
                    "is_authorisation": False,
                    "trade_authority": "risk/governor.py"}
        pid = conn.get("pid")
        return {
            "known_connection": True,
            "account_id": account_id,
            "connection_kind": MT5_TERMINAL,
            "pid": pid,
            "port": conn.get("port"),
            "instance": conn.get("instance"),
            "status": conn.get("status"),
            "last_heartbeat_at": conn.get("last_heartbeat_at"),
            "last_error": conn.get("last_error"),
            "process_alive": pid_alive(pid) if pid else None,
            "is_authorisation": False,
            "trade_authority": "risk/governor.py",
        }

    def find_live_workers(self, account_id: str) -> List[Dict[str, Any]]:
        """Every attached worker answering for this account, by port.

        Scans the recorded port plus neighbouring candidate ports that
        actually have a listener (the same widened set `_try_adopt`
        uses). A worker counts only when `/worker/health` names this
        account_id, the worker role, and `attached: true` -- an
        unattached claimant is not yet an engine on the account, and a
        neighbouring worker for a different account is simply skipped.

        Returns [] when no port is recorded: a first-ever start has no
        orphan to duplicate, and probing without a recorded port would
        break that contract. More than one entry is the duplicate
        condition of 2026-12-23 (three attached engines claimed
        1556265 on :8100/:8101/:8103 while the record named only
        :8103): callers must refuse to spawn beside it and escalate,
        never silently pick one.
        """
        recorded = self._recorded_port(account_id)
        if recorded is None:
            return []
        base, count = port_range()
        candidates = [recorded] + [
            candidate
            for candidate in range(base, min(base + 9, base + count))
            if candidate != recorded and port_in_use(candidate)
        ]
        live: List[Dict[str, Any]] = []
        for candidate in candidates:
            try:
                health = self._worker_request(
                    account_id, candidate, "/worker/health", method="GET")
            except SupervisorError:
                continue
            if (health.get("role") != "mt5_account_worker"
                    or health.get("account_id") != account_id
                    or health.get("attached") is not True):
                continue
            live.append({"port": int(candidate),
                         "recorded": int(candidate) == int(recorded),
                         "orders": health.get("orders"),
                         "cycles": health.get("cycles")})
        return live

    def note_healthy(self, account_id: str, *,
                     max_age_seconds: float = 60.0) -> bool:
        """Record a probe-verified healthy worker in the connection row.

        The Host probes the recorded worker every cycle; until
        2026-12-23 nothing ever called `heartbeat()` in production, so
        `account_connections` sat at status `starting` with a heartbeat
        from spawn day while the worker traded -- a stale record an
        operator could not trust. The Host calls this only after its
        own identity-verified probe succeeds, so `connected` here is a
        measured fact, not a hope. Throttled: a fresh connected row is
        left alone. Returns True when a write happened.
        """
        conn = self._connections.get(account_id, MT5_TERMINAL)
        if not conn:
            return False
        last = conn.get("last_heartbeat_at")
        try:
            age = time.time() - float(last) if last is not None else None
        except (TypeError, ValueError):
            age = None
        if (str(conn.get("status") or "") == "connected"
                and age is not None and age < max_age_seconds):
            return False
        ok_status = self._connections.set_status(
            account_id, MT5_TERMINAL, "connected", last_error="")
        ok_beat = self._connections.heartbeat(account_id, MT5_TERMINAL)
        return bool(ok_status and ok_beat)

    def start(self, account_id: str, *, instance: str = "") -> Dict[str, Any]:
        """Plan, launch and record one account's engine.

        Refuses (raises `SupervisorError`) when a process is already recorded as
        running for the account -- starting a second worker on the same logins
        is not idempotent, it is two engines trading one account.

        Before planning a launch, a live worker already serving this account
        on its recorded or a neighbouring candidate port is *adopted*
        instead (`_try_adopt`): the Host
        may have died and restarted while the worker survived, and spawning a
        replacement would die at attach on the terminal the orphan already
        owns. Adoption records the live pid and returns it with
        `"adopted": True` and no plan; a worker on the port that answers for
        a different login/server is refused, never adopted, never killed.
        """
        existing = self.runtime(account_id)
        if existing.get("known_connection") and existing.get("pid"):
            if pid_alive(existing["pid"]):
                # Recorded engine alive: refuse without probing (the
                # long-standing contract). Duplicate detection for
                # this shape is the Host's healthy-path scan
                # (`find_live_workers` every cycle), which escalates
                # and alerts; start() simply never spawns beside a
                # live recorded worker, duplicate or not.
                raise SupervisorError(
                    f"account {account_id!r} already has a running engine "
                    f"(pid {existing['pid']}, port {existing['port']})")
        # Single-flight per account (2026-12-23): with the recorded
        # pid dead, more than one attached worker already claiming
        # this account is a duplicate-engine condition. Refuse loudly
        # and name every port -- adopting one of them would cement
        # two engines on one account. Retiring duplicates is an
        # operator decision through the identity-verified shutdown
        # of each unrecorded port, never a side effect of start().
        live = self.find_live_workers(account_id)
        if len(live) > 1:
            ports = ", ".join(":%d" % w["port"] for w in live)
            raise SupervisorError(
                f"account {account_id!r} already has {len(live)} live "
                f"workers ({ports}); refusing to start or adopt another "
                "-- retire the unrecorded duplicate(s) first")

        adopted = self._try_adopt(account_id, existing)
        if adopted is not None:
            return adopted

        plan = self.plan(account_id, instance=instance)

        if self._spawn is None:
            # No launcher configured: refuse rather than record a worker that
            # never started. Claiming a "starting" runtime with no process is
            # exactly the lie this module exists to prevent.
            raise SupervisorError(
                "no process launcher is configured, so no worker was started")

        pid = int(self._spawn(plan))
        # The route must exist before its runtime can be recorded:
        # `set_runtime` is update-only and silently drops the pid/port
        # when no `account_connections` row exists (2026-12-02: both
        # December accounts had none, so the Host recorded pid=None, saw
        # no ports in use, and spawned duplicates on :8100). `register`
        # upserts on (account, kind), so this is a no-op for accounts
        # that already have a row.
        self._connections.register(
            account_id=account_id, connection_kind=MT5_TERMINAL)
        self._connections.set_runtime(
            account_id, MT5_TERMINAL, pid=pid, port=plan.port,
            instance=plan.instance, status=STATUS_STARTING)
        return {**self.runtime(account_id), "plan": plan.as_public(),
                "started": True}

    def adopt(self, account_id: str, *, pid: int, port: int) -> Dict[str, Any]:
        """Record a live worker this supervisor did not spawn.

        The worker is already serving the account (its identity was verified
        by the caller, see `_try_adopt`); this only writes the durable
        record, with status `connected` so the rail is routable at once.
        Refuses (raises `SupervisorError`) when the pid is not alive and
        when the recorded pid is alive and different (never clobber a live
        record). The connection row is declared here when it does not
        exist yet -- a live worker the Host never recorded (2026-12-02:
        the December workers) must be adoptable, not refused for a
        bookkeeping gap the caller's identity probe already closed.
        """
        pid = int(pid)
        if not pid_alive(pid):
            raise SupervisorError(
                f"cannot adopt pid {pid} for account {account_id!r}: "
                "process is not alive")
        existing = self.runtime(account_id)
        recorded_pid = existing.get("pid")
        if (recorded_pid and pid_alive(recorded_pid)
                and int(recorded_pid) != pid):
            raise SupervisorError(
                f"account {account_id!r} already has a running engine "
                f"(pid {recorded_pid}); refusing to adopt pid {pid}")
        # Declare the route first (see `start`): `set_runtime` is
        # update-only, and an unrecorded live worker is adoptable -- the
        # caller's identity probe, not the row, is the safety.
        self._connections.register(
            account_id=account_id, connection_kind=MT5_TERMINAL)
        if not self._connections.set_runtime(
                account_id, MT5_TERMINAL, pid=pid, port=int(port),
                status="connected"):
            raise SupervisorError(
                f"could not record the runtime for {account_id!r}; "
                "cannot adopt a worker")
        return {**self.runtime(account_id), "adopted": True}

    def adopt_existing(self, account_id: str) -> Optional[Dict[str, Any]]:
        """Adopt a live worker for this account if one answers, else None.

        The Host's memory-pressure guard calls this before deferring a
        replacement spawn: adoption is free (no new process), so it must
        be attempted even when spawning is deferred. Identity rules are
        `_try_adopt`'s; a foreign login raises, never adopts.
        """
        existing = self.runtime(account_id)
        recorded_pid = existing.get("pid")
        if recorded_pid and pid_alive(recorded_pid):
            return None
        return self._try_adopt(account_id, existing)

    def _try_adopt(self, account_id: str,
                   existing: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Adopt a live worker for this account, if one answers.

        Candidates, in order: the recorded port (probed exactly as
        before), then neighbouring ports in the supervisor's range
        (base..base+8) that actually have a listener. The widened scan
        exists because under memory pressure the Host's probes timed
        out, replacements were spawned beside live orphans, and the
        durable record ended up naming a dead pid on the old port
        while the live worker served two ports higher
        (2026-12-13/14) -- a recorded-port-only probe could never
        find it, so every recovery cycle spawned another twin.

        Returns the adopted runtime, or None when nothing adoptable
        answers (no recorded port, no listener, a listener that is
        not this account's worker, or a worker whose terminal is not
        attached) -- the caller then plans a fresh launch as before.
        Raises `SupervisorError` only for a live worker that claims
        this account_id but is attached to a *different* login/server:
        a foreign session is a human matter, never adopted and never
        killed. A neighbouring worker answering for a *different
        account_id* is simply skipped -- it is another account's
        worker, not a foreign session on this account.

        The pid comes from the port's listener
        (`tools.tradraig.pid_on_port`), never from the HTTP payloads.
        Adoption requires `/worker/health` with this account_id and
        `attached: true`, plus `/worker/account` with the configured
        login/server. Either check failing means "not ours".
        """
        port = (existing.get("port")
                if existing.get("known_connection") else None)
        try:
            port = int(port)
        except (TypeError, ValueError):
            return None
        if not 1 <= port <= 65535:
            return None
        try:
            account = self._registry.by_id(account_id)
            if account is None:
                return None
            venue = str(account.get("venue") or "").strip().lower()
            if venue != "mt5":
                return None
            status = self._credentials.status(venue, account_id)
            if not status.get("complete"):
                return None
            values = self._credentials.resolve_for_account(venue, account_id)
        except Exception:  # noqa: BLE001 - identity unresolvable: defer to plan()
            return None
        expected_login = str(values.get("login") or "").strip()
        expected_server = str(values.get("server") or "").strip()
        if not expected_login or not expected_server:
            return None
        base, count = port_range()
        candidates = [port] + [
            candidate
            for candidate in range(base, min(base + 9, base + count))
            if candidate != port and port_in_use(candidate)
        ]
        for candidate in candidates:
            adopted = self._adopt_on_port(
                account_id, candidate,
                expected_login=expected_login,
                expected_server=expected_server)
            if adopted is not None:
                return adopted
        return None

    def _adopt_on_port(self, account_id: str, port: int, *,
                       expected_login: str,
                       expected_server: str) -> Optional[Dict[str, Any]]:
        """Identity-verified adoption attempt on one candidate port."""
        try:
            health = self._worker_request(
                account_id, port, "/worker/health", method="GET")
        except SupervisorError:
            return None
        if (health.get("role") != "mt5_account_worker"
                or health.get("account_id") != account_id
                or health.get("attached") is not True):
            return None
        try:
            payload = self._worker_request(
                account_id, port, "/worker/account", method="GET")
        except SupervisorError:
            return None
        if payload.get("account_id") != account_id:
            return None
        worker_account = payload.get("account") or {}
        login = str(worker_account.get("login") or "").strip()
        server = str(worker_account.get("server") or "").strip()
        if login != expected_login or server != expected_server:
            raise SupervisorError(
                f"worker on port {port} is attached to a different "
                f"login/server ({login or '?'} / {server or '?'}); "
                "left running for a human decision")
        from tools.tradraig import pid_on_port

        pid = pid_on_port(port)
        if pid is None or not pid_alive(pid):
            return None
        adopted = self.adopt(account_id, pid=pid, port=port)
        adopted["identity"] = payload.get("identity")
        return adopted

    def stop(self, account_id: str, *, reason: str = "") -> Dict[str, Any]:
        """Gracefully stop the account worker, then clear its durable runtime.

        A live pid is never forgotten on the strength of a port number alone:
        the worker must identify itself as this account before it receives the
        authenticated shutdown request, and the process must exit before its
        runtime record is cleared.
        """
        prev = self.runtime(account_id)
        if not prev.get("known_connection"):
            raise SupervisorError(f"no connection recorded for {account_id!r}")

        pid = prev.get("pid")
        port = prev.get("port")
        shutdown_requested = False
        if port and not (pid and pid_alive(pid)) and port_in_use(int(port)):
            raise SupervisorError(
                f"account {account_id!r} has a recorded worker port but no "
                "verified live pid; the port is still occupied, so runtime "
                "was retained")
        if pid and pid_alive(pid):
            if not port:
                raise SupervisorError(
                    f"account {account_id!r} has a live process but no worker port; "
                    "runtime was retained")
            try:
                self._request_worker_shutdown(account_id, int(port), reason)
                shutdown_requested = True
            except SupervisorError:
                # The worker may have exited between the liveness check and the
                # request. Only that independently verified outcome permits
                # clearing the stale runtime.
                if pid_alive(pid):
                    raise

            deadline = time.monotonic() + self._worker_stop_timeout
            while (pid_alive(pid) or port_in_use(int(port))) \
                    and time.monotonic() < deadline:
                time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))
            if pid_alive(pid) or port_in_use(int(port)):
                raise SupervisorError(
                    f"account worker for {account_id!r} did not exit cleanly within "
                    f"{self._worker_stop_timeout:g}s; runtime was retained")

        if not self._connections.clear_runtime(
                account_id, MT5_TERMINAL,
                status="disconnected",
                last_error=(reason or None)):
            raise SupervisorError(
                f"account {account_id!r} runtime could not be cleared")
        return {"account_id": account_id, "stopped": True,
                "forgot_pid": pid, "port": port,
                "shutdown_requested": shutdown_requested,
                "process_alive_after": False if pid else None,
                "is_authorisation": False,
                "trade_authority": "risk/governor.py"}

    @staticmethod
    def _worker_request(account_id: str, port: int, path: str, *,
                        method: str, payload: Optional[Dict[str, Any]] = None
                        ) -> Dict[str, Any]:
        if not 1 <= int(port) <= 65535:
            raise SupervisorError("recorded worker port is invalid")
        from accounts.worker_auth import worker_token

        headers = {"Accept": "application/json"}
        token = worker_token(account_id)
        if token:
            headers["Authorization"] = f"Bearer {token}"
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload).encode("utf-8")
        request = Request(
            f"http://127.0.0.1:{int(port)}{path}",
            data=body,
            headers=headers,
            method=method,
        )
        try:
            with urlopen(request, timeout=2.0) as response:
                raw = response.read(65537)
        except HTTPError as exc:
            raise SupervisorError(
                f"account worker {method} {path} returned HTTP {exc.code}") \
                from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise SupervisorError(
                f"account worker {method} {path} is unreachable: {exc}") from exc
        if len(raw) > 65536:
            raise SupervisorError("account worker returned an oversized response")
        try:
            result = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise SupervisorError(
                f"account worker {method} {path} returned invalid JSON") from exc
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise SupervisorError(
                f"account worker {method} {path} did not confirm success")
        return result

    @classmethod
    def _request_worker_shutdown(cls, account_id: str, port: int,
                                 reason: str = "") -> None:
        health = cls._worker_request(
            account_id, port, "/worker/health", method="GET")
        if (health.get("account_id") != account_id
                or health.get("role") != "mt5_account_worker"):
            raise SupervisorError(
                "worker health did not confirm the registered account identity")
        result = cls._worker_request(
            account_id,
            port,
            "/worker/shutdown",
            method="POST",
            payload={"reason": str(reason or "")},
        )
        if result.get("account_id") != account_id or \
                result.get("stopping") is not True:
            raise SupervisorError(
                "account worker did not confirm its shutdown request")

    def reconcile(self) -> Dict[str, Any]:
        """Reconcile recorded runtimes against the live process table.

        A row that names a pid which is no longer alive is an orphan: the worker
        died (or the host restarted) without clearing its runtime, so the row is
        cleared and reported. This runs at boot and on demand, and is the reason
        the runtime columns are durable rather than in-memory.
        """
        orphans: List[Dict[str, Any]] = []
        live: List[Dict[str, Any]] = []
        for conn in self._connections.list_running(connection_kind=MT5_TERMINAL):
            pid = conn.get("pid")
            if pid and pid_alive(pid):
                live.append({"account_id": conn.get("account_id"),
                             "pid": pid, "port": conn.get("port")})
                continue
            self._connections.clear_runtime(
                conn.get("account_id"), MT5_TERMINAL,
                status="disconnected",
                last_error=f"reconciled: pid {pid} is not alive")
            orphans.append({"account_id": conn.get("account_id"),
                            "pid": pid, "port": conn.get("port")})
        return {"reconciled": True, "orphans": orphans, "live": live,
                "orphan_count": len(orphans), "live_count": len(live),
                "is_authorisation": False,
                "trade_authority": "risk/governor.py"}


def default_spawn(plan: LaunchPlan) -> int:
    """Launch one account worker detached, through the project's launcher.

    Returns the child pid. The plan's credential `env` is merged into the child
    environment and never written to the log name or the argv -- argv shows in a
    process listing, so it carries only `--port`. `log_name` is derived from the
    account id so a crashed worker's output lands in `logs/account-<id>.err.log`
    where an operator can find it.
    """
    import sys

    from tools.tradraig import _start_detached

    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    extra_env = dict(plan.env)
    extra_env.setdefault("TRADERAIG_ACCOUNT_PORT", str(plan.port))
    # A detached worker's stderr used to buffer its shutdown prints, which made
    # a clean signal exit indistinguishable from a native crash. Unbuffered
    # output lands in the .err.log immediately; this is a Python runtime env
    # var only -- it changes no trading risk, auth or platform flag.
    extra_env.setdefault("PYTHONUNBUFFERED", "1")
    if sys.platform == "win32":
        # A worker must not fight the parent for the console; the launcher
        # already detaches, this only names the intent.
        extra_env.setdefault("PYTHONUTF8", "1")
    return _start_detached(
        plan.command, cwd=here, log_name=f"account-{plan.account_id[:12]}",
        extra_env=extra_env)


def pid_alive(pid: Optional[int]) -> bool:
    """Best-effort liveness for a local pid.

    On POSIX this is `os.kill(pid, 0)`. On Windows there is no signal-0, so it
    falls back to a `tasklist` probe. Both are best-effort: a pid can be reused
    between the check and any action, which is why the runtime columns are
    reconciled rather than trusted, and why a "live" answer is treated as "a
    process with this pid exists", not "our worker is healthy".
    """
    if not pid:
        return False
    pid = int(pid)
    if os.name == "nt":
        import subprocess

        try:
            out = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                capture_output=True, text=True, timeout=4).stdout or ""
        except Exception:
            return False
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # Exists but owned by another user; it is a live pid.
        return True
    except OSError:
        return False
    return True
