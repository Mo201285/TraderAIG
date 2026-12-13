"""CEX Gateway: routes approved candidates to a centralized exchange.

Mirrors the ExecutionEngine contract (execute -> OrderTicket) and the
LiveMT5Executor discipline: live money only when the operator explicitly
arms the gate. Default is paper/testnet; real capital requires
`CEX_MODE=live` + `CEX_LIVE_ALLOWED=1` + live API keys.
"""
from __future__ import annotations

import uuid
from typing import Any, Dict, Optional

from core.config import settings
from core.contracts import OrderStatus, OrderType, PositionStatus, TradeDirection
from core.events import Event, EventType, bus
from core.log_scrub import scrub_secrets
from core.logging import get_logger
from core.state import OrderState, PositionState, state
from decision.candidate import TradeCandidate
from execution.cex.venues import VenueAdapter, VenueLockedError, build_venue
from risk.governor import RiskDecision, RiskDecisionKind


log = get_logger("execution.cex.gateway")


class CexGateway:
    """Single facade over the selected CEX venue.

    paper  -> deterministic fills from canonical market state (no network)
    testnet/live -> real signed orders through the venue adapter
    """

    def __init__(self, venue: Optional[VenueAdapter] = None,
                 account_id: str = "", venue_factory=None) -> None:
        self.account_id = str(
            account_id or getattr(settings.cex, "account_id", "") or
            getattr(venue, "account_id", "") or "").strip()
        self._venue = venue or build_venue(
            settings.cex.venue, settings.cex.mode, account_id=self.account_id)
        # Registry bind (joint م8): when present, refresh() rebuilds
        # the venue through this factory (profile-bound venue, keys
        # re-resolved from the vault ref) instead of the
        # settings-driven build_venue. None keeps the old behaviour.
        self._venue_factory = venue_factory
        self._tickets: Dict[str, Any] = {}
        self._last_error: str = ""

    def refresh(self) -> None:
        """Re-derive the venue from the Secrets Vault (28.18) so a rotated
        key applies to the running singleton without a restart. Keeps the
        in-flight ticket registry; only the credential-bound venue is rebuilt."""
        old = self._venue
        try:
            if self._venue_factory is not None:
                self._venue = self._venue_factory()
            else:
                self._venue = build_venue(
                    settings.cex.venue, settings.cex.mode,
                    account_id=self.account_id)
        except Exception:  # noqa: BLE001
            self._venue = old
            log.warning("CEX gateway refresh failed; keeping previous venue")
        if self._venue is not old:
            log.info("CEX gateway refreshed credentials from the vault")

    # -- Public execution contract --------------------------------------
    def execute(self, candidate: TradeCandidate,
                decision: RiskDecision) -> Optional[Any]:
        """Execute an approved candidate against the configured venue."""
        if decision.kind != RiskDecisionKind.APPROVED:
            log.warning(f"CEX execute() with non-approved decision "
                        f"({decision.kind.value}); abort")
            return None

        order = OrderState(
            order_id=uuid.uuid4().hex,
            symbol=candidate.symbol,
            order_type=OrderType.MARKET,
            direction=candidate.direction,
            volume=candidate.size,
            price=candidate.entry,
            sl=candidate.stop_loss,
            tp=candidate.take_profit,
            candidate_id=candidate.candidate_id,
            strategy_id=getattr(candidate, "strategy_id", None),
            risk_decision_id=getattr(decision, "decision_id", "") or "",
            venue=self._venue.name,
            status=OrderStatus.SUBMITTED,
            account_id=(self.account_id
                       if self._venue.mode != self._venue.PAPER else ""),
        )
        state.add_order(order)
        if self._venue.mode != self._venue.PAPER:
            valid, error = self.validate_account_binding()
            if not valid:
                self._last_error = error
                return self._reject(order, error)
        bus.emit(Event(
            type=EventType.ORDER_SUBMITTED,
            source="execution.cex",
            payload={"order": order.as_dict(), "candidate": candidate.as_dict()},
        ))

        if self._venue.mode == self._venue.PAPER:
            ticket = self._paper_submit(order)
        else:
            ticket = self._venue_submit(order)
        self._tickets[order.order_id] = ticket
        return ticket

    def close_position(self, position_id: str, price: Optional[float] = None) -> bool:
        """Close an open position (paper or venue)."""
        pos = state.get_position(position_id)
        if pos is None and self._venue.mode != self._venue.PAPER:
            valid, error = self.validate_account_binding()
            if not valid:
                self._last_error = error
                log.error("CEX close denied: %s", error)
                return False
            from persistence.repositories_trades import TradePositionRepository

            durable_rows = TradePositionRepository().list_positions(
                self.account_id, status="open", limit=500)
            durable = next((row for row in durable_rows
                            if row["position_id"] == position_id), None)
            if durable is not None and durable["venue"] == self._venue.name:
                pos = self._position_from_record(durable)
                state.add_position(pos)
        if pos is None:
            log.warning(f"CEX close_position: unknown {position_id}")
            return False

        if self._venue.mode == self._venue.PAPER:
            mk = state.get_market(pos.symbol)
            close_price = price
            if close_price is None and mk:
                close_price = mk.bid if pos.direction == TradeDirection.LONG else mk.ask
            if close_price is None:
                log.warning(f"CEX close_position {position_id}: no market data")
                return False
            state.close_position(position_id, close_price)
            bus.emit(Event(
                type=EventType.POSITION_CLOSED,
                source="execution.cex",
                payload={"position": pos.as_dict(), "close_price": close_price},
            ))
            log.info(f"CEX paper close {position_id} @ {close_price:.5f}")
            return True

        valid, error = self.validate_account_binding()
        if not valid:
            self._last_error = error
            log.error("CEX close denied: %s", error)
            return False

        from persistence.repositories_trades import (
            TradeCloseIntentRepository,
            TradePositionRepository,
        )

        position_repo = TradePositionRepository()
        durable = next((row for row in position_repo.list_positions(
            self.account_id, status="open", limit=500)
            if row["position_id"] == position_id), None)
        if durable is None or durable["venue"] != self._venue.name:
            self._last_error = (
                f"open CEX position {position_id} is not durably registered "
                f"for account {self.account_id} and venue {self._venue.name}")
            log.error("CEX close denied: %s", self._last_error)
            return False
        pos = self._position_from_record(durable)
        state.update_position(pos)

        intents = TradeCloseIntentRepository()
        intent = intents.active_for_position(self.account_id, position_id)
        if intent is None:
            intent_id = uuid.uuid4().hex
            side = "sell" if pos.direction == TradeDirection.LONG else "buy"
            intent = intents.create_intent({
                "intent_id": intent_id,
                "account_id": self.account_id,
                "venue": self._venue.name,
                "position_id": position_id,
                "symbol": pos.symbol,
                "side": side,
                "requested_qty": pos.volume,
            })
            try:
                submitted = self._venue.close_market_position(
                    pos.symbol, side, pos.volume,
                    client_order_id=intent["intent_id"])
            except Exception as exc:  # noqa: BLE001
                # The exchange may have accepted the request before the
                # transport failed. Keep the durable intent and reconcile by
                # client id; never issue a second close request here.
                self._last_error = f"close submission outcome unknown: {exc}"
                intents.apply_reconciliation(
                    self.account_id, intent["intent_id"],
                    {"status": "submitted", "error": self._last_error})
                log.error("CEX close submission needs reconciliation: %s",
                          self._last_error)
                return False
            submitted_status = str(submitted.get("status") or "submitted").lower()
            if submitted_status not in (
                    "submitted", "partial", "filled", "rejected",
                    "cancelled", "expired"):
                submitted_status = "submitted"
            intents.apply_reconciliation(
                self.account_id, intent["intent_id"],
                {
                    "order_id": submitted.get("order_id"),
                    "status": submitted_status,
                    "filled": submitted.get("filled", 0.0),
                    "price": submitted.get("price", 0.0),
                    "error": submitted.get("error", ""),
                })

        return self._reconcile_close_intent(intent["intent_id"])

    def validate_account_binding(self) -> tuple[bool, str]:
        """Check that non-paper execution uses one registered CEX account."""
        if self._venue.mode == self._venue.PAPER:
            return True, ""
        if not self.account_id:
            return False, "CEX_ACCOUNT_ID is required outside paper mode"
        if not self._venue.account_id or self._venue.account_id != self.account_id:
            return False, (
                "CEX venue credentials are not bound to CEX_ACCOUNT_ID")
        try:
            from accounts.registry import AccountRegistry
            from persistence.db import persistence_enabled

            if not persistence_enabled():
                return False, (
                    "CEX durable reconciliation requires TRADERAIG_PERSIST=1")
            account = AccountRegistry().by_id(self.account_id)
        except Exception as exc:  # noqa: BLE001
            return False, f"CEX account registry unavailable: {exc}"
        if account is None:
            return False, f"CEX account {self.account_id} is not registered"
        if str(account.get("venue") or "").lower() != self._venue.name:
            return False, (
                f"CEX account venue mismatch: account is "
                f"{account.get('venue')}, runtime is {self._venue.name}")
        if not self._venue._api_key or not self._venue._api_secret:
            return False, (
                f"account-scoped {self._venue.name} credentials are incomplete")
        if self._venue.name == "okx" and not getattr(
                self._venue, "_passphrase", ""):
            return False, "account-scoped OKX passphrase is missing"
        if self._venue.locked:
            return False, str(self._venue._last_error or
                              "CEX venue gate is locked")
        return True, ""

    def reconcile_close_intents(self) -> int:
        """Poll durable close intents; venue state, never acceptance, closes."""
        if self._venue.mode == self._venue.PAPER:
            return 0
        valid, error = self.validate_account_binding()
        if not valid:
            self._last_error = error
            return 0
        from persistence.repositories_trades import TradeCloseIntentRepository

        intents = TradeCloseIntentRepository()
        rows = intents.list_active(self.account_id)
        for intent in rows:
            self._reconcile_close_intent(intent["intent_id"])
        return len(rows)

    def restore_open_positions(self) -> bool:
        """Rehydrate this account's durable CEX positions after a restart."""
        if self._venue.mode == self._venue.PAPER:
            return True
        valid, error = self.validate_account_binding()
        if not valid:
            self._last_error = error
            return False
        from persistence.repositories_trades import TradePositionRepository

        try:
            rows = TradePositionRepository().list_positions(
                self.account_id, status="open", limit=500)
            for record in rows:
                if record["venue"] != self._venue.name:
                    self._last_error = (
                        f"durable CEX position venue mismatch for "
                        f"{record['position_id']}")
                    log.error("%s", self._last_error)
                    return False
                position = self._position_from_record(record)
                existing = state.get_position(position.position_id)
                if existing and existing.account_id not in ("", self.account_id):
                    self._last_error = (
                        f"position {position.position_id} is already owned by "
                        "another canonical account")
                    log.error("%s", self._last_error)
                    return False
                state.update_position(position)
            state.risk.open_positions = len(state.open_positions())
        except Exception as exc:  # noqa: BLE001
            self._last_error = f"CEX position restore failed: {exc}"
            log.error("%s", self._last_error)
            return False
        return True

    def _reconcile_close_intent(self, intent_id: str) -> bool:
        from persistence.repositories_trades import TradeCloseIntentRepository

        intents = TradeCloseIntentRepository()
        current = next((row for row in intents.list_active(self.account_id)
                        if row["intent_id"] == intent_id), None)
        if current is None:
            # It may have been completed by this call's immediate submission
            # response; load terminal state only through a scoped read.
            current = intents.get(self.account_id, intent_id)
        if current is None:
            self._last_error = f"close intent {intent_id} disappeared"
            return False
        if current["status"] not in ("submitted", "partial"):
            from persistence.repositories_trades import TradePositionRepository

            rows = TradePositionRepository().list_positions(
                self.account_id, limit=500)
            durable = next((row for row in rows
                            if row["position_id"] == current["position_id"]),
                           None)
            if durable is not None:
                position = self._position_from_record(durable)
                previous = state.get_position(position.position_id)
                state.update_position(position)
                state.risk.open_positions = len(state.open_positions())
                if (position.status == PositionStatus.CLOSED and
                        (previous is None or
                         previous.status != PositionStatus.CLOSED)):
                    self._emit_position_closed(position, intent_id, current)
                return position.status == PositionStatus.CLOSED
            return False
        try:
            result = self._venue.query_order(
                current["symbol"],
                order_id=current.get("venue_order_ref") or "",
                client_order_id=current["intent_id"])
        except Exception as exc:  # noqa: BLE001
            result = {"ok": False, "error": f"venue order lookup failed: {exc}"}
        if not result.get("ok"):
            result = {
                "status": current["status"],
                "filled": current.get("filled_qty") or 0.0,
                "price": current.get("avg_fill_price") or 0.0,
                "order_id": current.get("venue_order_ref"),
                "error": result.get("error", "venue order lookup failed"),
            }
        try:
            applied = intents.apply_reconciliation(
                self.account_id, intent_id, result)
        except Exception as exc:  # noqa: BLE001
            self._last_error = f"close reconciliation failed: {exc}"
            log.error("%s", self._last_error)
            return False

        # Persist only the incremental quantity the venue actually reported.
        # Both quantities/prices are cumulative from query_order; the derived
        # incremental price uses the same arithmetic as apply_reconciliation.
        applied_intent = applied["intent"]
        prev_qty = float(current.get("filled_qty") or 0.0)
        prev_price = float(current.get("avg_fill_price") or 0.0)
        next_qty = float(applied_intent.get("filled_qty") or 0.0)
        next_price = float(applied_intent.get("avg_fill_price") or 0.0)
        delta_qty = max(0.0, next_qty - prev_qty)
        if delta_qty > 1e-12 and next_price > 0:
            incremental_price = (
                (next_qty * next_price - prev_qty * prev_price) / delta_qty
                if prev_qty > 1e-12 and prev_price > 0 else next_price
            )
            self._persist_venue_fill(
                symbol=str(current.get("symbol") or ""),
                side=str(current.get("side") or ""),  # intent side is the close side
                qty=delta_qty, price=incremental_price, deal_kind="exit",
                order_ref=str(applied_intent.get("venue_order_ref")
                              or result.get("order_id") or ""),
                cumulative_qty=next_qty,
                venue_position_ref=str(applied["position"].get("venue_position_ref") or ""),
            )

        position = self._position_from_record(applied["position"])
        state.update_position(position)
        state.risk.open_positions = len(state.open_positions())
        if position.status == PositionStatus.CLOSED:
            self._emit_position_closed(position, intent_id, result)
            self._last_error = ""
            return True
        if result.get("error"):
            self._last_error = str(result["error"])
        return False

    @staticmethod
    def _emit_position_closed(position: PositionState, intent_id: str,
                              result: Dict[str, Any]) -> None:
        bus.emit(Event(
            type=EventType.POSITION_CLOSED,
            source="execution.cex",
            payload={"position": position.as_dict(),
                     "venue_result": result,
                     "close_intent_id": intent_id},
        ))

    @staticmethod
    def _position_from_record(record: Dict[str, Any]) -> PositionState:
        return PositionState(
            position_id=str(record["position_id"]),
            symbol=str(record["symbol"]),
            direction=(TradeDirection.LONG
                       if str(record["side"]).lower() == "long"
                       else TradeDirection.SHORT),
            volume=float(record.get("volume") or 0.0),
            entry_price=float(record.get("entry_price") or 0.0),
            current_price=float(record.get("current_price") or
                                record.get("entry_price") or 0.0),
            sl=record.get("sl"),
            tp=record.get("tp"),
            status=(PositionStatus.CLOSED
                    if record.get("status") == "closed"
                    else PositionStatus.OPEN),
            order_id=record.get("order_id") or None,
            strategy_id=record.get("strategy_id") or None,
            open_time=float(record.get("opened_at") or 0.0),
            close_time=record.get("closed_at"),
            unrealized_pnl=float(record.get("unrealized_pnl") or 0.0),
            realized_pnl=float(record.get("realized_pnl") or 0.0),
            swap=float(record.get("swap") or 0.0),
            account_id=str(record.get("account_id") or ""),
            venue=str(record.get("venue") or ""),
            venue_position_ref=str(record.get("venue_position_ref") or ""),
            initial_volume=float(
                record.get("initial_volume")
                or record.get("volume") or 0.0),
        )
    # -- Paper path (deterministic, mirror of ExecutionEngine) ----------
    def _paper_submit(self, order: OrderState) -> Any:
        from execution.engine import ExecutionStatus, OrderTicket
        mk = state.get_market(order.symbol)
        if mk is None or mk.ask <= 0 or mk.bid <= 0:
            ticket = OrderTicket(ticket=str(uuid.uuid4()), order_id=order.order_id,
                                 status=ExecutionStatus.SUBMITTED,
                                 note="waiting for market data")
            return ticket

        fill_price = mk.ask if order.direction == TradeDirection.LONG else mk.bid
        commission = abs(fill_price * order.volume) * 0.0001

        position = PositionState(
            position_id=str(uuid.uuid4()),
            symbol=order.symbol,
            direction=order.direction,
            volume=order.volume,
            initial_volume=order.volume,
            entry_price=round(fill_price, 5),
            current_price=round(fill_price, 5),
            sl=order.sl,
            tp=order.tp,
            order_id=order.order_id,
            strategy_id=getattr(order, "strategy_id", None),
            venue=self._venue.name,
        )
        state.add_position(position)

        order.status = OrderStatus.FILLED
        order.filled_price = round(fill_price, 5)
        order.slippage = 0.0
        order.commission = commission
        state.update_order(order)

        bus.emit(Event(type=EventType.ORDER_FILLED, source="execution.cex",
                       payload={"order": order.as_dict(),
                                "position": position.as_dict()}))
        bus.emit(Event(type=EventType.POSITION_OPENED, source="execution.cex",
                       payload={"position": position.as_dict()}))
        log.info(f"CEX paper FILLED {order.symbol} vol={order.volume} "
                 f"@ {fill_price:.5f}")

        return OrderTicket(ticket=str(uuid.uuid4()), order_id=order.order_id,
                           status=ExecutionStatus.FILLED,
                           note=f"paper filled at {fill_price:.5f}")

    # -- Venue path (real signed orders) ---------------------------------
    def _venue_submit(self, order: OrderState) -> Any:
        from execution.engine import ExecutionStatus, OrderTicket
        side = "buy" if order.direction == TradeDirection.LONG else "sell"
        self._save_durable_order(order, status="submitted")
        try:
            result = self._venue.place_market_order(
                order.symbol, side, order.volume,
                client_order_id=order.order_id)
        except VenueLockedError as exc:
            self._last_error = str(exc)
            return self._reject(order, self._last_error)

        if not result.get("ok"):
            try:
                lookup = self._venue.query_order(
                    order.symbol, client_order_id=order.order_id)
            except Exception as exc:  # noqa: BLE001
                lookup = {"ok": False,
                          "error": f"venue order lookup failed: {exc}"}
            if not lookup.get("ok"):
                self._last_error = str(result.get("error") or
                                       lookup.get("error") or
                                       "order submission outcome unknown")
                self._save_durable_order(order, status="submitted",
                                         error=self._last_error)
                return self._pending(order, result)
            result = lookup

        status = str(result.get("status") or "unknown").lower()
        if status not in ("filled", "partial", "rejected", "cancelled",
                          "expired"):
            try:
                lookup = self._venue.query_order(
                    order.symbol,
                    order_id=str(result.get("order_id") or ""),
                    client_order_id=order.order_id)
            except Exception as exc:  # noqa: BLE001
                lookup = {"ok": False,
                          "error": f"venue order lookup failed: {exc}"}
            if lookup.get("ok"):
                result = lookup
                status = str(result.get("status") or "unknown").lower()
            else:
                result.setdefault("error", lookup.get("error", ""))

        if status in ("rejected", "cancelled", "expired"):
            self._last_error = str(result.get("error") or
                                   f"venue order {status}")
            return self._reject(order, self._last_error)

        filled = max(0.0, float(result.get("filled") or 0.0))
        fill_price = max(0.0, float(result.get("price") or 0.0))
        if status not in ("filled", "partial") or filled <= 0 or fill_price <= 0:
            order.venue_order_ref = str(result.get("order_id") or "")
            self._save_durable_order(
                order, status="submitted", result=result,
                error=str(result.get("error") or "awaiting venue fill"))
            return self._pending(order, result)

        venue_filled = filled
        filled = min(filled, order.volume)
        order_status = (
            OrderStatus.FILLED
            if status == "filled" and filled >= order.volume - 1e-12
            else OrderStatus.PARTIAL
        )
        position = PositionState(
            position_id=str(uuid.uuid4()),
            symbol=order.symbol,
            direction=order.direction,
            volume=filled,
            initial_volume=filled,
            entry_price=round(fill_price, 5),
            current_price=round(fill_price, 5),
            sl=order.sl,
            tp=order.tp,
            order_id=order.order_id,
            strategy_id=getattr(order, "strategy_id", None),
            venue=self._venue.name,
            account_id=self.account_id,
        )
        order.venue_order_ref = str(result.get("order_id") or "")
        order.status = order_status
        order.filled_price = round(fill_price, 5)
        order.commission = abs(fill_price * filled) * 0.0001
        self._save_durable_order(order, status=order_status.value,
                                 result=result)
        self._save_durable_position(position)
        self._persist_venue_fill(
            symbol=order.symbol,
            side="buy" if order.direction == TradeDirection.LONG else "sell",
            qty=filled, price=fill_price, deal_kind="entry",
            order_ref=order.venue_order_ref, cumulative_qty=venue_filled,
        )
        state.add_position(position)
        state.update_order(order)

        bus.emit(Event(
            type=(EventType.ORDER_FILLED
                  if order_status == OrderStatus.FILLED
                  else EventType.ORDER_SUBMITTED),
            source="execution.cex",
            payload={"order": order.as_dict(), "position": position.as_dict(),
                     "venue": result, "status": order_status.value},
        ))
        bus.emit(Event(type=EventType.POSITION_OPENED, source="execution.cex",
                       payload={"position": position.as_dict()}))
        log.info(f"CEX {order_status.value.upper()} {order.symbol} "
                 f"vol={filled} @ {fill_price:.5f} "
                 f"(venue={self._venue.name} id={result.get('order_id')})")
        return OrderTicket(
            ticket=str(uuid.uuid4()), order_id=order.order_id,
            status=(ExecutionStatus.FILLED if order_status == OrderStatus.FILLED
                    else ExecutionStatus.SUBMITTED),
            note=(f"venue filled at {fill_price:.5f}"
                  if order_status == OrderStatus.FILLED
                  else f"venue partially filled at {fill_price:.5f}"))

    def _save_durable_order(self, order: OrderState, *, status: str,
                            result: Optional[Dict[str, Any]] = None,
                            error: str = "") -> None:
        if self._venue.mode == self._venue.PAPER:
            return
        from persistence.repositories_trades import TradeOrderRepository

        result = result or {}
        payload = {
            "order_id": order.order_id,
            "account_id": self.account_id,
            "venue": self._venue.name,
            "venue_order_ref": (result.get("order_id") or
                                order.venue_order_ref or None),
            "symbol": order.symbol,
            "side": order.direction.value,
            "order_type": order.order_type.value,
            "status": status,
            "requested_qty": order.volume,
            "candidate_id": order.candidate_id or "",
            "strategy_id": order.strategy_id or "",
            "risk_decision_id": order.risk_decision_id or "",
            "submitted_at": order.created_at,
            "filled_at": order.updated_at if status == "filled" else None,
        }
        if "filled" in result:
            payload["filled_qty"] = result["filled"]
        if "price" in result:
            payload["avg_fill_price"] = result["price"]
        TradeOrderRepository().save_order(payload)
        if error:
            self._last_error = error

    def _save_durable_position(self, position: PositionState) -> None:
        if self._venue.mode == self._venue.PAPER:
            return
        from persistence.repositories_trades import TradePositionRepository

        TradePositionRepository().save_position({
            "position_id": position.position_id,
            "account_id": self.account_id,
            "venue": self._venue.name,
            "symbol": position.symbol,
            "side": position.direction.value,
            "volume": position.volume,
            "entry_price": position.entry_price,
            "current_price": position.current_price,
            "sl": position.sl,
            "tp": position.tp,
            "status": position.status.value,
            "order_id": position.order_id or "",
            "strategy_id": position.strategy_id or "",
            "unrealized_pnl": position.unrealized_pnl,
            "realized_pnl": position.realized_pnl,
            "swap": position.swap,
            "opened_at": position.open_time,
        })

    def _persist_venue_fill(self, *, symbol: str, side: str, qty: float,
                            price: float, deal_kind: str, order_ref: str,
                            cumulative_qty: Optional[float] = None,
                            venue_position_ref: str = "") -> None:
        """Best-effort canonical deal row for an *observed* CEX fill.

        The venue adapters expose an aggregate order id plus cumulative filled
        quantity and average price, not per-execution trade ids. The key below
        is therefore a deterministic *derived observation* key; `source` says so
        explicitly and it is never presented as a venue trade id. Repeated
        observations of the same cumulative fill dedupe via `venue_deal_ref`.
        Measurements the venue did not report (fee, swap, P&L, fill time) stay
        NULL rather than being defaulted.
        """
        if self._venue.mode == self._venue.PAPER or not self.account_id:
            return
        order_ref = str(order_ref or "").strip()
        qty = float(qty or 0.0)
        price = float(price or 0.0)
        if not order_ref or qty <= 0 or price <= 0:
            return
        key_qty = float(cumulative_qty) if cumulative_qty is not None else qty
        if key_qty <= 0:
            return
        try:
            from execution.trade_persistence import persist_venue_deal

            persist_venue_deal({
                "venue": self._venue.name,
                "venue_deal_ref": f"{order_ref}:{deal_kind}:{key_qty:.10g}",
                "venue_order_ref": order_ref,
                "venue_position_ref": str(venue_position_ref or "") or None,
                "symbol": str(symbol or ""),
                "side": str(side or ""),
                "deal_kind": deal_kind,
                "qty": qty,
                "price": price,
            }, account_id=self.account_id,
                source=f"cex:{self._venue.name}:derived-observation")
        except Exception:  # noqa: BLE001 - durability must never break execution
            pass

    def _reject(self, order: OrderState, error: str) -> Any:
        from execution.engine import ExecutionStatus, OrderTicket
        order.status = OrderStatus.REJECTED
        state.update_order(order)
        if (self._venue.mode != self._venue.PAPER and self.account_id and
                self._venue.account_id == self.account_id):
            self._save_durable_order(order, status="rejected", error=error)
        bus.emit(Event(type=EventType.ORDER_REJECTED, source="execution.cex",
                       payload={"order": order.as_dict(), "error": error}))
        log.warning(f"CEX order {order.order_id[:8]} REJECTED: {error}")
        return OrderTicket(ticket=str(uuid.uuid4()), order_id=order.order_id,
                           status=ExecutionStatus.REJECTED, note=error)

    def _pending(self, order: OrderState, result: Dict[str, Any]) -> Any:
        from execution.engine import ExecutionStatus, OrderTicket
        bus.emit(Event(type=EventType.ORDER_SUBMITTED, source="execution.cex",
                       payload={"order": order.as_dict(), "venue": result}))
        return OrderTicket(ticket=str(uuid.uuid4()), order_id=order.order_id,
                           status=ExecutionStatus.SUBMITTED,
                           note=f"submitted to {self._venue.name}")

    # -- Status ---------------------------------------------------------
    def status(self) -> Dict[str, Any]:
        base = self._venue.health()
        base.update({
            "venue": self._venue.name,
            "mode_requested": self._venue.mode,
            "gate_live_allowed": settings.cex.live_allowed,
            "last_error": scrub_secrets(
                self._last_error or self._venue._last_error),
            "open_orders": len(state.orders),
        })
        return base


cex_gateway = CexGateway()


def build_cex_executor(venue: Optional[VenueAdapter] = None) -> CexGateway:
    """Factory for the API / live-engine wiring."""
    return CexGateway(venue=venue)
