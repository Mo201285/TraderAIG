"""WP-1 canonical ledger, per account, shadow only.

One book of record per account (totals are never combined across accounts):
intent -> order -> fill -> position-per-strategy -> cash/fees, keyed by an
idempotency key so a retried submission or a replayed venue event is a no-op
instead of a second order. Order state is monotonic and includes the honest
states real venues produce: ``unknown`` (sent, no acknowledgement -- zero
tolerance in the SRE SLO), ``partial`` and ``rejected``.

Reconciliation compares the ledger against a normalized venue snapshot
(MT5 deals or CEX REST+user-stream, normalized by the caller). A break is
named, never silently merged, and in shadow mode it *would* block new risk
while close/reduce/cancel and manual positions stay untouched. Nothing here
places an order, blocks one, or grants clearance/consent: every verdict
carries ``allowed: True`` and ``live_effect: "none"`` until governance
separately decides otherwise.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

# Monotonic order lifecycle. Terminal states never regress; ``unknown`` may
# resolve to any venue-confirmed state but never back to ``intended``.
ORDER_STATES = (
    "intended", "submitted", "unknown", "acknowledged",
    "partial", "filled", "rejected", "cancelled", "expired",
)
_TERMINAL = frozenset({"filled", "rejected", "cancelled", "expired"})
_TRANSITIONS: Dict[str, frozenset] = {
    "intended": frozenset({"submitted", "cancelled"}),
    "submitted": frozenset({"unknown", "acknowledged", "partial", "filled",
                            "rejected", "cancelled", "expired"}),
    "unknown": frozenset({"acknowledged", "partial", "filled",
                          "rejected", "cancelled", "expired"}),
    "acknowledged": frozenset({"partial", "filled", "cancelled", "expired"}),
    "partial": frozenset({"partial", "filled", "cancelled", "expired"}),
    "filled": frozenset(),
    "rejected": frozenset(),
    "cancelled": frozenset(),
    "expired": frozenset(),
}

# Actions that reduce risk are never blocked by a reconciliation break.
_RISK_REDUCING = frozenset({"close", "reduce", "cancel", "edit_sl_tp"})


def idempotency_key(account_id: str, strategy_id: str, intent_id: str) -> str:
    """Stable key: same account+strategy+intent always maps to one order."""
    raw = f"{account_id}\x00{strategy_id}\x00{intent_id}".encode()
    return hashlib.sha256(raw).hexdigest()[:32]


@dataclass
class LedgerOrder:
    key: str
    account_id: str
    strategy_id: str
    symbol: str
    side: str  # "buy" | "sell"
    quantity: float
    state: str = "intended"
    filled_quantity: float = 0.0
    venue_order_id: Optional[str] = None
    manual: bool = False
    fees: float = 0.0
    history: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "key": self.key, "account_id": self.account_id,
            "strategy_id": self.strategy_id, "symbol": self.symbol,
            "side": self.side, "quantity": self.quantity,
            "state": self.state, "filled_quantity": self.filled_quantity,
            "venue_order_id": self.venue_order_id, "manual": self.manual,
            "fees": self.fees, "history": list(self.history),
        }


class CanonicalLedger:
    """Per-account ledger. One instance per account; never combined."""

    def __init__(self, account_id: str) -> None:
        self.account_id = account_id
        self.orders: Dict[str, LedgerOrder] = {}
        self._seen_events: Dict[str, str] = {}  # event_id -> payload hash
        self.breaks: List[Dict[str, Any]] = []

    # -- intent / order -------------------------------------------------
    def record_intent(self, *, strategy_id: str, intent_id: str, symbol: str,
                      side: str, quantity: float,
                      manual: bool = False) -> Dict[str, Any]:
        key = idempotency_key(self.account_id, strategy_id, intent_id)
        existing = self.orders.get(key)
        if existing is not None:
            if (existing.symbol, existing.side, existing.quantity) != (
                    symbol, side, quantity):
                self._break("idempotency_conflict", key=key)
                return {"recorded": False, "duplicate": True, "key": key,
                        "reason": "idempotency_conflict",
                        "live_effect": "none"}
            return {"recorded": False, "duplicate": True, "key": key,
                    "state": existing.state, "live_effect": "none"}
        self.orders[key] = LedgerOrder(
            key=key, account_id=self.account_id, strategy_id=strategy_id,
            symbol=symbol, side=side, quantity=float(quantity),
            manual=manual, history=["intended"])
        return {"recorded": True, "duplicate": False, "key": key,
                "state": "intended", "live_effect": "none"}

    def apply_event(self, *, event_id: str, key: str, state: str,
                    filled_quantity: Optional[float] = None,
                    venue_order_id: Optional[str] = None,
                    fee: Optional[float] = None) -> Dict[str, Any]:
        """Apply a venue event idempotently; illegal moves are named breaks."""
        payload = json.dumps(
            [key, state, filled_quantity, venue_order_id, fee],
            sort_keys=True)
        digest = hashlib.sha256(payload.encode()).hexdigest()
        seen = self._seen_events.get(event_id)
        if seen is not None:
            if seen != digest:
                self._break("event_id_conflict", event_id=event_id)
                return {"applied": False, "duplicate": True,
                        "reason": "event_id_conflict", "live_effect": "none"}
            return {"applied": False, "duplicate": True,
                    "live_effect": "none"}
        order = self.orders.get(key)
        if order is None:
            self._break("event_for_unknown_order", key=key)
            return {"applied": False, "duplicate": False,
                    "reason": "event_for_unknown_order",
                    "live_effect": "none"}
        if state not in _TRANSITIONS.get(order.state, frozenset()):
            self._break("illegal_state_transition", key=key,
                        **{"from": order.state, "to": state})
            return {"applied": False, "duplicate": False,
                    "reason": "illegal_state_transition",
                    "live_effect": "none"}
        self._seen_events[event_id] = digest
        order.state = state
        order.history.append(state)
        if filled_quantity is not None:
            order.filled_quantity = max(order.filled_quantity,
                                        float(filled_quantity))
        if venue_order_id is not None:
            order.venue_order_id = venue_order_id
        if fee is not None:
            order.fees += float(fee)
        return {"applied": True, "duplicate": False, "state": state,
                "live_effect": "none"}

    # -- derived views ----------------------------------------------------
    def positions_by_strategy(self) -> Dict[str, Dict[str, float]]:
        """Net filled quantity per strategy/symbol; manual kept separate."""
        out: Dict[str, Dict[str, float]] = {}
        for o in self.orders.values():
            if o.filled_quantity <= 0:
                continue
            signed = o.filled_quantity if o.side == "buy" \
                else -o.filled_quantity
            bucket = "manual" if o.manual else o.strategy_id
            out.setdefault(bucket, {})[o.symbol] = round(
                out.setdefault(bucket, {}).get(o.symbol, 0.0) + signed, 10)
        return out

    def unknown_orders(self) -> List[str]:
        return [k for k, o in self.orders.items() if o.state == "unknown"]

    def fingerprint(self) -> str:
        """Deterministic replay fingerprint of the whole account book."""
        blob = json.dumps(
            [self.orders[k].as_dict() for k in sorted(self.orders)],
            sort_keys=True).encode()
        return hashlib.sha256(blob).hexdigest()

    # -- reconciliation ---------------------------------------------------
    def reconcile(self, venue_orders: Iterable[Dict[str, Any]]
                  ) -> Dict[str, Any]:
        """Compare against normalized venue records; name every break.

        Venue record: {venue_order_id, symbol, side, filled_quantity, state}.
        A ledger order the venue never saw, a venue order the ledger never
        intended, or a filled-quantity mismatch is a break -- reported,
        never merged away.
        """
        venue = {str(v["venue_order_id"]): v for v in venue_orders}
        found: List[Dict[str, Any]] = []
        for o in self.orders.values():
            if o.state in ("intended", "rejected", "cancelled", "expired"):
                continue
            v = venue.get(str(o.venue_order_id)) \
                if o.venue_order_id else None
            if v is None:
                found.append({"break": "ledger_order_missing_at_venue",
                              "key": o.key, "state": o.state})
            elif abs(float(v.get("filled_quantity", 0.0))
                     - o.filled_quantity) > 1e-9:
                found.append({"break": "filled_quantity_mismatch",
                              "key": o.key,
                              "ledger": o.filled_quantity,
                              "venue": float(v["filled_quantity"])})
        known = {str(o.venue_order_id) for o in self.orders.values()
                 if o.venue_order_id}
        for vid, v in venue.items():
            if vid not in known and float(v.get("filled_quantity", 0)) > 0:
                found.append({"break": "venue_fill_without_intent",
                              "venue_order_id": vid,
                              "symbol": v.get("symbol")})
        for b in found:
            self._break(b["break"], **{k: v for k, v in b.items()
                                       if k != "break"})
        return {
            "account_id": self.account_id,
            "reconciled": not found,
            "breaks": found,
            "unknown_orders": self.unknown_orders(),
            "would_block_new_risk": bool(found) or bool(self.unknown_orders()),
            "allowed": True,  # shadow: measurement only
            "live_effect": "none",
        }

    def new_risk_verdict(self, action: str = "open") -> Dict[str, Any]:
        """Shadow verdict: a break/unknown would block new risk only."""
        blockers = [b["break"] for b in self.breaks]
        if self.unknown_orders():
            blockers.append("unknown_order_state")
        would_block = bool(blockers) and action not in _RISK_REDUCING
        return {
            "account_id": self.account_id, "action": action,
            "would_block": would_block, "reasons": sorted(set(blockers)),
            "allowed": True, "mode": "shadow", "live_effect": "none",
        }

    def _break(self, name: str, **detail: Any) -> None:
        self.breaks.append({"break": name, **detail})
