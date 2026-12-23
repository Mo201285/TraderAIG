"""Execution telemetry wiring to the Truth Chain (measurement only).

Design prepared 2026-12-18. This module is the seam between the
durable Truth Chain records (``orders`` + append-only ``deals``) and
the spread / slippage / fill / latency measurement contract proven
in the strategy pipeline. It is deliberately *not* wired into any
executor, route, schedule or surface yet, and it sits behind
``TRADERAIG_EXECUTION_TELEMETRY`` (default off). Activation, a caller
and any surface are separate governance decisions.

Seam map (caller -> transport -> receiver -> stored state -> surface):

* Caller (future, not built): a read-only derivation over one
  account's orders/deals, or an executor-side evidence stamp at
  decision/submit/ack time. Nothing here submits, cancels, sizes,
  promotes, clears, consents or changes risk; ``live_effect`` is
  always ``"none"``.
* Transport: in-process dicts shaped like the durable records. No
  network hop is introduced by this module. If a summary ever
  crosses to the cloud it must use ``sanitized_export`` below:
  account alias + opaque ``account_mirror_key`` hash only, the same
  canonical (venue, login, server) identity the trips mirror proved
  on 2026-12-18. Login/server/account_id/venue refs never cross.
* Receiver: ``attempt_from_truth_chain`` validates identity before
  measuring. Every deal must belong to the same account and venue
  as the order, and to the same venue order ref when both carry
  one; a mismatch is refused by name, never merged (the switched-
  terminal attribution lesson). Totals are per account and are
  never combined across accounts.
* Stored state: none. This module writes nothing; a future store
  would be its own append-only table behind the same flag.
* Surface: none. A future read-only surface must name its source
  and render unmeasurable metrics as named gaps, never zero.

What the Truth Chain holds today, honestly: order intent
(side/qty/limit/stop), submitted/filled timestamps, venue ref,
rejection class/reason on the in-memory order, and append-only
deals (qty/price/fee/executed_at). What it does *not* hold yet:
the decision-time bid/ask quote, a distinct decision timestamp, an
ack timestamp, or per-fill fee currency completeness. Those metrics
are therefore ``unmeasurable_named`` here until an executor-side
evidence stamp records them at the moment they are known; they are
never reconstructed after the fact and never read as zero.
"""
from __future__ import annotations

import hashlib
import math
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

__all__ = [
    "ENV_FLAG",
    "TelemetryError",
    "attempt_from_truth_chain",
    "measure_attempt",
    "sanitized_export",
    "telemetry_enabled_by_env",
]

ENV_FLAG = "TRADERAIG_EXECUTION_TELEMETRY"

_SIDE = {"buy": "buy", "long": "buy", "sell": "sell", "short": "sell"}
_FILL_KINDS = ("entry", "fill", "inout")
_FORBIDDEN_EXPORT_KEYS = frozenset({
    "account", "account_id", "login", "venue_login", "server",
    "password", "credential", "email", "owner", "venue_order_ref",
    "venue_deal_ref", "venue_position_ref", "order_id", "deal_id",
})


def telemetry_enabled_by_env() -> bool:
    return os.getenv(ENV_FLAG, "0").strip().lower() in (
        "1", "true", "yes", "on")


class TelemetryError(RuntimeError):
    """Named refusal: ``code`` is the machine-readable reason."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _ts(value: Any) -> Optional[datetime]:
    """Epoch seconds or tz-aware ISO -> aware UTC; naive refused."""
    if value is None:
        return None
    num = _num(value)
    if num is not None:
        return datetime.fromtimestamp(num, tz=timezone.utc)
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(
                value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            return None
        return parsed.astimezone(timezone.utc)
    return None


def _iso(moment: Optional[datetime]) -> Optional[str]:
    if moment is None:
        return None
    return moment.astimezone(timezone.utc).isoformat().replace(
        "+00:00", "Z")


def attempt_from_truth_chain(
        order: Dict[str, Any],
        deals: Sequence[Dict[str, Any]],
        *,
        decision_quote: Optional[Dict[str, Any]] = None,
        decision_time: Any = None,
        ack_time: Any = None,
        risk_distance: Any = None,
        stamps: Optional[Dict[str, Any]] = None,
        enabled: Optional[bool] = None) -> Dict[str, Any]:
    """One order + its deals -> one telemetry attempt (pure).

    Identity is verified before measurement: account and venue must
    match on every deal, and the venue order ref must match when
    both sides carry one. Decision quote/time and ack time are
    optional evidence stamps; absent stamps stay absent and their
    metrics are named unmeasurable by ``measure_attempt``.
    """
    if enabled is None:
        enabled = telemetry_enabled_by_env()
    if not enabled:
        raise TelemetryError(
            "execution_telemetry_disabled",
            "execution telemetry is behind a flag and not activated")
    account_id = str(order.get("account_id") or "").strip()
    venue = str(order.get("venue") or "").strip()
    order_id = str(order.get("order_id") or "").strip()
    symbol = str(order.get("symbol") or "").strip()
    if not account_id or not venue or not order_id or not symbol:
        raise TelemetryError(
            "telemetry_identity_required",
            "an attempt needs account_id, venue, order_id, symbol")
    side = _SIDE.get(str(order.get("side") or "").strip().lower())
    if side is None:
        raise TelemetryError("telemetry_side_unmeasurable",
                             "order side is not buy/sell")
    quantity = _num(order.get("requested_qty", order.get("volume")))
    if quantity is None or quantity <= 0:
        raise TelemetryError("telemetry_quantity_required",
                             "requested quantity must be positive")
    stamp_submit = None
    if stamps:
        # A stamp bundle is evidence for exactly one durable order.
        # Candidate lineage alone is not the join: retries can share a
        # candidate, so the canonical order_id must be present and
        # every identity field the bundle carries must agree.
        if not str(stamps.get("order_id") or "").strip():
            raise TelemetryError(
                "telemetry_stamp_order_id_required",
                "stamp bundle is not linked to a Truth Chain order_id")
        expected = {
            "account_id": account_id,
            "venue": venue,
            "order_id": order_id,
            "candidate_id": str(order.get("candidate_id") or "").strip(),
            "symbol": symbol,
            "side": side,
        }
        for field, want in expected.items():
            got = str(stamps.get(field) or "").strip()
            if field == "side":
                got = _SIDE.get(got.lower(), got)
            if got and want and got != want:
                raise TelemetryError(
                    "telemetry_stamp_identity_mismatch:%s" % field,
                    "stamp bundle belongs to another attempt; "
                    "never merged")
        decision_quote = decision_quote or stamps.get("decision_quote")
        decision_time = decision_time or stamps.get("decision_time")
        ack_time = ack_time or stamps.get("ack_time")
        if risk_distance is None:
            risk_distance = stamps.get("risk_distance")
        stamp_submit = _ts(stamps.get("submit_time"))
        stamp_ref = str(stamps.get("venue_order_ref") or "").strip()
        order_ref = str(order.get("venue_order_ref") or "").strip()
        if stamp_ref and order_ref and stamp_ref != order_ref:
            raise TelemetryError(
                "telemetry_stamp_order_mismatch",
                "ack stamp belongs to another venue order")
    order_submitted = _ts(order.get("submitted_at",
                                    order.get("created_at")))
    if order_submitted is None:
        raise TelemetryError("telemetry_submit_time_required",
                             "submitted_at must be epoch or tz-aware")
    if stamp_submit is not None and stamp_submit < order_submitted:
        raise TelemetryError(
            "telemetry_stamp_submit_before_order",
            "submit stamp predates the durable order; never merged")
    # The durable row is created as order intent before dispatch;
    # the stamp is the actual venue submit. Use the stamp for
    # submit-relative latency/fill chronology when linked.
    submitted = stamp_submit or order_submitted

    venue_ref = str(order.get("venue_order_ref") or "").strip()
    fills: List[Dict[str, Any]] = []
    for deal in deals or []:
        if str(deal.get("account_id") or "").strip() != account_id:
            raise TelemetryError(
                "telemetry_deal_account_mismatch",
                "a deal belongs to another account; never merged")
        if str(deal.get("venue") or "").strip() != venue:
            raise TelemetryError(
                "telemetry_deal_venue_mismatch",
                "a deal belongs to another venue; never merged")
        deal_ref = str(deal.get("venue_order_ref") or "").strip()
        if venue_ref and deal_ref and deal_ref != venue_ref:
            raise TelemetryError(
                "telemetry_deal_order_mismatch",
                "a deal belongs to another order; never merged")
        kind = str(deal.get("deal_kind") or "entry").strip().lower()
        if kind not in _FILL_KINDS:
            continue  # exits/balance are not fills of this attempt
        price, qty = _num(deal.get("price")), _num(deal.get("qty"))
        executed = _ts(deal.get("executed_at"))
        if price is None or price <= 0 or qty is None or qty <= 0 \
                or executed is None:
            raise TelemetryError(
                "telemetry_fill_unmeasurable",
                "a fill needs positive price/qty and executed_at")
        # A fill whose venue offset was unmeasurable carries a raw
        # server epoch in executed_at: its chronology against the
        # host-clock submit is unverifiable, so it is named in the
        # fill's clock provenance and latency is unmeasurable --
        # neither refused as a chronology violation nor measured
        # as if the clocks agreed.
        offset_unmeasurable = (
            str(deal.get("offset_source") or "")
            == "offset_unmeasurable"
            or str(deal.get("executed_at_clock_source") or "")
            == "venue_server_raw_offset_unmeasurable")
        if executed < submitted and not offset_unmeasurable:
            raise TelemetryError(
                "telemetry_fill_before_submit",
                "chronology violation is refused, never repaired")
        fills.append({
            "fill_time": _iso(executed), "price": price,
            "quantity": qty, "fee": _num(deal.get("fee")),
            "fee_currency": deal.get("currency"),
            "venue_time_raw": _num(deal.get("venue_time_raw")),
            "clock_source": str(
                deal.get("executed_at_clock_source") or ""),
            "server_utc_offset_seconds": _num(
                deal.get("server_utc_offset_seconds")),
            "offset_source": str(deal.get("offset_source") or ""),
        })
    fills.sort(key=lambda f: f["fill_time"])
    filled_qty = sum(f["quantity"] for f in fills)
    if filled_qty > quantity + 1e-12:
        raise TelemetryError("telemetry_overfill_refused",
                             "filled exceeds requested")

    status = str(order.get("status") or "").strip().lower()
    terminal: Dict[str, Any] = {}
    if status in ("rejected", "cancelled", "canceled", "expired"):
        kind = {"rejected": "reject", "cancelled": "cancel",
                "canceled": "cancel", "expired": "expire"}[status]
        when = _ts(order.get("updated_at")) or submitted
        terminal = {"kind": kind, "time": _iso(when),
                    "reason": str(order.get("rejection_reason")
                                  or order.get("rejection_code")
                                  or "")}
        if kind == "reject" and not terminal["reason"]:
            raise TelemetryError(
                "telemetry_reject_reason_required",
                "a rejection without a named reason is refused")

    quote = None
    if decision_quote is not None:
        bid = _num(decision_quote.get("bid"))
        ask = _num(decision_quote.get("ask"))
        qtime = _ts(decision_quote.get("quote_time"))
        if bid is None or ask is None or bid <= 0 or ask < bid \
                or qtime is None:
            raise TelemetryError(
                "telemetry_quote_unmeasurable",
                "decision quote needs bid<=ask and tz-aware time")
        quote = {"bid": bid, "ask": ask, "quote_time": _iso(qtime),
                 "tick_time_raw": _num(
                     decision_quote.get("tick_time_raw")),
                 "tick_time_msc_raw": _num(
                     decision_quote.get("tick_time_msc_raw")),
                 "clock_source": str(
                     decision_quote.get("clock_source") or "")}

    return {
        "attempt_id": order_id,
        "order_id": order_id,
        "candidate_id": str(order.get("candidate_id") or ""),
        "account_id": account_id,
        "venue": venue,
        "symbol": symbol,
        "side": side,
        "quantity": quantity,
        "strategy_id": str(order.get("strategy_id") or ""),
        "decision_time": _iso(_ts(decision_time)),
        "submit_time": _iso(submitted),
        "ack_time": _iso(_ts(ack_time)),
        "quote": quote,
        "fills": fills,
        "terminal": terminal or None,
        "risk_distance": _num(risk_distance),
        "live_effect": "none",
    }


def measure_attempt(attempt: Dict[str, Any]) -> Dict[str, Any]:
    """Spread/slippage/fill/latency for one attempt (pure).

    Positive slippage/shortfall is adverse. Anything the records do
    not hold is named in ``unmeasurable`` and absent from
    ``metrics`` -- never zero.
    """
    metrics: Dict[str, float] = {}
    unmeasurable: List[str] = []
    fills = attempt.get("fills") or []
    filled_qty = sum(f["quantity"] for f in fills)
    submit = _ts(attempt.get("submit_time"))
    decision = _ts(attempt.get("decision_time"))
    ack = _ts(attempt.get("ack_time"))
    if decision is not None and submit is not None:
        metrics["latency_decision_submit_ms"] = (
            submit - decision).total_seconds() * 1000.0
    else:
        unmeasurable.append(
            "decision_time_missing_latency_unmeasurable")
    if ack is not None and submit is not None:
        metrics["latency_submit_ack_ms"] = (
            ack - submit).total_seconds() * 1000.0
    else:
        unmeasurable.append("ack_missing_latency_unmeasurable")

    quote = attempt.get("quote")
    mid = None
    if quote:
        mid = (quote["bid"] + quote["ask"]) / 2.0
        metrics["spread_bps"] = (quote["ask"] - quote["bid"]) / mid \
            * 10000.0
    else:
        unmeasurable.append("quote_missing_spread_unmeasurable")

    if quote and quote.get("tick_time_raw") is None:
        # Host-stamped quote with no venue tick clock: spread is
        # still measured, but quote age / server offset are not.
        unmeasurable.append(
            "tick_time_missing_quote_age_unmeasurable")
    metrics["fill_ratio"] = filled_qty / attempt["quantity"]
    if fills:
        vwap = sum(f["price"] * f["quantity"] for f in fills) \
            / filled_qty
        metrics["fill_vwap"] = vwap
        first = _ts(fills[0]["fill_time"])
        first_offset_unmeasurable = (
            str(fills[0].get("offset_source") or "")
            == "offset_unmeasurable"
            or str(fills[0].get("clock_source") or "")
            == "venue_server_raw_offset_unmeasurable")
        if first_offset_unmeasurable:
            unmeasurable.append(
                "fill_offset_unmeasurable_latency_unmeasurable")
        elif submit is not None and first is not None:
            metrics["latency_submit_first_fill_ms"] = (
                first - submit).total_seconds() * 1000.0
        if mid is not None:
            if attempt["side"] == "buy":
                touch = vwap - quote["ask"]
                shortfall = vwap - mid
            else:
                touch = quote["bid"] - vwap
                shortfall = mid - vwap
            metrics["slippage_vs_touch_bps"] = touch / mid * 10000.0
            metrics["implementation_shortfall_bps"] = \
                shortfall / mid * 10000.0
            risk = _num(attempt.get("risk_distance"))
            if risk is not None and risk > 0:
                metrics["slippage_r"] = shortfall / risk
            else:
                unmeasurable.append(
                    "risk_distance_undeclared_slippage_r_unmeasurable")
        else:
            unmeasurable.append(
                "quote_missing_slippage_unmeasurable")
        fees = [f.get("fee") for f in fills]
        currencies = {f.get("fee_currency") for f in fills}
        if all(f is not None for f in fees) \
                and len(currencies) == 1 and None not in currencies:
            metrics["fees_total"] = float(sum(fees))
        elif any(f is not None for f in fees):
            unmeasurable.append(
                "fees_incomplete_or_mixed_currency_unmeasurable")
    terminal = attempt.get("terminal")
    if terminal:
        metrics["rejected"] = 1.0 if terminal["kind"] == "reject" \
            else 0.0
        metrics["partial"] = 1.0 if fills and filled_qty < \
            attempt["quantity"] - 1e-12 else 0.0
    return {
        "attempt_id": attempt["attempt_id"],
        "account_id": attempt["account_id"],
        "venue": attempt["venue"],
        "symbol": attempt["symbol"],
        "side": attempt["side"],
        "strategy_id": attempt.get("strategy_id", ""),
        "metrics": metrics,
        "unmeasurable": unmeasurable,
        "live_effect": "none",
        "auto_changes": [],
        "proposals": [],
    }


def sanitized_export(measurement: Dict[str, Any], *,
                     venue: str, login: str, server: str = "",
                     account_alias: str) -> Dict[str, Any]:
    """The only shape allowed to cross to the cloud.

    Alias plus the opaque canonical-identity hash; account_id,
    login, server and venue refs are refused by construction --
    they are not copied, and a measurement carrying them in its
    metrics is refused by name.
    """
    from operations.mirror import account_mirror_key

    leaked = _FORBIDDEN_EXPORT_KEYS & set(measurement.get("metrics")
                                          or {})
    if leaked:
        raise TelemetryError(
            "telemetry_export_forbidden_field",
            "export carries forbidden field: %s" % sorted(leaked)[0])
    if not str(account_alias or "").strip():
        raise TelemetryError("telemetry_export_alias_required",
                             "an alias is required, never a login")
    return {
        "schema": 1,
        "kind": "execution-telemetry",
        "account_key": account_mirror_key(venue, login, server),
        "account_alias": str(account_alias),
        "venue": measurement["venue"],
        "symbol": measurement["symbol"],
        "side": measurement["side"],
        "strategy_id": measurement.get("strategy_id", ""),
        "metrics": dict(measurement.get("metrics") or {}),
        "unmeasurable": list(measurement.get("unmeasurable") or []),
        "attempt_ref": hashlib.sha256(
            str(measurement["attempt_id"]).encode("utf-8")
        ).hexdigest(),
        "live_effect": "none",
    }
