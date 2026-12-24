"""Real MetaTrader 5 adapter.

Connects to a live MT5 terminal through the official MetaTrader5
Python package, synchronizes canonical state, executes approved
trades, and feeds real history into the Experience Ledger.

Credentials come from settings (MT5_LOGIN / MT5_PASSWORD / MT5_SERVER).
With credentials present the adapter runs fully; without them it stays
in read-only observer mode and refuses to open positions.
"""
from __future__ import annotations

import os
import subprocess
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

from challenge.portfolio_risk import UNMEASURABLE_REASON_NO_TICK
from core.config import settings
from core.contracts import (
    Candle,
    OrderStatus,
    OrderType,
    TradeDirection,
)
from core.events import Event, EventType, bus
from core.logging import get_logger
from core.market_plane import canonical_symbol, canonical_timeframe, market_plane
from core.rejection import (RejectionClass, RejectionReason,
                            classify_venue_error)
from core.state import (
    AccountState,
    MarketState,
    OrderState,
    PositionState,
    state,
)
from decision.candidate import TradeCandidate
from execution import terminal_ownership
from governance.identity import RiskPolicy
from operations.trading_windows_shadow import (
    make_trading_windows_shadow_resolver,
    make_trading_windows_shadow_sink,
)
from risk.evaluation import EvaluationHaltStore
from risk.governor import (
    RiskDecision, RiskDecisionKind, RiskGovernor, live_stage_resolver)
from risk.veto_record import record_refusal


log = get_logger("execution.mt5")

_SYSTEM_MAGIC = 123456
_SYSTEM_COMMENT_PREFIX = "TraderAIG:"


def _mt5():
    """Lazy import: the MetaTrader5 package is Windows-only and heavy."""
    import MetaTrader5

    return MetaTrader5


def _shutdown_with_timeout(timeout: float = 3.0) -> None:
    """shutdown() can block while the terminal is processing; bound it."""
    t = threading.Thread(target=lambda: _mt5().shutdown(), daemon=True)
    t.start()
    t.join(timeout)


# MT5 timeframe -> seconds (for candle synthesis when needed)
_TF_SECONDS = {
    "M1": 60, "M5": 300, "M15": 900, "M30": 1800,
    "H1": 3600, "H4": 14400, "D1": 86400,
}


def _error_type_for(rejection: Optional[RejectionReason]):
    """Map a rejection class onto the learning ledger's error taxonomy."""
    from learning.experience import ErrorType

    if rejection is None:
        return ErrorType.UNKNOWN
    if rejection.rejection_class == RejectionClass.GOVERNANCE:
        return ErrorType.RISK_ERROR
    if rejection.rejection_class == RejectionClass.VENUE_SEND:
        return ErrorType.VENUE_REJECTION
    if rejection.rejection_class == RejectionClass.TRANSPORT:
        return ErrorType.OPERATIONAL_ERROR
    return ErrorType.UNKNOWN


class MT5Adapter:
    """Single facade over the live MT5 terminal.

    Two connection paths, in order of preference:
      1. Session attach: a running terminal (portable install on this
         machine) is adopted through its data directory, reusing the
         already-authorized demo account *(no password needed)*. First,
         because a credentials attempt with a stale vault password
         disconnects the terminal and destroys the saved session a
         later fallback would need.
      2. Explicit credentials (MT5_LOGIN / MT5_PASSWORD / MT5_SERVER),
         when the terminal holds no usable session.

    One adapter serves one account. By default (no arguments) it serves
    the configured account from ``settings.mt5`` -- the global singleton
    ``mt5_adapter``. Pass ``login`` / ``server`` / ``password`` /
    ``terminal_path`` / ``account_id`` to build an adapter for a different
    account (Option A, multi-engine): its own terminal, its own login and
    server, its own registry identity. The overrides are construction
    facts; a re-attach never changes them.
    """

    def __init__(self, login: Optional[int] = None,
                 server: Optional[str] = None,
                 password: Optional[str] = None,
                 terminal_path: Optional[str] = None,
                 account_id: Optional[str] = None) -> None:
        # Per-account overrides (Option A). None means "the configured
        # account": every property below falls back to settings.mt5, so
        # the no-argument adapter behaves exactly as before.
        self._login_override = login
        self._server_override = server
        self._password_override = password
        self._terminal_path_override = terminal_path
        self._account_id_override = (
            str(account_id).strip() if account_id else None)
        self._initialized = False
        self._last_error: str = ""
        # The last refusal, with its class. The pipeline needs to know
        # *who* refused (governance / venue / transport) so an execution
        # problem is never recorded as a broken idea.
        self._last_rejection: Optional[RejectionReason] = None
        self._last_execution_stamps: Optional[Dict[str, Any]] = None
        # Stamp bundles awaiting a terminal Truth Chain state (order
        # row persisted + entry deals ingested) before the telemetry
        # writer may store them. Bounded; measurement only.
        self._pending_execution_stamps: Dict[str, Dict[str, Any]] = {}
        self._connected_at: Optional[float] = None
        self._sync_stats: Dict[str, Any] = {}
        self._stop = threading.Event()
        self._watcher_active = False
        self._attach_mode = False
        self._last_durable_reconcile_at: float = 0.0
        self._recent_closed_ids: List[int] = []
        # Deal ids already replayed into the ledger. `sync_history` runs every
        # few seconds and the terminal returns the same closed deals each time;
        # the ledger is idempotent by record_id, but re-persisting every deal
        # on every cycle is pointless write pressure on the live database and
        # would keep the "experienced" stat climbing without new trades.
        self._seen_deals: set = set()
        # Symbols this terminal does not offer (the CEX paper loop asks an
        # FX/metals book for BTCUSDT every cycle). Remembered so the fact is
        # stated once instead of once per pass.
        self._unoffered_symbols: set = set()
        # Symbols whose last published quote carried no tick economics.
        # Remembered so the fact is warned once per symbol instead of once
        # per pass (same shape as _unoffered_symbols above); a healthy
        # tick clears the entry so a later hollow publish warns again.
        self._no_tick_warned: set = set()
        # Throttle for the challenge-baseline observation in
        # run_sync_cycle: the durable peak is sampled at the same cadence
        # as the adapter's other durable work (60s), not on every 5s
        # watch tick, so a 24/7 host does not merge the same row twelve
        # times a minute. Tests may set the interval to 0 to observe
        # every call.
        self._last_baseline_observe_at: float = 0.0
        self._baseline_observe_min_interval_s: float = 60.0
        # Login of the account this session is attached to. Stamped onto every
        # deal we ingest so the truth plane can tell this account's fills from
        # rows written by a different account or terminal session.
        self._account_ref: str = ""
        self._account_scope_id: str = ""
        # position ticket -> strategy_id: closes/deals replayed from history
        # have no candidate attached, so this bridge stamps provenance onto
        # the real mt5:* experience records (E1 appendix B).
        self._strategy_by_position: Dict[int, str] = {}
        # P2 close-measurement caches (measurement only, flag-gated):
        # position_id -> last observed (sl, tp) for modification
        # detection, and position_id -> first observed trigger
        # crossing. Bounded by open positions; entries are dropped
        # when a terminal close deal is measured.
        self._p2_trigger_cache: Dict[str, Any] = {}
        self._p2_crossings: Dict[str, Dict[str, Any]] = {}
        # Broker server clock minus UTC, in seconds (cached, refreshed
        # at most hourly). MT5 position timestamps are server-local;
        # canonical state keeps UTC epochs. See
        # _server_utc_offset_seconds().
        self._server_offset_s: float = 0.0
        self._server_offset_measured_at: float = 0.0
        # Measurement state beside the numeric offset: the measured
        # value (None = unmeasurable) and its source. The numeric
        # path keeps the old 0.0-on-unmeasurable behaviour; records
        # written from a conversion carry this state so an
        # unmeasurable offset is NAMED, never silently UTC.
        self._server_offset_measured_s: Optional[float] = None
        self._server_offset_source: str = ""
        self._offset_unmeasurable_logged: bool = False
        # Hard local gates (mirror of institutional defaults, never loosened).
        # Wired with the live registry-stage resolver so a quarantine that
        # lands mid-cycle vetoes locally too (G3 appendix B).
        #
        # `require_strategy_linkage=True` is the last stop before a real
        # `order_send`, and it is what makes "only what was tested" true rather
        # than aspirational. A candidate reaches `place_position` with
        # `strategy_id=None` whenever the pipeline resolved no live-stage prior
        # for its asset/regime/session -- and the strategy gate is *inert* in
        # that case, not failing. So without this, an unlinked, un-validated
        # candidate sails through the gate on the way to the broker. Every
        # other check here can be satisfied by a good-looking signal; this one
        # can only be satisfied by a strategy that actually earned its stage.
        # Real-account evaluation cycle, defense in depth behind
        # the desk's wiring: the terminal's own trade_mode says
        # whether this account is real. The resolver is lazy --
        # it reads the live terminal per candidate.
        # News/weekend windows are measured here in shadow only
        # (approved 2026-12-21): would_block records tagged
        # ``mt5_gate``; the check always passes, so this gate's veto
        # behaviour is unchanged until a post-shadow-week decision.
        self._gate = RiskGovernor(
            stage_resolver=live_stage_resolver,
            require_strategy_linkage=True,
            live_execution=True,
            evaluation_scope_resolver=self._evaluation_scope,
            evaluation_halt_store=EvaluationHaltStore(),
            trading_windows_shadow_resolver=(
                make_trading_windows_shadow_resolver()),
            trading_windows_shadow_sink=(
                make_trading_windows_shadow_sink(source="mt5_gate")))

    # ------------------------------------------------------------------
    # Identity (per-account overrides fall back to the configured account)
    # ------------------------------------------------------------------
    @property
    def login(self) -> int:
        """This adapter's MT5 login (override, else settings.mt5)."""
        if self._login_override is not None:
            return int(self._login_override)
        return int(getattr(settings.mt5, "login", 0) or 0)

    @property
    def server(self) -> str:
        """This adapter's MT5 server (override, else settings.mt5)."""
        if self._server_override is not None:
            return str(self._server_override)
        return str(getattr(settings.mt5, "server", "") or "")

    @property
    def password(self) -> str:
        """This adapter's MT5 password (override, else settings.mt5)."""
        if self._password_override is not None:
            return str(self._password_override)
        return str(getattr(settings.mt5, "password", "") or "")

    @property
    def terminal_path(self) -> str:
        """This adapter's terminal path (override, else settings.mt5)."""
        if self._terminal_path_override is not None:
            return str(self._terminal_path_override)
        return str(getattr(settings.mt5, "terminal_path", "") or "")

    # ------------------------------------------------------------------
    # Connection
    # ------------------------------------------------------------------
    @property
    def available(self) -> bool:
        return bool(self.login > 0 and self.password)

    @property
    def connected(self) -> bool:
        return self._initialized and bool(_mt5().terminal_info())

    @property
    def attach_mode(self) -> bool:
        return self._attach_mode

    def account_id(self) -> str:
        """The registry id for this terminal's `(login, server)`, or "".

        Identity is the pair: the same login on another server is another
        account. Resolved once per process and cached once it succeeds,
        because `sync_positions`
        tags every position with it and a per-cycle registry read would put a
        database round-trip inside the reconciliation loop. A registry that
        cannot be read is "unknown", not a guessed id -- an empty tag is treated
        as "belongs to this adapter" by the scoped close logic, which is the
        pre-existing single-account behaviour. An empty resolution is never
        cached: a transient registry outage is re-resolved on the next call
        instead of poisoning the process for life.

        An adapter built with an explicit ``account_id`` returns it
        directly (its identity is a construction fact, not a lookup).
        """
        if self._account_id_override:
            return self._account_id_override
        cached = getattr(self, "_account_id_cache", None)
        if cached:
            # A resolved id stays cached; an empty one is never stored,
            # so a transient lookup failure is re-resolved on the next
            # call instead of poisoning the process for life (2026-12-11:
            # worker 1708 cached "" at startup during PG recovery and
            # refused every engine start since).
            return cached
        login = int(self.login or 0)
        server = str(self.server or "")
        resolved = ""
        if login > 0:
            try:
                from accounts.registry import AccountRegistry

                row = AccountRegistry().for_login("mt5", str(login), server)
                if row:
                    resolved = str(row.get("account_id") or "")
            except Exception:  # noqa: BLE001 - identity is optional metadata
                resolved = ""
        if resolved:
            self._account_id_cache = resolved
        return resolved

    def forget_account_identity(self) -> None:
        """Drop the cached id after a re-attach to a different login."""
        self._account_id_cache = None

    def _scoped_account_id(self) -> str:
        """The account whose durable trade record this adapter writes.

        The worker injects `_account_scope_id` for its one account; the
        backend adapter has no injector, so it falls back to
        `account_id()` -- the registry identity of the terminal it is
        attached to. History persistence (deals) and the durable sync
        (round trips) gate on this: without the fallback, the backend's
        history replay fed only the learning ledger, and the durable
        deals/round_trips tables were never written outside a worker
        process that happened to run a sync cycle.
        """
        scoped = str(getattr(self, "_account_scope_id", "") or "").strip()
        if scoped:
            return scoped
        try:
            return str(self.account_id() or "").strip()
        except Exception:  # noqa: BLE001 - identity is optional metadata
            return ""

    def _terminal_running(self) -> bool:
        """True when a terminal64 process is alive (session attach candidate)."""
        try:
            out = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq terminal64.exe", "/NH"],
                capture_output=True, text=True, timeout=5,
            )
            return "terminal64.exe" in (out.stdout or "")
        except Exception:  # noqa: BLE001
            return False

    def _verify_attached_account(self, mt5) -> bool:
        """True when the attached terminal matches the expected identity.

        Only enforced when an expected (login, server) is configured; an
        adapter with no expected identity keeps the pre-existing
        session-attach behaviour (bind whatever the terminal holds).
        """
        expected_login = int(self.login or 0)
        expected_server = str(self.server or "")
        if expected_login <= 0 and not expected_server:
            return True
        try:
            info = mt5.account_info()
        except Exception:  # noqa: BLE001
            return False
        if info is None:
            return False
        try:
            login = int(getattr(info, "login", 0) or 0)
        except (TypeError, ValueError):
            return False
        server = str(getattr(info, "server", "") or "")
        return login == expected_login and server == expected_server

    # ------------------------------------------------------------------
    # Per-sync identity gate
    # ------------------------------------------------------------------
    # connect() verifies the attached account once, but the terminal
    # session can switch afterwards (2026-12-17: worker :8100's session
    # moved to a foreign account and its manual deals were booked under
    # the scoped December account, because _scoped_account_id() trusts
    # the worker's injected scope). Every ingestion path therefore
    # re-verifies the live (login, server) against the expected pair
    # before writing anything: a mismatch -- or an identity that cannot
    # be read at all -- quarantines the sync by name in
    # sync_stats/last_error and writes no canonical state, ledger,
    # durable row, or seen-deal mark, so the correct session can still
    # ingest the same window later. With no expected identity
    # configured the pre-existing behaviour is preserved exactly
    # (bind/ingest whatever the terminal holds, no extra read).
    def _identity_gate_verdict(self, source: str, live_login: Any,
                               live_server: Any,
                               readable: bool) -> bool:
        """Record one gate verdict; True means ingestion may proceed."""
        expected_login = int(self.login or 0)
        expected_server = str(self.server or "")
        if expected_login <= 0 and not expected_server:
            self._sync_stats["identity_gate"] = "not_configured"
            return True
        try:
            login = int(live_login or 0)
        except (TypeError, ValueError):
            login = 0
        server = str(live_server or "")
        if not readable or login <= 0 or not server:
            state_name = "quarantined_unreadable"
            live_label = "unreadable"
        elif login != expected_login or server != expected_server:
            state_name = "quarantined_mismatch"
            live_label = f"{login}@{server}"
        else:
            self._sync_stats["identity_gate"] = "ok"
            self._sync_stats["identity_gate_source"] = source
            self._sync_stats["identity_live_login"] = login
            self._sync_stats["identity_live_server"] = server
            if str(self._last_error or "").startswith(
                    "MT5_IDENTITY_QUARANTINE"):
                self._last_error = ""
            return True
        self._sync_stats["identity_gate"] = state_name
        self._sync_stats["identity_gate_source"] = source
        self._sync_stats["identity_expected_login"] = expected_login
        self._sync_stats["identity_expected_server"] = expected_server
        self._sync_stats["identity_live_login"] = login or None
        self._sync_stats["identity_live_server"] = server or None
        self._sync_stats["identity_gate_refusals"] = (
            self._sync_stats.get("identity_gate_refusals", 0) + 1)
        self._last_error = (
            f"MT5_IDENTITY_QUARANTINE: {source} ingestion refused; "
            f"expected {expected_login}@{expected_server}, "
            f"live {live_label}")
        log.warning(self._last_error)
        return False

    def _gate_sync_identity(self, mt5, source: str) -> bool:
        """Gate one sync path on a fresh live-identity read.

        No expected identity -> allowed without touching the terminal
        (legacy). Otherwise account_info() must be readable and match
        the expected (login, server) pair exactly; anything else is
        quarantined by `_identity_gate_verdict`.
        """
        if int(self.login or 0) <= 0 and not str(self.server or ""):
            self._sync_stats["identity_gate"] = "not_configured"
            return True
        try:
            info = mt5.account_info()
        except Exception:  # noqa: BLE001 - unreadable identity quarantines
            info = None
        if info is None:
            return self._identity_gate_verdict(source, None, None, False)
        return self._identity_gate_verdict(
            source, getattr(info, "login", None),
            getattr(info, "server", None), True)

    def connect(self) -> bool:
        """Connect to the terminal, preferring its own authorized session.

        Attempts, in order:
        1. session-attach -- initialize(path) only, using the running
           terminal's saved session. Preferred because a credentials
           attempt with a stale vault password disconnects the terminal
           and overwrites its saved password, destroying the very session
           a later fallback would need.
        2. credentials -- initialize(login, password, server, path) from
           the vault/settings, when available.

        After each successful initialize the bound account is verified
        against the expected (login, server) when one is configured; a
        mismatch shuts the session down and tries the next method. The
        lock is held until disconnect() or process exit; contenders fail
        closed instead of silently competing for the same terminal.
        """
        mt5 = _mt5()
        if self._initialized and self.connected:
            return True

        verdict = terminal_ownership.acquire(self.terminal_path)
        if not verdict["ok"]:
            self._last_error = f"MT5_OWNERSHIP: {verdict['reason']}"
            log.error(f"{self._last_error}; refusing mt5.initialize()")
            return False

        methods = []
        if self._terminal_running() and self.terminal_path:
            methods.append("session-attach")
        if self.available:
            methods.append("credentials")
        if not methods:
            terminal_ownership.release(self.terminal_path)
            self._last_error = ("MT5_LOCKED: no credentials (MT5_LOGIN/MT5_PASSWORD/"
                                "MT5_SERVER) and no running terminal to attach to")
            log.warning(self._last_error)
            return False

        ok = False
        mode = ""
        last_error = ""
        for index, mode in enumerate(methods):
            if mode == "session-attach":
                ok = mt5.initialize(path=self.terminal_path, timeout=15000)
            else:
                args = {
                    "login": self.login,
                    "password": self.password,
                    "server": self.server,
                }
                if self.terminal_path:
                    args["path"] = self.terminal_path
                ok = mt5.initialize(**args)
            if not ok:
                last_error = str(mt5.last_error())
                suffix = (
                    "; trying next method"
                    if index + 1 < len(methods) else ""
                )
                log.warning(f"MT5 initialize failed ({mode}): {last_error}{suffix}")
                continue
            if self._verify_attached_account(mt5):
                break
            log.error(
                f"MT5 {mode} bound a different account than "
                f"({self.login}, {self.server}); trying next method"
            )
            try:
                mt5.shutdown()
            except Exception:  # noqa: BLE001
                pass
            last_error = (
                "MT5_ACCOUNT_MISMATCH: attached account is not the expected "
                f"({self.login}, {self.server})"
            )
            ok = False

        if not ok:
            terminal_ownership.release(self.terminal_path)
            self._last_error = last_error or "MT5 initialize failed"
            log.error(f"MT5 initialize failed ({mode}): {self._last_error}")
            return False

        self._initialized = True
        self._attach_mode = mode == "session-attach"
        self._connected_at = time.time()
        self._sync_stats = {}
        # A re-attach may have bound a different login; identity is per session.
        self.forget_account_identity()
        log.info(f"MT5 connected (mode={mode})")
        return True

    def disconnect(self) -> None:
        if self._initialized:
            try:
                _shutdown_with_timeout()
            finally:
                self._initialized = False
                # Release only after shutdown: until then this process is still
                # bound to the terminal and no other process may take the lock.
                terminal_ownership.release(self.terminal_path)
            log.info("MT5 disconnected")

    # ------------------------------------------------------------------
    # Account
    # ------------------------------------------------------------------
    def sync_account(self) -> Optional[AccountState]:
        """Mirror broker account into canonical account state."""
        mt5 = _mt5()
        try:
            ai = mt5.account_info()
        except Exception:  # noqa: BLE001 - unreadable identity quarantines
            ai = None
        if ai is None:
            if int(self.login or 0) > 0 or str(self.server or ""):
                # Expected identity configured but unreadable: refuse by
                # name and write nothing (canonical account/peak stay).
                self._identity_gate_verdict(
                    "sync_account", None, None, False)
            else:
                self._last_error = str(mt5.last_error())
                log.warning(f"account_info failed: {self._last_error}")
            return None
        # The same read that would be ingested is the one verified, so
        # a session switch cannot slip between gate and write.
        if not self._identity_gate_verdict(
                "sync_account", getattr(ai, "login", None),
                getattr(ai, "server", None), True):
            return None

        account = AccountState(
            login=ai.login,
            broker=str(getattr(ai, "company", "")),
            balance=ai.balance,
            equity=ai.equity,
            margin=ai.margin,
            free_margin=ai.margin_free,
            leverage=ai.leverage,
            currency=ai.currency,
            server=ai.server,
            status="connected",
        )
        state.set_account(account)
        self._account_ref = str(ai.login)
        self._sync_stats["account_syncs"] = self._sync_stats.get("account_syncs", 0) + 1
        if ai.equity > state.risk.peak_equity:
            state.risk.peak_equity = ai.equity
        return account

    # ------------------------------------------------------------------
    # Market data
    # ------------------------------------------------------------------
    def sync_symbols(self) -> List[str]:
        """Refresh the list of tradeable symbols."""
        mt5 = _mt5()
        if not self._gate_sync_identity(mt5, "sync_symbols"):
            return []
        symbols = mt5.symbols_get()
        names = sorted({s.name for s in symbols}) if symbols else []
        self._sync_stats["symbols"] = len(names)
        return names

    def sync_market(self, symbol: str) -> Optional[MarketState]:
        """Mirror current tick/spread into canonical market state."""
        mt5 = _mt5()
        # A foreign session's quotes are another venue's prices; never
        # publish them under this account's scope.
        if not self._gate_sync_identity(mt5, "sync_market"):
            return None
        mt5.symbol_select(symbol, True)  # subscribe to the feed
        tick = mt5.symbol_info_tick(symbol)
        si = mt5.symbol_info(symbol)
        if tick is None or si is None:
            return None

        tick_size = float(getattr(si, "trade_tick_size", 0.0) or 0.0)
        tick_value = float(getattr(si, "trade_tick_value", 0.0) or 0.0)
        mk = MarketState(
            symbol=symbol,
            bid=tick.bid,
            ask=tick.ask,
            spread=(tick.ask - tick.bid),
            last_price=tick.last if tick.last > 0 else (tick.bid + tick.ask) / 2,
            last_tick_time=tick.time,
            tick_size=tick_size,
            tick_value=tick_value,
            # A quote with no tick economics is published MARKED, never as
            # healthy: tick_size/tick_value are contract facts, so zero
            # means this terminal does not know the symbol's contract, and
            # a reader that trusted the quote would size risk from numbers
            # that do not exist. The price fields stay (the SL guard can
            # still enforce its spread term from them), and the downstream
            # book_risk path already refuses such a book as `no_tick` --
            # the marker names the cause at the source instead of only at
            # the symptom. Refusing to publish instead would leave the
            # previous (stale) quote in place, which is worse: stale data
            # presented as current. The startup path is unchanged: no tick
            # at all still returns None above.
            unmeasurable_reason=(UNMEASURABLE_REASON_NO_TICK
                                 if tick_size <= 0 or tick_value <= 0
                                 else None),
            contract_size=float(getattr(si, "trade_contract_size", 0.0) or 0.0),
            volume_min=float(getattr(si, "volume_min", 0.0) or 0.0),
            volume_step=float(getattr(si, "volume_step", 0.0) or 0.0),
            volume_max=float(getattr(si, "volume_max", 0.0) or 0.0),
        )
        if mk.unmeasurable_reason is not None:
            self._sync_stats["market_syncs_no_tick"] = (
                self._sync_stats.get("market_syncs_no_tick", 0) + 1)
            if symbol not in self._no_tick_warned:
                self._no_tick_warned.add(symbol)
                log.warning(
                    f"{symbol} published without tick economics "
                    f"(tick_size={tick_size}, tick_value={tick_value}); "
                    "risk for this symbol is unmeasurable (no_tick)")
        elif symbol in self._no_tick_warned:
            self._no_tick_warned.discard(symbol)
        # The plane is the single writer for market data: publishing mirrors the
        # SAME object into canonical state, so risk/execution/schools keep
        # reading one instance while the plane keeps bars+quote+provenance.
        market_plane.publish_quote(mk, source="mt5")
        # P2: first observed tick crossing an open trigger (named
        # as such; measurement only, flag-gated, never raises).
        self._p2_observe_crossings(symbol, tick)
        if si.trade_mode == 0 or si.volume_max <= 0:
            log.debug(f"{symbol} is not tradeable in this terminal")
        self._sync_stats["market_syncs"] = self._sync_stats.get("market_syncs", 0) + 1
        return mk

    def sync_market_all(self, symbols: List[str]) -> List[MarketState]:
        return [m for sym in symbols if (m := self.sync_market(sym)) is not None]

    def register_market_feed(self) -> None:
        """Publish this terminal as the plane's highest-priority candle feed.

        Registered, not imported, by the plane (dependency inversion): the
        plane never knows about MetaTrader, and it still works with no terminal
        at all (bridge/CEX/backtest feeds only). `LiveEngine` registers the same
        source in its constructor; this is the path for standalone adapter users
        (scripts, probes, the chart API).
        """
        market_plane.register_feed("mt5", self.fetch_candles)

    def sync_candles(self, symbol: str, timeframe: str = "M15",
                     count: int = 300) -> List[Candle]:
        """Fetch a real window and publish it to the plane (proactive warm).

        A pull-on-read plane does not need this, but warming the cache at
        startup means the first decision cycle reads history that is already
        there instead of paying a terminal round-trip inside the cycle.
        """
        if not self._gate_sync_identity(_mt5(), "sync_candles"):
            return []
        candles = self.fetch_candles(symbol, timeframe, count)
        market_plane.publish_candles(symbol, timeframe, candles, source="mt5")
        return candles

    # ------------------------------------------------------------------
    # Positions & orders
    # ------------------------------------------------------------------
    def _server_utc_offset_seconds(self) -> float:
        """Broker server clock minus UTC, in seconds (cached, hourly)."""
        # MT5 timestamps (`p.time`, deal `d.time`, order
        # `time_done`/`time_setup`) are server-local; canonical state
        # and durable rows keep UTC epochs (the field default is
        # `time.time()`). Without the correction every server-time
        # timestamp reads ~1h late on this broker, which is exactly how
        # the position manager's time-stop was delayed by an hour on
        # top of the attribution miss, and how execution telemetry's
        # submit->first-fill latency read ~1h. Unmeasurable -> 0.0
        # numerically (behaviour unchanged, never raises), but the
        # measurement state beside it records None +
        # "offset_unmeasurable" so every record written from the
        # conversion names the fallback instead of passing a raw
        # server epoch off as UTC (2026-12-23 clock audit).
        now = time.time()
        if now - self._server_offset_measured_at < 3600.0:
            return self._server_offset_s
        self._server_offset_measured_at = now
        try:
            from challenge.live import measured_server_utc_offset_hours
            measured = measured_server_utc_offset_hours()
        except Exception:  # noqa: BLE001 - measurement is best-effort
            measured = None
        if measured is not None:
            self._server_offset_measured_s = float(measured) * 3600.0
            self._server_offset_source = "measured_tick"
            self._offset_unmeasurable_logged = False
        else:
            self._server_offset_measured_s = None
            self._server_offset_source = "offset_unmeasurable"
            if not self._offset_unmeasurable_logged:
                self._offset_unmeasurable_logged = True
                log.warning(
                    "server UTC offset unmeasurable: venue timestamps "
                    "stored raw and named offset_unmeasurable until "
                    "measurement recovers")
        self._server_offset_s = (self._server_offset_measured_s
                                 if self._server_offset_measured_s
                                 is not None else 0.0)
        return self._server_offset_s

    def _offset_measurement(self):
        """(measured offset seconds or None, source) for record
        provenance. Call after `_server_utc_offset_seconds()` so the
        cache is fresh. A test double that replaces the numeric
        method leaves the source unset; its returned value is then
        treated as measured, which is what those doubles mean."""
        offset_s = self._server_utc_offset_seconds()
        source = getattr(self, "_server_offset_source", "") or ""
        if not source:
            return float(offset_s), "measured_tick"
        return getattr(self, "_server_offset_measured_s", None), source

    def _durable_realized_pnl(self, ticket: str, *, repo=None) -> float:
        """Durable realized PnL for one ticket, or 0.0 when unknown.

        The durable position row is the memory of partials already
        banked: the terminal reports only unrealised profit, so after
        a restart the in-memory value is 0.0 for a position that
        already took a TP2 (61489176 banked +121.93, then read back
        as 0.0). `sync_positions` takes the max of this and the
        in-memory value. Fail-closed: any read failure keeps today's
        0.0, and a missing row is 0.0 -- a failed read can only ever
        leave the in-memory value standing, never invent one. `repo`
        is a seam for tests (a repository bound to the test session);
        production passes none and reads the live store.
        """
        try:
            from persistence.repositories_trades import (
                TradePositionRepository,
            )

            repository = (repo if repo is not None
                          else TradePositionRepository())
            row = repository.get_position(str(ticket))
        except Exception:  # noqa: BLE001 - durability is best-effort here
            return 0.0
        if not row:
            return 0.0
        try:
            return float(row.get("realized_pnl") or 0.0)
        except (TypeError, ValueError):
            return 0.0

    def sync_positions(self) -> List[PositionState]:
        """Mirror broker positions into canonical store."""
        mt5 = _mt5()
        if not self._gate_sync_identity(mt5, "sync_positions"):
            # Raise, like a positions_get failure: returning [] would
            # read as "flat" and let a mirroring caller close this
            # account's local positions. Nothing is written or closed.
            raise RuntimeError(self._last_error)
        acct = self.account_id()
        rows = mt5.positions_get()
        if rows is None:
            raise RuntimeError(
                f"MT5 positions_get failed: {mt5.last_error()}")
        remote: Dict[str, PositionState] = {}
        measured_offset_s, offset_source = self._offset_measurement()
        for p in rows:
            origin_meta = self._origin_meta(p)
            # A broker sync must never wipe partial-close bookkeeping: keep an
            # existing position's realized accumulation and carry swap as a
            # separate financing-cost field (E4) instead of mislabeling it
            # realized PnL.
            existing = state.get_position(str(p.ticket))
            # A restart rebuilds memory from the terminal, which reports
            # only unrealised profit: a partial already banked (61489176's
            # TP2 +121.93) would come back as 0.0 and the next persist
            # would clobber the durable row. The durable row is the memory
            # of partials -- the CEX gateway restores the same way -- so
            # the merge takes the higher of the two. A durable value is
            # only ever lowered by an evidence-backed settle
            # (operations.growth_ledger), never by a sync.
            realized = max(
                float(existing.realized_pnl or 0.0) if existing else 0.0,
                self._durable_realized_pnl(str(p.ticket)))
            pos = PositionState(
                position_id=str(p.ticket),
                symbol=p.symbol,
                direction=TradeDirection.LONG if p.type in (0, 6) else TradeDirection.SHORT,
                volume=p.volume,
                entry_price=p.price_open,
                current_price=p.price_current,
                sl=p.sl if p.sl > 0 else None,
                tp=p.tp if p.tp > 0 else None,
                # Server-local epoch -> UTC: the broker clock runs
                # UTC+1 here; canonical open_time is a UTC epoch.
                # Unmeasurable offset keeps the raw value numerically
                # and names it in the provenance attrs below.
                open_time=p.time - (measured_offset_s or 0.0),
                unrealized_pnl=p.profit,
                realized_pnl=realized,
                swap=float(p.swap or 0.0),
                account_id=acct,
                venue="mt5",
                venue_position_ref=str(p.ticket),
                # Step 9: preserve the entry volume across syncs
                # (mirrors the realized_pnl merge above) -- a
                # fresh initial_volume here would reset the slot
                # weight to 1.0 after every TP2 halving.
                initial_volume=(
                    existing.initial_volume if existing
                    and existing.initial_volume > 0 else p.volume),
            )
            setattr(pos, "origin", origin_meta["origin"])
            setattr(pos, "origin_magic", origin_meta["magic"])
            setattr(pos, "origin_comment", origin_meta["comment"])
            # Clock provenance for open_time, persisted beside it.
            setattr(pos, "venue_open_time_raw", float(p.time))
            setattr(pos, "opened_at_clock_source",
                    "venue_server_converted_utc"
                    if measured_offset_s is not None
                    else "venue_server_raw_offset_unmeasurable")
            setattr(pos, "server_utc_offset_seconds", measured_offset_s)
            setattr(pos, "offset_source", offset_source)
            sid = self._strategy_of_position(p)
            if sid:
                setattr(pos, "strategy_id", sid)
            remote[str(p.ticket)] = pos
            state.update_position(pos)
            try:
                from execution.trade_persistence import persist_position as _persist_position
                _persist_position(pos, account_id=acct, venue="mt5")
            except Exception:  # noqa: BLE001
                pass
            # P2: sealed-trigger state / modification chain
            # (measurement only; writes only on first sight or an
            # actual SL/TP change).
            self._p2_observe_position(p, acct, str(sid or ""))

        # Close canonically any position no longer present remotely -- but only
        # ones this terminal owns. A bridged position on another account is not
        # missing from its own venue just because this login cannot see it;
        # closing it here would report a live trade as closed. An untagged
        # position is legacy single-account state and is treated as ours.
        for local in list(state.open_positions()):
            if local.account_id and acct and local.account_id != acct:
                continue
            if local.position_id not in remote:
                # Simulated/paper positions never exist at the venue, so
                # "no longer present remotely" does not apply to them:
                # closing one here books a fake exit and re-persists it
                # as venue mt5 (Dec 9: paper fills for 1556265 were
                # closed by this loop and stored as mt5 with no ticket).
                # The paper desk owns their lifecycle; leave them alone.
                # Untagged ("") stays legacy behaviour: an untagged
                # position is single-account state treated as ours.
                if str(getattr(local, "venue", "") or "") not in ("", "mt5"):
                    continue
                venue_pnl = self._venue_realized_pnl(local.position_id)
                if venue_pnl is not None:
                    state.close_position(local.position_id,
                                         local.current_price,
                                         realized_pnl=venue_pnl)
                else:
                    state.close_position(local.position_id,
                                         local.current_price)
                closed = state.get_position(local.position_id)
                try:
                    from execution.trade_persistence import persist_position as _persist_position
                    _persist_position(closed or local, account_id=acct, venue="mt5")
                except Exception:  # noqa: BLE001
                    pass

        self._sync_stats["positions"] = len(remote)
        return list(remote.values())

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------
    def _record_refusal(self, candidate: TradeCandidate) -> None:
        """Write the veto row for the refusal stored in `_last_rejection`.

        Recording only: never raises into the trading path (a storage
        error is surfaced by the writer itself as a loud log + event).
        The local hard gate is the one refusal NOT recorded here --
        `veto_reason` already wrote its row inside `_gate_enable`.
        """
        rejection = getattr(self, "_last_rejection", None)
        if rejection is None:
            return
        try:
            record_refusal(
                state, candidate, kind="refused",
                reason=rejection.reason or "order refused",
                reason_code=rejection.code or "unspecified",
                account_id=self._scoped_account_id(),
                guard_values={"rejection_class": rejection.rejection_class.value},
            )
        except Exception:  # noqa: BLE001 - recording must never brick a refusal
            log.exception("veto row write failed for refused candidate "
                          f"{candidate.candidate_id[:8]}")

    # ------------------------------------------------------------------
    # P2 close measurement + rejection capture (measurement only)
    # ------------------------------------------------------------------
    def _p2_cache(self, name: str) -> Dict[str, Any]:
        cache = getattr(self, name, None)
        if cache is None:
            cache = {}
            setattr(self, name, cache)
        return cache

    def _p2_record_rejection(self, rejection_class: str, **kwargs) -> None:
        """Store one refused attempt with its named reason (P2).

        Flag off returns before any import or identity lookup.
        Failures log by name and are swallowed: measurement can
        never veto, delay or reclassify a refusal.
        """
        if not self._execution_telemetry_enabled():
            return
        try:
            from operations.close_measurement import (
                build_rejection_record,
                record_order_rejection_best_effort)
            account_id = self._scoped_account_id()
            if not account_id:
                log.warning(
                    "p2 rejection capture skipped: %s",
                    "rejection_account_identity_unmeasurable")
                return
            kwargs.setdefault("decision_at", time.time())
            record_order_rejection_best_effort(build_rejection_record(
                account_id=account_id,
                rejection_class=rejection_class, **kwargs),
                enabled=True)
        except Exception:  # noqa: BLE001 - measurement only
            log.exception("p2 rejection capture failed (named, swallowed)")

    def _p2_candidate_snapshot(self, candidate: TradeCandidate,
                               request: Optional[Dict[str, Any]] = None,
                               tick: Any = None) -> Dict[str, Any]:
        request = request or {}
        return {
            "symbol": candidate.symbol,
            "side": ("buy" if candidate.direction == TradeDirection.LONG
                     else "sell"),
            "volume": request.get("volume", candidate.size),
            "requested_price": request.get("price"),
            "deviation": request.get("deviation"),
            "filling_mode": request.get("type_filling"),
            "sealed_stop": candidate.stop_loss,
            "sealed_target": candidate.take_profit,
            "arrival_bid": getattr(tick, "bid", None),
            "arrival_ask": getattr(tick, "ask", None),
            "arrival_tick_time_raw": getattr(tick, "time", None),
            "candidate_id": candidate.candidate_id,
            "strategy_id": str(
                getattr(candidate, "strategy_id", "") or ""),
        }

    def _p2_seal_trigger(self, candidate: TradeCandidate,
                         position: Any, result: Any,
                         request: Dict[str, Any]) -> None:
        """Write-once original sealed SL/TP for a filled entry (P2)."""
        if not self._execution_telemetry_enabled():
            return
        try:
            from operations.close_measurement import (
                upsert_trigger_state_best_effort)
            account_id = self._scoped_account_id()
            ref = str(getattr(position, "position_id", "")
                      or getattr(result, "order", "") or "")
            if not account_id or not ref:
                return
            entry_ref = float(candidate.entry or request.get("price")
                              or 0.0) or None
            stop = float(candidate.stop_loss or 0.0) or None
            risk = (abs(entry_ref - stop)
                    if entry_ref and stop else None)
            upsert_trigger_state_best_effort(
                account_id=account_id, venue_position_ref=ref,
                update={
                    "symbol": candidate.symbol,
                    "position_side": (
                        "long" if candidate.direction
                        == TradeDirection.LONG else "short"),
                    "strategy_id": str(
                        getattr(candidate, "strategy_id", "") or ""),
                    "original_sl": stop,
                    "original_tp": float(
                        candidate.take_profit or 0.0) or None,
                    "original_basis": "sealed_at_entry",
                    "sealed_at": time.time(),
                    "sealed_at_clock_source": "host_utc",
                    "entry_reference_price": entry_ref,
                    "risk_distance_original": risk,
                    "final_sl": stop,
                    "final_tp": float(
                        candidate.take_profit or 0.0) or None,
                }, enabled=True)
            self._p2_cache("_p2_trigger_cache")[ref] = (
                stop, float(candidate.take_profit or 0.0) or None)
        except Exception:  # noqa: BLE001 - measurement only
            log.exception("p2 trigger seal failed (named, swallowed)")

    def _p2_observe_position(self, row: Any, account_id: str,
                             strategy_id: str = "") -> None:
        """Track final SL/TP + modification chain from sync (P2).

        First sight in this process loads or creates the trigger
        state (first-observed basis when we did not seal it);
        later syncs write only when SL/TP actually changed, so the
        reconciliation loop gains no per-cycle measurement write.
        """
        if not self._execution_telemetry_enabled() or not account_id:
            return
        try:
            ref = str(row.ticket)
            sl = float(row.sl) if getattr(row, "sl", 0) else None
            tp = float(row.tp) if getattr(row, "tp", 0) else None
            cache = self._p2_cache("_p2_trigger_cache")
            if ref not in cache:
                from operations.close_measurement import (
                    load_trigger_state_best_effort,
                    upsert_trigger_state_best_effort)
                existing = load_trigger_state_best_effort(
                    account_id=account_id, venue_position_ref=ref,
                    enabled=True)
                if existing is None:
                    upsert_trigger_state_best_effort(
                        account_id=account_id, venue_position_ref=ref,
                        update={
                            "symbol": row.symbol,
                            "position_side": (
                                "long" if row.type in (0, 6)
                                else "short"),
                            "strategy_id": strategy_id,
                            "original_sl": sl, "original_tp": tp,
                            "original_basis":
                                "first_observed_not_sealed",
                            "sealed_at": time.time(),
                            "sealed_at_clock_source": "host_utc",
                            "final_sl": sl, "final_tp": tp,
                        }, enabled=True)
                elif (existing.get("final_sl") != sl
                      or existing.get("final_tp") != tp):
                    self._p2_note_modification(
                        account_id, ref,
                        before=(existing.get("final_sl"),
                                existing.get("final_tp")),
                        after=(sl, tp), source="observed_sync")
                cache[ref] = (sl, tp)
                return
            before = cache[ref]
            if before != (sl, tp):
                self._p2_note_modification(
                    account_id, ref, before=before, after=(sl, tp),
                    source="observed_sync")
                cache[ref] = (sl, tp)
        except Exception:  # noqa: BLE001 - measurement only
            log.exception(
                "p2 trigger observe failed (named, swallowed)")

    def _p2_note_modification(self, account_id: str, ref: str, *,
                              before: Any, after: Any,
                              source: str) -> None:
        from operations.close_measurement import (
            upsert_trigger_state_best_effort)
        events = []
        for field, old, new in (("sl", before[0], after[0]),
                                ("tp", before[1], after[1])):
            if old != new:
                events.append({
                    "field": field, "before": old, "after": new,
                    "observed_at": time.time(),
                    "observed_at_clock_source": "host_utc",
                    "source": source,
                })
        if events:
            upsert_trigger_state_best_effort(
                account_id=account_id, venue_position_ref=ref,
                update={"final_sl": after[0], "final_tp": after[1],
                        "modifications": events},
                enabled=True)

    def _p2_observe_crossings(self, symbol: str, tick: Any) -> None:
        """First observed tick crossing an open position's trigger.

        Named exactly that: our polling path's first sight of the
        market at/past the trigger, with both clocks. The venue
        trigger tick itself is unobservable from this side and is
        never claimed. One crossing per position is kept (the
        first); persistence is one best-effort write per crossing.
        """
        if not self._execution_telemetry_enabled():
            return
        try:
            from operations.close_measurement import (
                first_observed_crossing,
                upsert_trigger_state_best_effort)
            account_id = self._scoped_account_id()
            if not account_id:
                return
            crossings = self._p2_cache("_p2_crossings")
            for pos in list(state.open_positions()):
                if pos.symbol != symbol:
                    continue
                if pos.account_id and pos.account_id != account_id:
                    continue
                if str(getattr(pos, "venue", "") or "") not in ("", "mt5"):
                    continue
                ref = str(pos.position_id)
                if ref in crossings:
                    continue
                side = ("long" if pos.direction == TradeDirection.LONG
                        else "short")
                hit = first_observed_crossing(
                    position_side=side, sl=pos.sl, tp=pos.tp,
                    bid=getattr(tick, "bid", None),
                    ask=getattr(tick, "ask", None))
                if hit is None:
                    continue
                hit.update({
                    "basis": "first_observed_crossing",
                    "tick_time_raw": getattr(tick, "time", None),
                    "tick_clock_source": "venue_server_raw",
                    "observed_at": time.time(),
                    "observed_at_clock_source": "host_utc",
                    "observation_source": "sync_market_poll",
                })
                crossings[ref] = hit
                upsert_trigger_state_best_effort(
                    account_id=account_id, venue_position_ref=ref,
                    update={"symbol": symbol, "position_side": side,
                            "crossings": [hit]},
                    enabled=True)
        except Exception:  # noqa: BLE001 - measurement only
            log.exception(
                "p2 crossing observe failed (named, swallowed)")

    def _p2_manager_decision_stamp(
            self, pos: Any, tick: Any, action: str, volume: float,
            condition_price: Any = None,
            condition_source: str = "") -> None:
        """Stamp a manager close decision BEFORE dispatch (P2).

        Arrival quote on the correct side (closing a long sells at
        bid, a short buys at ask) plus the sealed condition price
        when the decision carries one. The ladder tp2 level is known
        only to the position manager (meta ladder), never to the
        position object, so the manager passes it explicitly as
        ``condition_price``/``condition_source``; a ``tp2_price`` /
        ``tp2`` attribute on the position remains a named fallback.
        Absent both, condition stays None and the close records
        ``manager_condition_price_unmeasurable`` exactly as before --
        never an assumed price. Best-effort: a failed stamp logs by
        name and the close proceeds exactly as before --
        close/reduce is never blocked by measurement.
        """
        if not self._execution_telemetry_enabled():
            return
        try:
            from operations.close_measurement import (
                upsert_trigger_state_best_effort)
            account_id = self._scoped_account_id()
            if not account_id:
                return
            is_long = pos.direction == TradeDirection.LONG
            sealed_condition = condition_price
            sealed_source = str(condition_source or "")
            if sealed_condition is None:
                sealed_condition = (
                    getattr(pos, "tp2_price", None)
                    or getattr(pos, "tp2", None))
                if sealed_condition is not None and not sealed_source:
                    sealed_source = "position_tp2_attribute"
            stamp = {
                "action": action,
                "arrival_price": (getattr(tick, "bid", None) if is_long
                                  else getattr(tick, "ask", None)),
                "arrival_side": "bid" if is_long else "ask",
                "bid": getattr(tick, "bid", None),
                "ask": getattr(tick, "ask", None),
                "tick_time_raw": getattr(tick, "time", None),
                "tick_clock_source": "venue_server_raw",
                "decision_at": time.time(),
                "decision_clock_source": "host_utc",
                "observation_source": "manager_close_decision",
                "condition_price": sealed_condition,
                "condition_source": sealed_source or None,
                "tp2_price": sealed_condition,
                "tp2_source": sealed_source or None,
                "requested_qty": volume,
            }
            upsert_trigger_state_best_effort(
                account_id=account_id,
                venue_position_ref=str(pos.position_id),
                update={"symbol": pos.symbol,
                        "position_side": "long" if is_long else "short",
                        "manager_decisions": [stamp]},
                enabled=True)
        except Exception:  # noqa: BLE001 - measurement only
            log.exception(
                "p2 manager decision stamp failed (named, swallowed)")

    def _p2_dispatch_rejection(self, action: str, result: Any,
                               snapshot: Dict[str, Any]) -> None:
        """Classify + record a failed dispatch (close/modify/entry).

        Governance refusal (consent/authorization, decided before
        any send) is a governor veto; a broker answer with a
        retcode is a venue rejection; no answer at all is
        transport. The three are never merged.
        """
        rejection = getattr(self, "_last_rejection", None)
        if (result is None and rejection is not None
                and rejection.rejection_class
                == RejectionClass.GOVERNANCE):
            self._p2_record_rejection(
                "governor_veto", action=action,
                reason_code=rejection.code, reason=rejection.reason,
                **snapshot)
        elif result is not None:
            self._p2_record_rejection(
                "venue_rejection", action=action,
                retcode=getattr(result, "retcode", None),
                broker_comment=str(
                    getattr(result, "comment", "") or ""),
                reason_code=(rejection.code if rejection else ""),
                **snapshot)
        else:
            self._p2_record_rejection(
                "transport_unreachable", action=action,
                reason_code=(rejection.code if rejection
                             else "no_venue_answer"),
                reason=(rejection.reason if rejection else ""),
                **snapshot)

    def _p2_close_measurement_for_deal(
            self, d: Any, account_id: str, strategy_id: str,
            measured_offset_s: Optional[float],
            offset_source: str) -> None:
        """Build + store the three-price record for one exit deal."""
        if not self._execution_telemetry_enabled() or not account_id:
            return
        try:
            from operations.close_measurement import (
                build_close_measurement, classify_close_class,
                load_trigger_state_best_effort,
                record_close_measurement_best_effort)
            from operations.management_proof import (
                deal_close_reason, deal_close_reason_raw)
            if int(getattr(d, "entry", -1)) != 1:
                return
            raw = deal_close_reason_raw(getattr(d, "reason", None))
            name = deal_close_reason(getattr(d, "reason", None))
            close_class = classify_close_class(raw, name)
            # Exit deal side is opposite the position: a SELL deal
            # (type 1) closes a long, a BUY deal (type 0) a short.
            position_side = "long" if int(d.type) == 1 else "short"
            position_ref = str(
                getattr(d, "position_id", None)
                or getattr(d, "position", "") or "")
            trigger_state = None
            if position_ref:
                trigger_state = load_trigger_state_best_effort(
                    account_id=account_id,
                    venue_position_ref=position_ref, enabled=True)
            trigger_state = trigger_state or {}
            field = {"server_sl": "sl", "server_tp": "tp"}.get(
                close_class)
            trigger_original = (
                trigger_state.get(f"original_{field}") if field else None)
            trigger_final = (
                trigger_state.get(f"final_{field}") if field else None)
            crossings = trigger_state.get("crossings") or []
            crossing = None
            if field:
                crossing = next(
                    (c for c in crossings
                     if c.get("trigger_kind") == field),
                    crossings[0] if crossings else None)
                if crossing is None:
                    crossing = self._p2_cache(
                        "_p2_crossings").get(position_ref)
            decisions = trigger_state.get("manager_decisions") or []
            offset_s = measured_offset_s or 0.0
            payload = build_close_measurement(
                account_id=account_id, symbol=str(d.symbol),
                venue_deal_ref=str(
                    getattr(d, "ticket", None)
                    or getattr(d, "deal", "") or ""),
                venue_position_ref=position_ref,
                venue_order_ref=str(getattr(d, "order", "") or ""),
                position_side=position_side,
                close_reason_raw=raw, close_reason=name,
                trigger_original=trigger_original,
                trigger_final=trigger_final,
                trigger_original_at=trigger_state.get("sealed_at"),
                trigger_original_clock_source=str(
                    trigger_state.get("sealed_at_clock_source") or ""),
                modifications=trigger_state.get("modifications") or [],
                crossing=crossing,
                manager_decision=decisions[-1] if decisions else None,
                fill_price=getattr(d, "price", None),
                fill_at=float(d.time) - offset_s,
                fill_clock_source=(
                    "venue_server_converted_utc"
                    if measured_offset_s is not None
                    else "venue_server_raw_offset_unmeasurable"),
                venue_time_raw=float(d.time),
                qty=getattr(d, "volume", None),
                fee=getattr(d, "commission", None),
                swap=getattr(d, "swap", None),
                risk_distance=trigger_state.get(
                    "risk_distance_original"),
                strategy_id=strategy_id
                or str(trigger_state.get("strategy_id") or ""))
            record_close_measurement_best_effort(payload, enabled=True)
            if close_class != "manager_expert":
                # Terminal close: bound the in-memory caches. A
                # manager partial may leave the position open, so
                # its state stays for the next exit deal.
                self._p2_cache("_p2_trigger_cache").pop(
                    position_ref, None)
                self._p2_cache("_p2_crossings").pop(position_ref, None)
        except Exception:  # noqa: BLE001 - measurement only
            log.exception(
                "p2 close measurement failed (named, swallowed)")

    # ------------------------------------------------------------------
    # Execution telemetry evidence stamps (measurement only)
    # ------------------------------------------------------------------
    @staticmethod
    def _execution_telemetry_enabled() -> bool:
        return os.getenv("TRADERAIG_EXECUTION_TELEMETRY", "0").strip().lower() in (
            "1", "true", "yes", "on")

    def _stamp_decision(self, candidate: TradeCandidate, tick: Any,
                        order_id: Optional[str] = None):
        """Record decision quote evidence; never alter execution.

        Flag off returns before importing telemetry code, reading the
        clock, or resolving account identity. Flag on failures are
        logged by name and swallowed: measurement cannot veto a trade.
        """
        self._last_execution_stamps = None
        if not self._execution_telemetry_enabled():
            return None
        if not str(order_id or "").strip():
            # Candidate lineage is not a Truth Chain join. Without
            # the durable order_id, measurement stays absent rather
            # than keying evidence to the wrong attempt.
            log.warning("execution telemetry decision stamp skipped: %s",
                        "telemetry_stamp_order_id_required")
            return None
        try:
            from datetime import datetime, timezone
            from operations.execution_evidence_stamps import decision_stamp
            now = datetime.now(timezone.utc)
            entry = float(candidate.entry or tick.ask or tick.bid or 0.0)
            stop = float(candidate.stop_loss or 0.0)
            risk = abs(entry - stop) if entry and stop else None
            return decision_stamp(
                account_id=self._scoped_account_id(), venue="mt5",
                order_id=str(order_id), candidate_id=candidate.candidate_id,
                symbol=candidate.symbol,
                side=candidate.direction.value, bid=tick.bid, ask=tick.ask,
                quote_time=now.isoformat(), decision_time=now.isoformat(),
                # The tick's own server clock, raw: quote_time above
                # is host UTC at stamp time, and without tick.time
                # the quote's age and the server offset are both
                # unmeasurable after the fact.
                tick_time=getattr(tick, "time", None),
                tick_time_msc=getattr(tick, "time_msc", None),
                strategy_id=candidate.strategy_id or "",
                risk_distance=risk or None, enabled=True)
        except Exception as exc:  # noqa: BLE001 - measurement only
            log.warning("execution telemetry decision stamp skipped: %s",
                        getattr(exc, "code", type(exc).__name__))
            return None

    def _stamp_submit_ack(self, candidate: TradeCandidate, decision,
                          submit_time, result) -> None:
        if decision is None or not self._execution_telemetry_enabled():
            return
        try:
            from datetime import datetime, timezone
            from operations.execution_evidence_stamps import (
                ack_stamp, stamp_bundle, submit_stamp)
            identity = dict(
                account_id=decision["account_id"], venue="mt5",
                order_id=decision["order_id"],
                candidate_id=candidate.candidate_id,
                symbol=candidate.symbol,
                side=candidate.direction.value)
            submit = submit_stamp(**identity, submit_time=submit_time,
                                  enabled=True)
            ack = None
            if result is not None:
                ack = ack_stamp(
                    **identity, ack_time=datetime.now(timezone.utc).isoformat(),
                    venue_order_ref=getattr(result, "order", "") or "",
                    enabled=True)
            bundle = stamp_bundle(decision, submit, ack, enabled=True)
            self._last_execution_stamps = bundle
            pending = getattr(self, "_pending_execution_stamps", None)
            if pending is None:
                pending = self._pending_execution_stamps = {}
            pending[str(bundle.get("order_id") or "")] = {
                "stamps": bundle, "terminal_reason": "", "attempts": 0}
            while len(pending) > 256:
                pending.pop(next(iter(pending)))
            # Durable twin of the memory queue: a worker restart
            # must not lose a deferred bundle. Best-effort and
            # measurement only; failure keeps the memory copy.
            from operations.execution_telemetry_pending import (
                enqueue_pending_bundle_best_effort)
            enqueue_pending_bundle_best_effort(bundle, enabled=True)
        except Exception as exc:  # noqa: BLE001 - measurement only
            log.warning("execution telemetry submit/ack stamp skipped: %s",
                        getattr(exc, "code", type(exc).__name__))

    def _note_telemetry_terminal(self, order_id: Optional[str],
                                 reason: str) -> None:
        if not reason or not self._execution_telemetry_enabled():
            return
        pending = getattr(self, "_pending_execution_stamps", None) or {}
        entry = pending.get(str(order_id or ""))
        account_id = ""
        if entry is not None:
            entry["terminal_reason"] = str(reason)
            account_id = str(
                (entry.get("stamps") or {}).get("account_id") or "")
        if not account_id:
            account_id = str(
                getattr(self, "_account_scope_id", "") or
                getattr(self, "_account_id_override", "") or "")
        if account_id and order_id:
            try:
                from operations.execution_telemetry_pending import (
                    note_pending_terminal_reason_best_effort)
                note_pending_terminal_reason_best_effort(
                    account_id=account_id, order_id=str(order_id),
                    reason=str(reason), enabled=True)
            except Exception:  # noqa: BLE001 - measurement only
                pass

    def _write_execution_telemetry(
            self, order_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Best-effort telemetry write for pending stamp bundles.

        Flag off returns before importing writer/persistence code.
        A deferred bundle (order row or entry deals not yet in the
        Truth Chain) stays pending for the next history sync; a
        written or permanently refused bundle leaves the queue.
        Failure is logged by code and swallowed: measurement can
        never block or alter execution.
        """
        if not self._execution_telemetry_enabled():
            return None
        pending = getattr(self, "_pending_execution_stamps", None)
        if pending is None:
            pending = self._pending_execution_stamps = {}
        # Restart survival: reload this account's durable pending
        # bundles into memory (memory entries win; they are the
        # same bundle by construction). Scoped identity only --
        # the worker-injected scope or the construction override,
        # never a guessed account.
        scope = str(
            getattr(self, "_account_scope_id", "") or
            getattr(self, "_account_id_override", "") or "")
        if scope:
            try:
                from operations.execution_telemetry_pending import (
                    load_pending_bundles_best_effort)
                for oid, entry in load_pending_bundles_best_effort(
                        account_id=scope,
                        order_id=str(order_id or ""),
                        enabled=True).items():
                    pending.setdefault(oid, entry)
            except Exception:  # noqa: BLE001 - measurement only
                pass
        if not pending:
            return None
        order_ids = ([str(order_id)] if order_id
                     else list(pending.keys()))
        last = None
        for oid in order_ids:
            entry = pending.get(oid)
            if entry is None:
                continue
            try:
                from operations.execution_telemetry_writer import (
                    write_execution_telemetry_best_effort)
                stamps = entry.get("stamps") or {}
                last = write_execution_telemetry_best_effort(
                    account_id=str(stamps.get("account_id") or ""),
                    order_id=oid, stamps=stamps,
                    terminal_reason=str(
                        entry.get("terminal_reason") or ""),
                    enabled=True)
            except Exception as exc:  # noqa: BLE001 - measurement only
                last = {"state": "failed",
                        "code": "telemetry_writer_failed:%s"
                                % type(exc).__name__,
                        "written": False, "live_effect": "none"}
                log.warning("execution telemetry writer skipped: %s",
                            last["code"])
            state = str((last or {}).get("state") or "")
            account_id = str(stamps.get("account_id") or scope or "")
            if state in ("written", "refused", "disabled"):
                pending.pop(oid, None)
                if account_id:
                    try:
                        from operations.\
                            execution_telemetry_pending import (
                                remove_pending_bundle_best_effort)
                        remove_pending_bundle_best_effort(
                            account_id=account_id, order_id=oid,
                            enabled=True)
                    except Exception:  # noqa: BLE001
                        pass
            else:
                entry["attempts"] = int(entry.get("attempts") or 0) + 1
                dropped = entry["attempts"] >= 20
                if account_id:
                    try:
                        from operations.\
                            execution_telemetry_pending import (
                                mark_pending_attempt_best_effort)
                        marked = mark_pending_attempt_best_effort(
                            account_id=account_id, order_id=oid,
                            code=str((last or {}).get("code") or ""),
                            enabled=True)
                        dropped = dropped or bool(
                            marked.get("dropped"))
                    except Exception:  # noqa: BLE001
                        pass
                if dropped:
                    log.warning(
                        "execution telemetry bundle dropped after "
                        "20 deferred attempts: %s",
                        (last or {}).get("code"))
                    pending.pop(oid, None)
        return last

    def place_position(self, candidate: TradeCandidate,
                       decision_kind: RiskDecisionKind,
                       policy: Optional[RiskPolicy] = None,
                       order_id: Optional[str] = None) -> Optional[PositionState]:
        """Execute an approved candidate on the live terminal."""
        mt5 = _mt5()
        # Each attempt speaks for itself: a refusal from an earlier attempt
        # must never be attached to this one (a later fill is not a refusal).
        self._last_rejection = None
        if decision_kind != RiskDecisionKind.APPROVED:
            log.warning(f"refusing unapproved candidate {candidate.candidate_id[:8]}")
            self._last_rejection = RejectionReason.governance(
                "candidate was not approved by the risk gate",
                code="not_approved")
            self._record_refusal(candidate)
            self._p2_record_rejection(
                "governor_veto", action="entry",
                reason_code="not_approved",
                reason=self._last_rejection.reason,
                **self._p2_candidate_snapshot(candidate))
            return None

        if not self.connected:
            log.warning("place_position skipped: MT5 not connected")
            self._last_rejection = RejectionReason.transport(
                "MT5 not connected", code="not_connected")
            self._record_refusal(candidate)
            self._p2_record_rejection(
                "transport_unreachable", action="entry",
                reason_code="not_connected",
                reason=self._last_rejection.reason,
                **self._p2_candidate_snapshot(candidate))
            return None

        # Local hard gate (mirror of governor; independent of Python policy).
        if not self._gate_enable(candidate, policy):
            self._last_rejection = RejectionReason.governance(
                "local hard risk gate refused the candidate",
                code="local_hard_gate")
            self._p2_record_rejection(
                "governor_veto", action="entry",
                reason_code="local_hard_gate",
                reason=self._last_rejection.reason,
                **self._p2_candidate_snapshot(candidate))
            return None

        sym_info = mt5.symbol_info(candidate.symbol)
        if sym_info is None:
            log.error(f"unknown symbol {candidate.symbol}")
            self._last_rejection = RejectionReason.transport(
                f"unknown symbol {candidate.symbol}", code="unknown_symbol")
            self._record_refusal(candidate)
            self._p2_record_rejection(
                "pre_send_validation", action="entry",
                reason_code="unknown_symbol",
                reason=self._last_rejection.reason,
                **self._p2_candidate_snapshot(candidate))
            return None

        # Filling mode: some brokers advertise one mode but only accept
        # another (e.g. XAUUSD here accepts FOK while filling_mode=1). We
        # walk a precedence chain and fall back only on "unsupported mode".
        tick = mt5.symbol_info_tick(candidate.symbol)
        if tick is None:
            log.error(f"no tick for {candidate.symbol}")
            self._last_rejection = RejectionReason.transport(
                f"no tick for {candidate.symbol}", code="no_tick")
            self._record_refusal(candidate)
            self._p2_record_rejection(
                "pre_send_validation", action="entry",
                reason_code="no_tick",
                reason=self._last_rejection.reason,
                **self._p2_candidate_snapshot(candidate))
            return None

        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": candidate.symbol,
            "volume": float(candidate.size),
            "type": (mt5.ORDER_TYPE_BUY if candidate.direction == TradeDirection.LONG
                     else mt5.ORDER_TYPE_SELL),
            "price": (tick.ask if candidate.direction == TradeDirection.LONG else tick.bid),
            "deviation": 20,
            "magic": _SYSTEM_MAGIC,
            "comment": f"{_SYSTEM_COMMENT_PREFIX}{candidate.thesis_id[:8]}",
            "type_time": mt5.ORDER_TIME_GTC,
        }
        if candidate.stop_loss and candidate.stop_loss > 0:
            request["sl"] = float(candidate.stop_loss)
        if candidate.take_profit and candidate.take_profit > 0:
            request["tp"] = float(candidate.take_profit)

        evidence_decision = self._stamp_decision(candidate, tick, order_id)
        submit_time = None
        if evidence_decision is not None:
            from datetime import datetime, timezone
            submit_time = datetime.now(timezone.utc).isoformat()
        result = self._dispatch(request)
        self._stamp_submit_ack(candidate, evidence_decision, submit_time, result)
        if result is None or result.retcode != mt5.TRADE_RETCODE_DONE:
            if (result is None and self._last_rejection
                    and self._last_rejection.rejection_class
                    == RejectionClass.GOVERNANCE):
                self._record_execution(candidate, self._last_rejection.reason)
                self._record_refusal(candidate)
                bus.emit(Event(
                    type=EventType.ORDER_REJECTED,
                    source="execution.mt5",
                    payload={"candidate": candidate.as_dict(),
                             "error": self._last_rejection.reason,
                             "rejection": self._last_rejection.as_dict()},
                ))
                self._note_telemetry_terminal(
                    order_id, self._last_rejection.reason)
                self._write_execution_telemetry(order_id)
                self._p2_dispatch_rejection(
                    "entry", result,
                    self._p2_candidate_snapshot(candidate, request, tick))
                return None
            err = mt5.last_error() if result is None else result.comment
            log.error(f"order_send failed: {err}")
            # The broker answered and refused: this is a venue refusal, not a
            # broken idea and not a connectivity problem. The class and the
            # venue code travel with the error so the pipeline can record
            # "invalid_stops" instead of a generic "rejected".
            self._last_rejection = RejectionReason.venue_send(
                str(err), code=classify_venue_error(str(err)).value)
            self._record_execution(candidate, err)
            self._record_refusal(candidate)
            bus.emit(Event(
                type=EventType.ORDER_REJECTED,
                source="execution.mt5",
                payload={"candidate": candidate.as_dict(), "error": str(err),
                         "rejection": self._last_rejection.as_dict()},
            ))
            self._last_error = f"order_send: {err}"
            self._note_telemetry_terminal(order_id, str(err))
            self._write_execution_telemetry(order_id)
            # P2: retcode raw + broker comment + sealed snapshot.
            # A broker answer is a venue rejection; no answer at
            # all is transport. Never merged.
            if result is not None:
                self._p2_record_rejection(
                    "venue_rejection", action="entry",
                    retcode=getattr(result, "retcode", None),
                    broker_comment=str(
                        getattr(result, "comment", "") or ""),
                    reason_code=self._last_rejection.code,
                    reason=str(err),
                    **self._p2_candidate_snapshot(
                        candidate, request, tick))
            else:
                self._p2_record_rejection(
                    "transport_unreachable", action="entry",
                    reason_code="no_venue_answer", reason=str(err),
                    **self._p2_candidate_snapshot(
                        candidate, request, tick))
            return None

        self._record_execution(candidate, None, result)
        self._stamp_strategy_by_position(result.order, candidate)
        bus.emit(Event(
            type=EventType.ORDER_FILLED,
            source="execution.mt5",
            payload={"candidate": candidate.as_dict(),
                     "ticket": result.order, "price": result.price},
        ))
        # Fetch and store the resulting position from the broker. Its entry
        # price is what the terminal actually booked: `result.price` is 0.0
        # for market sends on this build, and an audit line that says the
        # trade filled at 0.0 is worse than no line at all.
        time.sleep(0.2)
        position = self._find_position_by_ticket(result.order)
        fill_price = (
            getattr(position, "entry_price", None)
            or float(getattr(result, "price", 0.0) or 0.0)
            or float(request.get("price") or 0.0)
        )
        log.info(f"MT5 FILLED {candidate.symbol} {candidate.direction.value} "
                 f"vol={candidate.size} @ {fill_price} (ticket={result.order})")
        # Usually deferred here (entry deals not ingested yet); the
        # bundle stays pending for history sync. Never blocks fill.
        self._write_execution_telemetry(order_id)
        # P2: write-once original sealed trigger for this position
        # (measurement only; failure never affects the fill).
        self._p2_seal_trigger(candidate, position, result, request)
        return position

    def _dispatch(self, request: Dict[str, Any]) -> Any:
        """Send an order/close request, walking the filling-mode chain
        and only switching mode when the broker rejects the current one."""
        mt5 = _mt5()
        self._last_rejection = None
        chain = (
            getattr(mt5, "ORDER_FILLING_FOK", 0),
            getattr(mt5, "ORDER_FILLING_IOC", 1),
            getattr(mt5, "ORDER_FILLING_RETURN", 2),
            getattr(mt5, "ORDER_FILLING_BOC", 3),
        )
        result = None
        for filling in chain:
            refusal = self._live_execution_refusal()
            if refusal:
                self._last_error = refusal[1]
                self._last_rejection = RejectionReason.governance(
                    refusal[1], code=refusal[0])
                log.warning("live MT5 order refused: %s", refusal[1])
                return None
            request["type_filling"] = filling
            result = mt5.order_send(request)
            if result is not None and result.retcode == mt5.TRADE_RETCODE_DONE:
                return result
            ret = getattr(result, "retcode", None)
            msg = f"{getattr(result, 'comment', '') or ''} {mt5.last_error() or ''}"
            if ret != 10022 and not ("filling" in msg.lower() and "support" in msg.lower()):
                # Real rejection (not a filling-mode fallback): stop here.
                break
        if result is None:
            return None
        return result

    def _live_execution_refusal(self) -> Optional[tuple[str, str]]:
        """Return the reason a live MT5 order is not currently authorized."""
        from operations.live_engine import mt5_live_armed

        if not mt5_live_armed():
            return "mt5_live_consent_off", "MT5 live consent is not enabled"
        try:
            from accounts.live_authorization import account_live_authorizations

            authorization = account_live_authorizations.session_status(
                self.live_identity())
        except Exception as exc:  # noqa: BLE001 - authorization must fail closed
            log.error("account live authorization check failed: %s", exc)
            return ("account_live_authorization_unavailable",
                    "account live authorization could not be verified")
        if not authorization.get("authorized"):
            return (
                "account_live_authorization_required",
                str(authorization.get("reason")
                    or "account live authorization is required"),
            )
        return None

    def _gate_enable(self, candidate: TradeCandidate, policy) -> bool:
        # Pass this terminal's identity so the shadow window guard
        # measures with the account's real toggles (registry matcher
        # and account-row lookup both accept login@server), not the
        # approved defaults. Shadow only: never a veto reason.
        account_id = (f"{self.login}@{self.server}"
                      if self.login and self.server else None)
        d = self._gate.veto_reason(candidate, policy,
                                   account_id=account_id)
        if d.kind != RiskDecisionKind.APPROVED:
            log.warning(f"local MT5 gate vetoed {candidate.candidate_id[:8]}: {d.reason}")
            return False
        return True

    def close_position(self, position_id: str,
                       policy: Optional[RiskPolicy] = None) -> bool:
        """Close an open position fully on the live terminal."""
        if not self.connected:
            log.warning("close_position skipped: MT5 not connected")
            return False
        pos = state.get_position(position_id)
        if pos is None:
            return False
        mt5 = _mt5()
        tick = mt5.symbol_info_tick(pos.symbol)
        if tick is None:
            return False
        close_type = (mt5.ORDER_TYPE_SELL if pos.direction == TradeDirection.LONG
                      else mt5.ORDER_TYPE_BUY)
        req = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": pos.symbol,
            "volume": float(pos.volume),
            "type": close_type,
            "position": int(position_id),
            "price": tick.bid if close_type == mt5.ORDER_TYPE_SELL else tick.ask,
            "deviation": 20,
            "magic": _SYSTEM_MAGIC,
            "comment": f"{_SYSTEM_COMMENT_PREFIX}close",
            "type_time": mt5.ORDER_TIME_GTC,
        }
        # P2: manager decision arrival stamp BEFORE dispatch
        # (best-effort; a failed stamp never blocks the close).
        self._p2_manager_decision_stamp(
            pos, tick, "close", float(pos.volume))
        result = self._dispatch(req)
        ok = result is not None and result.retcode == mt5.TRADE_RETCODE_DONE
        if ok:
            try:
                self._recent_closed_ids.append(int(position_id))
            except (TypeError, ValueError):
                pass  # non-numeric ids never come from a real broker terminal
            state.close_position(position_id, req["price"])
            bus.emit(Event(
                type=EventType.POSITION_CLOSED,
                source="execution.mt5",
                payload={"position_id": position_id, "price": req["price"]},
            ))
            log.info(f"MT5 closed position {position_id}")
        else:
            self._last_error = (
                self._last_rejection.reason
                if self._last_rejection
                and self._last_rejection.rejection_class == RejectionClass.GOVERNANCE
                else str(result.comment if result else mt5.last_error()))
            log.error(f"close failed: {self._last_error}")
            self._p2_dispatch_rejection("close", result, {
                "symbol": pos.symbol,
                "side": "sell" if close_type == mt5.ORDER_TYPE_SELL
                        else "buy",
                "volume": req["volume"],
                "requested_price": req["price"],
                "deviation": req["deviation"],
                "filling_mode": req.get("type_filling"),
                "sealed_stop": pos.sl, "sealed_target": pos.tp,
                "arrival_bid": getattr(tick, "bid", None),
                "arrival_ask": getattr(tick, "ask", None),
                "arrival_tick_time_raw": getattr(tick, "time", None),
                "venue_position_ref": str(position_id),
            })
        return ok

    def modify_position(self, position_id: str,
                        new_sl: Optional[float] = None,
                        new_tp: Optional[float] = None) -> bool:
        """Modify SL and/or TP on an open live position (TRADE_ACTION_SLTP)."""
        if not self.connected:
            return False
        pos = state.get_position(position_id)
        if pos is None:
            return False
        mt5 = _mt5()
        req = {
            "action": mt5.TRADE_ACTION_SLTP,
            "symbol": pos.symbol,
            "position": int(position_id),
            "sl": float(new_sl) if new_sl is not None else float(pos.sl or 0),
            "tp": float(new_tp) if new_tp is not None else float(pos.tp or 0),
            "magic": _SYSTEM_MAGIC,
        }
        before_sl, before_tp = pos.sl, pos.tp
        # P2 rejection capture (measurement only): arrival tick at
        # the modify decision, fetched before dispatch only when
        # telemetry is on. Best-effort -- a missing/raising tick
        # records arrival null named unmeasurable and the modify
        # proceeds exactly as before; prices sent, timing of the
        # dispatch itself and retry behaviour are unchanged.
        decision_at = time.time()
        arrival_tick = None
        if self._execution_telemetry_enabled():
            try:
                arrival_tick = mt5.symbol_info_tick(pos.symbol)
            except Exception:  # noqa: BLE001 - measurement only
                log.exception(
                    "p2 modify arrival tick failed "
                    "(named, swallowed)")
                arrival_tick = None
        result = self._dispatch(req)
        ok = result is not None and result.retcode == mt5.TRADE_RETCODE_DONE
        if ok:
            if new_sl is not None:
                pos.sl = new_sl
            if new_tp is not None:
                pos.tp = new_tp
            pos.last_update = time.time()
            state.update_position(pos)
            log.debug(f"MT5 modified {position_id}: sl={pos.sl} tp={pos.tp}")
            # P2: append the modification event to the trigger
            # chain (measurement only, never raises).
            if self._execution_telemetry_enabled():
                try:
                    account_id = self._scoped_account_id()
                    if account_id:
                        self._p2_note_modification(
                            account_id, str(position_id),
                            before=(before_sl, before_tp),
                            after=(pos.sl, pos.tp),
                            source="manager_modify_position")
                        self._p2_cache("_p2_trigger_cache")[
                            str(position_id)] = (pos.sl, pos.tp)
                except Exception:  # noqa: BLE001 - measurement only
                    log.exception(
                        "p2 modification note failed "
                        "(named, swallowed)")
        else:
            reason = (self._last_rejection.reason
                      if self._last_rejection
                      and self._last_rejection.rejection_class
                      == RejectionClass.GOVERNANCE
                      else getattr(result, "comment", ""))
            log.warning(f"MT5 modify failed: {reason}")
            self._p2_dispatch_rejection("modify", result, {
                "symbol": pos.symbol,
                "side": ("long" if pos.direction == TradeDirection.LONG
                         else "short"),
                "volume": pos.volume or None,
                "sealed_stop": req["sl"] or None,
                "sealed_target": req["tp"] or None,
                "pre_modify_sl": before_sl,
                "pre_modify_tp": before_tp,
                "pre_modify_source": "position_state_pre_modify",
                "arrival_bid": getattr(arrival_tick, "bid", None),
                "arrival_ask": getattr(arrival_tick, "ask", None),
                "arrival_tick_time_raw": getattr(
                    arrival_tick, "time", None),
                "decision_at": decision_at,
                "filling_mode": req.get("type_filling"),
                "venue_position_ref": str(position_id),
            })
        return ok

    def close_partial(self, position_id: str,
                      volume: float,
                      policy: Optional[RiskPolicy] = None,
                      condition_price: Optional[float] = None,
                      condition_source: str = "") -> bool:
        """Close a fraction of an open position (ladder partial-exit).

        ``condition_price``/``condition_source`` are measurement-only
        (the manager's ladder tp2 level): they reach only the P2
        decision stamp, never the request price/volume/timing.
        """
        if not self.connected or volume <= 0:
            return False
        pos = state.get_position(position_id)
        if pos is None:
            return False
        mt5 = _mt5()
        tick = mt5.symbol_info_tick(pos.symbol)
        if tick is None:
            return False
        close_type = (mt5.ORDER_TYPE_SELL if pos.direction == TradeDirection.LONG
                      else mt5.ORDER_TYPE_BUY)
        req = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": pos.symbol,
            "volume": round(float(volume), 2),
            "type": close_type,
            "position": int(position_id),
            "price": tick.bid if close_type == mt5.ORDER_TYPE_SELL else tick.ask,
            "deviation": 20,
            "magic": _SYSTEM_MAGIC,
            "comment": f"{_SYSTEM_COMMENT_PREFIX}partial",
            "type_time": mt5.ORDER_TIME_GTC,
        }
        # P2: manager decision arrival stamp BEFORE dispatch.
        self._p2_manager_decision_stamp(
            pos, tick, "partial_close", round(float(volume), 2),
            condition_price=condition_price,
            condition_source=condition_source)
        result = self._dispatch(req)
        ok = result is not None and result.retcode == mt5.TRADE_RETCODE_DONE
        if ok:
            remaining = round(pos.volume - volume, 2)
            realized = (req["price"] - pos.entry_price) * volume * (
                1 if pos.direction == TradeDirection.LONG else -1)
            pos.volume = remaining
            # Book the partial result into the daily guard immediately; the
            # volume is already reduced so the final close only adds the last
            # piece (no double count) - E4 appendix B.
            state.settle_realized(position_id, realized)
            if remaining < 1e-6:
                state.close_position(position_id, req["price"])
            else:
                state.update_position(pos)
            log.info(f"MT5 partial close {position_id}: {volume} @ {req['price']}")
        else:
            reason = (self._last_rejection.reason
                      if self._last_rejection
                      and self._last_rejection.rejection_class
                      == RejectionClass.GOVERNANCE
                      else getattr(result, "comment", ""))
            log.warning(f"MT5 partial close failed: {reason}")
            self._p2_dispatch_rejection("partial_close", result, {
                "symbol": pos.symbol,
                "side": "sell" if close_type == mt5.ORDER_TYPE_SELL
                        else "buy",
                "volume": req["volume"],
                "requested_price": req["price"],
                "deviation": req["deviation"],
                "filling_mode": req.get("type_filling"),
                "sealed_stop": pos.sl, "sealed_target": pos.tp,
                "arrival_bid": getattr(tick, "bid", None),
                "arrival_ask": getattr(tick, "ask", None),
                "arrival_tick_time_raw": getattr(tick, "time", None),
                "venue_position_ref": str(position_id),
            })
        return ok

    def _find_position_by_ticket(self, ticket: int) -> Optional[PositionState]:
        for _ in range(5):
            self.sync_positions()
            pos = state.get_position(str(ticket))
            if pos is not None:
                return pos
            time.sleep(0.3)
        return None

    # ------------------------------------------------------------------
    # History -> Experience Memory
    # ------------------------------------------------------------------
    def sync_history(self, days: int = 7) -> List[Dict[str, Any]]:
        """Pull closed deals and commit them into the Experience Ledger."""
        mt5 = _mt5()
        # Gate before the ledger hydrate and before any history query:
        # a foreign session's deals/orders must not be booked under the
        # scoped account, and no deal id may be marked seen, so the
        # correct session can still ingest this window later. This
        # covers the deals path, the filled-orders fallback, and the
        # recent-closed position-keyed fallback below.
        if not self._gate_sync_identity(mt5, "sync_history"):
            return []
        self._last_error = ""

        # history_*_get interprets timestamps in the *server's local zone*,
        # not UTC. A UTC-clamped window silently drops the most recent
        # hours of activity, so pad both ends (covers GMT+/- few hours).
        now = time.time()
        slack = int(4 * 3600)
        from_date = int(now - days * 86400 - slack)

        # A fresh process replays the window from scratch. Hydrate the ledger
        # first so its id index already holds the deals persistence knows
        # about: otherwise every restart re-counts the same fills as new
        # experience and re-teaches the schools lessons they already learned.
        from learning.experience import ledger
        ledger.load_from_db()

        def _deals_of_from_window() -> Any:
            return mt5.history_deals_get(from_date, int(now + slack))

        def _orders_of_from_window() -> Any:
            return mt5.history_orders_get(from_date, int(now + slack))

        deals = _deals_of_from_window()
        if deals is None:
            # Some builds/servers disable history_deals while orders work:
            # fall back to reconstructing rounds from filled orders.
            err = mt5.last_error()
            orders = _orders_of_from_window()
            if orders is None:
                self._last_error = str(err)
                self._write_execution_telemetry()
                return []
            self._last_error = None
            records: List[Dict[str, Any]] = []
            for o in orders:
                if getattr(o, "state", None) != mt5.ORDER_STATE_FILLED:
                    continue
                records.append(self._order_to_record(o))
            self._sync_stats["history"] = len(records)
            self._write_execution_telemetry()
            return records

        records: List[Dict[str, Any]] = []
        for d in deals:
            deal_id = getattr(d, "deal", None) or getattr(d, "ticket", None)
            if deal_id is not None and deal_id in self._seen_deals:
                continue
            # Only actual deal closes (not entry/balance ops worth recording).
            if d.entry in (0, 1) and d.type in (0, 1):  # market entries & exits
                if deal_id is not None:
                    self._seen_deals.add(deal_id)
                records.append(self._deal_to_record(d))

        # Position-keyed lookup ignores the calendar entirely and returns a
        # closed round's deals even when the window query came back empty
        # (timezone gap or terminal cache still warming up).
        if not records and self._recent_closed_ids:
            seen = set()
            for pid in self._recent_closed_ids:
                extra = mt5.history_deals_get(position=int(pid))
                if extra is None:
                    continue
                for d in extra:
                    did = getattr(d, "deal", 0)
                    if d.entry in (0, 1) and d.type in (0, 1) \
                            and did not in seen and did not in self._seen_deals:
                        seen.add(did)
                        self._seen_deals.add(did)
                        records.append(self._deal_to_record(d))
            self._recent_closed_ids = []

        self._sync_stats["history"] = len(records)
        # Entry deals were persisted by _deal_to_record above; a
        # pending stamp bundle may now be measurable. Flag off is a
        # no-op before any writer/persistence import.
        self._write_execution_telemetry()
        return records

    def _classify_origin(self, magic: Any = None, comment: Any = None) -> str:
        comment_text = str(comment or "")
        if magic == _SYSTEM_MAGIC or comment_text.startswith(_SYSTEM_COMMENT_PREFIX):
            return "system"
        if magic in (None, 0, "") and not comment_text:
            return "manual"
        return "manual"

    def _origin_meta(self, row: Any) -> Dict[str, Any]:
        magic = getattr(row, "magic", None)
        comment = getattr(row, "comment", "")
        return {
            "origin": self._classify_origin(magic=magic, comment=comment),
            "magic": magic,
            "comment": comment,
        }

    def _stamp_strategy_by_position(self, ticket: Any,
                                    candidate: TradeCandidate) -> None:
        """Remember ticket -> strategy_id so history deals replay it (E1)."""
        sid = getattr(candidate, "strategy_id", None)
        if not sid:
            return
        try:
            self._strategy_by_position[int(ticket)] = str(sid)
        except (TypeError, ValueError):
            pass

    def _venue_realized_pnl(self, position_id: str) -> Optional[float]:
        """The venue's realized result for one position, from its deals.

        Sums profit + commission + swap of the position's exit deals
        (OUT/INOUT/OUT_BY) exactly as the terminal reports them, using the
        position-keyed history query (calendar-free). Commission and swap are
        SIGNED venue figures, so they are added -- the same arithmetic
        `_deal_to_record` uses. Profit alone understated a close that paid
        swap (trip #12: +20.11 profit, -5.10 swap, true +15.01). Returns
        None when the terminal cannot answer, so callers fall back to their
        price estimate instead of inventing a figure.
        """
        try:
            deals = _mt5().history_deals_get(position=int(position_id))
        except Exception:  # noqa: BLE001 - history is best-effort truth
            return None
        if not deals:
            return None
        total = 0.0
        found = False
        for d in deals:
            if int(getattr(d, "entry", 0) or 0) not in (1, 2, 3):
                continue
            total += (float(getattr(d, "profit", 0.0) or 0.0)
                      + float(getattr(d, "commission", 0.0) or 0.0)
                      + float(getattr(d, "swap", 0.0) or 0.0))
            found = True
        return total if found else None

    def _strategy_of_position(self, row: Any) -> Optional[str]:
        """Best-effort strategy provenance for a history row (deal/order)."""
        pid = getattr(row, "position", None)
        if pid is None:
            pid = getattr(row, "position_id", None)
        try:
            return self._strategy_by_position.get(int(pid))
        except (TypeError, ValueError):
            return None

    def _record_execution(self, candidate: TradeCandidate,
                          error: Optional[str] = None,
                          result: Any = None) -> None:
        """Commit an execution attempt into the Experience Ledger (memory)."""
        from learning.experience import ExperienceRecord, ledger

        filled = result is not None and error is None
        metadata = {
            "origin": "system",
            "magic": _SYSTEM_MAGIC,
            "comment": f"{_SYSTEM_COMMENT_PREFIX}{candidate.thesis_id[:8]}",
        }
        if self._account_scope_id:
            metadata["account_id"] = self._account_scope_id
        sid = getattr(candidate, "strategy_id", None)
        if sid:
            metadata["strategy_id"] = str(sid)
        # The refusal is classified, not flattened: a broker refusal
        # ("Invalid stops") is an execution problem, a governor veto is a
        # risk decision, and a dead terminal is a transport problem. The
        # class is what later learning can be conditioned on.
        rejection = self._last_rejection
        if error and rejection is None:
            rejection = RejectionReason.from_error(str(error))
        # Every attempt is its own event: the same candidate may be attempted
        # more than once (retry after a refusal, a second signal), and the
        # ledger is keyed by record_id. A candidate-only id made the second
        # attempt overwrite the first one's evidence.
        ts = time.time()
        record = ExperienceRecord(
            record_id=f"exec:{candidate.candidate_id}:{int(ts * 1000)}",
            decision_id=candidate.candidate_id,
            timestamp=ts,
            candidate_id=candidate.candidate_id,
            thesis_id=candidate.thesis_id,
            actual_result={
                "pnl": 0.0,
                "filled": filled,
                "symbol": candidate.symbol,
                "direction": candidate.direction.value,
                "rejection_reason": error,
                "rejection_class": (rejection.rejection_class.value
                                    if rejection else RejectionClass.NONE.value),
                "rejection_code": (rejection.code if rejection else ""),
                "source": "mt5",
                "origin": "system",
            },
            metadata=metadata,
        )
        if error:
            record.error_classification = _error_type_for(rejection)
        ledger.record(record)
        self._sync_stats["execution_attempts"] = (
            self._sync_stats.get("execution_attempts", 0) + 1)

    def _deal_to_record(self, d: Any) -> Dict[str, Any]:
        from learning.experience import ErrorType, ExperienceRecord, ledger

        direction = TradeDirection.LONG if d.type == 0 else TradeDirection.SHORT
        pnl = d.profit + (d.commission or 0) + (d.swap or 0)
        deal_id = getattr(d, "ticket", None) or getattr(d, "deal", 0)
        origin_meta = self._origin_meta(d)
        metadata = dict(origin_meta)
        sid = self._strategy_of_position(d)
        if sid:
            metadata["strategy_id"] = sid
        account_ref = self._account_ref or (str(self.login) if self.login else "")
        if account_ref:
            metadata["account"] = str(account_ref)
        if self._account_scope_id:
            metadata["account_id"] = self._account_scope_id
        # `d.time` is a server-local epoch; canonical timestamps are UTC.
        # Same measured correction as position open_time, applied at
        # ingestion so the ledger and the durable deal row agree.
        measured_offset_s, offset_source = self._offset_measurement()
        offset_s = measured_offset_s or 0.0
        from operations.management_proof import (
            deal_close_reason, deal_close_reason_raw)
        metadata["close_reason"] = deal_close_reason(
            getattr(d, "reason", None))
        metadata["close_reason_raw"] = deal_close_reason_raw(
            getattr(d, "reason", None))
        metadata["venue_time_raw"] = float(d.time)
        metadata["executed_at_clock_source"] = (
            "venue_server_converted_utc"
            if measured_offset_s is not None
            else "venue_server_raw_offset_unmeasurable")
        metadata["server_utc_offset_seconds"] = measured_offset_s
        metadata["offset_source"] = offset_source
        record = ExperienceRecord(
            record_id=(f"mt5:{self._account_scope_id}:{deal_id}"
                       if self._account_scope_id else f"mt5:{deal_id}"),
            decision_id=f"mt5-deal:{deal_id}",
            timestamp=d.time - offset_s,
            actual_result={
                "pnl": round(pnl, 2),
                "filled": True,
                "symbol": d.symbol,
                "volume": d.volume,
                "price": d.price,
                "direction": direction.value,
                "source": "mt5",
                "origin": origin_meta["origin"],
                # MT5 deal entry: 0 in, 1 out, 2 in/out, 3 out by. A deal is a
                # fill either way, but only an out deal closes a position --
                # the truth plane must not read an entry as a closed trade.
                "deal_entry": int(getattr(d, "entry", 1)),
            },
            slippage=0.0,
            fees=float(d.commission or 0) + float(d.swap or 0),
            metadata=metadata,
        )
        record.error_classification = (
            ErrorType.EXPECTED_LOSS if pnl < 0 else None
        )
        if ledger.record(record):
            self._sync_stats["experienced"] = (
                self._sync_stats.get("experienced", 0) + 1)
        try:
            acct = self._scoped_account_id()
            if acct:
                from execution.trade_persistence import persist_mt5_deal
                persist_mt5_deal(
                    d, account_id=acct, strategy_id=str(sid or ""),
                    server_utc_offset_seconds=measured_offset_s,
                    offset_source=offset_source)
                # P2: three-price close measurement for exit deals
                # (measurement only; manual closes are counted as
                # excluded, never decomposed or reattributed).
                self._p2_close_measurement_for_deal(
                    d, acct, str(sid or ""), measured_offset_s,
                    offset_source)
        except Exception:  # noqa: BLE001
            pass
        return record.as_dict()

    def _order_to_record(self, o: Any) -> Dict[str, Any]:
        """Ledger entry reconstructed from a filled history order when the
        deals API is unavailable (history_deals_get returns -2 on some
        builds); profit is unknown, so we record the trade shape only."""
        from learning.experience import ExperienceRecord, ledger

        direction = TradeDirection.LONG if o.type in (0, 2) else TradeDirection.SHORT
        origin_meta = self._origin_meta(o)
        metadata = dict(origin_meta)
        sid = self._strategy_of_position(o)
        if sid:
            metadata["strategy_id"] = sid
        account_ref = self._account_ref or (str(self.login) if self.login else "")
        if account_ref:
            metadata["account"] = str(account_ref)
        if self._account_scope_id:
            metadata["account_id"] = self._account_scope_id
        # time_done/time_setup are server-local epochs, like deal.time.
        # A missing time stays 0 (unknown), never a negative epoch.
        raw_ts = getattr(o, "time_done", 0) or getattr(o, "time_setup", 0)
        measured_offset_s, offset_source = self._offset_measurement()
        metadata["venue_time_raw"] = float(raw_ts) if raw_ts else None
        metadata["executed_at_clock_source"] = (
            "venue_server_converted_utc"
            if measured_offset_s is not None
            else "venue_server_raw_offset_unmeasurable")
        metadata["server_utc_offset_seconds"] = measured_offset_s
        metadata["offset_source"] = offset_source
        record = ExperienceRecord(
            record_id=(f"mt5o:{self._account_scope_id}:{o.ticket}"
                       if self._account_scope_id else f"mt5o:{o.ticket}"),
            decision_id=f"mt5-order:{o.ticket}",
            timestamp=(raw_ts - (measured_offset_s or 0.0)
                       if raw_ts else 0),
            actual_result={
                "pnl": None,
                "filled": True,
                "symbol": o.symbol,
                "volume": o.volume,
                "price": o.price_open,
                "direction": direction.value,
                "source": "mt5-orders",
                "origin": origin_meta["origin"],
            },
            slippage=0.0,
            fees=0.0,
            metadata=metadata,
        )
        if ledger.record(record):
            self._sync_stats["experienced"] = (
                self._sync_stats.get("experienced", 0) + 1)
        return record.as_dict()

    # ------------------------------------------------------------------
    # Live candles (feed for the intelligence/pipeline stages)
    # ------------------------------------------------------------------
    def _symbol_missing_from_venue(self, mt5, symbol: str) -> bool:
        """True only when a *connected* terminal says it does not know `symbol`.

        The CEX paper loop reads BTCUSDT/ETHUSDT from this FX/metals terminal
        every cycle. That is a configuration fact, not a terminal fault, and it
        used to be recorded as one: `last_error` is the operator's connection
        health, and a warning per pass buries the warnings that matter.

        A terminal that has lost its link answers `symbol_info() is None` for
        every symbol, so that case must stay a fault -- hence the connected
        check first. Anything unexpected also stays a fault: claiming a venue
        does not offer a symbol is the stronger, quieter claim, so it needs the
        evidence.
        """
        try:
            info = mt5.terminal_info()
            if info is None or not bool(getattr(info, "connected", False)):
                return False
            return mt5.symbol_info(symbol) is None
        except Exception:  # noqa: BLE001
            return False

    def fetch_candles(self, symbol: str, timeframe: str = "M15",
                      count: int = 300, start_pos: int = 0) -> List[Candle]:
        """Pull real candles from the terminal into canonical Candle objects.

        Accepts any timeframe spelling (`15m`, `TIMEFRAME_M15`) and returns the
        canonical vocabulary, so a window can never mix MT5 constants with venue
        interval strings. `start_pos` selects a historical MT5 bar offset.
        """
        start_pos = int(start_pos)
        if start_pos < 0:
            raise ValueError("start_pos must be non-negative")
        tf_name = canonical_timeframe(timeframe)
        mt5 = _mt5()
        # Venue bars from a foreign session are another broker's
        # history; refuse them under this account's scope.
        if not self._gate_sync_identity(mt5, "fetch_candles"):
            return []
        tf = getattr(mt5, f"TIMEFRAME_{tf_name}", mt5.TIMEFRAME_M15)
        rates = mt5.copy_rates_from_pos(symbol, tf, start_pos, count)
        if rates is None or len(rates) == 0:
            if self._symbol_missing_from_venue(mt5, symbol):
                if symbol not in self._unoffered_symbols:
                    self._unoffered_symbols.add(symbol)
                    log.info(
                        f"copy_rates skipped for {symbol}: this terminal does "
                        "not offer the symbol")
                return []
            self._last_error = str(mt5.last_error())
            log.warning(f"copy_rates failed for {symbol}: {self._last_error}")
            return []
        # Bar times are RAW venue server epochs, deliberately not
        # converted here (conversion is a separate decision and
        # would shift every historical series). They are labelled
        # with their clock and the measured offset so a consumer
        # aligning bars to UTC session/news windows can see the
        # +1h instead of silently inheriting it.
        measured_offset_s, _offset_source = self._offset_measurement()
        candles = [
            Candle(symbol=canonical_symbol(symbol), timeframe=tf_name,
                   time=int(r["time"]),
                   open=float(r["open"]), high=float(r["high"]),
                   low=float(r["low"]), close=float(r["close"]),
                   volume=float(r["real_volume"] or 0), tick_volume=float(r["tick_volume"]),
                   clock_source="venue_server_raw",
                   server_utc_offset_seconds=measured_offset_s)
            for r in rates
        ]
        self._sync_stats["candles_fetched"] = (
            self._sync_stats.get("candles_fetched", 0) + len(candles))
        return candles

    def run_sync_cycle(self, symbols: Optional[List[str]] = None) -> Dict[str, int]:
        """One full live reconciliation pass:
        account -> symbols -> market -> positions -> history -> experience."""
        if not self._lazy_connect_if_possible():
            return {"connected": False, "last_error": self._last_error}
        # Whole-cycle quarantine: a foreign/unreadable session ingests
        # nothing this cycle -- no account, baseline, symbols, market,
        # positions, history, or durable write. Each step below also
        # re-gates on its own read, so a mid-cycle switch is caught at
        # the next ingestion path.
        if not self._gate_sync_identity(_mt5(), "run_sync_cycle"):
            return {**self._sync_stats, "connected": True,
                    "last_error": self._last_error}
        account = self.sync_account()
        if account is not None:
            # The polling path observes: one venue reading folds into the
            # durable challenge baseline (peak/day/trading-days). The
            # governor deliberately does NOT observe -- a veto must not
            # move the reference points the next veto is measured against
            # -- so this reconciliation pass is the only live writer.
            # Best effort: a failed observation must never break the sync
            # cycle (see _observe_challenge_baseline).
            self._observe_challenge_baseline(account)
        if symbols is None:
            symbols = self.sync_symbols()
        if symbols:
            self.sync_market_all(symbols[:100])
        self.sync_positions()
        self.sync_history()
        self._durable_sync_best_effort()
        return self._sync_stats

    def _observe_challenge_baseline(self, account: AccountState,
                                    *, now: Optional[float] = None) -> None:
        """Fold this sync's account reading into the durable baseline.

        One observation per sync cycle at most, throttled to
        `_baseline_observe_min_interval_s` (60s by default): the peak,
        the day's start and the trading-day count advance from venue
        facts, so the challenge verdict's trailing drawdown stops
        measuring from `start_equity` (a static rule wearing the
        trailing name) once a real peak exists. The governor's own
        in-memory peak (`state.risk.peak_equity`) is untouched by this
        -- it already advances on every sync_account.

        Day boundary: a REGISTERED broker offset (a provider term) rolls
        the day on the broker's midnight; with none registered the day
        rolls on the UTC day window the trading tables use, passed as an
        explicit `day_epoch` -- never as a 0.0 offset, so the stored
        epoch never claims to be a broker day nobody registered, and
        never from a live-measured offset, which is a verdict-path input
        that can flap across a DST change or a reconnect. A persisted
        day must come from a registered term or the system's UTC window.

        Never raises: a zero reading, an unresolvable policy, a missing
        store, or a failed write all skip silently (debug-logged), so a
        broken observation path degrades to the old behaviour -- the
        baseline simply does not advance -- instead of taking the sync
        cycle down with it. `now` is an injection point for tests.
        """
        try:
            login = int(getattr(account, "login", 0) or 0)
        except (TypeError, ValueError):
            return
        if login <= 0:
            return
        # The baseline is keyed by login and folds equity into durable
        # peak/day marks: a foreign reading must never move this
        # account's reference points. Verified from the reading itself;
        # in the sync cycle sync_account has already gated the same
        # terminal read.
        if not self._identity_gate_verdict(
                "observe_challenge_baseline", login,
                getattr(account, "server", None), True):
            return
        equity = float(getattr(account, "equity", 0.0) or 0.0)
        balance = float(getattr(account, "balance", 0.0) or 0.0)
        if equity <= 0 and balance <= 0:
            # A terminal reporting nothing (or a dead attach) must not
            # fold a zero into the low-water marks: a 0 peak/low would
            # make every later drawdown read as a breach from nothing.
            return
        stamp = float(now if now is not None else time.time())
        if stamp - float(self._last_baseline_observe_at or 0.0) < \
                float(self._baseline_observe_min_interval_s):
            return
        try:
            from challenge.live import live_policy
            from challenge.service import challenge_service as svc
        except Exception:  # noqa: BLE001 - observation is best-effort
            return
        kwargs: Dict[str, Any] = {}
        try:
            policy = live_policy()
            offset = getattr(policy, "server_utc_offset_hours", None)
        except Exception:  # noqa: BLE001 - no registered offset: UTC day
            offset = None
        if offset is not None:
            kwargs["server_utc_offset_hours"] = float(offset)
        else:
            kwargs["day_epoch"] = int(stamp // 86400)
        try:
            svc.observe(str(login), equity=equity, balance=balance,
                        margin=float(getattr(account, "margin", 0.0) or 0.0),
                        # Positions sync later in this same cycle, so no
                        # open-risk figure exists yet at this point; the
                        # baseline stores it but nothing reads it back --
                        # evaluate() passes the current reading's own value.
                        open_risk=0.0, **kwargs)
        except Exception:  # noqa: BLE001 - observation never breaks sync
            log.debug("challenge baseline observation failed", exc_info=True)
            return
        self._last_baseline_observe_at = stamp

    def _durable_sync_best_effort(self) -> None:
        """Persist canonical in-memory state and derive round trips/cycles.

        Best-effort and throttled: never breaks the live sync cycle. This closes
        part of the execution-truth gap by ensuring orders/positions/deals have a
        durable footprint and recomputable performance artifacts.
        """
        # Durable writes are ingestion too: persisting canonical state
        # or rebuilding round trips/cycles for the scoped account while
        # the terminal holds a foreign session would cement the wrong
        # attribution. Refuse before any persist/rebuild.
        if not self._gate_sync_identity(_mt5(), "durable_sync"):
            return
        acct = self._scoped_account_id()
        if not acct:
            return
        now = time.time()
        last = float(getattr(self, "_last_durable_reconcile_at", 0.0) or 0.0)
        try:
            from execution.trade_persistence import persist_account_state
            persisted = persist_account_state(acct)
            self._sync_stats["durable_orders"] = persisted.get("orders", 0)
            self._sync_stats["durable_positions"] = persisted.get("positions", 0)
        except Exception:  # noqa: BLE001
            pass
        # Rebuild round trips/cycles periodically to bound cost.
        if now - last < 60.0:
            return
        try:
            from execution.trade_persistence import rebuild_round_trips_and_cycles
            result = rebuild_round_trips_and_cycles(acct)
            self._last_durable_reconcile_at = now
            if isinstance(result, dict):
                self._sync_stats["round_trips_upserted"] = result.get("round_trips_upserted", 0)
                self._sync_stats["cycles_upserted"] = result.get("cycles_upserted", 0)
        except Exception:  # noqa: BLE001
            self._last_durable_reconcile_at = now

    def start_watcher(self, interval_seconds: float = 5.0,
                      symbols: Optional[List[str]] = None) -> bool:
        """Background reconciliation loop; no-op without credentials."""
        if not self.available:
            log.warning("Live MT5 watcher inactive: no credentials in .env")
            return False
        if self._watcher_active:
            return True

        def _run() -> None:
            while not self._stop.is_set():
                try:
                    stats = self.run_sync_cycle(symbols)
                    if self._connected_at:
                        log.debug(f"MT5 cycle: {stats}")
                except Exception:  # noqa: BLE001
                    log.exception("MT5 sync cycle failed")
                self._stop.wait(interval_seconds)

        self._watcher_active = True
        self._stop.clear()
        t = threading.Thread(target=_run, name="mt5-live-watcher", daemon=True)
        t.start()
        log.info(f"Live MT5 watcher started (interval={interval_seconds}s)")
        return True

    def stop_watcher(self) -> None:
        self._stop.set()
        self._watcher_active = False

    # ------------------------------------------------------------------
    # Status helpers
    # ------------------------------------------------------------------
    def status(self) -> Dict[str, Any]:
        return {
            "available": self.available,
            "connected": self.connected,
            "attach_mode": self._attach_mode,
            "login": self.login,
            "session_login": self._live_session_login(),
            "terminal_config_login": self._terminal_config_login() or None,
            "server": self.server,
            "account_id": self.account_id(),
            "trade_allowed": self._trade_allowed(),
            "last_error": self._last_error,
            "last_rejection": (self._last_rejection.as_dict()
                               if self._last_rejection else None),
            "connected_at": self._connected_at,
            "identity_gate": self._sync_stats.get("identity_gate"),
            "sync_stats": self._sync_stats,
        }

    def _trade_allowed(self) -> Optional[bool]:
        """Whether the terminal currently permits automated trading."""
        if not self.connected:
            return None
        try:
            ti = _mt5().terminal_info()
            return bool(ti and ti.trade_allowed)
        except Exception:  # noqa: BLE001
            return None

    def _evaluation_scope(self) -> Optional[Dict[str, Any]]:
        """The account scope for the evaluation-halt gate, read live.

        Defense in depth behind the desk's wiring: the terminal's own
        `trade_mode` says whether this account is real (2). When the
        terminal is not connected `live_identity()` returns None and the
        scope is None -- the halt check stays inert rather than guessing.
        The constant is imported lazily: `accounts.onboarding` sits above
        `execution` in the import graph.
        """
        identity = self.live_identity()
        if identity is None:
            return None
        try:
            from accounts.onboarding import MT5_TRADE_MODE_REAL
        except Exception:  # noqa: BLE001 - unknown constant, no scope
            return None
        try:
            account_id = self.account_id()
        except Exception:  # noqa: BLE001 - unknown account, no scope
            return None
        if not account_id:
            return None
        return {"account_id": account_id,
                "is_real": identity.get("trade_mode") == MT5_TRADE_MODE_REAL}

    def live_identity(self) -> Optional[Dict[str, Any]]:
        """Return the connected MT5 identity used to authorize each order."""
        if not self.connected:
            return None
        try:
            mt5 = _mt5()
            account = mt5.account_info()
            terminal = mt5.terminal_info()
        except Exception as exc:  # noqa: BLE001
            log.error("could not read current MT5 identity: %s", exc)
            return None
        if account is None:
            return None
        try:
            trade_mode = int(getattr(account, "trade_mode"))
        except (AttributeError, TypeError, ValueError):
            trade_mode = None
        return {
            "venue_login": str(getattr(account, "login", "") or "").strip(),
            "venue_server": str(getattr(account, "server", "") or "").strip(),
            "trade_mode": trade_mode,
            "terminal_company": str(
                getattr(terminal, "company", "")
                or getattr(account, "company", "") or "").strip(),
        }

    def _live_session_login(self) -> Optional[str]:
        """The login of the live MT5 session, or None when not connected.

        `session_login` used to be read from `config/common.ini`, a
        terminal cache file: on 2026-12-23 all four terminals carried
        stale `Login=1394844` from 2026-11-26 while the live sessions
        were 1556265/1848210, so every consumer comparing session_login
        to the configured login was comparing against a fossil. The
        ini value is still exposed, honestly named
        `terminal_config_login`; identity decisions use this live read
        (the same `account_info()` behind `identity_live_login`).
        """
        identity = self.live_identity()
        if not identity:
            return None
        login = str(identity.get("venue_login") or "").strip()
        return login or None

    def _terminal_config_login(self) -> Optional[str]:
        """Login cached in the terminal's config/common.ini, if any.

        Diagnostic only: MT5 rewrites this file on its own schedule
        and it can name an account the terminal no longer serves.
        Never an identity source.
        """
        try:
            cfg = self.terminal_path
            if not cfg:
                return None
            ini = os.path.join(os.path.dirname(cfg), "config", "common.ini")
            raw = open(ini, "rb").read()
            encoding = "utf-16" if raw.startswith(b"\xff\xfe") else "utf-8"
            for line in raw.decode(encoding, errors="ignore").splitlines():
                if line.strip().lower().startswith("login="):
                    return line.strip().split("=", 1)[1]
        except Exception:  # noqa: BLE001
            return None
        return None

    def _lazy_connect_if_possible(self) -> bool:
        if self.connected:
            return True
        return self.connect()


mt5_adapter = MT5Adapter()


class LiveMT5Executor:
    """ExecutionEngine-compatible executor that routes approved candidates
    to the real MetaTrader terminal instead of the simulator.

    It mirrors the ExecutionEngine contract: `execute(candidate, decision)`
    returns an OrderTicket whose status is FILLED / REJECTED / ERROR, and it
    keeps the canonical order + position state in sync with the broker.
    """

    def __init__(self, adapter: Optional[MT5Adapter] = None,
                 account_id: Optional[str] = None,
                 endpoint_resolver: Optional[Any] = None,
                 state_ref: Optional[Any] = None,
                 require_worker: bool = False) -> None:
        self._adapter = adapter or mt5_adapter
        self._state = state_ref if state_ref is not None else state
        self._tickets: Dict[str, Any] = {}
        # The account this executor trades. When it has a recorded worker, orders
        # go over that worker's loopback rail instead of this process's terminal,
        # so two accounts can execute from one canonical process without the
        # second login ever being attached here. `endpoint_resolver` is injectable
        # for tests; the default is `execution.worker_client.endpoint_for`.
        self._account_id = account_id
        self._endpoint_resolver = endpoint_resolver
        self._require_worker = bool(require_worker)
        # account_id -> endpoint that last accepted an order, so their positions
        # can be mirrored back into canonical state each cycle.
        self._workers: Dict[str, Any] = {}

    def account_id(self) -> str:
        if self._account_id is None:
            try:
                self._account_id = self._adapter.account_id()
            except Exception:  # noqa: BLE001 - identity is optional metadata
                self._account_id = ""
        return self._account_id or ""

    def _resolve_worker(self) -> Optional[Any]:
        """The live worker for this executor's account, or None for local."""
        account_id = self.account_id()
        if not account_id:
            return None
        resolver = self._endpoint_resolver
        if resolver is None:
            from execution.worker_client import endpoint_for as resolver
        return resolver(account_id)

    def _record_refusal(self, candidate: TradeCandidate,
                        decision: Any, reason_code: str, reason: str,
                        guard_values: Optional[Dict[str, Any]] = None) -> None:
        """Write the veto row for an executor-level refusal.

        The executor writes the refusal the governor never saw (a
        non-approved decision handed to it, a linkage abstention, a
        worker/transport failure). The adapter's own refusals are
        recorded inside `place_position` and are NOT repeated here.
        A worker-rail refusal is recorded twice by design -- once by
        the worker's adapter on the terminal, once here -- with the
        governor decision id linking this row to the approval.
        """
        try:
            record_refusal(
                self._state, candidate, kind="refused",
                reason=reason, reason_code=reason_code,
                account_id=self.account_id(),
                guard_values={**(guard_values or {}),
                              "governor_decision_id": str(getattr(decision, "decision_id", "") or "")},
            )
        except Exception:  # noqa: BLE001 - recording must never brick a refusal
            log.exception("veto row write failed for refused candidate "
                          f"{candidate.candidate_id[:8]}")

    def _write_telemetry(self, order_id: str) -> None:
        """Measurement only; a writer failure never alters a ticket."""
        try:
            writer = getattr(
                self._adapter, "_write_execution_telemetry", None)
            if writer is not None:
                writer(order_id)
        except Exception:  # noqa: BLE001 - measurement only
            log.warning("execution telemetry writer skipped: %s",
                        "telemetry_writer_failed")

    def execute(self, candidate: TradeCandidate,
                decision: RiskDecision) -> Optional[Any]:
        from execution.engine import ExecutionStatus, OrderTicket

        if decision.kind != RiskDecisionKind.APPROVED:
            log.warning("LiveMT5Executor.execute() with non-approved decision "
                        f"({decision.kind.value}); abort")
            self._record_refusal(candidate, decision, "not_approved",
                                 f"execute() called with non-approved decision ({decision.kind.value})",
                                 {"governor_kind": decision.kind.value})
            return None

        if not str(getattr(candidate, "strategy_id", "") or "").strip():
            # Early abstention. The adapter's hard gate refuses an
            # unlinked candidate deterministically at the last stop
            # (require_strategy_linkage): no live-stage prior was
            # resolved for its asset/regime/session, which is the
            # strategies' own evidence saying "not here". Creating the
            # order first made that abstention read as a venue
            # rejection and sent a doomed order across the worker rail;
            # abstain here instead -- no order, no round-trip -- and
            # let the pipeline record a governance decision.
            rejection = RejectionReason.governance(
                "no live-eligible strategy prior resolved for this "
                "candidate; abstaining before order creation",
                code="no_live_strategy_linkage")
            ticket = OrderTicket(str(uuid.uuid4()), "",
                                 ExecutionStatus.REJECTED,
                                 note=rejection.reason)
            ticket.rejection_class = rejection.rejection_class.value
            ticket.rejection_code = rejection.code
            log.info(
                f"MT5 execution abstained for {candidate.candidate_id[:8]} "
                f"({candidate.symbol}): no live strategy linkage")
            self._record_refusal(candidate, decision,
                                 "no_live_strategy_linkage", rejection.reason,
                                 {"strategy_id": getattr(candidate, "strategy_id", None)})
            return ticket

        order = OrderState(
            order_id=str(uuid.uuid4()),
            symbol=candidate.symbol,
            order_type=OrderType.MARKET,
            direction=candidate.direction,
            volume=candidate.size,
            price=candidate.entry,
            sl=candidate.stop_loss,
            tp=candidate.take_profit,
            candidate_id=candidate.candidate_id,
            strategy_id=getattr(candidate, "strategy_id", None),
            venue="mt5",  # the broker rail (see execution/venue_score.MT5_VENUE)
            status=OrderStatus.SUBMITTED,
            account_id=self.account_id(),
            risk_decision_id=str(getattr(decision, "decision_id", "") or ""),
        )
        self._state.add_order(order)
        try:
            from execution.trade_persistence import persist_order as _persist_order
            _persist_order(order, decision=decision, account_id=self.account_id(),
                           venue="mt5")
        except Exception:  # noqa: BLE001
            pass
        bus.emit(Event(
            type=EventType.ORDER_SUBMITTED,
            source="execution.mt5",
            payload={"order": order.as_dict(), "candidate": candidate.as_dict()},
        ))

        try:
            endpoint = self._resolve_worker()
        except Exception as exc:  # noqa: BLE001 - fail closed before venue dispatch
            note = f"worker endpoint lookup failed ({type(exc).__name__})"
            ticket = OrderTicket(str(uuid.uuid4()), order.order_id,
                                 ExecutionStatus.ERROR, note=note)
            self._finish(order, ticket, filled=False,
                         rejection=RejectionReason.transport(
                             note, code="worker_lookup_failed"))
            self._record_refusal(candidate, decision,
                                 "worker_lookup_failed", note,
                                 {"error_type": type(exc).__name__})
            log.error(f"MT5 order refused: {note}")
            return ticket
        if endpoint is not None:
            return self._execute_via_worker(endpoint, order, candidate, decision)
        if self._require_worker:
            note = f"no worker is recorded for account {self.account_id()}"
            ticket = OrderTicket(str(uuid.uuid4()), order.order_id,
                                 ExecutionStatus.ERROR, note=note)
            self._finish(order, ticket, filled=False,
                         rejection=RejectionReason.transport(
                             note, code="worker_missing"))
            self._record_refusal(candidate, decision,
                                 "worker_missing", note)
            return ticket

        if not self._adapter._lazy_connect_if_possible():
            ticket = OrderTicket(str(uuid.uuid4()), order.order_id,
                                 ExecutionStatus.ERROR,
                                 note="MT5 terminal not reachable")
            self._finish(order, ticket, filled=False,
                         rejection=RejectionReason.transport(
                             "MT5 terminal not reachable",
                             code="terminal_unreachable"))
            self._record_refusal(candidate, decision,
                                 "terminal_unreachable",
                                 "MT5 terminal not reachable")
            return ticket

        pos = self._adapter.place_position(candidate, decision.kind,
                                           order_id=order.order_id)
        if pos is None:
            # The adapter knows why it refused: governance gate, transport
            # problem, or a broker refusal. Carrying that class forward is
            # what keeps "the broker said Invalid stops" from being filed as
            # a failed idea.
            rejection = getattr(self._adapter, "_last_rejection", None)
            if rejection is None:
                rejection = RejectionReason.venue_send(
                    str(self._adapter.status().get("last_error")
                        or "order rejected"))
            note = rejection.reason or "order rejected"
            ticket = OrderTicket(
                str(uuid.uuid4()), order.order_id, ExecutionStatus.REJECTED,
                note=f"{rejection.rejection_class.value}: {note}",
            )
            self._finish(order, ticket, filled=False, rejection=rejection)
            self._write_telemetry(order.order_id)
            return ticket

        # Broker opened a real position: re-sync canonical positions so the
        # state reflects the broker ticket, then surface a filled ticket.
        self._adapter.sync_positions()
        order.status = OrderStatus.FILLED
        order.filled_price = pos.entry_price
        order.venue_order_ref = str(getattr(pos, "position_id", "") or order.venue_order_ref or "")
        self._state.update_order(order)
        try:
            from execution.trade_persistence import persist_order as _persist_order
            from execution.trade_persistence import persist_position as _persist_position
            acct = self.account_id()
            _persist_order(order, decision=decision, account_id=acct, venue="mt5")
            if pos is not None:
                if not getattr(pos, "account_id", "") and acct:
                    pos.account_id = acct
                pos.order_id = order.order_id
                if not getattr(pos, "strategy_id", None):
                    pos.strategy_id = getattr(order, "strategy_id", None)
                _persist_position(pos, account_id=acct, venue="mt5")
        except Exception:  # noqa: BLE001
            pass
        self._write_telemetry(order.order_id)
        bus.emit(Event(
            type=EventType.POSITION_OPENED,
            source="execution.mt5",
            payload={"position": pos.as_dict()},
        ))
        # The filled ticket IS the venue position id: the pipeline
        # attributes the fill's management meta (time-stop, ladder)
        # under ticket.ticket, and the position manager looks it up
        # by position id. A random UUID here meant the meta was never
        # found again (time-stop/TP2 dead).
        ticket = OrderTicket(str(pos.position_id), order.order_id,
                             ExecutionStatus.FILLED,
                             note=f"filled at {pos.entry_price} (ticket={pos.position_id})")
        self._tickets[order.order_id] = ticket
        return ticket

    def _execute_via_worker(self, endpoint: Any, order: Any,
                            candidate: TradeCandidate,
                            decision: Optional[RiskDecision] = None) -> Optional[Any]:
        """Send an already-approved candidate to the account's own worker.

        The worker holds the terminal for `endpoint.account_id`; this process
        never attaches that login. A failure is returned as ERROR/REJECTED and
        is never retried on the local terminal -- that terminal is a different
        account, so a fallback would fill the wrong one.
        """
        from execution.engine import ExecutionStatus, OrderTicket
        from execution.worker_client import WorkerClient, WorkerError

        try:
            result = WorkerClient(endpoint).place_order(
                self._order_frame(candidate, decision=decision, order=order))
        except WorkerError as exc:
            # A transport failure means NO ANSWER, not "no fill": the worker
            # may have received the frame and filled it while this side was
            # still waiting (2026-11-23, trade #11: the reply timed out and
            # the fill landed seconds later, orphaned, and the orphan cost
            # the round trip its strategy attribution). The worker
            # serializes orders under its lock and records each outcome by
            # candidate_id, so re-asking with the identical frame is safe:
            # it returns the recorded outcome instead of sending twice.
            # Only when the retry also fails in transport is the order
            # declared unreachable.
            log.warning(f"worker order reply lost for {candidate.symbol} "
                        f"({exc}); re-asking the worker for the outcome")
            result = self._reask_worker_order(endpoint, order, candidate,
                                              decision)
            if result is None:
                ticket = OrderTicket(str(uuid.uuid4()), order.order_id,
                                     ExecutionStatus.ERROR, note=str(exc))
                self._finish(order, ticket, filled=False,
                             rejection=RejectionReason.transport(
                                 str(exc), code="worker_unreachable"))
                self._record_refusal(candidate, decision,
                                     "worker_unreachable", str(exc),
                                     {"worker_account_id": endpoint.account_id})
                log.error(f"worker order failed for {candidate.symbol}: {exc}")
                return ticket

        if not result.get("ok"):
            note = str(result.get("error") or "worker rejected the order")
            ticket = OrderTicket(str(uuid.uuid4()), order.order_id,
                                 ExecutionStatus.REJECTED, note=note)
            self._finish(order, ticket, filled=False,
                         rejection=RejectionReason.venue_send(
                             note, code=classify_venue_error(note).value))
            self._record_refusal(candidate, decision,
                                 classify_venue_error(note).value, note,
                                 {"rail": "worker",
                                  "worker_account_id": endpoint.account_id})
            log.warning(f"worker rejected {candidate.candidate_id[:8]}: {note}")
            return ticket

        pos = self._position_from_row(result.get("position") or {},
                                      candidate=candidate,
                                      account_id=endpoint.account_id)
        if not pos.position_id:
            ticket = OrderTicket(str(uuid.uuid4()), order.order_id,
                                 ExecutionStatus.ERROR,
                                 note="worker reported a fill with no ticket")
            self._finish(order, ticket, filled=False,
                         rejection=RejectionReason.transport(
                             "worker reported a fill with no ticket",
                             code="worker_inconsistent_reply"))
            self._record_refusal(candidate, decision,
                                 "worker_inconsistent_reply",
                                 "worker reported a fill with no ticket",
                                 {"worker_account_id": endpoint.account_id})
            return ticket

        existing = self._state.get_position(pos.position_id)
        if existing is None:
            self._state.add_position(pos)
        else:
            pos.realized_pnl = existing.realized_pnl
            pos.swap = existing.swap
            self._state.update_position(pos)
        self._workers[endpoint.account_id] = endpoint

        order.status = OrderStatus.FILLED
        order.filled_price = pos.entry_price
        order.venue_order_ref = str(getattr(pos, "position_id", "") or order.venue_order_ref or "")
        self._state.update_order(order)
        try:
            from execution.trade_persistence import persist_order as _persist_order
            from execution.trade_persistence import persist_position as _persist_position
            acct = str(endpoint.account_id or self.account_id() or "")
            _persist_order(order, decision=decision, account_id=acct, venue="mt5")
            # Preserve canonical governed lineage on the filled position.
            pos.account_id = acct or getattr(pos, "account_id", "")
            pos.order_id = getattr(order, "order_id", None) or getattr(pos, "order_id", None)
            if not getattr(pos, "strategy_id", None):
                pos.strategy_id = getattr(order, "strategy_id", None)
            pos.venue = "mt5"
            if not getattr(pos, "venue_position_ref", None):
                pos.venue_position_ref = str(getattr(pos, "position_id", "") or "")
            _persist_position(pos, account_id=acct, venue="mt5")
        except Exception:  # noqa: BLE001
            pass
        bus.emit(Event(
            type=EventType.POSITION_OPENED,
            source="execution.mt5.worker",
            payload={"position": pos.as_dict(),
                     "account_id": endpoint.account_id,
                     "duplicate": bool(result.get("duplicate"))},
        ))
        # See the local fill path above: the ticket is the venue
        # position id so attribution survives to the manager.
        ticket = OrderTicket(
            str(pos.position_id), order.order_id, ExecutionStatus.FILLED,
            note=(f"filled at {pos.entry_price} (ticket={pos.position_id}, "
                  f"worker={endpoint.account_id})"))
        self._tickets[order.order_id] = ticket
        return ticket

    def _reask_worker_order(self, endpoint: Any, order: Any,
                            candidate: TradeCandidate,
                            decision: Optional[RiskDecision] = None
                            ) -> Optional[Dict[str, Any]]:
        """Re-ask the worker for one order whose reply was lost in transport.

        Returns the worker's result dict, or None when the re-ask also
        fails in transport. Idempotency lives in the worker: sends are
        serialized under its orders lock and each outcome is recorded by
        candidate_id, so the identical frame can never place the order
        twice -- a processed frame returns its recorded outcome flagged
        ``duplicate``.
        """
        from execution.worker_client import WorkerClient, WorkerError

        time.sleep(2.0)
        try:
            result = WorkerClient(endpoint).place_order(
                self._order_frame(candidate, decision=decision, order=order))
        except WorkerError as exc:
            log.error(f"worker order re-ask also failed for "
                      f"{candidate.symbol}: {exc}")
            return None
        if result.get("duplicate"):
            log.info(f"worker order outcome recovered after a lost reply: "
                     f"candidate {candidate.candidate_id[:8]} was already "
                     f"processed by the worker")
        return result

    def _order_frame(self, candidate: TradeCandidate,
                     decision: Optional[RiskDecision] = None,
                     order: Any = None) -> Dict[str, Any]:
        risk_decision_id = ""
        if decision is not None:
            risk_decision_id = str(getattr(decision, "decision_id", "") or "")
        if not risk_decision_id and order is not None:
            risk_decision_id = str(getattr(order, "risk_decision_id", "") or "")
        return {
            "candidate_id": candidate.candidate_id,
            "thesis_id": candidate.thesis_id,
            "symbol": candidate.symbol,
            "direction": candidate.direction.value,
            "volume": float(candidate.size),
            "entry": float(candidate.entry or 0.0),
            "stop_loss": float(candidate.stop_loss or 0.0),
            "take_profit": float(candidate.take_profit or 0.0),
            "risk_reward": float(candidate.risk_reward or 0.0),
            "confidence": float(candidate.confidence or 0.0),
            "priority": int(candidate.priority or 0),
            "strategy_id": candidate.strategy_id,
            "account_id": self.account_id(),
            "order_id": str(getattr(order, "order_id", "") or "") if order is not None else "",
            "risk_decision_id": risk_decision_id,
        }

    def _position_from_row(self, row: Dict[str, Any], *,
                           candidate: Optional[TradeCandidate] = None,
                           account_id: str = "") -> PositionState:
        """Build canonical PositionState from a worker's JSON row."""
        direction_raw = str(row.get("direction")
                            or (candidate.direction.value if candidate else "long"))
        try:
            direction = TradeDirection(direction_raw.split(".")[-1].lower())
        except ValueError:
            direction = TradeDirection.FLAT
        entry = float(row.get("entry_price") or 0.0)
        position_id = str(row.get("position_id") or "")
        return PositionState(
            position_id=position_id,
            symbol=str(row.get("symbol") or (candidate.symbol if candidate else "")),
            direction=direction,
            volume=float(row.get("volume") or 0.0),
            entry_price=entry,
            current_price=float(row.get("current_price") or entry),
            sl=(float(row["sl"]) if row.get("sl") else None),
            tp=(float(row["tp"]) if row.get("tp") else None),
            order_id=(row.get("order_id") or None),
            strategy_id=(row.get("strategy_id")
                         or (candidate.strategy_id if candidate else None)),
            account_id=account_id,
            venue="mt5",
            venue_position_ref=position_id,
            initial_volume=float(
                row.get("initial_volume") or row.get("volume") or 0.0),
        )

    def sync_remote_accounts(self) -> List[Dict[str, Any]]:
        """Mirror every worker-routed account's positions into canonical state.

        Runs after the local terminal's own reconciliation. It is account-scoped
        in both directions: a position this executor opened through a worker is
        kept open until *that* worker stops reporting it, and only positions
        tagged with that account can be closed by its sync.
        """
        from execution.worker_client import WorkerClient

        mirrored: List[Dict[str, Any]] = []
        for account_id, endpoint in list(self._workers.items()):
            try:
                payload = WorkerClient(endpoint).positions()
            except Exception as exc:  # noqa: BLE001 - reported, loop continues
                log.warning(f"worker positions failed for {account_id}: {exc}")
                continue
            if not payload.get("ok"):
                log.warning(f"worker positions refused for {account_id}: "
                            f"{payload.get('error')}")
                continue
            seen = set()
            for row in payload.get("positions") or []:
                pos = self._position_from_row(row, account_id=account_id)
                if not pos.position_id:
                    continue
                seen.add(pos.position_id)
                existing = self._state.get_position(pos.position_id)
                if existing is None:
                    self._state.add_position(pos)
                else:
                    pos.realized_pnl = existing.realized_pnl
                    pos.swap = existing.swap
                    self._state.update_position(pos)
            for local in self._state.open_positions():
                if local.account_id != account_id:
                    continue
                if local.position_id not in seen:
                    venue_pnl = None
                    try:
                        venue_pnl = self._adapter._venue_realized_pnl(
                            local.position_id)
                    except Exception:  # noqa: BLE001 - estimate fallback
                        venue_pnl = None
                    if venue_pnl is not None:
                        self._state.close_position(
                            local.position_id, local.current_price,
                            realized_pnl=venue_pnl)
                    else:
                        self._state.close_position(local.position_id,
                                                   local.current_price)
            mirrored.append({"account_id": account_id, "positions": len(seen)})
        return mirrored

    def _finish(self, order: OrderState, ticket: Any, filled: bool = False,
                rejection: Optional[RejectionReason] = None) -> None:
        order.status = OrderStatus.FILLED if filled else OrderStatus.REJECTED
        if rejection is not None:
            order.apply_rejection(rejection)
            # Stamp the ticket too: the pipeline reads the ticket, not the
            # order, and it needs the class rather than a free-text note.
            try:
                ticket.rejection_class = rejection.rejection_class.value
                ticket.rejection_code = rejection.code
            except AttributeError:  # pragma: no cover - exotic ticket types
                pass
        self._state.update_order(order)
        try:
            from execution.trade_persistence import persist_order as _persist_order
            _persist_order(order, decision=None, account_id=self.account_id(),
                           venue="mt5")
        except Exception:  # noqa: BLE001
            pass
        self._tickets[order.order_id] = ticket

    def last(self, order_id: str) -> Optional[Any]:
        return self._tickets.get(order_id)
