"""Canonical State management for TraderAIG.

Single source of truth for all system state. Components read through
defined contracts, and only the owning component may write.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from .contracts import (
    OrderStatus,
    OrderType,
    PositionStatus,
    RegimeSnapshot,
    TradeDirection,
)
from .logging import get_logger

from core.rejection import RejectionClass, RejectionReason
from core.events import Event, EventType, bus


log = get_logger("core.state")


@dataclass
class AccountState:
    login: int
    broker: str = ""
    balance: float = 0.0
    equity: float = 0.0
    margin: float = 0.0
    free_margin: float = 0.0
    leverage: int = 100
    currency: str = "USD"
    server: str = ""
    status: str = "active"
    last_update: float = field(default_factory=time.time)

    def as_dict(self) -> Dict[str, Any]:
        return {k: v for k, v in self.__dict__.items()}


@dataclass
class OrderState:
    order_id: str
    symbol: str
    order_type: OrderType
    direction: TradeDirection
    volume: float
    price: Optional[float] = None
    sl: Optional[float] = None
    tp: Optional[float] = None
    status: OrderStatus = OrderStatus.PENDING
    candidate_id: Optional[str] = None
    strategy_id: Optional[str] = None
    filled_price: Optional[float] = None
    slippage: float = 0.0
    commission: float = 0.0
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    # Account and venue attribution, added with the durable trade schema. Every
    # one of these has a default and none of them is first, because a field
    # inserted ahead of an existing default-valued field would silently shift
    # every positional construction site in the tree -- and a position that
    # migrated to a different account would fail exactly the check that was
    # supposed to catch it.
    #
    # `account_id` is the registry's opaque key. `venue_order_ref` is the
    # broker/exchange ticket and is kept separate from `order_id` because an MT5
    # ticket is unique per server, so it cannot be the system's primary key
    # without merging accounts on two brokers that both issued ticket #1.
    account_id: str = ""
    venue: str = ""
    venue_order_ref: str = ""
    risk_decision_id: str = ""
    # Why the order ended the way it did. `rejection_class` separates a
    # governance veto from a venue refusal ("Invalid stops", "Market closed")
    # and from a transport failure, so an execution problem is never read as
    # a broken strategy. Both are empty for an order that was never refused.
    rejection_class: str = RejectionClass.NONE.value
    rejection_code: str = ""
    rejection_reason: str = ""
    rejection_details: Dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return {k: v for k, v in self.__dict__.items()}

    def apply_rejection(self, rejection: "RejectionReason") -> None:
        """Record a refusal on this order, keeping the class and the reason."""
        self.rejection_class = rejection.rejection_class.value
        self.rejection_code = rejection.code
        self.rejection_reason = rejection.reason
        self.rejection_details = dict(rejection.details)
        self.updated_at = time.time()


@dataclass
class PositionState:
    position_id: str
    symbol: str
    direction: TradeDirection
    volume: float
    entry_price: float
    current_price: float
    sl: Optional[float] = None
    tp: Optional[float] = None
    status: PositionStatus = PositionStatus.OPEN
    order_id: Optional[str] = None
    strategy_id: Optional[str] = None
    open_time: float = field(default_factory=time.time)
    close_time: Optional[float] = None
    unrealized_pnl: float = 0.0
    realized_pnl: float = 0.0
    swap: float = 0.0
    last_update: float = field(default_factory=time.time)
    # Same additive-attribution rule as `OrderState`: trailing, defaulted, and
    # never first.
    #
    # `position_id` is overloaded in this codebase -- a system uuid in the
    # simulator and the CEX engine, the broker's own ticket in
    # `execution/mt5_adapter.py` -- which is why the venue's own identifier gets
    # its own field here instead of being read back out of `position_id`.
    account_id: str = ""
    venue: str = ""
    venue_position_ref: str = ""
    # Step 9 (fractional slots): the volume the position OPENED
    # with. `slot_weight` divides current by initial; 0.0 means
    # unknown (a pre-step-9 position, or a first sight after a
    # partial) and counts a full slot. Appended LAST so positional
    # construction keeps working. Set at first sight by every
    # construction site; the MT5 sync preserves it across syncs.
    initial_volume: float = 0.0

    @property
    def risk(self) -> float:
        """Rough risk in account currency: SL distance * volume."""
        if self.sl is None:
            return 0.0
        if self.direction == TradeDirection.LONG:
            return max(0.0, self.entry_price - self.sl) * self.volume
        return max(0.0, self.sl - self.entry_price) * self.volume

    def market_value(self) -> float:
        return self.current_price * self.volume

    def as_dict(self) -> Dict[str, Any]:
        return {k: v for k, v in self.__dict__.items()}


@dataclass
class ThesisState:
    thesis_id: str
    symbol: str
    direction: TradeDirection
    entry_zone: List[float]
    stop_loss: float
    take_profit: List[float]
    confidence: float = 0.5
    status: str = "pending"
    regime_id: Optional[str] = None
    evidence_ids: List[str] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def as_dict(self) -> Dict[str, Any]:
        return {k: v for k, v in self.__dict__.items()}


@dataclass
class RiskState:
    timestamp: float = field(default_factory=time.time)
    open_positions: int = 0
    daily_pnl: float = 0.0
    current_drawdown: float = 0.0
    peak_equity: float = 0.0
    last_day_epoch: int = field(default_factory=lambda: int(time.time()) // 86400)
    exposure_by_symbol: Dict[str, float] = field(default_factory=dict)
    last_risk_check: float = field(default_factory=time.time)
    risk_score: float = 0.0
    vetoes: List[Dict[str, Any]] = field(default_factory=list)
    # Veto rows whose durable write failed (the row stays in memory and
    # the failure is loud: error log + risk.veto_persist_failed event).
    veto_persist_failures: int = 0
    management_proof_events: List[Dict[str, Any]] = field(default_factory=list)
    # Proof events whose durable write failed (the event stays in memory
    # and the failure is loud: error log + risk.management_proof_persist_failed
    # event) -- the same fail-closed rule as vetoes.
    proof_persist_failures: int = 0
    # Lessons the shared learning core recorded (step 5, design §5).
    # Same shape as vetoes / proof events: complete-by-construction
    # dicts (operations.learning_core.build_lesson), kept in memory
    # either way; a durable-write failure is loud, never silent.
    learning_lessons: List[Dict[str, Any]] = field(default_factory=list)
    # Lessons whose durable write failed (the lesson stays in memory
    # and the failure is loud: error log + learning.core_persist_failed
    # event) -- the same fail-closed rule as vetoes and proof events.
    learning_core_persist_failures: int = 0
    breaches: List[Dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {k: v for k, v in self.__dict__.items()}


@dataclass
class MarketState:
    symbol: str
    bid: float = 0.0
    ask: float = 0.0
    spread: float = 0.0
    last_price: float = 0.0
    last_tick_time: float = 0.0
    tick_size: float = 0.0
    tick_value: float = 0.0
    # Why this quote's tick economics cannot be measured, or None when
    # they can. Set ONLY by the publisher (MT5Adapter.sync_market);
    # readers that need tick economics must still check the numbers --
    # the marker names the cause, it does not replace the check. The
    # value reuses the portfolio_risk vocabulary
    # (challenge.portfolio_risk.UNMEASURABLE_REASON_NO_TICK == "no_tick"):
    # tick_size/tick_value are contract facts, so zero means the
    # terminal does not know the symbol's contract, not that the
    # economics are genuinely zero. A quote published with this set is
    # a hollow quote: its price fields may still be usable (the SL
    # guard can enforce its spread term from them), but no risk figure
    # may be sized from it.
    unmeasurable_reason: Optional[str] = None
    contract_size: float = 0.0
    volume_min: float = 0.0
    volume_step: float = 0.0
    volume_max: float = 0.0
    regime: Optional[RegimeSnapshot] = None
    candles: Dict[str, List[float]] = field(default_factory=dict)
    # Wall-clock epoch (time.time()) when this quote was last accepted by
    # MarketPlane.publish_quote; 0.0 when the quote never passed through
    # the plane (backtest / paper / test fixtures build MarketState
    # directly). The governor's live-only feed-health sub-checks key on
    # this field: it is the only wall-clock timestamp on the quote.
    # `last_tick_time` above is the VENUE's clock (MT5 server-local, e.g.
    # UTC+1 on FTTrading, UTC+2 on FundedNext-Server3) and must never be
    # compared with wall-clock time: a naive `time.time() -
    # last_tick_time` reads ~0 for every live MT5 tick (the server runs
    # ahead of UTC) and only fires after a stall longer than the offset.
    published_at: float = 0.0

    def as_dict(self) -> Dict[str, Any]:
        return {k: v for k, v in self.__dict__.items()}


class CanonicalState:
    """Thread-safe store of canonical truth.

    Uses a read-write lock so readers (analysis modules) can run in
    parallel while writers (execution/state sync) get exclusive access.
    """

    def __init__(self, owner_id: Optional[str] = None) -> None:
        self._lock = threading.RLock()
        # Which tenant this instance belongs to. `None` marks the process-wide
        # instance created at the bottom of this module -- the one the engines
        # write and the default tenant reads. A non-None owner is a tenant
        # state materialised by `state_for()` (multi-tenant slice I2).
        self.owner_id = owner_id
        self.account = AccountState(login=0)
        self.market: Dict[str, MarketState] = {}
        self.orders: Dict[str, OrderState] = {}
        self.positions: Dict[str, PositionState] = {}
        self.thesis: Dict[str, ThesisState] = {}
        self.risk = RiskState()

    # -- Account --------------------------------------------------------
    def get_account(self) -> AccountState:
        with self._lock:
            return self.account

    def set_account(self, account: AccountState) -> None:
        with self._lock:
            self.account = account
            if account.equity > self.risk.peak_equity:
                self.risk.peak_equity = account.equity
            log.info(
                f"Account state updated: balance={account.balance:.2f} "
                f"equity={account.equity:.2f} margin={account.margin:.2f} "
                f"free_margin={account.free_margin:.2f}"
            )

    # -- Market ---------------------------------------------------------
    def get_market(self, symbol: str) -> Optional[MarketState]:
        with self._lock:
            return self.market.get(symbol)

    def upsert_market(self, state: MarketState) -> None:
        with self._lock:
            self.market[state.symbol] = state

    # -- Orders ---------------------------------------------------------
    def add_order(self, order: OrderState) -> None:
        with self._lock:
            self.orders[order.order_id] = order
            log.info(f"Order {order.order_id} registered: {order.symbol} {order.direction}")

    def get_order(self, order_id: str) -> Optional[OrderState]:
        with self._lock:
            return self.orders.get(order_id)

    def update_order(self, order: OrderState) -> None:
        with self._lock:
            if order.order_id in self.orders:
                order.updated_at = time.time()
                self.orders[order.order_id] = order
                log.info(f"Order {order.order_id} status -> {order.status}")

    def orders_by_status(self, status: OrderStatus) -> List[OrderState]:
        with self._lock:
            return [o for o in self.orders.values() if o.status == status]

    # -- Positions ------------------------------------------------------
    def add_position(self, position: PositionState) -> None:
        with self._lock:
            self.positions[position.position_id] = position
            self.risk.open_positions = len([p for p in self.positions.values()
                                            if p.status == PositionStatus.OPEN])
            self._recompute_exposure()
            log.info(f"Position {position.position_id} opened: "
                     f"{position.symbol} {position.direction} vol={position.volume}")

    def get_position(self, position_id: str) -> Optional[PositionState]:
        with self._lock:
            return self.positions.get(position_id)

    def update_position(self, position: PositionState) -> None:
        with self._lock:
            position.last_update = time.time()
            self.positions[position.position_id] = position
            self._recompute_exposure()

    def settle_realized(self, position_id: str, amount: float) -> None:
        """Book a realized PnL increment from a partial close (E4 appendix B).

        Partial exits never touch the full-close path, so without this the
        daily-loss guard could not see mid-close realized results. The amount
        accumulates on the position and flows into ``risk.daily_pnl`` with the
        same day-roll discipline as a close. Financing swap is *not* settled
        here: it is reported by the broker sync and booked once at close, so
        it can never be double-counted.
        """
        with self._lock:
            self.roll_risk_day()
            pos = self.positions.get(position_id)
            if pos is None or pos.status == PositionStatus.CLOSED:
                log.warning(f"settle_realized skipped: no open position "
                            f"{position_id} ({amount:+.2f})")
                return
            pos.realized_pnl += amount
            pos.last_update = time.time()
            self.positions[position_id] = pos
            self.risk.daily_pnl += amount

    def close_position(self, position_id: str, close_price: float,
                       realized_pnl: float = None) -> None:
        with self._lock:
            self.roll_risk_day()
            pos = self.positions.get(position_id)
            if pos is None or pos.status == PositionStatus.CLOSED:
                return
            pos.status = PositionStatus.CLOSED
            pos.close_time = time.time()
            pos.current_price = close_price
            # Accumulate the final piece onto any partial-close realized PnL
            # instead of overwriting it (E4): a close after partial exits must
            # report the position's full realized result, not just the last
            # lot. Only the *final* piece is added to daily_pnl (partials were
            # already settled) plus the swap, which is booked exactly once.
            final = self._calc_pnl(pos)
            if realized_pnl is not None:
                # The venue's own total for the whole position (e.g. the
                # sum of its exit deals' profit) replaces the price
                # estimate, which is only as good as the last synced
                # price before the position vanished -- a stop-out can
                # fill far from it, even on the other side of the entry.
                # Book only the not-yet-settled remainder so partial
                # closes already settled stay counted exactly once.
                final = float(realized_pnl) - pos.realized_pnl
            pos.realized_pnl += final
            pos.unrealized_pnl = 0.0
            self.risk.open_positions = len([p for p in self.positions.values()
                                            if p.status == PositionStatus.OPEN])
            self.risk.daily_pnl += final + pos.swap
            self._recompute_exposure()
            log.info(f"Position {position_id} closed: realized_pnl="
                     f"{pos.realized_pnl:.2f} swap={pos.swap:.2f}")

    def open_positions(self) -> List[PositionState]:
        with self._lock:
            return [p for p in self.positions.values() if p.status == PositionStatus.OPEN]

    def _calc_pnl(self, pos: PositionState) -> float:
        if pos.direction == TradeDirection.LONG:
            return (pos.current_price - pos.entry_price) * pos.volume
        return (pos.entry_price - pos.current_price) * pos.volume

    # -- Thesis ---------------------------------------------------------
    def add_thesis(self, thesis: ThesisState) -> None:
        with self._lock:
            self.thesis[thesis.thesis_id] = thesis

    def get_thesis(self, thesis_id: str) -> Optional[ThesisState]:
        with self._lock:
            return self.thesis.get(thesis_id)

    def update_thesis(self, thesis: ThesisState) -> None:
        with self._lock:
            thesis.updated_at = time.time()
            self.thesis[thesis.thesis_id] = thesis

    # -- Risk -----------------------------------------------------------
    def roll_risk_day(self, now: Optional[float] = None) -> bool:
        """Reset daily_pnl when the UTC trading day changes.

        Returns True when the day actually rolled over (daily_pnl zeroed).
        """
        with self._lock:
            epoch = int((now if now is not None else time.time()) // 86400)
            if epoch == self.risk.last_day_epoch:
                return False
            self.risk.last_day_epoch = epoch
            self.risk.daily_pnl = 0.0
            log.info(f"New trading day: daily_pnl reset to {self.risk.daily_pnl:.2f}")
            return True

    def _recompute_exposure(self) -> None:
        """Recompute exposure by symbol from open positions (single source)."""
        exposure: Dict[str, float] = {}
        for p in self.positions.values():
            if p.status == PositionStatus.OPEN and p.volume > 0:
                symbol = p.symbol or "UNKNOWN"
                exposure[symbol] = exposure.get(symbol, 0.0) + p.volume
        self.risk.exposure_by_symbol = exposure

    def record_veto(self, veto: Dict[str, Any]) -> None:
        # Phase 4 tenant isolation: stamp the veto with this state's owner
        # ("" for the default/operator state, whose owner_id is None) so the
        # shared table can be partitioned by owner on read.
        veto["owner_user_id"] = self.owner_id or ""
        with self._lock:
            if "recorded_at" not in veto:
                veto["recorded_at"] = time.time()
            self.risk.vetoes.append(veto)
        if not self._persist_veto(veto):
            # Fail CLOSED on a storage error: the row stays in memory,
            # and the loss is loud (error log + bus event + counter)
            # instead of the old debug-only swallow. Never raises into
            # the trading path.
            with self._lock:
                self.risk.veto_persist_failures += 1
            log.error(f"Veto persistence FAILED for {veto.get('decision_id', '?')}: "
                      f"row kept in memory only; check the database")
            try:
                bus.emit(Event(
                    type=EventType.RISK_VETO_PERSIST_FAILED,
                    source="core.state",
                    payload={"decision_id": veto.get("decision_id"),
                             "reason": veto.get("reason")},
                ))
            except Exception:  # noqa: BLE001 - recording must never brick a refusal
                log.exception("veto persist-failure event could not be emitted")

    def record_management_event(self, event: Dict[str, Any]) -> None:
        """Record one management proof event (step 3).

        Same fail-closed rule as `record_veto`: the event stays in
        memory either way; a storage failure is loud (error log + bus
        event + counter) and never raises into the trading path.
        """
        with self._lock:
            if "recorded_at" not in event:
                event["recorded_at"] = time.time()
            self.risk.management_proof_events.append(event)
        if not self._persist_management_event(event):
            with self._lock:
                self.risk.proof_persist_failures += 1
            log.error(f"Proof-event persistence FAILED for "
                      f"{event.get('event_id', '?')}: "
                      f"event kept in memory only; check the database")
            try:
                bus.emit(Event(
                    type=EventType.MANAGEMENT_PROOF_PERSIST_FAILED,
                    source="core.state",
                    payload={"event_id": event.get("event_id"),
                             "action": event.get("action")},
                ))
            except Exception:  # noqa: BLE001 - recording must never brick management
                log.exception("proof persist-failure event could not be emitted")

    def record_learning_lesson(self, lesson: Dict[str, Any]) -> None:
        """Record one learning-core lesson (step 5).

        Same fail-closed rule as `record_veto` and
        `record_management_event`: the lesson stays in memory either
        way; a storage failure is loud (error log + bus event +
        counter) and never raises into the trading path. Recording a
        lesson is not acting on it -- lessons are proposals until
        governance decides (design §7).
        """
        with self._lock:
            if "recorded_at" not in lesson:
                lesson["recorded_at"] = time.time()
            self.risk.learning_lessons.append(lesson)
        if not self._persist_learning_lesson(lesson):
            with self._lock:
                self.risk.learning_core_persist_failures += 1
            log.error(f"Learning-lesson persistence FAILED for "
                      f"{lesson.get('lesson_id', '?')}: "
                      f"lesson kept in memory only; check the database")
            try:
                bus.emit(Event(
                    type=EventType.LEARNING_CORE_PERSIST_FAILED,
                    source="core.state",
                    payload={"lesson_id": lesson.get("lesson_id"),
                             "strategy_id": lesson.get("strategy_id")},
                ))
            except Exception:  # noqa: BLE001 - recording must never brick learning
                log.exception("lesson persist-failure event could not be emitted")

    @staticmethod
    def _persist_learning_lesson(lesson: Dict[str, Any]) -> bool:
        """Persist one lesson. True when saved or persistence is off.

        False only on a storage error (the session is still always
        closed). Callers treat False as a loud failure, never a silent
        skip.
        """
        try:
            from persistence.db import make_live_session, persistence_enabled
            from persistence.repositories import LearningLessonRepository

            if not persistence_enabled():
                return True
            session = make_live_session()
            try:
                LearningLessonRepository(session).save(lesson)
            finally:
                session.close()
            return True
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def _persist_management_event(event: Dict[str, Any]) -> bool:
        """Persist one proof event. True when saved or persistence is off.

        False only on a storage error (the session is still always
        closed). Callers treat False as a loud failure, never a silent
        skip.
        """
        try:
            from persistence.db import make_live_session, persistence_enabled
            from persistence.repositories import ManagementProofRepository

            if not persistence_enabled():
                return True
            session = make_live_session()
            try:
                ManagementProofRepository(session).save(event)
            finally:
                session.close()
            return True
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def _persist_veto(veto: Dict[str, Any]) -> bool:
        """Persist one veto row. True when saved or persistence is off.

        False only on a storage error (the session is still always
        closed). Callers treat False as a loud failure, never a silent
        skip.
        """
        try:
            from persistence.db import make_live_session, persistence_enabled
            from persistence.repositories import RiskVetoRepository

            if not persistence_enabled():
                return True
            session = make_live_session()
            try:
                RiskVetoRepository(session).save(veto)
            finally:
                # Each veto created a fresh session that was never closed; the
                # pool exhausted and unrelated DB lookups timed out (§98).
                session.close()
            return True
        except Exception:  # noqa: BLE001
            return False

    def hydrate_risk_vetoes(self, limit: int = 300) -> int:
        """Load persisted vetoes into memory once (no-op if already populated).

        Returns how many records were loaded (0 when nothing/disabled/duplicate).
        """
        # Phase 4 tenant isolation (slice I3 for this table): the table
        # now carries owner_user_id, so each state hydrates only its own
        # rows -- the default state ("") its pre-partition and operator
        # history, a tenant state only the vetoes its own engine recorded.
        if self.risk.vetoes:
            return 0
        try:
            from persistence.db import make_live_session, persistence_enabled
            from persistence.repositories import RiskVetoRepository

            if not persistence_enabled():
                return 0
            session = make_live_session()
            try:
                rows = RiskVetoRepository(session).list(
                    limit, owner_user_id=self.owner_id or "")
            finally:
                session.close()
            with self._lock:
                self.risk.vetoes = rows
            return len(rows)
        except Exception:  # noqa: BLE001
            return 0

    def record_breach(self, breach: Dict[str, Any]) -> None:
        with self._lock:
            self.risk.breaches.append(breach)


# Module-level singleton.
state = CanonicalState()


# ---------------------------------------------------------------------------
# Owner-keyed provider (multi-tenant slice I2).
# ---------------------------------------------------------------------------
#
# `state` answers "what is the truth of this box", which is the right question
# for the engines (they have no caller) and the wrong one for a request (the
# caller is a tenant). `state_for(owner_id)` is the seam that turns the tenant
# `owner_scope()` resolved into the state that request must read, and it lives
# here next to the singleton it replaces -- a provider in another module would
# make two places that have to agree about which object is canonical.
#
# Two rules, both deliberate:
#
# 1. The default tenant (and bootstrap, `owner_id is None`) resolves to the
#    singleton by object identity. A one-operator box therefore keeps reading
#    and writing exactly what it did before this slice existed; a copy would
#    satisfy a value comparison today and drift the moment an engine wrote.
# 2. Every other owner gets its own instance, created once per owner. Lazy
#    creation means a deployment with one user allocates nothing new at all.
#
# `core.state` must not import `governance` (the identity layer imports this
# one), so the default tenant is recognised through a provider the API layer
# registers at startup instead of a direct call.

_owner_states: Dict[str, CanonicalState] = {}
_owner_states_lock = threading.Lock()
_default_owner_provider: Optional[Callable[[], Optional[str]]] = None


def set_default_owner_provider(provider: Optional[Callable[[], Optional[str]]]) -> None:
    """Register how the default tenant is recognised (see the note above)."""
    global _default_owner_provider
    _default_owner_provider = provider


def state_for(owner_id: Optional[str]) -> CanonicalState:
    """The state of the tenant `owner_id` (multi-tenant slice I2).

    Returns the process singleton for the default tenant and for bootstrap, and
    one stable per-owner instance for everyone else. Callers must never cache
    the result across a request boundary: the owner is resolved per request by
    `operations.api.owner_scope()`, and handing a later request the state of an
    earlier tenant is the exact confusion this function exists to prevent.
    """
    if owner_id is None:
        return state
    if _default_owner_provider is not None:
        default_owner = _default_owner_provider()
        if default_owner is not None and owner_id == default_owner:
            return state
    with _owner_states_lock:
        bucket = _owner_states.get(owner_id)
        if bucket is None:
            bucket = CanonicalState(owner_id=owner_id)
            _owner_states[owner_id] = bucket
        return bucket


def reset_owner_states() -> None:
    """Drop every non-default tenant state (tests and restart semantics).

    The default tenant is the singleton itself and is never touched here.
    """
    with _owner_states_lock:
        _owner_states.clear()
