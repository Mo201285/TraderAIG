"""One MT5 account's terminal host, on its own port (Phase F5b).

Why a process and not a thread
==============================

`MetaTrader5.initialize()` binds the **process** to one terminal and one login.
`execution/mt5_adapter.py` reads a single `settings.mt5` for exactly this reason:
there is no way for two accounts to share one interpreter. Serving several MT5
accounts therefore means one process per account, each attaching its own
terminal, each on its own port. `accounts/supervisor.py` (F5a) plans and records
those processes; this is the thing it launches.

What this worker is *not*
=========================

It is **not** a second canonical state. `operations/live_engine.py` records why a
standalone `scripts/paper_engine.py` was deleted: a separate process means a
separate `MarketPlane`, a separate `state` and a separate opportunity board, so
every fill it made was invisible to `/system/health` and the dashboard -- the
"two canonical states" outcome rule 28.1 forbids.

So this worker deliberately does NOT import the API app, does NOT build a market
plane or an opportunity board, and does NOT decide anything about a trade. It
holds exactly one thing the main process cannot hold for several accounts at
once: a bound MT5 terminal session. It exposes a minimal surface so the main
process (or an operator) can ask the account "are you attached?", "run one
reconciliation pass", "what is open?", "give me your candles/ticks" and "send
this already-approved order". The market routes are the account's own terminal
read out loud -- the main process still owns the plane, the analysis and the
decision.

The order route is execution-only, not authority: it accepts a candidate frame
that the caller has already had approved by the Risk Governor, requires the
worker bearer token when one is configured, and is idempotent by candidate id so
a retried request cannot double-fill. It never sizes, vetoes or invents a trade,
and it never writes canonical state -- the main process does that from the
returned position. The Risk Governor remains the only trade authority
(`operations/live_engine.py`).

Exit codes:
  0  clean shutdown (Ctrl-C / a stop signal)
  1  the terminal could not be attached (bad credentials, no terminal)
  2  bad arguments
"""
from __future__ import annotations

import argparse
import inspect
import json
import logging
import math
import os
import pathlib
import signal
import sys
import threading
import time
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, Optional
from urllib.parse import parse_qs, urlparse

# Put the project root on sys.path before any project import, and resolve it from
# this file's own location: a scheduled task or a detached launcher can run with
# any working directory, and a relative root would make the log path and the
# imports depend on that CWD instead of on where the script actually lives.
_root = pathlib.Path(__file__).resolve().parents[1]
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

from accounts import worker_lifecycle  # noqa: E402 - observability sidecar only


logger = logging.getLogger(__name__)


#: The account whose credentials this worker should attach. Set by the
#: supervisor as an env var so the argv stays free of anything account-specific
#: beyond the port -- argv shows up in process listings and `tasklist` output.
ACCOUNT_ID_ENV = "TRADERAIG_ACCOUNT_ID"
ACCOUNT_PORT_ENV = "TRADERAIG_ACCOUNT_PORT"

#: How long a cached venue window may serve before a background refresh
# is triggered (serve-stale-while-revalidate). The lab autogen -- the
# only production caller of /worker/candles -- accepts a last bar up to
# 2h old (crypto) or 7d old (forex/metal), so 5 minutes is far inside
# its freshness bound while keeping terminal round-trips rare.
VENUE_CANDLE_TTL_S = 300.0

#: Delay a warming caller is asked to wait before retrying /candles.
VENUE_CANDLE_WARMING_RETRY_AFTER_S = 5


def apply_account_env(account_id: str) -> Dict[str, str]:
    """Populate MT5_* from the account's vault credentials when they are unset.

    The supervisor (F5a) already resolves the account's `(login, password,
    server)` and passes them in the child environment, so in the normal launch
    path this finds them already present and changes nothing. It exists for the
    worker to be *runnable on its own* (an operator debugging one account by
    hand), where only `TRADERAIG_ACCOUNT_ID` is set and the credentials still
    have to come from the vault.

    Returns the keys it set, never their values -- a caller must not log a
    password, and a return of the whole map would invite exactly that.

    MUST run before `core.config` is imported: settings is a frozen singleton
    built at import time, so a var set afterwards is a var the adapter never
    sees.
    """
    set_keys: list[str] = []
    if not account_id:
        return {"set": set_keys}
    # Only fill what is missing, so an explicit env from the supervisor wins and
    # this is a no-op in the normal path.
    if all(os.getenv(k) for k in ("MT5_LOGIN", "MT5_PASSWORD", "MT5_SERVER")):
        return {"set": set_keys}

    from accounts.registry import AccountRegistry, CredentialService

    account = AccountRegistry().by_id(account_id)
    if account is None:
        raise SystemExit(f"no account {account_id!r} in the registry")
    venue = str(account.get("venue") or "").strip().lower()
    if venue != "mt5":
        raise SystemExit(
            f"account {account_id!r} is {venue!r}; this worker hosts MT5 only")

    values = CredentialService().resolve_for_account(venue, account_id)
    mapping = {"login": "MT5_LOGIN", "password": "MT5_PASSWORD",
               "server": "MT5_SERVER"}
    for field, env_name in mapping.items():
        if not os.getenv(env_name) and values.get(field):
            os.environ[env_name] = str(values[field])
            set_keys.append(env_name)
    return {"set": set_keys}


def _number(value: Any, name: str, *, required: bool = False,
            minimum: float = 0.0, exclusive: bool = False) -> float:
    """Parse one numeric field, refusing NaN/inf and out-of-range values.

    A frame is a transport contract, not a policy: the values must be usable by
    the terminal, and nothing here decides whether they are *good*.
    """
    if value is None or value == "":
        if required:
            raise ValueError(f"{name} is required")
        return 0.0
    try:
        num = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number") from None
    if not math.isfinite(num):
        raise ValueError(f"{name} must be finite")
    if exclusive and num <= minimum:
        raise ValueError(f"{name} must be > {minimum}")
    if not exclusive and num < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return num


def _validate_order_frame(payload: Any, account_id: str) -> Dict[str, Any]:
    """Normalise an order frame, or raise ValueError with the first defect."""
    if not isinstance(payload, dict):
        raise ValueError("order frame must be a JSON object")

    frame_account = str(payload.get("account_id") or "").strip()
    if frame_account and account_id and frame_account != account_id:
        raise ValueError(
            f"account_id {frame_account!r} does not match this worker's "
            f"account {account_id!r}")

    candidate_id = str(payload.get("candidate_id") or "").strip()
    if not candidate_id:
        raise ValueError("candidate_id is required: it is the idempotency key")

    symbol = str(payload.get("symbol") or "").strip().upper()
    if not symbol:
        raise ValueError("symbol is required")

    direction = str(payload.get("direction") or "").strip().lower()
    if direction not in ("long", "short"):
        raise ValueError("direction must be 'long' or 'short'")

    volume = _number(payload.get("volume"), "volume", required=True,
                     minimum=0.0, exclusive=True)
    stop_loss = _number(payload.get("stop_loss"), "stop_loss")
    take_profit = _number(payload.get("take_profit"), "take_profit")
    entry = _number(payload.get("entry"), "entry")

    priority = payload.get("priority", 0)
    try:
        priority = int(priority)
    except (TypeError, ValueError):
        raise ValueError("priority must be an integer") from None

    return {
        "candidate_id": candidate_id,
        "thesis_id": str(payload.get("thesis_id") or candidate_id),
        "symbol": symbol,
        "direction": direction,
        "volume": volume,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "entry": entry,
        "risk_reward": _number(payload.get("risk_reward"), "risk_reward"),
        "confidence": _number(payload.get("confidence"), "confidence"),
        "priority": priority,
        "strategy_id": (str(payload.get("strategy_id")).strip()
                        if payload.get("strategy_id") else None),
    }


def signal_source_from_entry(entry: Any) -> str:
    """The signal source for one managed entry; default cloud, fail closed.

    The entry's ``signal_source`` is 'cloud' (today's behaviour) unless
    it is explicitly 'venue', which pins the account's engine windows to
    the terminal's bars (step 6). Anything else is a misconfiguration and
    raises instead of silently choosing a source. The live cutover is a
    governance decision, recorded in competitions.json, never a default.
    """
    raw = (entry or {}).get("signal_source")
    if raw is None or str(raw).strip() == "":
        return "cloud"
    value = str(raw).strip().lower()
    if value not in ("cloud", "venue"):
        raise ValueError(
            "account_worker: signal_source must be 'cloud' or 'venue', "
            f"got {raw!r}")
    return value


class WorkerState:
    """The one fact this worker holds: a bound terminal for one account.

    Kept as an object rather than module globals so the HTTP handler can be
    constructed against it in a test without importing the real adapter.
    """

    def __init__(self, account_id: str, *, host: str = "127.0.0.1") -> None:
        self.account_id = account_id
        self.host = host
        self.started_at = time.time()
        self.cycles = 0
        self.last_cycle_at: Optional[float] = None
        self.last_error: Optional[str] = None
        self._adapter: Any = None
        self._stop = threading.Event()
        self._sync_lock = threading.Lock()
        # Idempotency book: candidate_id -> the successful result. A duplicate
        # request returns the same ticket instead of sending a second order.
        # Failures are NOT recorded, so a genuine retry after a rejected send is
        # still allowed.
        self._orders: Dict[str, Dict[str, Any]] = {}
        self._orders_lock = threading.Lock()
        self.orders = 0
        self.last_order_at: Optional[float] = None
        # The hosted live engine (Phase 3, per-account engine start).
        # Built lazily on the first engine request, never at worker
        # startup: a build failure must not kill the worker, whose
        # primary job is serving the terminal.
        self._engine: Any = None
        # Venue candle cache (2026-12-06 backend-thread-starvation
        # fix): /worker/candles serves the terminal's own bars from
        # here, never from a live MT5 fetch on the request thread. A
        # 60 s MT5 IPC stall used to wedge the request thread -- and,
        # through the backend's WorkerClient probe, a uvicorn thread
        # -- for the full stall. The cache is venue-only, fed by
        # adapter.fetch_candles in a background thread; it is NOT the
        # engine's market plane (whose BTCUSD window is cloud-owned,
        # so serving it here would silently feed cloud bars into the
        # retest's venue leg, and which holds no M1 bars and no bars
        # for symbols outside the engine's scope).
        # key (symbol, timeframe) -> {"rows", "fetched_at",
        # "requested", "limited"}.
        self._venue_candles: Dict[Any, Dict[str, Any]] = {}
        self._venue_candle_lock = threading.Lock()
        self._venue_candle_refreshing = set()

    def attach(self, adapter: Any) -> bool:
        """Record the adapter and connect it. False on an attach failure."""
        self._adapter = adapter
        if hasattr(adapter, "_account_scope_id"):
            adapter._account_scope_id = self.account_id
        ok = bool(adapter.connect())
        if not ok:
            self.last_error = getattr(adapter, "_last_error", None) or \
                "MT5 terminal could not be attached"
        return ok

    def sync(self, symbols: Optional[list] = None) -> Dict[str, Any]:
        """One reconciliation pass through the adapter. Counts, never trades."""
        if self._adapter is None:
            return {"ok": False, "error": "no terminal attached"}
        try:
            with self._sync_lock:
                stats = self._adapter.run_sync_cycle(symbols)
        except Exception as exc:  # noqa: BLE001 - reported, not swallowed
            self.last_error = str(exc)
            return {"ok": False, "error": str(exc)}
        self.cycles += 1
        self.last_cycle_at = time.time()
        # A quarantined cycle ingested nothing because the terminal
        # session is not this account's: report it as the failure it
        # is (health last_error + not-ok), never as a clean sync.
        if isinstance(stats, dict) and str(
                stats.get("identity_gate") or "").startswith("quarantined"):
            self.last_error = str(
                stats.get("last_error")
                or getattr(self._adapter, "_last_error", None)
                or "MT5_IDENTITY_QUARANTINE")
            return {"ok": False, "error": self.last_error,
                    "cycles": self.cycles, "stats": stats}
        self.last_error = None
        return {"ok": True, "cycles": self.cycles, "stats": stats}

    def health(self) -> Dict[str, Any]:
        adapter = self._adapter
        return {
            "ok": True,
            "role": "mt5_account_worker",
            "account_id": self.account_id,
            "host": self.host,
            "uptime_s": round(time.time() - self.started_at, 1),
            "attached": bool(adapter is not None and getattr(
                adapter, "connected", False)),
            "attach_mode": getattr(adapter, "attach_mode", None),
            "cycles": self.cycles,
            "last_cycle_at": self.last_cycle_at,
            "orders": self.orders,
            "last_order_at": self.last_order_at,
            "last_error": self.last_error,
            # The same explicit non-claim the rest of the account surface makes.
            "is_authorisation": False,
            "trade_authority": "risk/governor.py",
        }

    def positions(self) -> Dict[str, Any]:
        """The account's open positions, straight from its own terminal.

        This is a read of the venue, not of the main process's canonical store:
        the caller mirrors the result and owns reconciliation. `sync_positions`
        also publishes into this process's state, which is scoped to this one
        account and is never served as canonical truth.
        """
        if self._adapter is None:
            return {"ok": False, "error": "no terminal attached"}
        try:
            rows = self._adapter.sync_positions()
        except Exception as exc:  # noqa: BLE001 - reported, not swallowed
            self.last_error = str(exc)
            return {"ok": False, "error": str(exc)}
        return {
            "ok": True,
            "account_id": self.account_id,
            "positions": [p.as_dict() for p in rows],
        }

    def history(self, days: Any = 7) -> Dict[str, Any]:
        if self._adapter is None or not getattr(self._adapter, "connected", False):
            return {"ok": False, "status": 503, "error": "no terminal attached"}
        try:
            days = int(days)
        except (TypeError, ValueError):
            return {"ok": False, "status": 400, "error": "days must be an integer"}
        if not 1 <= days <= 10000:
            return {"ok": False, "status": 400,
                    "error": "days must be between 1 and 10000"}
        try:
            with self._sync_lock:
                self._adapter.sync_history(days=days)
                error = getattr(self._adapter, "_last_error", None)
                if error:
                    raise RuntimeError(str(error))
                from learning.experience import ledger

                cutoff = time.time() - days * 86400 - 4 * 3600
                records = [
                    {**record.as_dict(), "metadata": dict(record.metadata)}
                    for record in ledger.all()
                    if record.timestamp >= cutoff
                    and record.metadata.get("account_id") == self.account_id
                ]
        except Exception as exc:  # noqa: BLE001 - reported to the requesting desk
            self.last_error = str(exc)
            return {"ok": False, "status": 503, "error": str(exc)}
        records.sort(key=lambda row: row["timestamp"])
        self.last_error = None
        return {
            "ok": True,
            "account_id": self.account_id,
            "days": days,
            "count": len(records),
            "records": records,
            "is_authorisation": False,
        }

    def account(self) -> Dict[str, Any]:
        if self._adapter is None or not getattr(self._adapter, "connected", False):
            return {"ok": False, "error": "no terminal attached"}
        try:
            account = self._adapter.sync_account()
            status = self._adapter.status()
        except Exception as exc:  # noqa: BLE001 - reported, not swallowed
            self.last_error = str(exc)
            return {"ok": False, "error": str(exc)}
        if account is None:
            detail = str(status.get("last_error") or "account sync failed")
            self.last_error = detail
            return {"ok": False, "error": detail}
        # The session identity this terminal is actually bound to, in the
        # shape the saved-consent check verifies. The worker owns the
        # session, so it is the only process that can report this truth;
        # the backend's launch gate consumes it from here.
        live_identity = getattr(self._adapter, "live_identity", None)
        identity = live_identity() if callable(live_identity) else None
        return {
            "ok": True,
            "account_id": self.account_id,
            "account": account.as_dict(),
            "trade_allowed": status.get("trade_allowed"),
            "identity": identity,
        }

    def modify_position(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        adapter = self._adapter
        if adapter is None or not getattr(adapter, "connected", False):
            return {"ok": False, "status": 503, "error": "no terminal attached"}
        position_id = str(payload.get("position_id") or "").strip()
        if not position_id:
            return {"ok": False, "status": 400, "error": "position_id is required"}
        if payload.get("new_sl") is None and payload.get("new_tp") is None:
            return {"ok": False, "status": 400,
                    "error": "new_sl or new_tp is required"}
        try:
            new_sl = (_number(payload["new_sl"], "new_sl")
                      if payload.get("new_sl") is not None else None)
            new_tp = (_number(payload["new_tp"], "new_tp")
                      if payload.get("new_tp") is not None else None)
            adapter.sync_positions()
            ok = bool(adapter.modify_position(position_id, new_sl, new_tp))
        except Exception as exc:  # noqa: BLE001 - reported, not swallowed
            self.last_error = str(exc)
            return {"ok": False, "status": 502, "error": str(exc)}
        if not ok:
            detail = str((adapter.status() or {}).get("last_error")
                         or "position modification was refused")
            self.last_error = detail
            return {"ok": False, "status": 502, "error": detail}
        self.last_error = None
        return {"ok": True, "account_id": self.account_id,
                "position_id": position_id}

    def close_position(self, position_id: str) -> Dict[str, Any]:
        adapter = self._adapter
        if adapter is None or not getattr(adapter, "connected", False):
            return {"ok": False, "status": 503, "error": "no terminal attached"}
        position_id = str(position_id or "").strip()
        if not position_id:
            return {"ok": False, "status": 400, "error": "position_id is required"}
        try:
            adapter.sync_positions()
            ok = bool(adapter.close_position(position_id))
        except Exception as exc:  # noqa: BLE001 - reported, not swallowed
            self.last_error = str(exc)
            return {"ok": False, "status": 502, "error": str(exc)}
        if not ok:
            detail = str((adapter.status() or {}).get("last_error")
                         or "position close was refused")
            self.last_error = detail
            return {"ok": False, "status": 502, "error": detail}
        self.last_error = None
        return {"ok": True, "account_id": self.account_id,
                "position_id": position_id}

    def close_partial(self, position_id: str, volume: Any,
                      condition_price: Any = None,
                      condition_source: Any = "") -> Dict[str, Any]:
        adapter = self._adapter
        if adapter is None or not getattr(adapter, "connected", False):
            return {"ok": False, "status": 503, "error": "no terminal attached"}
        position_id = str(position_id or "").strip()
        if not position_id:
            return {"ok": False, "status": 400, "error": "position_id is required"}
        try:
            volume = _number(volume, "volume", required=True,
                             minimum=0.0, exclusive=True)
            # Measurement-only manager condition (ladder tp2): a
            # malformed value degrades to unmeasurable, never to a
            # refused close.
            try:
                condition = _number(
                    condition_price, "condition_price",
                    minimum=0.0, exclusive=True) or None
            except (TypeError, ValueError):
                condition = None
            adapter.sync_positions()
            # Measurement kwargs only where the adapter accepts
            # them; a legacy adapter closes exactly as before.
            try:
                params = inspect.signature(
                    adapter.close_partial).parameters
            except (TypeError, ValueError):
                params = {}
            if "condition_price" in params or any(
                    p.kind is inspect.Parameter.VAR_KEYWORD
                    for p in params.values()):
                ok = bool(adapter.close_partial(
                    position_id, volume, condition_price=condition,
                    condition_source=str(condition_source or "")[:128]))
            else:
                ok = bool(adapter.close_partial(position_id, volume))
        except (TypeError, ValueError) as exc:
            return {"ok": False, "status": 400, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001 - reported, not swallowed
            self.last_error = str(exc)
            return {"ok": False, "status": 502, "error": str(exc)}
        if not ok:
            detail = str((adapter.status() or {}).get("last_error")
                         or "partial close was refused")
            self.last_error = detail
            return {"ok": False, "status": 502, "error": detail}
        self.last_error = None
        return {"ok": True, "account_id": self.account_id,
                "position_id": position_id, "volume": volume}

    def candles(self, symbol: str, timeframe: str = "M15",
                count: int = 300) -> Dict[str, Any]:
        """This account's own candle window, served from the venue cache.

        The worker fetches from its terminal in a background thread; it
        does not interpret or decide. An empty window is reported as
        such, with the adapter's last error when it has one, rather
        than fabricated bars.

        Cache contract (2026-12-06 thread-starvation fix): the request
        thread NEVER calls the terminal. A cold key returns 503
        ``warming`` and triggers one background refresh; a warm key
        serves the cached bars with ``served_from: "mt5-cache"``,
        ``cache_age_s`` and ``stale`` markers. A key whose terminal
        genuinely holds fewer bars than requested is reported as
        ``only N bars available`` (no retry loop: history only grows,
        and the next TTL refresh re-measures it).
        """
        if self._adapter is None:
            return {"ok": False, "error": "no terminal attached"}
        symbol = str(symbol or "").strip().upper()
        if not symbol:
            return {"ok": False, "status": 400, "error": "symbol is required"}
        try:
            count = int(count)
        except (TypeError, ValueError):
            return {"ok": False, "status": 400, "error": "count must be an integer"}
        if not 1 <= count <= 5000:
            return {"ok": False, "status": 400,
                    "error": "count must be between 1 and 5000"}
        now = time.time()
        key = self._venue_candle_key(symbol, timeframe)
        with self._venue_candle_lock:
            entry = self._venue_candles.get(key)
        if entry is not None:
            rows = list(entry.get("rows") or [])
            fetched_at = float(entry.get("fetched_at") or 0.0)
            age = max(0.0, now - fetched_at)
            stale = age >= VENUE_CANDLE_TTL_S
            if len(rows) >= count:
                if stale:
                    self._trigger_candle_refresh(
                        symbol, timeframe,
                        max(count, int(entry.get("requested") or count)))
                return {
                    "ok": True,
                    "account_id": self.account_id,
                    "symbol": symbol,
                    "timeframe": str(rows[0].timeframe or timeframe),
                    "candles": [asdict(c) for c in rows[-count:]],
                    "served_from": "mt5-cache",
                    "fetched_at": fetched_at,
                    "cache_age_s": round(age, 1),
                    "stale": stale,
                }
            if entry.get("limited"):
                return {"ok": False, "status": 503,
                        "error": (f"only {len(rows)} bars available for "
                                  f"{symbol} {timeframe}"),
                        "available": len(rows),
                        "served_from": "mt5-cache"}
        self._trigger_candle_refresh(
            symbol, timeframe,
            max(count, int((entry or {}).get("requested") or count)))
        return {"ok": False, "status": 503,
                "error": f"candles warming for {symbol} {timeframe}",
                "warming": True,
                "retry_after_s": VENUE_CANDLE_WARMING_RETRY_AFTER_S,
                "served_from": "mt5-cache"}

    @staticmethod
    def _venue_candle_key(symbol: str, timeframe: str):
        return (str(symbol).strip().upper(), str(timeframe).strip())

    def refresh_candles(self, symbol: str, timeframe: str,
                        count: int) -> bool:
        """Fetch one venue window into the cache (background thread).

        Synchronous by design: the background refresh calls this, and
        so do tests that need a warm cache without racing a thread. A
        failed fetch keeps the previous entry (serve stale, never
        poison the cache with an empty window); True means rows were
        stored. The fetch count is the largest count ever requested
        for the key, so a window only ever grows.
        """
        adapter = self._adapter
        if adapter is None:
            return False
        symbol = str(symbol or "").strip().upper()
        timeframe = str(timeframe or "M15").strip()
        try:
            count = int(count)
        except (TypeError, ValueError):
            return False
        try:
            rows = adapter.fetch_candles(symbol, timeframe, count)
        except Exception as exc:  # noqa: BLE001 - a dead feed is not a crash
            self.last_error = str(exc)
            return False
        rows = list(rows or [])
        if not rows:
            self.last_error = getattr(adapter, "_last_error", None) or \
                f"no candles for {symbol} {timeframe}"
            return False
        key = self._venue_candle_key(symbol, timeframe)
        with self._venue_candle_lock:
            entry = self._venue_candles.get(key) or {}
            entry.update({
                "rows": rows,
                "fetched_at": time.time(),
                "requested": max(count, int(entry.get("requested") or 0)),
                "limited": len(rows) < count,
            })
            self._venue_candles[key] = entry
        self.last_error = None
        return True

    def _trigger_candle_refresh(self, symbol: str, timeframe: str,
                                count: int) -> None:
        """Start one background refresh for a key, unless one runs.

        Single-flight per key: concurrent requests for a cold key
        share one fetch instead of hammering the terminal. The thread
        is a daemon, so it can never block worker shutdown; a stalled
        MT5 IPC call strands only this thread, never a request thread.
        """
        key = self._venue_candle_key(symbol, timeframe)
        with self._venue_candle_lock:
            if key in self._venue_candle_refreshing:
                return
            self._venue_candle_refreshing.add(key)

        def _run() -> None:
            try:
                self.refresh_candles(symbol, timeframe, count)
            finally:
                with self._venue_candle_lock:
                    self._venue_candle_refreshing.discard(key)

        threading.Thread(target=_run, name="worker-candle-refresh",
                         daemon=True).start()

    def quotes(self, symbols: list) -> Dict[str, Any]:
        """Current ticks for this account's terminal, one row per symbol.

        Only market fields are returned: `MarketState.regime` is an analyzed
        object owned by the decision plane, not a tick, and serialising it would
        smuggle a second analysis surface into the rail.
        """
        if self._adapter is None:
            return {"ok": False, "error": "no terminal attached"}
        wanted = [str(s).strip().upper() for s in symbols if str(s).strip()]
        wanted = list(dict.fromkeys(wanted))
        if not wanted:
            return {"ok": False, "status": 400, "error": "symbols is required"}
        if len(wanted) > 50:
            return {"ok": False, "status": 400,
                    "error": "at most 50 symbols per request"}
        fields = ("symbol", "bid", "ask", "spread", "last_price",
                  "last_tick_time", "tick_size", "tick_value", "contract_size",
                  "volume_min", "volume_step", "volume_max")
        try:
            rows = self._adapter.sync_market_all(wanted)
        except Exception as exc:  # noqa: BLE001 - reported, not swallowed
            self.last_error = str(exc)
            return {"ok": False, "error": str(exc)}
        if not rows:
            return {"ok": False,
                    "error": getattr(self._adapter, "_last_error", None)
                    or "no quotes available"}
        return {
            "ok": True,
            "account_id": self.account_id,
            "quotes": [{k: getattr(m, k, None) for k in fields} for m in rows],
        }

    def place(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Execute one pre-approved candidate on this account's terminal.

        The caller (the account's execution router) has already obtained a Risk
        Governor APPROVED decision; this object has no policy and cannot approve
        anything. The only gate here is the transport contract: a well-formed
        frame, the right account, an attached terminal, and idempotency by
        `candidate_id`.
        """
        adapter = self._adapter
        if adapter is None or not getattr(adapter, "connected", False):
            return {"ok": False, "status": 503,
                    "error": "no terminal attached", "duplicate": False}

        try:
            frame = _validate_order_frame(payload, self.account_id)
        except ValueError as exc:
            return {"ok": False, "status": 400, "error": str(exc),
                    "duplicate": False}

        candidate_id = frame["candidate_id"]
        with self._orders_lock:
            prior = self._orders.get(candidate_id)
            if prior is not None:
                return {**prior, "duplicate": True}

            from core.contracts import TradeDirection
            from decision.candidate import TradeCandidate
            from risk.governor import RiskDecisionKind

            candidate = TradeCandidate(
                candidate_id=candidate_id,
                thesis_id=frame["thesis_id"],
                symbol=frame["symbol"],
                direction=(TradeDirection.LONG if frame["direction"] == "long"
                           else TradeDirection.SHORT),
                entry=frame["entry"],
                stop_loss=frame["stop_loss"],
                take_profit=frame["take_profit"],
                size=frame["volume"],
                risk_reward=frame["risk_reward"],
                confidence=frame["confidence"],
                priority=frame["priority"],
                strategy_id=frame["strategy_id"],
            )
            # The canonical Truth Chain order_id travels in the frame
            # from the main process; the deterministic fallback is the
            # same id this worker persists below. Either way the
            # executor stamps key on it, never on candidate_id alone.
            order_id = str(payload.get("order_id") or "").strip() \
                or f"wk:{self.account_id}:{candidate_id}"
            pos = adapter.place_position(
                candidate, RiskDecisionKind.APPROVED, order_id=order_id)
            if pos is None:
                err = (adapter.status() or {}).get("last_error") or "order rejected"
                self.last_error = err
                try:
                    writer = getattr(
                        adapter, "_write_execution_telemetry", None)
                    if writer is not None:
                        writer(order_id)
                except Exception:  # noqa: BLE001 - measurement only
                    pass
                return {"ok": False, "status": 502, "error": err,
                        "duplicate": False}

            pos.account_id = self.account_id
            pos.order_id = order_id
            pos.venue = "mt5"
            pos.venue_position_ref = str(pos.position_id)
            if not getattr(pos, "strategy_id", None) and frame.get("strategy_id"):
                setattr(pos, "strategy_id", frame["strategy_id"])
            # Best-effort durable execution truth for worker-routed fills.
            # Lineage comes from the pre-approved frame (candidate/thesis/strategy/
            # account and, when provided, canonical order/risk decision ids). Never
            # invent risk_decision_id here.
            try:
                from types import SimpleNamespace
                from execution.trade_persistence import persist_order, persist_position
                now_ts = time.time()
                # Persist submitted_at as the stamped venue submit
                # when telemetry captured it; otherwise the fill-time
                # approximation this path has always used.
                submitted_ts = now_ts
                bundle = getattr(adapter, "_last_execution_stamps", None)
                if isinstance(bundle, dict) \
                        and bundle.get("order_id") == order_id \
                        and bundle.get("submit_time"):
                    try:
                        from datetime import datetime
                        submitted_ts = datetime.fromisoformat(
                            str(bundle["submit_time"]).replace(
                                "Z", "+00:00")).timestamp()
                    except ValueError:
                        submitted_ts = now_ts
                order = SimpleNamespace(
                    order_id=order_id,
                    account_id=self.account_id,
                    venue="mt5",
                    venue_order_ref=str(getattr(pos, "position_id", "") or ""),
                    symbol=frame["symbol"],
                    direction=(TradeDirection.LONG if frame["direction"] == "long"
                               else TradeDirection.SHORT),
                    order_type="market",
                    status="filled",
                    volume=frame["volume"],
                    price=frame.get("entry") or None,
                    filled_price=getattr(pos, "entry_price", None),
                    currency="USD",
                    commission=None,
                    candidate_id=candidate_id,
                    thesis_id=frame.get("thesis_id") or candidate_id,
                    strategy_id=frame.get("strategy_id") or "",
                    risk_decision_id=str(payload.get("risk_decision_id") or ""),
                    created_at=submitted_ts,
                    updated_at=now_ts,
                )
                persist_order(order, account_id=self.account_id, venue="mt5")
                setattr(pos, "order_id", order.order_id)
                persist_position(pos, account_id=self.account_id, venue="mt5")
            except Exception:  # noqa: BLE001
                pass
            try:
                writer = getattr(
                    adapter, "_write_execution_telemetry", None)
                if writer is not None:
                    writer(order_id)
            except Exception:  # noqa: BLE001 - measurement only
                pass

            result = {
                "ok": True,
                "status": 200,
                "duplicate": False,
                "account_id": self.account_id,
                "position": pos.as_dict(),
            }
            self._orders[candidate_id] = result
            self.orders += 1
            self.last_order_at = time.time()
            self.last_error = None
            return result

    def stop(self) -> None:
        self._stop.set()

    # -- hosted live engine (Phase 3, per-account engine start) --------
    #
    # The engine lives in THIS process because this process owns the
    # account's terminal session (one mt5.initialize() per process per
    # terminal). It shares the worker's already-connected adapter and
    # never disconnects it: stopping the engine must not kill the
    # terminal session this worker serves. The engine is built lazily
    # on the first engine request; a build failure is reported, never
    # fatal to the worker.

    def _ensure_engine(self) -> Any:
        """The account's engine, built on first use, or raise the reason."""
        if self._engine is not None:
            return self._engine
        from operations.managed_accounts import managed_account_entry

        entry = managed_account_entry(self.account_id)
        if entry is None:
            raise RuntimeError(
                f"no managed entry for account {self.account_id} "
                "in competitions.json")
        symbols = entry.get("symbols") or []
        if not symbols:
            raise RuntimeError(
                f"no symbols configured for account {self.account_id} "
                "in competitions.json; the engine scope is required")
        adapter = self._adapter
        if adapter is None or not getattr(adapter, "connected", False):
            raise RuntimeError("no terminal attached")
        from operations.engine_factory import build_engine_for_worker

        engine = build_engine_for_worker(
            self.account_id, adapter=adapter,
            login=entry["login"], server=entry["server"],
            symbols=list(symbols),
            reconciliation_evidence=_WorkerSyncEvidence(self),
            signal_source=signal_source_from_entry(entry))
        self._engine = engine
        # -- December bridge (recommendations system): subscribe this
        # worker to recommendation.issued so approved December
        # recommendations reach the cloud register. The bridge never
        # raises and never blocks the engine; a missing bridge env
        # only disables it with one log line.
        try:
            from operations.december_bridge import ensure_december_bridge

            ensure_december_bridge(self.account_id,
                                   login=entry.get("login"))
        except Exception:  # noqa: BLE001 -- the bridge is advisory
            logger.exception(
                "december bridge failed to start; continuing without it")
        return engine

    def engine_status(self) -> Dict[str, Any]:
        """This account's engine readiness, measured in this process.

        The backend proxies its GET /mt5/engine here for a managed
        account; the worker must never call the backend's readiness
        (which would proxy back to itself).
        """
        try:
            engine = self._ensure_engine()
        except Exception as exc:  # noqa: BLE001 - reported, not swallowed
            self.last_error = str(exc)
            return {"ok": False, "status": 503, "error": str(exc)}
        try:
            from operations.live_engine import (
                live_engine_readiness_for_engine,
            )

            readiness = live_engine_readiness_for_engine(
                engine, self.account_id)
        except Exception as exc:  # noqa: BLE001 - reported, not swallowed
            self.last_error = str(exc)
            return {"ok": False, "status": 503, "error": str(exc)}
        return {"ok": True, "account_id": self.account_id, **readiness}

    def engine_start(self, interval: Any = 30.0) -> Dict[str, Any]:
        """Start the hosted engine (full re-validation inside start())."""
        try:
            engine = self._ensure_engine()
        except Exception as exc:  # noqa: BLE001 - reported, not swallowed
            self.last_error = str(exc)
            return {"ok": False, "status": 503, "error": str(exc)}
        try:
            interval = float(interval)
        except (TypeError, ValueError):
            return {"ok": False, "status": 400,
                    "error": "interval must be a number"}
        if not 1.0 <= interval <= 3600.0:
            return {"ok": False, "status": 400,
                    "error": "interval must be between 1 and 3600 seconds"}
        started = bool(engine.start(interval))
        status = engine.status()
        if not started:
            return {"ok": False, "status": 409,
                    "error": "live engine refused to start",
                    "errors": status.get("errors") or [],
                    "engine_status": status}
        return {"ok": True, "started": True, "account_id": self.account_id,
                "engine_status": status}

    def engine_stop(self, reason: str = "", caller: str = ""
                    ) -> Dict[str, Any]:
        """Stop the hosted engine without disconnecting the terminal."""
        engine = self._engine
        if engine is None:
            return {"ok": True, "stopped": False,
                    "account_id": self.account_id,
                    "reason": "no engine built for this account"}
        was_running = bool(engine.status().get("running"))
        engine.stop(reason=reason or "operator stop via API",
                    caller=caller or "worker:engine_stop")
        return {"ok": True, "stopped": was_running,
                "account_id": self.account_id,
                "engine_status": engine.status()}

    def stop_engine(self) -> None:
        """Stop the hosted engine (if any) for worker shutdown."""
        engine = self._engine
        if engine is None:
            return
        try:
            engine.stop(reason="worker shutting down",
                        caller="worker:shutdown")
        except Exception as exc:  # noqa: BLE001 - shutdown must not fail
            self.last_error = str(exc)


class _WorkerSyncEvidence:
    """The worker's own reconciliation evidence for the launch gate.

    The sync loop is a reconciliation pass (its own docstring says
    so): each successful cycle reconciles the terminal session with
    the durable store. The gate's freshness check reads this, not the
    process-global reconciliation engine, which has no data in the
    worker process before a first start -- so without it the gate
    could never go green.
    """

    def __init__(self, state: "WorkerState") -> None:
        self._state = state

    def summary(self, recent: int = 1) -> Dict[str, Any]:
        return {
            "attempted": int(self._state.cycles),
            "last_ok": bool(self._state.cycles > 0
                            and self._state.last_error is None),
            "last_at": self._state.last_cycle_at,
        }


def build_handler(state: WorkerState, *, token: str = "",
                  shutdown: Optional[Callable[[], None]] = None) -> type:
    """A request handler bound to one `WorkerState`.

    Reads are health, open positions and a sync request. The one write is an
    order frame that the caller has already had approved; there is deliberately
    no account-write route, no sizing route and no policy route. An optional
    `token` (from `TRADERAIG_WORKER_TOKEN`) is checked as a bearer if set, so a
    worker on a shared host is not wide open; unset means loopback-only trust,
    which is the default because the supervisor launches it on 127.0.0.1.
    """

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:  # noqa: D401 - quiet by default
            return

        def _authorized(self) -> bool:
            if not token:
                return True
            header = self.headers.get("Authorization", "")
            return header == f"Bearer {token}"

        def _send(self, code: int, payload: Dict[str, Any]) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _drain_body(self) -> None:
            """Consume the request body before replying without reading it.

            Replying and then closing (HTTP/1.0) with body bytes still in
            the socket buffer makes Windows reset the connection, and the
            client can see ConnectionAbortedError instead of the reply
            (the flaky shutdown test, CI #485). Draining first -- bounded,
            so a bogus Content-Length cannot pin the handler -- lets the
            reply arrive cleanly. Routes that parse JSON already consume
            the body in `_read_json`; this is for the routes that do not.
            """
            try:
                remaining = int(self.headers.get("Content-Length", "0") or 0)
            except (TypeError, ValueError):
                return
            remaining = min(max(remaining, 0), 1024 * 1024)
            while remaining > 0:
                chunk = self.rfile.read(min(remaining, 65536))
                if not chunk:
                    break
                remaining -= len(chunk)

        def do_GET(self) -> None:  # noqa: N802 - http.server API
            if not self._authorized():
                return self._send(401, {"ok": False, "error": "unauthorized"})
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/")
            query = parse_qs(parsed.query)
            if path in ("/worker/health", "/health"):
                return self._send(200, state.health())
            if path in ("/worker/positions", "/positions"):
                result = state.positions()
                return self._send(200 if result.get("ok") else 503, result)
            if path in ("/worker/history", "/history"):
                result = state.history((query.get("days") or [7])[0])
                return self._send(int(result.get("status") or
                                      (200 if result.get("ok") else 503)), result)
            if path in ("/worker/account", "/account"):
                result = state.account()
                return self._send(200 if result.get("ok") else 503, result)
            if path in ("/worker/candles", "/candles"):
                result = state.candles(
                    (query.get("symbol") or [""])[0],
                    (query.get("timeframe") or ["M15"])[0],
                    (query.get("count") or [300])[0])
                return self._send(int(result.get("status") or
                                      (200 if result.get("ok") else 503)), result)
            if path in ("/worker/quotes", "/quotes"):
                raw = (query.get("symbols") or [""])[0]
                result = state.quotes([s for s in raw.split(",") if s.strip()])
                return self._send(int(result.get("status") or
                                      (200 if result.get("ok") else 503)), result)
            if path in ("/worker/engine", "/engine"):
                result = state.engine_status()
                # The code comes from ok, not from result["status"]: the
                # readiness payload carries its own "status" (the engine
                # status dict), which is not an HTTP code.
                return self._send(200 if result.get("ok") else 503, result)
            return self._send(404, {"ok": False, "error": "unknown route",
                                    "routes": ["/worker/health",
                                    "/worker/account",
                                               "/worker/positions",
                                               "/worker/history",
                                               "/worker/candles",
                                               "/worker/quotes",
                                               "/worker/engine",
                                               "/worker/order",
                                               "/worker/sync"]})

        def do_POST(self) -> None:  # noqa: N802 - http.server API
            if not self._authorized():
                self._drain_body()
                return self._send(401, {"ok": False, "error": "unauthorized"})
            path = self.path.rstrip("/")
            if path in ("/worker/shutdown", "/shutdown"):
                if shutdown is None:
                    self._drain_body()
                    return self._send(503, {
                        "ok": False, "error": "shutdown_unavailable"})
                # stop first: the client asserts on the stop event
                # after reading the 202, so sending first is a race.
                state.stop()
                self._drain_body()
                self._send(202, {
                    "ok": True,
                    "account_id": state.account_id,
                    "stopping": True,
                    "is_authorisation": False,
                })
                threading.Thread(
                    target=shutdown,
                    name="account-worker-shutdown",
                    daemon=True,
                ).start()
                return
            if path in ("/worker/order", "/order"):
                body = self._read_json()
                if body is None:
                    return
                result = state.place(body)
                return self._send(int(result.get("status") or 200), result)
            if path in ("/worker/position/modify", "/position/modify"):
                body = self._read_json()
                if body is None:
                    return
                result = state.modify_position(body)
                return self._send(int(result.get("status") or 200), result)
            if path in ("/worker/position/close", "/position/close"):
                body = self._read_json()
                if body is None:
                    return
                result = state.close_position(body.get("position_id"))
                return self._send(int(result.get("status") or 200), result)
            if path in ("/worker/position/partial", "/position/partial"):
                body = self._read_json()
                if body is None:
                    return
                result = state.close_partial(
                    body.get("position_id"), body.get("volume"),
                    body.get("condition_price"),
                    body.get("condition_source"))
                return self._send(int(result.get("status") or 200), result)
            if path in ("/worker/sync", "/sync"):
                body = self._read_json() or {}
                symbols = body.get("symbols") if isinstance(body, dict) else None
                result = state.sync(symbols)
                return self._send(200 if result.get("ok") else 503, result)
            if path in ("/worker/engine/start", "/engine/start"):
                body = self._read_json()
                if body is None:
                    return
                result = state.engine_start(body.get("interval", 30))
                return self._send(int(result.get("status") or 200), result)
            if path in ("/worker/engine/stop", "/engine/stop"):
                body = self._read_json()
                if body is None:
                    return
                result = state.engine_stop(str(body.get("reason") or ""),
                                           str(body.get("caller") or ""))
                return self._send(int(result.get("status") or 200), result)
            self._drain_body()
            return self._send(404, {"ok": False, "error": "unknown route",
                                    "routes": ["/worker/health",
                                               "/worker/positions",
                                               "/worker/shutdown",
                                               "/worker/order",
                                               "/worker/sync",
                                               "/worker/engine/start",
                                               "/worker/engine/stop"]})

        def _read_json(self) -> Optional[Dict[str, Any]]:
            length = int(self.headers.get("Content-Length", "0") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                body = json.loads(raw or b"{}")
            except ValueError:
                self._send(400, {"ok": False, "error": "body is not JSON"})
                return None
            if not isinstance(body, dict):
                self._send(400, {"ok": False, "error": "body must be a JSON object"})
                return None
            return body

    return _Handler


def _rehydrate_identity() -> int:
    """Load the identity mirror into this worker process (§55).

    The Risk Governor's challenge gate resolves the acting principal through
    `identity.principal_user_id()`, which reads the in-memory mirror. A worker
    is a fresh process, so that mirror is empty until rehydrated, and every
    candidate is vetoed `no_principal` even when a server principal is
    configured (§54). This is the same boot step `main.py` performs -- not a
    second authority, not a permission check, and not a client-supplied role.
    `identity.rehydrate()` already no-ops when persistence is disabled.
    """
    try:
        from governance.identity import identity

        restored = identity.rehydrate()
        print(f"account_worker: governance rehydrated: users={restored}",
              file=sys.stderr)
        return restored
    except Exception as exc:  # noqa: BLE001
        print(f"account_worker: identity rehydrate skipped: {exc}",
              file=sys.stderr)
        return 0


def run(*, port: int, account_id: str, symbols: Optional[list] = None,
        interval: float = 5.0, watch: bool = True) -> int:
    """Attach the terminal, serve health/sync, watch until stopped.

    `watch=True` runs a background reconciliation loop against the same adapter,
    which is what keeps a per-account terminal's state fresh for the main
    process to pull. It is the worker's own loop -- it does not write the
    canonical state, it just keeps the terminal warm and the venue data
    available on demand.
    """
    _rehydrate_identity()

    if account_id:
        # Fills MT5_LOGIN/PASSWORD/SERVER from the vault only when they are not
        # already in the environment; the normal supervisor launch passes them,
        # so this is a no-op there and a real resolution for a manual run.
        apply_account_env(account_id)

    # Import after the env is in place: `core.config.settings` is frozen at
    # import and the adapter reads it for the login/server/password.
    from execution.mt5_adapter import mt5_adapter

    state = WorkerState(account_id, host="127.0.0.1")
    if not state.attach(mt5_adapter):
        worker_lifecycle.record(account_id, "attach_failed",
                                error=str(state.last_error))
        print(f"account_worker: attach failed: {state.last_error}",
              file=sys.stderr)
        return 1

    if watch:
        def _loop() -> None:
            while not state._stop.is_set():
                state.sync(symbols)
                state._stop.wait(max(1.0, interval))

        threading.Thread(target=_loop, name="account-worker-watch",
                         daemon=True).start()

    token = os.getenv("TRADERAIG_WORKER_TOKEN", "")
    server_ref: Dict[str, ThreadingHTTPServer] = {}

    def _shutdown_server() -> None:
        server = server_ref.get("httpd")
        if server is not None:
            server.shutdown()

    handler = build_handler(state, token=token, shutdown=_shutdown_server)
    httpd = ThreadingHTTPServer(("127.0.0.1", int(port)), handler)
    httpd.daemon_threads = True
    server_ref["httpd"] = httpd

    def _shutdown(*_a: Any) -> None:
        # Observability only: a graceful signal exit used to be silent in the
        # worker log, indistinguishable from an external kill. The sidecar line
        # is written first because stderr from a detached process is not
        # reliably captured (see the silent-stop diagnosis in the acceptance
        # report); the sidecar is opened and closed per event.
        worker_lifecycle.record(account_id, "shutdown_signal", args=repr(_a))
        print(f"account_worker: shutdown signal received args={_a!r}",
              file=sys.stderr)
        state.stop()
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _shutdown)
        except (ValueError, OSError):  # pragma: no cover - platform dependent
            pass

    worker_lifecycle.record(account_id, "started", port=int(port),
                            watch=bool(watch),
                            attach_mode=str(getattr(mt5_adapter, 'attach_mode', None)))
    print(f"account_worker: hosting account {account_id!r} on "
          f"127.0.0.1:{port} (attach_mode={getattr(mt5_adapter, 'attach_mode', None)})")
    try:
        httpd.serve_forever()
    except BaseException as exc:  # noqa: BLE001 - log the cause, then re-raise
        worker_lifecycle.record(account_id, "loop_exception",
                                error_type=type(exc).__name__, error=str(exc))
        print(f"account_worker: serving loop exited via "
              f"{type(exc).__name__}: {exc}", file=sys.stderr)
        raise
    finally:
        worker_lifecycle.record(account_id, "loop_ended_cleanup")
        print("account_worker: serving loop ended; starting cleanup",
              file=sys.stderr)
        # The hosted engine first: its thread must end while the
        # session is still up, and its stop never disconnects the
        # adapter -- the disconnect below is what releases the
        # terminal at process exit.
        state.stop_engine()
        state.stop()
        try:
            mt5_adapter.disconnect()
        except Exception:  # noqa: BLE001
            pass
        httpd.server_close()
    return 0


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Host one MT5 account's terminal session on its own port.")
    parser.add_argument("--port", type=int,
                        default=int(os.getenv(ACCOUNT_PORT_ENV, "0") or "0"),
                        help="port to serve on (required)")
    parser.add_argument("--account-id", default=os.getenv(ACCOUNT_ID_ENV, ""),
                        help="the registry account this worker hosts")
    parser.add_argument("--symbols", default="",
                        help="comma-separated symbols to reconcile")
    parser.add_argument("--interval", type=float, default=5.0,
                        help="seconds between reconciliation passes")
    parser.add_argument("--no-watch", action="store_true",
                        help="do not run the background reconciliation loop")
    args = parser.parse_args(argv)

    if not args.port:
        print("account_worker: --port is required (or TRADERAIG_ACCOUNT_PORT)",
              file=sys.stderr)
        return 2
    symbols = [s.strip() for s in str(args.symbols).split(",") if s.strip()]
    try:
        rc = run(port=args.port, account_id=args.account_id,
                 symbols=symbols or None, interval=args.interval,
                 watch=not args.no_watch)
    except SystemExit as exc:
        worker_lifecycle.record(args.account_id, "exit", return_code=2,
                                cause=f"SystemExit: {exc}")
        print(f"account_worker: {exc}", file=sys.stderr)
        return 2
    except BaseException as exc:  # noqa: BLE001 - the final cause must survive
        worker_lifecycle.record(args.account_id, "exit", return_code=2,
                                cause=f"{type(exc).__name__}: {exc}")
        raise
    worker_lifecycle.record(args.account_id, "exit", return_code=rc)
    return rc


if __name__ == "__main__":  # pragma: no cover - entrypoint
    raise SystemExit(main())
