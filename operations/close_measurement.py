"""P2 close measurement + rejection-reason capture (measurement only).

Approved by Mohamed 2026-12-24 (build only; merge/publish separate
decisions). Design: execution-quality measurement §8.1-8.2 and the
P1 close-measurement audit §1 (three prices, classes never pooled,
adverse-positive sign, original sealed R denominator).

Three prices per exit deal:

* (a) the sealed trigger -- original SL/TP as sent at entry, every
  modification event after it, and the final governing trigger;
* (b) the market price at the trigger, correct side of the book
  (closing a long sells at bid, closing a short buys at ask). A
  venue-side SL/TP fires inside the broker, so the exact trigger
  tick is unobservable from this side: (b) is the FIRST OBSERVED
  tick crossing the trigger on our polling path, stored under that
  exact name (``first_observed_crossing``) with both clocks. It is
  never claimed to be the venue trigger tick. No observed crossing
  means (b) is NULL and named unmeasurable -- never reconstructed
  from candles and never filled from the fill price;
* (c) the actual fill price from deals.

Decomposition, adverse-positive (positive = worse than the
reference for the position): ``gap`` = (b) vs final (a) is market
movement through the trigger; ``slippage`` = (c) vs (b) is
execution after the observed crossing; ``total`` = (c) vs final
(a). ``gap + slippage == total`` whenever all three prices exist.
Each component is reported in price, bps (denominator: final
trigger price) and R (denominator: the ORIGINAL sealed risk
distance, never the distance after a stop move). A missing input
makes that component named-unmeasurable while the others still
report; a computed zero from observed inputs is a measured zero
and is labelled as such -- assumed zero does not exist here.

Close classes are kept separate and never pooled: ``server_sl``,
``server_tp``, ``manager_expert`` (measured as a reverse entry:
decision arrival price is (b), the manager's sealed condition
price such as tp2 is (a) when known), ``manual_client`` /
``manual_mobile`` / ``manual_web`` (excluded from engine
measurement by name, counted only, never touched or reattributed),
venue classes ``venue_rollover`` / ``venue_so`` (exceptional) /
``venue_vmargin`` / ``venue_split``, and ``unknown_reason`` which
stays in the denominator. The raw ENUM_DEAL_REASON code travels
beside its corrected name on every record (2026-12-23 fix).

Rejection capture stores, per refused attempt: the MT5 retcode
raw and named (unknown codes preserved as ``unknown_<n>``), the
broker comment, and the sealed request snapshot. Four refusal
classes are distinguished and never merged: ``venue_rejection``
(the broker answered and refused), ``governor_veto`` (internal
governance/risk said no before any send), ``pre_send_validation``
(local validation refused before a request could be built) and
``transport_unreachable`` (nothing reached a venue). This module
captures reason + sealed intent ONLY: lost-opportunity
counterfactual outcomes are NOT computed here -- they require a
separately sealed uniform-horizon protocol, and inventing the
outcome of a trade that never happened would be fabrication.

Storage is three NEW tables only (``close_measurements``,
``order_rejection_records``, ``position_trigger_states`` in
``persistence.models_trades``), payload-JSON shaped like the
execution-telemetry pending queue. No existing table gains a
column, so publish needs no ALTER before restart:
``ensure_schema``'s ``create_all`` creates the new tables on
PostgreSQL and SQLite alike, and the non-SQLite drift assert only
checks columns of tables that already exist. No backfill, no
relabelling: a close-measurement row is created ONLY when a
``position_trigger_states`` row already exists for the deal's
(account, venue position) -- i.e. the position was sealed at
entry, first-observed open under P2, or manager-stamped before
its close. A historical exit deal first synced long after its
fill (pre-P2 history, a newly linked account's past, a late
sync) has no trigger state and is skipped by name
(``close_measurement_skipped_no_trigger_state_observed_under_p2``),
never recorded retroactively. A position observed open before a
worker shutdown keeps its persisted trigger state, so a close
that fills during downtime still records at restart sync; a
position opened and closed entirely while the worker was down,
never observed under P2, is skipped by the same named gate --
it has no sealed trigger, crossing or arrival stamp, so it is
unmeasurable by construction, consistent with no-backfill.
Manual closes are exclusion-counted only when their position was
observed under P2; historical manual first-sync deals are
skipped by the gate like any other, never decomposed or
reattributed either way.

Activation deviation, documented 2026-12-24: the first P2
activation (measurement boundary 2026-12-24T01:00:38.668Z =
03:00:38.668 EET) ran WITHOUT this gate, and worker-startup
deal sync created 662 retroactive rows for pre-P2 closes
(fill from 2026-12-16 to before the boundary), all components
named unmeasurable, no invented prices. Mohamed decided
2026-12-24 to KEEP those 662 rows documented as
retroactive-unmeasurable; deletion is a separate decision.
Binding sample condition for every read/statistic over
``close_measurements``: payload ``prices.fill_at`` >=
1798074038.668 (the boundary epoch; approved wording
``fill_at >= 2026-12-24 03:00:38 EET``). ``fill_at`` is epoch
seconds inside the payload JSON, not a column: the adapter
stores ``deal.time - measured_offset`` with
``fill_clock_source="venue_server_converted_utc"`` when the
venue offset was measured, so the epoch comparison above is
against UTC; when the offset was unmeasurable the stored value
is raw venue epoch named
``venue_server_raw_offset_unmeasurable`` and is NOT comparable
to the UTC boundary -- such rows stay out of any
boundary-filtered sample unless their offset is established.
An unfiltered denominator is contaminated by the 662 known
retroactive rows. Capture is gated by the existing
``TRADERAIG_EXECUTION_TELEMETRY`` flag (same measurement master
switch as entry telemetry; no new flag), every hook is read-only
and best-effort: a measurement failure logs a named error and can
never raise into an order, close or risk path. Records are
per-account and never combined. ``live_effect`` is always
``"none"``. Nothing here submits, cancels, sizes, modifies,
promotes, clears, consents or changes risk.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import time
import uuid
from typing import Any, Dict, List, Optional

from core.logging import get_logger

log = get_logger("operations.close_measurement")

__all__ = [
    "CLOSE_CLASSES",
    "REJECTION_CLASSES",
    "retcode_name",
    "classify_close_class",
    "first_observed_crossing",
    "decompose_close",
    "build_close_measurement",
    "build_rejection_record",
    "record_close_measurement",
    "record_order_rejection",
    "upsert_trigger_state",
    "load_trigger_state",
    "measurement_enabled",
    "record_close_measurement_best_effort",
    "record_order_rejection_best_effort",
    "upsert_trigger_state_best_effort",
    "load_trigger_state_best_effort",
]

# MT5 TRADE_RETCODE_* (MetaTrader5 API enumeration). The raw code
# is always stored; this map only names it. An unlisted code is
# preserved as unknown_<n>, never dropped or guessed.
RETCODE_NAMES = {
    10004: "requote",
    10006: "request_rejected",
    10007: "request_canceled_by_trader",
    10008: "order_placed",
    10009: "request_completed",
    10010: "request_completed_partial",
    10011: "request_processing_error",
    10012: "request_canceled_timeout",
    10013: "invalid_request",
    10014: "invalid_volume",
    10015: "invalid_price",
    10016: "invalid_stops",
    10017: "trade_disabled",
    10018: "market_closed",
    10019: "not_enough_money",
    10020: "price_changed",
    10021: "no_quotes",
    10022: "invalid_order_filling_type",
    10023: "no_connection",
    10024: "only_real_accounts",
    10025: "too_many_requests",
    10026: "auto_trading_disabled_by_server",
    10027: "auto_trading_disabled_by_client",
    10028: "request_locked",
    10029: "order_or_position_frozen",
    10030: "invalid_order_filling_type_unsupported",
    10031: "no_connection_trade_server",
    10032: "only_real_accounts_allowed",
    10033: "pending_orders_limit_reached",
    10034: "volume_limit_reached",
    10035: "invalid_or_prohibited_order_type",
    10036: "position_already_closed",
    10038: "close_volume_exceeds_position",
    10039: "close_order_already_exists",
    10040: "hedging_prohibited",
    10041: "prohibited_by_fifo_rule",
}

CLOSE_CLASSES = (
    "server_sl", "server_tp", "manager_expert",
    "manual_client", "manual_mobile", "manual_web",
    "venue_rollover", "venue_so", "venue_vmargin", "venue_split",
    "unknown_reason",
)

REJECTION_CLASSES = (
    "venue_rejection", "governor_veto",
    "pre_send_validation", "transport_unreachable",
)

_MANUAL_CLASSES = ("manual_client", "manual_mobile", "manual_web")

# Correct ENUM_DEAL_REASON vocabulary -> close class. Raw code is
# authoritative; the name is only a fallback for a caller that has
# a corrected label but no code (never a legacy inverted label --
# callers pass deal_close_reason()/raw from management_proof).
_CLASS_BY_RAW = {
    0: "manual_client",
    1: "manual_mobile",
    2: "manual_web",
    3: "manager_expert",
    4: "server_sl",
    5: "server_tp",
    6: "venue_so",
    7: "venue_rollover",
    8: "venue_vmargin",
    9: "venue_split",
}
_CLASS_BY_NAME = {
    "client": "manual_client",
    "mobile": "manual_mobile",
    "web": "manual_web",
    "expert": "manager_expert",
    "sl": "server_sl",
    "tp": "server_tp",
    "so": "venue_so",
    "rollover": "venue_rollover",
    "vmargin": "venue_vmargin",
    "split": "venue_split",
}


def measurement_enabled(enabled: Optional[bool] = None) -> bool:
    """Same master switch as entry execution telemetry."""
    if enabled is not None:
        return bool(enabled)
    return os.getenv(
        "TRADERAIG_EXECUTION_TELEMETRY", "0").strip().lower() in (
            "1", "true", "yes", "on")


def _num(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _price(value: Any) -> Optional[float]:
    out = _num(value)
    return out if out is not None and out > 0 else None


def _int(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def retcode_name(retcode: Any) -> Optional[str]:
    """Name an MT5 retcode; unknown codes stay unknown_<n>."""
    raw = _int(retcode)
    if raw is None:
        return None
    return RETCODE_NAMES.get(raw, f"unknown_{raw}")


def classify_close_class(close_reason_raw: Any = None,
                         close_reason: Any = None) -> str:
    """Close class from the raw venue code (authoritative).

    A corrected label is accepted only when no raw code exists.
    Anything else -- no code, no label, an unlisted code -- is
    ``unknown_reason`` and stays in the denominator.
    """
    raw = _int(close_reason_raw)
    if raw is not None:
        return _CLASS_BY_RAW.get(raw, "unknown_reason")
    name = str(close_reason or "").strip().lower()
    return _CLASS_BY_NAME.get(name, "unknown_reason")


def first_observed_crossing(*, position_side: str,
                            sl: Any = None, tp: Any = None,
                            bid: Any = None,
                            ask: Any = None) -> Optional[Dict[str, Any]]:
    """First observed tick crossing a sealed trigger, or None.

    Correct side of the book (MT5 convention): a long position's
    SL/TP fire on bid, a short position's on ask. The result is
    named ``first_observed_crossing`` by the caller -- it is the
    first tick OUR polling path saw at/past the trigger, not the
    venue's trigger tick, which is unobservable from this side.
    SL is checked before TP; both cannot be crossed by one tick
    unless the triggers themselves are inverted, in which case
    the stop is the conservative reading and the record says so.
    """
    side = str(position_side or "").strip().lower()
    bid_v, ask_v = _price(bid), _price(ask)
    sl_v, tp_v = _price(sl), _price(tp)
    if side == "long" and bid_v is not None:
        if sl_v is not None and bid_v <= sl_v:
            return {"trigger_kind": "sl", "trigger_price": sl_v,
                    "market_price": bid_v, "market_side": "bid",
                    "bid": bid_v, "ask": ask_v}
        if tp_v is not None and bid_v >= tp_v:
            return {"trigger_kind": "tp", "trigger_price": tp_v,
                    "market_price": bid_v, "market_side": "bid",
                    "bid": bid_v, "ask": ask_v}
    if side == "short" and ask_v is not None:
        if sl_v is not None and ask_v >= sl_v:
            return {"trigger_kind": "sl", "trigger_price": sl_v,
                    "market_price": ask_v, "market_side": "ask",
                    "bid": bid_v, "ask": ask_v}
        if tp_v is not None and ask_v <= tp_v:
            return {"trigger_kind": "tp", "trigger_price": tp_v,
                    "market_price": ask_v, "market_side": "ask",
                    "bid": bid_v, "ask": ask_v}
    return None


def _adverse(position_side: str, reference: float,
             observed: float) -> float:
    """Adverse-positive distance of observed vs reference.

    Long: a lower observed price is worse -> reference - observed.
    Short: a higher observed price is worse -> observed - reference.
    Unified for SL and TP: a TP fill beyond the target is negative
    (favourable), an SL fill beyond the stop is positive.
    """
    if position_side == "long":
        return reference - observed
    return observed - reference


def _component(position_side: str, reference: Optional[float],
               observed: Optional[float], *,
               reference_name: str, observed_name: str,
               bps_denominator: Optional[float],
               risk_distance: Optional[float]) -> Dict[str, Any]:
    if reference is None or observed is None:
        missing = (reference_name if reference is None
                   else observed_name)
        return {"price": None, "bps": None, "r": None,
                "status": f"unmeasurable:{missing}"}
    value = _adverse(position_side, reference, observed)
    out: Dict[str, Any] = {
        "price": value,
        "bps": (value / bps_denominator * 10000.0
                if bps_denominator else None),
        "r": (value / risk_distance if risk_distance else None),
        # A zero computed from two observed prices is a measured
        # zero, named as such; it is never an assumed zero.
        "status": "measured_zero" if value == 0.0 else "measured",
    }
    if out["bps"] is None:
        out["bps_status"] = "unmeasurable:bps_denominator"
    if out["r"] is None:
        out["r_status"] = "unmeasurable:risk_distance"
    return out


def decompose_close(*, position_side: str,
                    trigger_final: Any = None,
                    market_price: Any = None,
                    fill_price: Any = None,
                    risk_distance: Any = None,
                    trigger_name: str = "trigger_final",
                    market_name: str = "first_observed_crossing",
                    ) -> Dict[str, Dict[str, Any]]:
    """Gap / slippage / total, adverse-positive, honestly missing.

    gap = market (b) vs final trigger (a); slippage = fill (c)
    vs market (b); total = fill (c) vs final trigger (a). bps
    denominator is the final trigger price; R denominator is the
    original sealed risk distance supplied by the caller.
    """
    side = str(position_side or "").strip().lower()
    if side not in ("long", "short"):
        side = "long"  # sign only; caller validates side upstream
    trigger = _price(trigger_final)
    market = _price(market_price)
    fill = _price(fill_price)
    risk = _num(risk_distance)
    risk = risk if risk is not None and risk > 0 else None
    return {
        "gap": _component(
            side, trigger, market,
            reference_name=trigger_name, observed_name=market_name,
            bps_denominator=trigger, risk_distance=risk),
        "slippage": _component(
            side, market, fill,
            reference_name=market_name, observed_name="fill_price",
            bps_denominator=trigger, risk_distance=risk),
        "total": _component(
            side, trigger, fill,
            reference_name=trigger_name, observed_name="fill_price",
            bps_denominator=trigger, risk_distance=risk),
    }


def build_close_measurement(
        *, account_id: str, venue: str = "mt5", symbol: str = "",
        venue_deal_ref: str = "", venue_position_ref: str = "",
        venue_order_ref: str = "", position_side: str = "",
        close_reason_raw: Any = None, close_reason: Any = None,
        trigger_original: Any = None, trigger_final: Any = None,
        trigger_original_at: Any = None,
        trigger_original_clock_source: str = "",
        trigger_final_at: Any = None,
        trigger_final_clock_source: str = "",
        modifications: Optional[List[Dict[str, Any]]] = None,
        crossing: Optional[Dict[str, Any]] = None,
        manager_decision: Optional[Dict[str, Any]] = None,
        fill_price: Any = None, fill_at: Any = None,
        fill_clock_source: str = "", venue_time_raw: Any = None,
        qty: Any = None, fee: Any = None, swap: Any = None,
        risk_distance: Any = None, strategy_id: str = "",
        recorded_at: Optional[float] = None) -> Dict[str, Any]:
    """One close-measurement record (schema 1, live_effect none).

    ``crossing`` is a first_observed_crossing observation (see
    ``first_observed_crossing``) or None. ``manager_decision`` is
    the pre-send decision stamp for a manager close: arrival
    bid/ask, correct-side arrival price, tick/host timestamps with
    clock sources, and the sealed condition price (tp2) when the
    manager had one. Manual closes produce a minimal exclusion
    record -- counted, never decomposed, never reattributed.
    """
    raw = _int(close_reason_raw)
    name = str(close_reason or "").strip().lower() or None
    if name is None and raw is not None:
        from operations.management_proof import deal_close_reason
        name = deal_close_reason(raw)
    close_class = classify_close_class(raw, name)
    side = str(position_side or "").strip().lower()
    base: Dict[str, Any] = {
        "schema": 1,
        "kind": "close-measurement",
        "account_id": str(account_id or ""),
        "venue": str(venue or "mt5"),
        "symbol": str(symbol or ""),
        "venue_deal_ref": str(venue_deal_ref or ""),
        "venue_position_ref": str(venue_position_ref or ""),
        "venue_order_ref": str(venue_order_ref or ""),
        "position_side": side,
        "close_class": close_class,
        "close_reason_raw": raw,
        "close_reason": name,
        "strategy_id": str(strategy_id or ""),
        "recorded_at": (_num(recorded_at)
                        if recorded_at is not None else time.time()),
        "recorded_at_clock_source": "host_utc",
        "live_effect": "none",
    }
    if close_class in _MANUAL_CLASSES:
        # Counted for exclusion proof only. No prices, no
        # decomposition: a manual close is the owner's, and this
        # record must not become a measurement of it.
        base.update({
            "excluded_from_engine_measurement": True,
            "exclusion_reason": "manual_close_owner_action",
            "prices": None, "components": None,
            "unmeasurable": ["manual_excluded_from_engine_measurement"],
        })
        return base

    trigger_orig = _price(trigger_original)
    trigger_fin = _price(trigger_final)
    fill = _price(fill_price)
    market: Optional[float] = None
    market_block: Optional[Dict[str, Any]] = None
    trigger_name = "trigger_final"
    market_name = "first_observed_crossing"
    unmeasurable: List[str] = []

    if close_class in ("server_sl", "server_tp"):
        want = "sl" if close_class == "server_sl" else "tp"
        crossing_trigger = _price(
            (crossing or {}).get("trigger_price"))
        if (crossing and crossing.get("trigger_kind") == want
                and trigger_fin is not None
                and crossing_trigger is not None
                and abs(crossing_trigger - trigger_fin)
                > max(1e-9, abs(trigger_fin) * 1e-9)):
            # The trigger moved after the observed crossing; that
            # tick crossed a trigger that no longer governed the
            # close, so it is not (b) for this deal.
            unmeasurable.append(
                "first_observed_crossing_stale_trigger_moved")
            crossing = None
        if crossing and crossing.get("trigger_kind") == want:
            if trigger_fin is None:
                # The crossing observation itself carries the
                # governing trigger price it crossed.
                trigger_fin = crossing_trigger
            market = _price(crossing.get("market_price"))
            market_block = {
                "basis": "first_observed_crossing",
                "note": ("first tick our polling path observed "
                         "at/past the trigger; the venue trigger "
                         "tick itself is unobservable from here"),
                "trigger_kind": want,
                "market_price": market,
                "market_side": crossing.get("market_side"),
                "bid": _price(crossing.get("bid")),
                "ask": _price(crossing.get("ask")),
                "tick_time_raw": _num(crossing.get("tick_time_raw")),
                "tick_clock_source": crossing.get(
                    "tick_clock_source", "venue_server_raw"),
                "observed_at": _num(crossing.get("observed_at")),
                "observed_at_clock_source": crossing.get(
                    "observed_at_clock_source", "host_utc"),
                "observation_source": crossing.get(
                    "observation_source", ""),
            }
        elif crossing:
            unmeasurable.append(
                "first_observed_crossing_trigger_kind_mismatch")
        else:
            unmeasurable.append("first_observed_crossing_unmeasurable")
    elif close_class == "manager_expert":
        # Reverse-entry measurement: (a) is the manager's sealed
        # condition price (tp2) when known, (b) is the decision
        # arrival price on the correct side. gap = decision delay
        # (arrival vs condition), slippage = fill vs arrival.
        trigger_name = "manager_condition_price"
        market_name = "manager_decision_arrival"
        decision = manager_decision or {}
        if trigger_fin is None:
            trigger_fin = _price(decision.get("condition_price"))
        if trigger_orig is None:
            trigger_orig = trigger_fin
        market = _price(decision.get("arrival_price"))
        if market is not None:
            market_block = {
                "basis": "manager_decision_arrival",
                "note": ("arrival quote stamped before the close "
                         "request was sent"),
                "market_price": market,
                "market_side": decision.get("arrival_side"),
                "bid": _price(decision.get("bid")),
                "ask": _price(decision.get("ask")),
                "tick_time_raw": _num(decision.get("tick_time_raw")),
                "tick_clock_source": decision.get(
                    "tick_clock_source", "venue_server_raw"),
                "observed_at": _num(decision.get("decision_at")),
                "observed_at_clock_source": decision.get(
                    "decision_clock_source", "host_utc"),
                "observation_source": decision.get(
                    "observation_source", "manager_close_decision"),
                "condition_price": _price(
                    decision.get("condition_price")),
                "condition_source": (
                    decision.get("condition_source") or None),
                "tp2_price": _price(
                    decision.get("tp2_price")
                    if decision.get("tp2_price") is not None
                    else decision.get("condition_price")),
                "tp2_source": (
                    decision.get("tp2_source")
                    or decision.get("condition_source") or None),
                "requested_qty": _num(decision.get("requested_qty")),
            }
        else:
            unmeasurable.append("manager_decision_arrival_unmeasurable")
        if trigger_fin is None:
            unmeasurable.append("manager_condition_price_unmeasurable")
    else:
        # venue_rollover / venue_so / venue_vmargin / venue_split /
        # unknown_reason: no sealed trigger governs the close, so
        # no decomposition is claimed. The record stays in the
        # denominator with its class and fill.
        unmeasurable.append(
            "venue_close_no_sealed_trigger"
            if close_class != "unknown_reason"
            else "unknown_close_reason")

    components = None
    if close_class in ("server_sl", "server_tp", "manager_expert"):
        components = decompose_close(
            position_side=side, trigger_final=trigger_fin,
            market_price=market, fill_price=fill,
            risk_distance=risk_distance,
            trigger_name=trigger_name, market_name=market_name)
        for comp_name, comp in components.items():
            status = str(comp.get("status") or "")
            if status.startswith("unmeasurable:"):
                named = status.split(":", 1)[1]
                if named not in unmeasurable:
                    unmeasurable.append(named)
            for key in ("bps_status", "r_status"):
                extra = str(comp.get(key) or "")
                if extra.startswith("unmeasurable:"):
                    named = extra.split(":", 1)[1]
                    if named not in unmeasurable:
                        unmeasurable.append(named)
    if fill is None and "fill_price" not in unmeasurable:
        unmeasurable.append("fill_price")

    base.update({
        "excluded_from_engine_measurement": False,
        "exceptional": close_class == "venue_so",
        "prices": {
            "trigger_original": trigger_orig,
            "trigger_original_at": _num(trigger_original_at),
            "trigger_original_clock_source":
                trigger_original_clock_source or None,
            "trigger_final": trigger_fin,
            "trigger_final_at": _num(trigger_final_at),
            "trigger_final_clock_source":
                trigger_final_clock_source or None,
            "market_at_trigger": market_block,
            "fill_price": fill,
            "fill_at": _num(fill_at),
            "fill_clock_source": fill_clock_source or None,
            "venue_time_raw": _num(venue_time_raw),
        },
        "modifications": list(modifications or []),
        "risk_distance_original": (
            _num(risk_distance)
            if _num(risk_distance) and _num(risk_distance) > 0
            else None),
        "qty": _num(qty), "fee": _num(fee), "swap": _num(swap),
        "components": components,
        "unmeasurable": unmeasurable,
    })
    return base


def build_rejection_record(
        *, account_id: str, rejection_class: str, venue: str = "mt5",
        action: str = "entry", symbol: str = "", side: str = "",
        volume: Any = None, requested_price: Any = None,
        deviation: Any = None, filling_mode: Any = None,
        sealed_stop: Any = None, sealed_target: Any = None,
        retcode: Any = None, broker_comment: str = "",
        reason_code: str = "", reason: str = "",
        decision_at: Any = None, decision_clock_source: str = "host_utc",
        arrival_bid: Any = None, arrival_ask: Any = None,
        arrival_tick_time_raw: Any = None,
        pre_modify_sl: Any = None, pre_modify_tp: Any = None,
        pre_modify_source: str = "",
        candidate_id: str = "", strategy_id: str = "",
        order_id: str = "", venue_position_ref: str = "",
        attempt_id: str = "",
        recorded_at: Optional[float] = None) -> Dict[str, Any]:
    """One refused-attempt record (schema 1, live_effect none).

    Reason + sealed intent only. ``counterfactual_status`` names
    the boundary: no lost-opportunity outcome is computed until a
    uniform-horizon protocol is sealed separately (sealed
    2026-12-24; computation is a separate step).

    Modify attempts additionally carry the protection that was in
    force BEFORE the refused change (``pre_modify_sl`` /
    ``pre_modify_tp`` + source) beside the intended sealed values,
    plus an explicit arrival capture status: absent tick stays
    null named ``unmeasurable:no_arrival_tick``, never
    candle-substituted. Non-modify records keep their exact
    previous shape.
    """
    cls = str(rejection_class or "").strip().lower()
    if cls not in REJECTION_CLASSES:
        cls = "transport_unreachable"
    raw_retcode = _int(retcode)
    is_modify = str(action or "").strip().lower() == "modify"
    request_snapshot = {
        "symbol": str(symbol or ""),
        "side": str(side or ""),
        "volume": _num(volume),
        "requested_price": _price(requested_price),
        "deviation": _num(deviation),
        "filling_mode": _int(filling_mode),
        "sealed_stop": _price(sealed_stop),
        "sealed_target": _price(sealed_target),
        "venue_position_ref": str(venue_position_ref or ""),
    }
    if is_modify:
        request_snapshot["pre_modify_sl"] = _price(pre_modify_sl)
        request_snapshot["pre_modify_tp"] = _price(pre_modify_tp)
        request_snapshot["pre_modify_source"] = (
            str(pre_modify_source or "") or None)
    arrival = {
        "bid": _price(arrival_bid),
        "ask": _price(arrival_ask),
        "tick_time_raw": _num(arrival_tick_time_raw),
        "tick_clock_source": "venue_server_raw",
    }
    if is_modify:
        arrival["capture_status"] = (
            "reported"
            if arrival["bid"] is not None
            and arrival["ask"] is not None
            else "unmeasurable:no_arrival_tick")
    return {
        "schema": 1,
        "kind": "order-rejection",
        "attempt_id": str(attempt_id or uuid.uuid4().hex),
        "account_id": str(account_id or ""),
        "venue": str(venue or "mt5"),
        "action": str(action or "entry"),
        "rejection_class": cls,
        "retcode_raw": raw_retcode,
        "retcode_name": retcode_name(raw_retcode),
        "retcode_status": ("reported" if raw_retcode is not None
                           else "unmeasurable:no_venue_answer"),
        "broker_comment": str(broker_comment or "")[:512],
        "reason_code": str(reason_code or ""),
        "reason": str(reason or "")[:512],
        "request_snapshot": request_snapshot,
        "decision_at": _num(decision_at),
        "decision_clock_source": decision_clock_source or "host_utc",
        "arrival": arrival,
        "candidate_id": str(candidate_id or ""),
        "strategy_id": str(strategy_id or ""),
        "order_id": str(order_id or ""),
        "counterfactual_status": (
            "not_computed_requires_sealed_uniform_horizon_protocol"),
        "recorded_at": (_num(recorded_at)
                        if recorded_at is not None else time.time()),
        "recorded_at_clock_source": "host_utc",
        "live_effect": "none",
    }


# ------------------------------------------------------------------
# Storage: three new tables, payload-JSON, idempotent, per-account.
# ------------------------------------------------------------------

def _canonical(payload: Dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)


def _row_id(*parts: str) -> str:
    return hashlib.sha256(
        "|".join(str(p) for p in parts).encode("utf-8")).hexdigest()


def record_close_measurement(session: Any,
                             payload: Dict[str, Any]) -> Dict[str, Any]:
    """Store one close measurement; first record for a deal stands.

    Activation gate (2026-12-24): a NEW row is created only when
    a ``position_trigger_states`` row exists for the payload's
    (account, venue position) -- the position was sealed at
    entry, first-observed open under P2, or manager-stamped. A
    historical exit deal first synced long after its fill has
    no trigger state and is skipped by name, never backfilled
    (see module docstring for the 662-row activation deviation
    this gate closes). An already-recorded deal still returns
    ``already_recorded_first_stands`` first, so rows that exist
    keep their idempotency semantics unchanged.
    """
    from persistence.models_trades import CloseMeasurementRecord

    account_id = str(payload.get("account_id") or "")
    deal_ref = str(payload.get("venue_deal_ref") or "")
    if not account_id or not deal_ref:
        return {"created": False, "code": "close_measurement_identity_required",
                "live_effect": "none"}
    existing = (
        session.query(CloseMeasurementRecord)
        .filter(CloseMeasurementRecord.account_id == account_id,
                CloseMeasurementRecord.venue_deal_ref == deal_ref)
        .first())
    if existing is not None:
        return {"created": False, "code": "already_recorded_first_stands",
                "live_effect": "none"}
    position_ref = str(payload.get("venue_position_ref") or "")
    if not position_ref or load_trigger_state(
            session, account_id=account_id,
            venue_position_ref=position_ref) is None:
        log.debug(
            "close measurement skipped "
            "code=close_measurement_skipped_no_trigger_state_"
            "observed_under_p2 account=%s deal=%s position=%s",
            account_id, deal_ref, position_ref or "<none>")
        return {
            "created": False,
            "code": ("close_measurement_skipped_no_trigger_state_"
                     "observed_under_p2"),
            "live_effect": "none"}
    session.add(CloseMeasurementRecord(
        record_id=_row_id("close", account_id, deal_ref),
        account_id=account_id,
        venue=str(payload.get("venue") or "mt5"),
        venue_deal_ref=deal_ref,
        venue_position_ref=str(payload.get("venue_position_ref") or ""),
        symbol=str(payload.get("symbol") or ""),
        close_class=str(payload.get("close_class") or "unknown_reason"),
        payload_json=_canonical(payload),
        recorded_at=float(payload.get("recorded_at") or time.time()),
    ))
    session.commit()
    return {"created": True, "code": "recorded", "live_effect": "none"}


def record_order_rejection(session: Any,
                           payload: Dict[str, Any]) -> Dict[str, Any]:
    """Store one refused attempt; attempt_id is the idempotency key."""
    from persistence.models_trades import OrderRejectionRecord

    account_id = str(payload.get("account_id") or "")
    attempt_id = str(payload.get("attempt_id") or "")
    if not account_id or not attempt_id:
        return {"created": False, "code": "rejection_identity_required",
                "live_effect": "none"}
    existing = (
        session.query(OrderRejectionRecord)
        .filter(OrderRejectionRecord.account_id == account_id,
                OrderRejectionRecord.attempt_id == attempt_id)
        .first())
    if existing is not None:
        return {"created": False, "code": "already_recorded_first_stands",
                "live_effect": "none"}
    session.add(OrderRejectionRecord(
        record_id=_row_id("rejection", account_id, attempt_id),
        account_id=account_id,
        attempt_id=attempt_id,
        venue=str(payload.get("venue") or "mt5"),
        symbol=str((payload.get("request_snapshot") or {}).get(
            "symbol") or ""),
        rejection_class=str(payload.get("rejection_class") or ""),
        retcode_raw=_int(payload.get("retcode_raw")),
        payload_json=_canonical(payload),
        recorded_at=float(payload.get("recorded_at") or time.time()),
    ))
    session.commit()
    return {"created": True, "code": "recorded", "live_effect": "none"}


def load_trigger_state(session: Any, *, account_id: str,
                       venue_position_ref: str) -> Optional[Dict[str, Any]]:
    from persistence.models_trades import PositionTriggerStateRecord

    row = (
        session.query(PositionTriggerStateRecord)
        .filter(
            PositionTriggerStateRecord.account_id == str(account_id),
            PositionTriggerStateRecord.venue_position_ref
            == str(venue_position_ref))
        .first())
    if row is None:
        return None
    try:
        return json.loads(row.payload_json or "{}")
    except (TypeError, ValueError):
        return None


def upsert_trigger_state(session: Any, *, account_id: str,
                         venue_position_ref: str,
                         update: Dict[str, Any]) -> Dict[str, Any]:
    """Merge one observation into a position's trigger state.

    The ORIGINAL sealed trigger is write-once: the first state
    that carries ``original_sl``/``original_tp`` with
    ``original_basis="sealed_at_entry"`` fixes them, and no later
    observation rewrites them. A state first seen on sync (worker
    restart, position opened before P2) records
    ``original_basis="first_observed_not_sealed"`` so nobody reads
    a first-observed value as the sealed original. Modification
    events, crossings and manager decisions append; final SL/TP
    track the latest observation. Returns the merged state.
    """
    from persistence.models_trades import PositionTriggerStateRecord

    account_id = str(account_id or "")
    ref = str(venue_position_ref or "")
    if not account_id or not ref:
        return {}
    row = (
        session.query(PositionTriggerStateRecord)
        .filter(
            PositionTriggerStateRecord.account_id == account_id,
            PositionTriggerStateRecord.venue_position_ref == ref)
        .first())
    state: Dict[str, Any] = {}
    if row is not None:
        try:
            state = json.loads(row.payload_json or "{}")
        except (TypeError, ValueError):
            state = {}
    now = time.time()
    if not state:
        state = {
            "schema": 1, "kind": "position-trigger-state",
            "account_id": account_id, "venue_position_ref": ref,
            "venue": "mt5", "symbol": "", "position_side": "",
            "strategy_id": "",
            "original_sl": None, "original_tp": None,
            "original_basis": None, "sealed_at": None,
            "sealed_at_clock_source": None,
            "entry_reference_price": None,
            "risk_distance_original": None,
            "final_sl": None, "final_tp": None,
            "modifications": [], "crossings": [],
            "manager_decisions": [],
            "created_at": now, "updated_at": now,
            "live_effect": "none",
        }
    for key in ("symbol", "position_side", "strategy_id"):
        if update.get(key) and not state.get(key):
            state[key] = str(update[key])
    # Original sealed trigger: write-once, and a sealed basis
    # upgrades a first-observed placeholder only if the position
    # was in fact sealed by us at entry (same process lifetime
    # ordering makes this the entry write, not a rewrite).
    if update.get("original_basis") == "sealed_at_entry" and (
            state.get("original_basis") != "sealed_at_entry"):
        state["original_sl"] = _price(update.get("original_sl"))
        state["original_tp"] = _price(update.get("original_tp"))
        state["original_basis"] = "sealed_at_entry"
        state["sealed_at"] = _num(update.get("sealed_at")) or now
        state["sealed_at_clock_source"] = update.get(
            "sealed_at_clock_source", "host_utc")
        state["entry_reference_price"] = _price(
            update.get("entry_reference_price"))
        risk = _num(update.get("risk_distance_original"))
        state["risk_distance_original"] = (
            risk if risk is not None and risk > 0 else None)
    elif state.get("original_basis") is None and (
            update.get("original_sl") is not None
            or update.get("original_tp") is not None):
        state["original_sl"] = _price(update.get("original_sl"))
        state["original_tp"] = _price(update.get("original_tp"))
        state["original_basis"] = update.get(
            "original_basis", "first_observed_not_sealed")
        state["sealed_at"] = _num(update.get("sealed_at"))
        state["sealed_at_clock_source"] = update.get(
            "sealed_at_clock_source")
    for key in ("final_sl", "final_tp"):
        if key in update:
            state[key] = _price(update.get(key))
    for list_key in ("modifications", "crossings", "manager_decisions"):
        for item in update.get(list_key) or []:
            if not isinstance(item, dict):
                continue
            # Manager decisions are per-decision records: a second
            # partial appends its own stamp (the deal build reads
            # the latest), but re-sealing the IDENTICAL decision
            # (retry/duplicate hook) must not duplicate it.
            if list_key == "manager_decisions" and any(
                    _canonical(existing) == _canonical(item)
                    for existing in state.get(list_key) or []):
                continue
            state.setdefault(list_key, []).append(item)
    state["updated_at"] = now
    payload = _canonical(state)
    if row is None:
        session.add(PositionTriggerStateRecord(
            record_id=_row_id("trigger", account_id, ref),
            account_id=account_id, venue_position_ref=ref,
            venue="mt5", symbol=str(state.get("symbol") or ""),
            payload_json=payload, updated_at=now))
    else:
        row.payload_json = payload
        row.symbol = str(state.get("symbol") or "")
        row.updated_at = now
    session.commit()
    return state


# ------------------------------------------------------------------
# Best-effort wrappers: the only entry points execution hooks use.
# A failure logs a named error and returns a named result; it can
# never raise into an order, close or risk path.
# ------------------------------------------------------------------

def _best_effort(name: str, fn, enabled: Optional[bool]):
    if not measurement_enabled(enabled):
        return {"created": False, "code": "measurement_disabled",
                "live_effect": "none"}
    session = None
    try:
        from persistence.db import make_live_session
        session = make_live_session()
        return fn(session)
    except Exception as exc:  # noqa: BLE001 - measurement only
        log.warning("close measurement %s failed (named, swallowed): %s",
                    name, exc)
        if session is not None:
            try:
                session.rollback()
            except Exception:  # noqa: BLE001
                pass
        return {"created": False,
                "code": f"measurement_write_failed:{name}",
                "live_effect": "none"}
    finally:
        if session is not None:
            try:
                session.close()
            except Exception:  # noqa: BLE001
                pass


def record_close_measurement_best_effort(
        payload: Dict[str, Any], *,
        enabled: Optional[bool] = None) -> Dict[str, Any]:
    return _best_effort(
        "record_close_measurement",
        lambda s: record_close_measurement(s, payload), enabled)


def record_order_rejection_best_effort(
        payload: Dict[str, Any], *,
        enabled: Optional[bool] = None) -> Dict[str, Any]:
    return _best_effort(
        "record_order_rejection",
        lambda s: record_order_rejection(s, payload), enabled)


def upsert_trigger_state_best_effort(
        *, account_id: str, venue_position_ref: str,
        update: Dict[str, Any],
        enabled: Optional[bool] = None) -> Dict[str, Any]:
    result = _best_effort(
        "upsert_trigger_state",
        lambda s: upsert_trigger_state(
            s, account_id=account_id,
            venue_position_ref=venue_position_ref, update=update),
        enabled)
    return result if isinstance(result, dict) else {}


def load_trigger_state_best_effort(
        *, account_id: str, venue_position_ref: str,
        enabled: Optional[bool] = None) -> Optional[Dict[str, Any]]:
    if not measurement_enabled(enabled):
        return None
    result = _best_effort(
        "load_trigger_state",
        lambda s: load_trigger_state(
            s, account_id=account_id,
            venue_position_ref=venue_position_ref),
        enabled)
    return result if isinstance(result, dict) and result else None
