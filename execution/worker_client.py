"""HTTP client for one account worker's loopback order rail.

The worker owns the terminal; the main process owns the decision and canonical
state. This client is the seam between them: it resolves the account's recorded
runtime to an endpoint, authenticates with the per-account derived bearer, and
returns the worker's JSON verbatim.

"Owning the terminal" means holding one process-bound `MetaTrader5.initialize()`
session as the account's data/execution rail. It does not create a second
`MarketPlane`, canonical state or opportunity board, and it is not a second
decision engine (ratified `PROJECT_MAP.md` row 866; `AGENTS.md` "One process,
one canonical state").

Failure is never "fall back to the local terminal". An account that has a
recorded worker has it because its own login is bound there; executing on the
main process's terminal instead would send the order to a different account.
So a worker that cannot be reached is an error for that order, not a reason to
re-route it.
"""
from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Tuple
from urllib.parse import urlencode, urlparse

from accounts.worker_auth import worker_token

#: Statuses a recorded runtime may hold and still be routed to. `starting` is
#: included because the child is up before its first heartbeat; a dead pid is
#: not, and `disconnected`/`failed` never are.
ROUTABLE_STATUSES = frozenset({"starting", "connected", "degraded"})

#: Connect timeout for the worker rail (loopback): a healthy local
#: worker accepts in milliseconds. Past 2 s the process is wedged or
#: the port is black-holed, and burning the whole read budget on the
#: connect would leave the backend thread occupied for nothing
#: (2026-12-06: slow synchronous probes drained uvicorn's thread
#: pool behind MT5 IPC stalls of up to 60 s).
WORKER_CONNECT_TIMEOUT_S = 2.0

#: Hard ceiling on any single worker read. The per-call floors below
#: (history/engine_status 60 s, order/start 30 s) are the documented
#: evidence-based values -- the slowest observed warm engine reads are
#: ~42 s, so the 60 s floor stays -- and the ceiling exists so no
#: future floor can occupy a backend thread past a minute.
WORKER_MAX_READ_TIMEOUT_S = 60.0


class WorkerError(RuntimeError):
    """A worker call that could not be completed, with the reason stated."""

    def __init__(self, message: str, *, status: Optional[int] = None,
                 body: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.body = body


@dataclass(frozen=True)
class WorkerEndpoint:
    account_id: str
    port: int
    token: str = ""
    base: str = "http://127.0.0.1"

    @property
    def url(self) -> str:
        return f"{self.base}:{int(self.port)}"


def endpoint_for(account_id: str) -> Optional[WorkerEndpoint]:
    """Resolve one account's live worker, or None when none is recorded."""
    account_id = str(account_id or "").strip()
    if not account_id:
        return None
    from accounts.supervisor import AccountSupervisor

    try:
        view = AccountSupervisor().runtime(account_id)
    except Exception as exc:  # noqa: BLE001 - do not route to another terminal
        # Observability only: keep the old prefix for callers/tests, but carry
        # the original failure so the generic message no longer hides it.
        raise WorkerError(
            f"worker lookup failed for account {account_id} "
            f"({type(exc).__name__}: {exc})") from exc
    if not view.get("known_connection"):
        return None

    port = view.get("port")
    pid = view.get("pid")
    if port is None and pid is None:
        return None

    status = str(view.get("status") or "").lower()
    if status not in ROUTABLE_STATUSES:
        raise WorkerError(
            f"worker for account {account_id} is not routable "
            f"(status={status or 'unknown'})")
    if pid is None:
        raise WorkerError(
            f"worker for account {account_id} has no recorded process id")
    if not port:
        raise WorkerError(
            f"worker for account {account_id} has no recorded port")
    if view.get("process_alive") is False:
        raise WorkerError(
            f"worker for account {account_id} is not running (pid={pid})")
    try:
        port = int(port)
    except (TypeError, ValueError) as exc:
        raise WorkerError(
            f"worker for account {account_id} has an invalid port") from exc
    if not 1 <= port <= 65535:
        raise WorkerError(
            f"worker for account {account_id} has an invalid port")
    return WorkerEndpoint(account_id=account_id, port=port,
                          token=worker_token(account_id))


class WorkerClient:
    """A thin JSON client. No retries: order idempotency lives in the worker."""

    def __init__(self, endpoint: WorkerEndpoint, *, timeout: float = 5.0,
                 connect_timeout: float = WORKER_CONNECT_TIMEOUT_S,
                 opener: Optional[Callable[..., Any]] = None) -> None:
        self.endpoint = endpoint
        self.timeout = float(timeout)
        self.connect_timeout = float(connect_timeout)
        # An injected opener is a test transport (single-timeout
        # contract: timeout=read_timeout). None means the default
        # transport, which splits connect and read timeouts.
        self._opener = opener

    def _request(self, method: str, path: str,
                 body: Optional[Dict[str, Any]] = None, *,
                 timeout: Optional[float] = None) -> Dict[str, Any]:
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if self.endpoint.token:
            headers["Authorization"] = f"Bearer {self.endpoint.token}"
        req = urllib.request.Request(self.endpoint.url + path, data=data,
                                     headers=headers, method=method)
        # The read timeout is the per-call budget (floors included),
        # capped so no call can occupy a backend thread past a minute.
        read_timeout = self.timeout if timeout is None else timeout
        read_timeout = min(float(read_timeout), WORKER_MAX_READ_TIMEOUT_S)
        try:
            status, raw = self._exchange(req, read_timeout=read_timeout)
        except urllib.error.HTTPError as exc:
            # Injected-opener path: urllib raises for 4xx/5xx. Normalize
            # to the same (status, body) pair the default transport
            # returns, so the mapping below is the single error path.
            try:
                raw = exc.read() or b""
            except Exception:  # noqa: BLE001
                raw = b""
            status = int(exc.code)
        except (urllib.error.URLError, OSError,
                http.client.HTTPException) as exc:
            raise WorkerError(
                f"worker {self.endpoint.account_id} unreachable at "
                f"{self.endpoint.url}: {exc}") from None
        if status >= 400:
            detail = ""
            try:
                detail = raw.decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                pass
            parsed = None
            try:
                parsed = json.loads(detail) if detail else None
            except ValueError:
                parsed = detail or None
            # A 5xx with a structured body is the worker reporting a venue
            # outcome (terminal refused the fill, no money, market closed). That
            # is an answer, not a transport failure, so the executor can map it
            # to REJECTED. A 4xx is this caller's defect (bad frame, bad token)
            # and must raise: silently turning an auth failure into "rejected"
            # would hide a misconfigured rail.
            if status >= 500 and isinstance(parsed, dict) and "ok" in parsed:
                return parsed
            raise WorkerError(
                f"worker {self.endpoint.account_id} returned HTTP {status}"
                + (f": {parsed}" if parsed else ""),
                status=status, body=parsed) from None
        try:
            return json.loads(raw or b"{}")
        except ValueError:
            raise WorkerError(
                f"worker {self.endpoint.account_id} returned non-JSON") from None

    def _exchange(self, req: urllib.request.Request, *,
                  read_timeout: float) -> Tuple[int, bytes]:
        """One HTTP exchange: (status, raw body).

        The default transport splits the timeouts: the TCP connect
        uses ``connect_timeout`` (fail fast on a wedged worker) and
        the response read uses ``read_timeout``. An injected ``opener``
        keeps the old single-timeout contract (``timeout=read_timeout``)
        so transport fakes in tests keep working.
        """
        if self._opener is not None:
            with self._opener(req, timeout=read_timeout) as resp:
                return int(getattr(resp, "status", 200)), resp.read()
        parsed = urlparse(req.full_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        conn_cls = (http.client.HTTPSConnection
                    if parsed.scheme == "https"
                    else http.client.HTTPConnection)
        conn = conn_cls(host, port, timeout=self.connect_timeout)
        try:
            conn.request(req.get_method(), path, body=req.data,
                         headers=dict(req.header_items()))
            # The connect above ran under connect_timeout; the read gets
            # the (longer) read budget from here on.
            if conn.sock is not None:
                conn.sock.settimeout(read_timeout)
            resp = conn.getresponse()
            return int(resp.status), resp.read()
        finally:
            conn.close()

    def health(self) -> Dict[str, Any]:
        return self._request("GET", "/worker/health")

    def positions(self) -> Dict[str, Any]:
        return self._request("GET", "/worker/positions")

    def history(self, days: int = 7) -> Dict[str, Any]:
        query = urlencode({"days": int(days)})
        return self._request(
            "GET", f"/worker/history?{query}",
            timeout=max(self.timeout, 60.0))

    def account(self) -> Dict[str, Any]:
        return self._request("GET", "/worker/account")

    def candles(self, symbol: str, timeframe: str = "M15",
                count: int = 300) -> Dict[str, Any]:
        query = urlencode({"symbol": symbol, "timeframe": timeframe,
                           "count": int(count)})
        return self._request("GET", f"/worker/candles?{query}")

    def quotes(self, symbols: list) -> Dict[str, Any]:
        query = urlencode({"symbols": ",".join(symbols)})
        return self._request("GET", f"/worker/quotes?{query}")

    def place_order(self, frame: Dict[str, Any]) -> Dict[str, Any]:
        # An order send is not a read: the worker holds its orders lock
        # while the terminal answers, and on a loaded host a fill can take
        # far longer than the 5 s read default (2026-11-23: a fill landed
        # ~19 s after the frame was sent). Timing the order call out early
        # makes a slow fill look like a lost worker, so the order call gets
        # the same floor treatment as history().
        return self._request("POST", "/worker/order", frame,
                             timeout=max(self.timeout, 30.0))

    def modify_position(self, position_id: str, *,
                        new_sl: Optional[float] = None,
                        new_tp: Optional[float] = None) -> Dict[str, Any]:
        return self._request("POST", "/worker/position/modify", {
            "position_id": str(position_id),
            "new_sl": new_sl,
            "new_tp": new_tp,
        })

    def close_position(self, position_id: str) -> Dict[str, Any]:
        return self._request("POST", "/worker/position/close", {
            "position_id": str(position_id),
        })

    def close_partial(self, position_id: str, volume: float,
                      condition_price: Optional[float] = None,
                      condition_source: str = "") -> Dict[str, Any]:
        # condition_* is measurement-only (manager ladder tp2 level
        # for the P2 decision stamp); it never sizes or prices.
        return self._request("POST", "/worker/position/partial", {
            "position_id": str(position_id),
            "volume": float(volume),
            "condition_price": condition_price,
            "condition_source": str(condition_source or ""),
        })

    def engine_status(self) -> Dict[str, Any]:
        """The worker-hosted engine's readiness (GET /worker/engine).

        A status read re-validates the launch gate inside the worker
        (authorization, account proof, launch checks), so it gets a
        longer floor than a start rather than the 5 s read default:
        the slowest observed warm reads are ~42 s, and the first reads
        after a worker restart and reads on a running-engine worker
        can exceed 30 s. Timing one out early makes a slow-but-healthy
        worker look unreachable -- which refuses the auto-start and
        exhausts the Host's restart budget.
        """
        return self._request("GET", "/worker/engine",
                             timeout=max(self.timeout, 60.0))

    def engine_start(self, interval: float = 30.0) -> Dict[str, Any]:
        """Start the worker-hosted engine (POST /worker/engine/start).

        A start re-validates the whole launch gate inside the worker
        (authorization, account proof, launch checks), so it gets the
        same long floor as an order send rather than the 5 s read
        default.
        """
        return self._request("POST", "/worker/engine/start",
                             {"interval": float(interval)},
                             timeout=max(self.timeout, 30.0))

    def engine_stop(self, reason: str = "",
                    caller: str = "") -> Dict[str, Any]:
        """Stop the worker-hosted engine (POST /worker/engine/stop)."""
        return self._request("POST", "/worker/engine/stop", {
            "reason": str(reason or ""),
            "caller": str(caller or ""),
        })
