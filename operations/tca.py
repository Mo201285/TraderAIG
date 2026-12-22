"""WP-2 TCA closure -- shadow measurement only.

Arrival-price implementation-shortfall decomposition over attempt
records (open / close / modify, MT5 or CEX), per-account venue /
symbol / hour / regime scorecards, cost-realisation tolerance versus
simulation assumptions, and a weekly review artifact.

Semantics preserved from ``operations.execution_telemetry_wiring``:
positive shortfall is adverse; anything the records do not hold is
named in ``unknown`` and absent from components -- never zero.  In
particular MT5 commission absent from fills stays the named gap
``commission_not_exposed_by_mt5_api``; it is never assumed zero.

Decomposition identity (bps of arrival mid, side-signed)::

    total_price = delay + spread + execution
    delay       = sign * (submit_mid - arrival_mid)
    spread      = half the submit-time spread
    execution   = sign * (fill_vwap - submit_touch)

Fees/commission and funding/swap are separate bps components when
measurable.  Nothing here places, modifies or cancels an order, and
no executor behaviour changes: every verdict carries
``live_effect: "none"``.  Totals are never combined across accounts.
"""
from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

__all__ = [
    "decompose_attempt",
    "scorecards",
    "cost_realisation",
    "weekly_review_markdown",
    "ACTIONS",
]

ACTIONS = frozenset({"open", "close", "modify"})
_SIDES = frozenset({"buy", "sell"})
_COMPONENTS = ("delay_bps", "spread_bps", "execution_bps",
               "fees_bps", "funding_swap_bps")


def _num(value: Any) -> Optional[float]:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out and abs(out) != float("inf") else None


def _ts(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(
            tzinfo=timezone.utc)
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(
        tzinfo=timezone.utc)


def _quote_mid_touch(quote: Any, side: str):
    if not isinstance(quote, dict):
        return None, None, None
    bid, ask = _num(quote.get("bid")), _num(quote.get("ask"))
    if bid is None or ask is None or bid <= 0 or ask < bid:
        return None, None, None
    mid = (bid + ask) / 2.0
    touch = ask if side == "buy" else bid
    return mid, touch, (ask - bid) / 2.0


def decompose_attempt(attempt: Dict[str, Any]) -> Dict[str, Any]:
    """Decompose one attempt record (pure, shadow only).

    Accepts the telemetry attempt shape plus optional
    ``submit_quote``, ``action`` (open/close/modify, default open),
    ``regime``, ``funding_swap`` (signed cost in quote currency,
    positive = paid), and ``assumed_cost_bps`` from simulation.
    """
    side = str(attempt.get("side") or "").lower()
    action = str(attempt.get("action") or "open").lower()
    if side not in _SIDES:
        raise ValueError("tca_side_invalid: %r" % side)
    if action not in ACTIONS:
        raise ValueError("tca_action_invalid: %r" % action)
    sign = 1.0 if side == "buy" else -1.0
    venue = str(attempt.get("venue") or "")
    components: Dict[str, float] = {}
    unknown: List[str] = []

    arrival_mid, _, _ = _quote_mid_touch(
        attempt.get("quote") or attempt.get("decision_quote"), side)
    submit_mid, submit_touch, half_spread = _quote_mid_touch(
        attempt.get("submit_quote"), side)
    fills = attempt.get("fills") or []
    filled_qty = sum(_num(f.get("quantity")) or 0.0 for f in fills)
    vwap = None
    if fills and filled_qty > 0:
        vwap = sum((_num(f.get("price")) or 0.0)
                   * (_num(f.get("quantity")) or 0.0)
                   for f in fills) / filled_qty

    if action == "modify" and vwap is None:
        unknown.append("modify_no_fill_price_components_unmeasurable")
    elif arrival_mid is None:
        unknown.append("arrival_quote_missing_shortfall_unmeasurable")
    elif vwap is None:
        unknown.append("no_fill_shortfall_unmeasurable")
    else:
        components["total_price_bps"] = (
            sign * (vwap - arrival_mid) / arrival_mid * 10000.0)
        if submit_mid is None:
            unknown.append(
                "submit_quote_missing_delay_spread_execution_split_"
                "unmeasurable")
        else:
            components["delay_bps"] = (
                sign * (submit_mid - arrival_mid)
                / arrival_mid * 10000.0)
            components["spread_bps"] = (
                half_spread / arrival_mid * 10000.0)
            components["execution_bps"] = (
                sign * (vwap - submit_touch)
                / arrival_mid * 10000.0)

    # Fees / commission: measurable only when every fill carries a
    # fee in one declared currency.  Absence is a named gap.
    if fills:
        fees = [_num(f.get("fee")) for f in fills]
        currencies = {f.get("fee_currency") for f in fills}
        notional = (vwap or 0.0) * filled_qty
        if all(f is not None for f in fees) and len(currencies) == 1 \
                and None not in currencies and notional > 0:
            components["fees_bps"] = (
                sum(fees) / notional * 10000.0)
        elif venue.lower().startswith("mt5"):
            unknown.append("commission_not_exposed_by_mt5_api")
        else:
            unknown.append("fees_incomplete_or_mixed_currency")
    funding = _num(attempt.get("funding_swap"))
    if funding is not None:
        notional = (vwap or 0.0) * filled_qty
        if notional > 0:
            components["funding_swap_bps"] = (
                funding / notional * 10000.0)
        else:
            unknown.append("funding_swap_notional_unmeasurable")
    elif action in ("open", "close") and fills:
        unknown.append("funding_swap_not_recorded")

    known_total = None
    if "total_price_bps" in components:
        known_total = components["total_price_bps"] + sum(
            components.get(k, 0.0)
            for k in ("fees_bps", "funding_swap_bps"))
    decision = _ts(attempt.get("decision_time"))
    submit = _ts(attempt.get("submit_time"))
    latency_ms = None
    if decision is not None and submit is not None:
        latency_ms = (submit - decision).total_seconds() * 1000.0
    else:
        unknown.append("decision_or_submit_time_missing_latency")

    return {
        "attempt_id": str(attempt.get("attempt_id")
                          or attempt.get("order_id") or ""),
        "account_id": str(attempt.get("account_id") or ""),
        "venue": venue,
        "symbol": str(attempt.get("symbol") or ""),
        "side": side,
        "action": action,
        "regime": str(attempt.get("regime") or "unlabelled"),
        "hour_utc": submit.hour if submit is not None else None,
        "components_bps": components,
        "known_total_bps": known_total,
        "complete": not unknown,
        "unknown": unknown,
        "latency_decision_submit_ms": latency_ms,
        "assumed_cost_bps": _num(attempt.get("assumed_cost_bps")),
        "live_effect": "none",
    }


def scorecards(decomposed: Iterable[Dict[str, Any]]
               ) -> Dict[str, Any]:
    """Per-account scorecards; accounts are never combined."""
    by_account: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for row in decomposed:
        by_account[row["account_id"]].append(row)
    out: Dict[str, Any] = {}
    for account_id, rows in sorted(by_account.items()):
        groups: Dict[tuple, List[Dict[str, Any]]] = defaultdict(list)
        for row in rows:
            groups[(row["venue"], row["symbol"], row["hour_utc"],
                    row["regime"], row["action"])].append(row)
        cards = []
        for key in sorted(groups, key=lambda k: tuple(
                "" if v is None else str(v) for v in k)):
            members = groups[key]
            card: Dict[str, Any] = {
                "venue": key[0], "symbol": key[1],
                "hour_utc": key[2], "regime": key[3],
                "action": key[4], "attempts": len(members),
                "complete": sum(1 for m in members if m["complete"]),
                "unknown_counts": {},
            }
            for m in members:
                for name in m["unknown"]:
                    card["unknown_counts"][name] = \
                        card["unknown_counts"].get(name, 0) + 1
            for comp in _COMPONENTS + ("total_price_bps",):
                values = [m["components_bps"][comp] for m in members
                          if comp in m["components_bps"]]
                if values:
                    card[comp] = {
                        "n": len(values),
                        "mean": statistics.fmean(values),
                        "median": statistics.median(values),
                    }
            totals = [m["known_total_bps"] for m in members
                      if m["known_total_bps"] is not None]
            if totals:
                card["known_total_bps"] = {
                    "n": len(totals),
                    "mean": statistics.fmean(totals),
                    "median": statistics.median(totals),
                }
            cards.append(card)
        out[account_id] = {"scorecards": cards,
                           "live_effect": "none"}
    return {"accounts": out, "combined_across_accounts": False,
            "live_effect": "none"}


def cost_realisation(decomposed: Iterable[Dict[str, Any]],
                     tolerance: float = 0.20) -> Dict[str, Any]:
    """Realised known cost vs simulation assumption, per account.

    Verdicts: ``within_tolerance`` / ``exceeds_tolerance`` /
    ``insufficient_data`` (no paired assumption+realisation, or any
    paired row incomplete -- an incomplete known total cannot prove
    the assumption held).
    """
    by_account: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for row in decomposed:
        by_account[row["account_id"]].append(row)
    out: Dict[str, Any] = {}
    for account_id, rows in sorted(by_account.items()):
        paired = [r for r in rows
                  if r["assumed_cost_bps"] is not None
                  and r["known_total_bps"] is not None]
        incomplete = [r for r in paired if not r["complete"]]
        if not paired or incomplete:
            verdict = "insufficient_data"
        else:
            realised = statistics.fmean(
                r["known_total_bps"] for r in paired)
            assumed = statistics.fmean(
                r["assumed_cost_bps"] for r in paired)
            verdict = ("within_tolerance"
                       if realised <= assumed * (1.0 + tolerance)
                       else "exceeds_tolerance")
        entry: Dict[str, Any] = {
            "paired": len(paired),
            "incomplete_paired": len(incomplete),
            "tolerance": tolerance,
            "verdict": verdict,
            "live_effect": "none",
        }
        if paired:
            entry["mean_realised_bps"] = statistics.fmean(
                r["known_total_bps"] for r in paired)
            entry["mean_assumed_bps"] = statistics.fmean(
                r["assumed_cost_bps"] for r in paired)
        out[account_id] = entry
    return {"accounts": out, "combined_across_accounts": False,
            "live_effect": "none"}


def weekly_review_markdown(decomposed: List[Dict[str, Any]],
                           week_label: str) -> str:
    """Weekly TCA review artifact (report generation only)."""
    cards = scorecards(decomposed)["accounts"]
    realisation = cost_realisation(decomposed)["accounts"]
    lines = [
        "# TCA weekly review — %s" % week_label,
        "",
        "Shadow measurement only; `live_effect: none`. Totals are "
        "per account and never combined. Unknown components are "
        "named, never zero.",
        "",
    ]
    if not cards:
        lines.append("No attempts recorded this week.")
    for account_id in sorted(cards):
        lines.append("## Account %s" % account_id)
        entry = realisation.get(account_id, {})
        lines.append(
            "- Cost realisation: %s (paired %s, incomplete %s)"
            % (entry.get("verdict", "insufficient_data"),
               entry.get("paired", 0),
               entry.get("incomplete_paired", 0)))
        for card in cards[account_id]["scorecards"]:
            total = card.get("known_total_bps", {})
            lines.append(
                "- %s %s hour=%s regime=%s action=%s attempts=%d "
                "complete=%d mean_known_total_bps=%s unknown=%s"
                % (card["venue"], card["symbol"], card["hour_utc"],
                   card["regime"], card["action"], card["attempts"],
                   card["complete"],
                   ("%.3f" % total["mean"]) if total else "n/a",
                   card["unknown_counts"] or "none"))
        lines.append("")
    return "\n".join(lines) + "\n"
