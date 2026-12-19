"""CEX live engine: real venue feed + the decision pipeline.

Runs the full flow on a CEX venue's public feed for each configured symbol,
mirroring the MT5 `LiveEngine`:

    venue klines/ticker -> TradingLoop pipeline -> approved candidate ->
    PaperExecutor desk (paper/testnet watch) OR CexGateway (real venue order)

Used by `python main.py --cex`. The venue's own gate decides what may execute:
paper mode fills deterministically in-process (no network), testnet/live route
through the gateway only when the explicit arm (CEX_MODE + CEX_LIVE_ALLOWED +
keys) is present — otherwise orders are refused with VenueLockedError.
"""
from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from core.config import settings
from core.logging import get_logger
from core.log_scrub import scrub_secrets
from core.market_plane import MarketPlane, canonical_symbol, market_plane
from core.pipeline import TradingLoop
from core.state import MarketState, state
from execution.cex.gateway import CexGateway
from execution.cex.venues import build_venue
from learning.experience import ledger
from operations.backtest import PaperExecutor
from operations.macro_feed import macro_updater
from operations.management_proof import record_proof_event
from operations.position_manager import PositionManager
from schools.board import school_board


if TYPE_CHECKING:
    from operations.account_profile import AccountProfile


log = get_logger("cex.live")


class CexLiveEngine:
    """Owns a CEX venue feed and the per-symbol decision loops.

    paper=True: watch mode. The venue's public feed drives the pipeline, but
    every approved candidate is filled on a PaperExecutor desk in-process —
    nothing reaches the venue but public market reads. This is the default
    until `CEX_MODE=testnet/live` + `CEX_LIVE_ALLOWED=1` + venue keys arm the
    gateway.
    """

    def __init__(self, symbols: Optional[List[str]] = None,
                 timeframe: str = "M15",
                 venue_name: Optional[str] = None,
                 venue_mode: Optional[str] = None,
                 use_school_board: bool = True,
                 learn_every: int = 5,
                 htf_timeframe: Optional[str] = None,
                 htf_refresh_seconds: float = 300.0,
                 poll_seconds: float = 15.0,
                 plane: Optional[MarketPlane] = None,
                 paper: Optional[bool] = None,
                 venue=None,
                 profile: Optional["AccountProfile"] = None,
                 account_id: Optional[str] = None,
                 venue_factory=None) -> None:
        # Registry bind (joint م8): when a profile is bound, the venue
        # and the account id come from the profile (bind_cex_engine
        # builds both); otherwise the engine keeps its settings-driven
        # venue. ``symbols`` is the bound derivation then, never
        # CEX_SYMBOLS — and an explicit empty list means idle, not
        # "fall back to the env default".
        self._profile = profile
        self._binding = None
        self._account_id = (account_id if account_id is not None
                            else getattr(settings.cex, "account_id", ""))
        if venue is not None:
            self._venue = venue
        else:
            self._venue = build_venue(
                venue_name or settings.cex.venue,
                venue_mode or settings.cex.mode,
                account_id=self._account_id)
        self._paper = paper if paper is not None else self._venue.is_paper_mode
        self._symbols = (list(symbols) if symbols is not None
                         else self._default_symbols())
        self._timeframe = timeframe
        self._use_school_board = use_school_board
        self._learn_every = learn_every
        self._htf_timeframe = htf_timeframe
        self._htf_refresh_seconds = htf_refresh_seconds
        self._poll_seconds = float(poll_seconds)
        self._paper_seeded = False
        self._paper_desks: Dict[str, PaperExecutor] = {}
        self._executor = CexGateway(
            venue=self._venue,
            account_id=self._account_id,
            venue_factory=venue_factory)
        self._loops = {}
        # `cex:<venue>` ranks below `mt5` and above the file bridge, so a CEX
        # window can never overwrite a terminal window for the same symbol, and
        # the plane can serve this venue even with no MT5 terminal at all.
        self._feed_source = f"cex:{getattr(self._venue, 'name', 'venue')}"
        self._plane = plane if plane is not None else market_plane
        self._registered_fetcher = None
        self._ensure_feed()
        for sym in self._symbols:
            desk = PaperExecutor() if self._paper else None
            if desk is not None:
                desk.scorecard_account_id = self._account_id
                self._paper_desks[sym] = desk
            self._loops[sym] = TradingLoop(
                sym, timeframe, enable_execution=True,
                executor=desk if self._paper else self._executor,
                use_school_board=use_school_board,
                htf_timeframe=htf_timeframe or "H1")
        self._pos_manager = PositionManager(
            adapter=self._executor,
            paper=self._paper,
            ledger_path=str(settings.logging.directory / "position_manager_cex.json"))
        self._last_bar_time: Dict[str, float] = {}
        self._htf_last_fetch: Dict[str, float] = {}
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._cycles: int = 0
        self._last_cycle_at: Optional[str] = None
        self._errors: List[str] = []
        # Positions already observed without a stop (one proof event
        # each; the set keeps the observation from repeating every
        # cycle).
        self._stop_no_config: set = set()

    # -- Bootstrap ------------------------------------------------------
    @staticmethod
    def _default_symbols() -> List[str]:
        raw = os.getenv("CEX_SYMBOLS", "BTCUSDT") or "BTCUSDT"
        return [s.strip().upper() for s in raw.split(",") if s.strip()]

    def connect(self) -> bool:
        # The venue gate is evaluated per order; a free public feed means we
        # only need reachability, which candles prove naturally.
        if not self._paper:
            valid, error = self._executor.validate_account_binding()
            if not valid:
                self._errors.append(scrub_secrets(error))
                log.error("CexLiveEngine account binding failed: %s", error)
                return False
            if not self._executor.restore_open_positions():
                error = self._executor.status().get("last_error") or (
                    "CEX open positions could not be restored")
                self._errors.append(scrub_secrets(error))
                log.error("CexLiveEngine position restore failed: %s", error)
                return False
            self._executor.reconcile_close_intents()
        try:
            probe = self._venue.health()
            log.info(f"CexLiveEngine venue {probe.get('venue')} "
                     f"(mode={probe.get('mode')}, "
                     f"locked={bool(probe.get('locked'))})")
            return True
        except Exception as exc:  # noqa: BLE001
            log.error(f"CexLiveEngine connect failed: {exc}")
            self._errors.append(scrub_secrets(str(exc)))
            return False

    @property
    def venue_locked(self) -> bool:
        return bool(self._venue.locked)

    # -- One cycle ------------------------------------------------------
    def cycle(self) -> int:
        """Pull the venue feed once and run the pipeline per symbol."""
        if self._paper:
            return self._cycle_paper()
        if self._venue.locked:
            log.error("CexLiveEngine: venue locked — refusing to run a live "
                      "loop against a gate that would reject every order")
            self._errors.append(scrub_secrets("venue_locked"))
            return -1
        # Live gate re-check (design §8.5, joint م8): consent can be
        # withdrawn while the loop runs; a live cycle refuses the
        # moment live_armed is gone, it never finishes a cycle blind.
        if self._venue.mode == "live" and not self._venue.live_armed:
            log.error("CexLiveEngine: live consent missing — refusing live "
                      "cycle (mode live, venue not live_armed)")
            self._errors.append(scrub_secrets("cex_live_consent_required"))
            return -1
        valid, error = self._executor.validate_account_binding()
        if not valid:
            log.error("CexLiveEngine: %s", error)
            self._errors.append(scrub_secrets(error))
            return -1

        self._executor.reconcile_close_intents()
        self._cache_macro()
        latest: Dict[str, Any] = {}
        for sym in self._symbols:
            try:
                loup = self._loops[sym]
                self._ensure_feed()
                self._publish_quote(sym)
                read = self._plane.read(sym, self._timeframe, 300,
                                        max_age_seconds=self._poll_seconds)
                candles = read.candles
                if not candles:
                    log.warning(
                        f"CexLiveEngine cycle({sym}): no market data "
                        f"(source={read.source or 'none'}, "
                        f"freshness={read.freshness})")
                    continue
                latest[sym] = candles[-1]
                # A new bar is a NEW BAR TIME, not a longer buffer: the plane
                # caps the window at 300 bars, so its length stops growing after
                # warm-up and a length test would stop feeding the pipeline for
                # ever while the loop kept reporting healthy.
                bar_time = candles[-1].time
                if bar_time > self._last_bar_time.get(sym, 0.0):
                    self._last_bar_time[sym] = bar_time
                    if self._htf_timeframe and \
                            time.time() - self._htf_last_fetch.get(sym, 0) \
                            >= self._htf_refresh_seconds:
                        htf = self._plane.read(sym, self._htf_timeframe, 300)
                        if htf.candles:
                            loup.on_htf_candles(list(htf.candles[-200:]))
                        self._htf_last_fetch[sym] = time.time()
                    loup.on_new_candle(list(candles[-120:]))
            except Exception as exc:  # noqa: BLE001
                log.error(f"CexLiveEngine cycle({sym}) failed: {exc}")
                self._errors.append(scrub_secrets(str(exc)))

        self._cycles += 1
        self._last_cycle_at = datetime.now(timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ")
        # Client-side stop (design §8.6, joint م8): the venue holds no
        # conditional orders, so the loop itself closes a position
        # whose stop the feed touched — before the manager's TP2 /
        # breakeven rules see the same candle (worst case first, as
        # in paper).
        self._apply_client_side_stops(latest)
        self._pos_manager.tick(latest, attribution=school_board)
        if self._use_school_board and self._cycles % self._learn_every == 0:
            school_board.learn_from_ledger(ledger.all())
        return self._cycles

    def _apply_client_side_stops(self, latest, positions=None):
        """Close, from the loop, any live position whose stop the venue
        feed touched (design §8.6, joint م8).

        CEX venues hold no conditional orders, so a stop lives in the
        loop: on the first candle whose wick touches the position's
        stop, the loop closes the position with a market order through
        the gateway. Runs in the LIVE cycle only — in paper mode the
        PaperExecutor owns SL intrabar (``_cycle_paper`` never calls
        this). A position without a stop is observed once (proof
        event, kind observation) and left alone — a missing stop is a
        governance fact, not something the loop invents. A failed close
        is recorded (kind fire, outcome failed) and retried next cycle:
        the position stays open, so the next candle tries again.
        ``positions`` is an injectable seam for tests; the live path
        reads the state's open positions."""
        if self._paper:
            return
        open_positions = (positions if positions is not None
                          else state.open_positions())
        for pos in open_positions:
            if getattr(pos, "venue", "") != self._venue.name:
                continue
            status = getattr(pos, "status", None)
            if status is not None:
                status_value = getattr(status, "value", status)
                if str(status_value).lower() != "open":
                    continue
            candle = latest.get(pos.symbol)
            if candle is None:
                continue
            sl = getattr(pos, "sl", None)
            if sl is None:
                if pos.position_id not in self._stop_no_config:
                    self._stop_no_config.add(pos.position_id)
                    self._record_stop_proof(
                        pos, "stop_loss_hit", "observation",
                        {"configured": False})
                continue
            direction = getattr(pos, "direction", None)
            direction_value = getattr(direction, "value", direction)
            is_short = str(direction_value or "").lower() == "short"
            if is_short:
                touched = candle.high >= sl
                trigger_price = candle.high
            else:
                touched = candle.low <= sl
                trigger_price = candle.low
            if not touched:
                continue
            self._record_stop_proof(
                pos, "stop_loss_hit", "opportunity",
                {"sl": sl, "trigger_price": trigger_price})
            try:
                ok = self._executor.close_position(pos.position_id)
            except Exception:  # noqa: BLE001 - a failed close is a fact
                ok = False
                log.exception("CexLiveEngine: client-side stop close "
                              "failed for %s", pos.position_id)
            self._record_stop_proof(
                pos, "stop_loss_hit", "fire",
                {"sl": sl, "trigger_price": trigger_price,
                 "outcome": "ok" if ok else "failed"})

    def _record_stop_proof(self, pos, action, kind, detail):
        """One proof event for a client-side stop decision, through the
        shared funnel (never raises — recording must never stop the
        loop). Mirrors PositionManager._record_proof: the action is
        the counted ``stop_loss_hit``, so a loop-closed stop lands in
        the same proof-of-fire counter as a venue stop hit."""
        account_id = (getattr(self._executor, "account_id", "")
                      or (self._profile.name if self._profile else ""))
        try:
            record_proof_event(
                state, account_id=account_id, symbol=pos.symbol,
                strategy_id=getattr(pos, "strategy_id", None),
                position_id=pos.position_id, action=action, kind=kind,
                detail=detail)
        except Exception:  # noqa: BLE001 - proof recording never raises
            log.exception("CexLiveEngine: stop proof event failed")

    def _ensure_feed(self) -> None:
        """(Re)bind the plane's feed to the venue actually in use.

        A venue can be swapped or fail over after construction, so the binding
        is refreshed per cycle rather than frozen at __init__ time — otherwise
        the plane would silently keep pulling from the replaced venue. The
        previous source is unregistered, because two same-rank CEX feeds would
        leave the pull target up to dict ordering.
        """
        fetcher = self._venue.fetch_candles
        source = f"cex:{getattr(self._venue, 'name', 'venue')}"
        if self._registered_fetcher != fetcher or source != self._feed_source:
            if self._registered_fetcher is not None and self._feed_source != source:
                self._plane.unregister_feed(self._feed_source)
            self._plane.register_feed(source, fetcher)
            self._registered_fetcher = fetcher
            self._feed_source = source

    def _publish_quote(self, symbol: str) -> Optional[MarketState]:
        """Publish the venue's real book ticker into the canonical plane.

        Before the plane the CEX rail wrote *no* market state at all, so risk,
        execution and the schools saw `None` for every crypto symbol. The
        venue's public `bookTicker` is a real bid/ask pair, so the quote is
        marked `derived=False`; a failed or empty ticker is skipped rather than
        back-filled from a bar close.
        """
        sym = canonical_symbol(symbol)
        try:
            tick = self._venue.fetch_ticker(sym)
        except Exception as exc:  # noqa: BLE001
            log.warning(f"CexLiveEngine ticker({sym}) failed: {exc}")
            self._errors.append(scrub_secrets(f"ticker:{sym}:{exc}"))
            return None
        if not isinstance(tick, dict) or not tick.get("ok"):
            return None
        bid = float(tick.get("bid") or 0.0)
        ask = float(tick.get("ask") or 0.0)
        if bid <= 0.0 and ask <= 0.0:
            return None
        mid = (bid + ask) / 2.0 if (bid > 0.0 and ask > 0.0) else max(bid, ask)
        return self._plane.publish_quote(MarketState(
            symbol=sym, bid=bid, ask=ask, spread=max(0.0, ask - bid),
            last_price=mid,
            # The public ticker carries no exchange timestamp; the honest claim
            # is "observed by us now", not a borrowed bar time.
            last_tick_time=time.time()), source=self._feed_source)

    def _cache_macro(self) -> None:
        try:
            macro_updater.refresh()
        except Exception as exc:  # noqa: BLE001
            self._errors.append(scrub_secrets(f"macro:{exc}"))

    def _cycle_paper(self) -> int:
        """Watch mode: venue feed in, paper fills out, no venue orders."""
        self._cache_macro()
        if not self._paper_seeded:
            self._paper_seeded = self._seed_account()

        latest: Dict[str, Any] = {}
        for sym in self._symbols:
            try:
                loup = self._loops[sym]
                self._ensure_feed()
                self._publish_quote(sym)
                read = self._plane.read(sym, self._timeframe, 300,
                                        max_age_seconds=self._poll_seconds)
                candles = read.candles
                if not candles:
                    log.warning(
                        f"CexLiveEngine paper cycle({sym}): no market data "
                        f"(source={read.source or 'none'}, "
                        f"freshness={read.freshness})")
                    continue
                latest[sym] = candles[-1]
                # A new bar is a NEW BAR TIME, not a longer buffer: the plane
                # caps the window at 300 bars, so its length stops growing after
                # warm-up and a length test would stop feeding the pipeline for
                # ever while the loop kept reporting healthy.
                bar_time = candles[-1].time
                if bar_time > self._last_bar_time.get(sym, 0.0):
                    self._last_bar_time[sym] = bar_time
                    if self._htf_timeframe and \
                            time.time() - self._htf_last_fetch.get(sym, 0) \
                            >= self._htf_refresh_seconds:
                        htf = self._plane.read(sym, self._htf_timeframe, 300)
                        if htf.candles:
                            loup.on_htf_candles(list(htf.candles[-200:]))
                        self._htf_last_fetch[sym] = time.time()
                    loup.on_new_candle(list(candles[-120:]))
                self._paper_desks[sym].mark(candles[-1])
            except Exception as exc:  # noqa: BLE001
                log.error(f"CexLiveEngine paper cycle({sym}) failed: {exc}")
                self._errors.append(scrub_secrets(str(exc)))

        self._cycles += 1
        self._last_cycle_at = datetime.now(timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ")
        self._pos_manager.tick(latest, attribution=school_board)
        if self._use_school_board and self._cycles % self._learn_every == 0:
            school_board.learn_from_ledger(ledger.all())
        return self._cycles

    def _seed_account(self) -> bool:
        """Publish the paper desk's balances, unless a real venue owns the slot.

        Canonical state holds ONE account, and the MT5 watcher is its authority
        for a live login. Seeding over it replaces login 1400167 with login 0 --
        so the challenge layer reads "unconnected", resolves no policy, and
        refuses, while every log line still shows a healthy $100k account. The
        symptom is a governance layer quietly switched off by a paper desk.

        So the seed is conditional, and the condition is the one that matters:
        a real venue account present means this desk does not get to speak for
        the account. It keeps its own balances in `_paper_desks` either way;
        only the single shared account slot is protected.
        """
        from core.state import AccountState
        existing = state.get_account()
        if int(getattr(existing, "login", 0) or 0):
            log.debug("CEX paper account not seeded: canonical account is "
                      "held by venue login %s", existing.login)
            return True
        result = self._venue.fetch_balances()
        if not result.get("ok"):
            error = str(result.get("error") or "venue balance read failed")
            self._errors.append(scrub_secrets(f"balance_seed:{error}"))
            log.error("CEX paper account balance read failed (%s): %s",
                      self._venue.name, error)
            return False
        balances = {k: v["free"] for k, v in
                    result.get("balances", {}).items()}
        # Venue-valued equity (OKX totalEq) wins; summing unlike
        # currency units (1 BTC + 5000 USDT) is not equity.
        venue_equity = result.get("equity_usd")
        equity = (float(venue_equity)
                  if isinstance(venue_equity, (int, float))
                  else sum(balances.values()))
        state.set_account(AccountState(
            login=0, broker=f"cex:{self._venue.name}",
            balance=equity, equity=equity, leverage=1,
            currency="USD", server=self._venue.mode))
        log.info(f"CEX paper account seeded ({self._venue.name}, "
                 f"mode={self._venue.mode}, balance={equity:.2f})")
        return True

    # -- Background loop ------------------------------------------------
    def start(self, interval: float = 30.0) -> bool:
        if self._thread and self._thread.is_alive():
            return True
        # Live gate (design §8.5, joint م8): live execution needs live
        # consent — the venue's live_armed. Refused BEFORE connecting,
        # so no venue account is touched without consent.
        if (not self._paper and self._venue.mode == "live"
                and not self._venue.live_armed):
            self._errors.append(scrub_secrets("cex_live_consent_required"))
            log.error("CexLiveEngine: live consent missing — refusing to "
                      "start the live loop (mode live, venue not "
                      "live_armed)")
            return False
        self._stop.clear()
        if not self.connect():
            return False

        def _run() -> None:
            while not self._stop.is_set():
                started = time.time()
                try:
                    self.cycle()
                except Exception as exc:  # noqa: BLE001
                    log.error(f"CexLiveEngine loop: {exc}")
                    self._errors.append(scrub_secrets(str(exc)))
                elapsed = time.time() - started
                self._stop.wait(max(1.0, interval - elapsed))

        self._thread = threading.Thread(target=_run, name="cex-live-engine",
                                        daemon=True)
        self._thread.start()
        log.info(f"CexLiveEngine background loop started (interval={interval}s, "
                 f"venue={self._venue.name}, mode={self._venue.mode}, "
                 f"paper={self._paper})")
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        log.info("CexLiveEngine stopped")

    # -- Status ---------------------------------------------------------
    def status(self) -> Dict:
        base = self._venue.health()
        base.update({
            "paper": self._paper,
            "cycles": self._cycles,
            "last_cycle_at": self._last_cycle_at,
            "symbols": self._symbols,
            "timeframe": self._timeframe,
            "htf_timeframe": self._htf_timeframe,
            "errors": [scrub_secrets(e) for e in self._errors[-5:]],
            "running": bool(self._thread and self._thread.is_alive()),
        })
        if self._profile is not None:
            base["bound"] = True
            base["profile"] = self._profile.name
            base["exchange"] = self._profile.exchange
            base["mode"] = self._profile.mode
            base["market_type"] = self._profile.market_type
            base["live_armed"] = bool(
                getattr(self._venue, "live_armed", False))
            if self._binding is not None:
                base["binding"] = self._binding.as_dict()
        else:
            base["bound"] = False
        if self._paper:
            base["paper_stats"] = {
                sym: self._paper_desks[sym].stats()
                for sym in self._symbols
            }
        return base


cex_live_engine = CexLiveEngine()
