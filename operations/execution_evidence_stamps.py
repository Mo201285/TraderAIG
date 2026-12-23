"""Executor evidence stamps: decision quote, submit, ack.

Measurement only, behind TRADERAIG_EXECUTION_TELEMETRY (default
off). Stamps are recorded by an executor at the moment each fact
is known; they are never reconstructed after the fact. This
module submits nothing, sizes nothing and changes no risk:
``live_effect`` is always ``"none"``. No executor calls it yet;
wiring a caller, merging, deploying and activating the flag are
separate governance decisions.

Identity is verified across stamps before measurement: account,
venue, order, symbol and side must agree, chronology
quote <= decision <= submit <= ack is enforced, and a mismatch
is refused by name, never merged.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from operations.execution_telemetry_wiring import (
    TelemetryError, _iso, _num, _ts, telemetry_enabled_by_env)

__all__ = [
    "ack_stamp", "decision_stamp", "stamp_bundle", "submit_stamp",
]

_SIDE = {"buy": "buy", "long": "buy", "sell": "sell", "short": "sell"}


def _gate(enabled: Optional[bool]) -> None:
    if enabled is None:
        enabled = telemetry_enabled_by_env()
    if not enabled:
        raise TelemetryError(
            "execution_telemetry_disabled",
            "evidence stamps are behind a flag and not activated")


def _identity(account_id: Any, venue: Any, order_id: Any,
              symbol: Any, side: Any,
              candidate_id: Any = "") -> Dict[str, str]:
    ident = {
        "account_id": str(account_id or "").strip(),
        "venue": str(venue or "").strip(),
        "order_id": str(order_id or "").strip(),
        "candidate_id": str(candidate_id or "").strip(),
        "symbol": str(symbol or "").strip(),
        "side": _SIDE.get(str(side or "").strip().lower(), ""),
    }
    if not all(ident[field] for field in
               ("account_id", "venue", "order_id", "symbol", "side")):
        raise TelemetryError(
            "stamp_identity_required",
            "a stamp needs account_id, venue, order_id, symbol, side")
    return ident


def decision_stamp(*, account_id: Any, venue: Any, order_id: Any,
                   symbol: Any, side: Any, candidate_id: Any = "",
                   bid: Any, ask: Any,
                   quote_time: Any, decision_time: Any,
                   tick_time: Any = None, tick_time_msc: Any = None,
                   quote_clock_source: Any = "venue_server_raw",
                   decision_clock_source: Any = "host_utc",
                   strategy_id: Any = "", risk_distance: Any = None,
                   enabled: Optional[bool] = None) -> Dict[str, Any]:
    """Decision moment with the bid/ask known at that moment.

    ``quote_time``/``decision_time`` are host-clock stamps;
    ``tick_time`` is the venue tick's own raw server epoch, kept
    beside them with its clock source. Without it the quote's age
    and the server offset are unmeasurable after the fact -- the
    gap the 2026-12-23 clock audit named. A missing tick_time is
    stored as None and named unmeasurable downstream, never
    backfilled from the host clock."""
    _gate(enabled)
    ident = _identity(account_id, venue, order_id, symbol, side,
                      candidate_id)
    bid_n, ask_n = _num(bid), _num(ask)
    quote_t, decision_t = _ts(quote_time), _ts(decision_time)
    if bid_n is None or ask_n is None or bid_n <= 0 or ask_n < bid_n \
            or quote_t is None or decision_t is None:
        raise TelemetryError(
            "stamp_decision_unmeasurable",
            "decision stamp needs bid<=ask and tz-aware times")
    if quote_t > decision_t:
        raise TelemetryError(
            "stamp_quote_after_decision",
            "a quote known after the decision is lookahead")
    risk = _num(risk_distance)
    if risk_distance is not None and (risk is None or risk <= 0):
        raise TelemetryError(
            "stamp_risk_distance_unmeasurable",
            "declared risk distance must be positive")
    tick_raw = _num(tick_time)
    tick_msc = _num(tick_time_msc)
    return {
        "kind": "decision", **ident,
        "strategy_id": str(strategy_id or ""),
        "decision_time": _iso(decision_t),
        "decision_clock_source": str(decision_clock_source or "host_utc"),
        "quote": {"bid": bid_n, "ask": ask_n,
                  "quote_time": _iso(quote_t),
                  "tick_time_raw": tick_raw,
                  "tick_time_msc_raw": tick_msc,
                  "clock_source": str(
                      quote_clock_source or "venue_server_raw")},
        "risk_distance": risk,
        "live_effect": "none",
    }


def submit_stamp(*, account_id: Any, venue: Any, order_id: Any,
                 symbol: Any, side: Any, candidate_id: Any = "",
                 submit_time: Any,
                 enabled: Optional[bool] = None) -> Dict[str, Any]:
    _gate(enabled)
    ident = _identity(account_id, venue, order_id, symbol, side,
                      candidate_id)
    submit_t = _ts(submit_time)
    if submit_t is None:
        raise TelemetryError("stamp_submit_time_required",
                             "submit_time must be tz-aware")
    return {"kind": "submit", **ident,
            "submit_time": _iso(submit_t),
            "clock_source": "host_utc", "live_effect": "none"}


def ack_stamp(*, account_id: Any, venue: Any, order_id: Any,
              symbol: Any, side: Any, candidate_id: Any = "",
              ack_time: Any,
              venue_order_ref: Any = "",
              enabled: Optional[bool] = None) -> Dict[str, Any]:
    _gate(enabled)
    ident = _identity(account_id, venue, order_id, symbol, side,
                      candidate_id)
    ack_t = _ts(ack_time)
    if ack_t is None:
        raise TelemetryError("stamp_ack_time_required",
                             "ack_time must be tz-aware")
    return {"kind": "ack", **ident, "ack_time": _iso(ack_t),
            "clock_source": "host_utc",
            "venue_order_ref": str(venue_order_ref or "").strip(),
            "live_effect": "none"}


def stamp_bundle(decision: Optional[Dict[str, Any]] = None,
                 submit: Optional[Dict[str, Any]] = None,
                 ack: Optional[Dict[str, Any]] = None,
                 *, enabled: Optional[bool] = None) -> Dict[str, Any]:
    """Validate stamps together -> kwargs for attempt_from_truth_chain.

    Absent stamps stay absent (their metrics remain named
    unmeasurable); present stamps must share one identity and
    obey quote <= decision <= submit <= ack.
    """
    _gate(enabled)
    stamps = [s for s in (decision, submit, ack) if s]
    if not stamps:
        raise TelemetryError("stamp_bundle_empty",
                             "at least one stamp is required")
    kinds = [s.get("kind") for s in stamps]
    if kinds != sorted(kinds, key=("decision", "submit", "ack").index) \
            or len(set(kinds)) != len(kinds):
        raise TelemetryError("stamp_bundle_kind_mismatch",
                             "one stamp per kind, in order")
    first = stamps[0]
    for stamp in stamps[1:]:
        for field in ("account_id", "venue", "order_id",
                      "candidate_id", "symbol", "side"):
            if stamp.get(field) != first.get(field):
                raise TelemetryError(
                    "stamp_identity_mismatch:%s" % field,
                    "stamps belong to different attempts; never merged")
    decision_t = _ts(decision.get("decision_time")) if decision else None
    submit_t = _ts(submit.get("submit_time")) if submit else None
    ack_t = _ts(ack.get("ack_time")) if ack else None
    if decision_t and submit_t and submit_t < decision_t:
        raise TelemetryError("stamp_submit_before_decision",
                             "chronology violation is refused")
    if submit_t and ack_t and ack_t < submit_t:
        raise TelemetryError("stamp_ack_before_submit",
                             "chronology violation is refused")
    if decision_t and ack_t and ack_t < decision_t:
        raise TelemetryError("stamp_ack_before_decision",
                             "chronology violation is refused")
    return {
        "account_id": first.get("account_id", ""),
        "venue": first.get("venue", ""),
        "order_id": first.get("order_id", ""),
        "candidate_id": first.get("candidate_id", ""),
        "symbol": first.get("symbol", ""),
        "side": first.get("side", ""),
        "decision_quote": decision.get("quote") if decision else None,
        "decision_time": decision.get("decision_time")
        if decision else None,
        "decision_clock_source": decision.get(
            "decision_clock_source", "host_utc") if decision else None,
        "ack_time": ack.get("ack_time") if ack else None,
        "risk_distance": decision.get("risk_distance")
        if decision else None,
        "submit_time": submit.get("submit_time") if submit else None,
        "venue_order_ref": ack.get("venue_order_ref") if ack else "",
        "live_effect": "none",
    }
