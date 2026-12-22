"""WP-3 independent pre-trade hard gate, per account, shadow only.

Conference claim intake (not evidence): FIX EMEA pre-trade risk controls
and TradeTech execution governance -- an independent gate that can say
no before an order exists, separate from the strategy that proposed it.
This module is that gate as a pure model: it judges a proposed intent
against one account snapshot and returns named vetoes. It places no
order, blocks none, and grants no clearance/consent: every verdict
carries ``allowed: True``, ``mode: "shadow"`` and ``live_effect:
"none"`` until governance separately decides otherwise. ``live`` mode
is refused by name.

Invariants, mirroring WP-1/WP-2 and the trading-windows guard:

- One account at a time; totals are never combined across accounts.
- Risk-reducing actions (close/reduce/cancel/SL-TP edit) are never
  would-blocked, whatever the account state.
- Manual intents are Mohamed's: the gate does not judge them.
- Blindness is named, never treated as healthy: missing equity, feed
  age, clock skew, reference price or margin requirement each veto
  new risk by name instead of passing silently.
- Owner risk template anchors the defaults: 1% stop risk per trade,
  3% daily loss, 10% trailing drawdown, with a drawdown ladder that
  shrinks the allowed stop risk before the hard trailing limit.
  Collar/throttle/staleness defaults are proposals for governance to
  ratify from measured distributions, not verified thresholds.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple

RISK_REDUCING = frozenset({"close", "reduce", "cancel", "edit_sl_tp"})
NEW_RISK = frozenset({"open", "add"})


@dataclass(frozen=True)
class GateLimits:
    """Proposed defaults; governance ratifies, code does not widen."""

    max_stop_risk_pct: float = 0.01        # owner template: 1%/trade
    daily_loss_pct: float = 0.03           # owner template: 3%/day
    trailing_drawdown_pct: float = 0.10    # owner template: 10%
    # (drawdown fraction, scale applied to max_stop_risk_pct)
    drawdown_ladder: Tuple[Tuple[float, float], ...] = (
        (0.05, 0.5), (0.075, 0.25), (0.10, 0.0))
    max_order_notional_pct: float = 1.0    # of equity, per order
    max_gross_notional_pct: float = 2.0    # of equity, all positions
    max_net_notional_pct: float = 1.0      # of equity, signed
    max_margin_at_risk_pct: float = 0.50   # margin used / equity
    price_collar_bps: float = 50.0         # vs reference mid
    max_messages_per_minute: int = 60      # order-message throttle
    max_feed_age_s: float = 30.0           # stale-feed guard
    max_clock_skew_s: float = 5.0          # venue vs local clock


def ladder_scale(drawdown_pct: float, limits: GateLimits) -> float:
    """Allowed fraction of the base stop-risk budget at this drawdown."""
    scale = 1.0
    for threshold, tier_scale in limits.drawdown_ladder:
        if drawdown_pct >= threshold:
            scale = tier_scale
    return scale


def _verdict(account_id: str, action: str, reasons: List[str],
             extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "account_id": account_id, "action": action,
        "allowed": True, "mode": "shadow", "live_effect": "none",
        "would_block": bool(reasons), "reasons": sorted(set(reasons)),
    }
    if extra:
        out.update(extra)
    return out


def evaluate(intent: Dict[str, Any], account: Dict[str, Any],
             limits: Optional[GateLimits] = None,
             mode: str = "shadow") -> Dict[str, Any]:
    """Judge one intent against one account snapshot (shadow).

    ``intent``: action, symbol, side, notional, stop_risk_amount,
    margin_required, price, reference_mid, manual.
    ``account``: account_id, equity, peak_equity, daily_pnl,
    gross_notional, net_notional (signed), margin_used,
    reconciliation_breaks (list), unknown_orders (int),
    feed_age_s, clock_skew_s, messages_last_minute.
    Missing measurement is blindness and vetoes new risk by name.
    """
    if mode != "shadow":
        raise ValueError(f"hard_gate_mode_refused:{mode}")
    limits = limits or GateLimits()
    account_id = str(account.get("account_id", "unknown"))
    action = str(intent.get("action", "open"))

    if intent.get("manual"):
        return _verdict(account_id, action, [],
                        {"manual_untouched": True})
    if action in RISK_REDUCING:
        return _verdict(account_id, action, [],
                        {"risk_reducing_always_allowed": True})
    if action not in NEW_RISK:
        return _verdict(account_id, action,
                        [f"unknown_action:{action}"])

    reasons: List[str] = []
    equity = account.get("equity")
    if equity is None or equity <= 0:
        # Blind on the denominator: every ratio below is unmeasurable.
        return _verdict(account_id, action, ["account_equity_blind"])

    notional = float(intent.get("notional") or 0.0)
    signed = notional if intent.get("side") != "sell" else -notional

    # --- exposure: per-order, gross, net -------------------------------
    if notional > limits.max_order_notional_pct * equity:
        reasons.append("order_notional_limit")
    gross = float(account.get("gross_notional") or 0.0)
    if gross + notional > limits.max_gross_notional_pct * equity:
        reasons.append("gross_notional_limit")
    net = float(account.get("net_notional") or 0.0)
    if abs(net + signed) > limits.max_net_notional_pct * equity:
        reasons.append("net_notional_limit")

    # --- margin at risk -------------------------------------------------
    margin_required = intent.get("margin_required")
    if margin_required is None:
        reasons.append("margin_requirement_blind")
    else:
        margin_used = float(account.get("margin_used") or 0.0)
        if (margin_used + float(margin_required)) / equity \
                > limits.max_margin_at_risk_pct:
            reasons.append("margin_at_risk_limit")

    # --- stop risk, daily loss, drawdown ladder ------------------------
    peak = account.get("peak_equity")
    if peak is None or peak <= 0:
        reasons.append("peak_equity_blind")
        drawdown = 0.0
    else:
        drawdown = max(0.0, (peak - equity) / peak)
    scale = ladder_scale(drawdown, limits)
    if drawdown >= limits.trailing_drawdown_pct:
        reasons.append("trailing_drawdown_limit")
    stop_risk = intent.get("stop_risk_amount")
    if stop_risk is None:
        reasons.append("stop_risk_blind")
    elif float(stop_risk) > limits.max_stop_risk_pct * scale * equity:
        reasons.append("stop_risk_limit"
                       if scale == 1.0 else "drawdown_ladder_limit")

    daily_pnl = account.get("daily_pnl")
    if daily_pnl is None:
        reasons.append("daily_pnl_blind")
    elif float(daily_pnl) <= -limits.daily_loss_pct * equity:
        reasons.append("daily_loss_limit")
    elif stop_risk is not None and float(daily_pnl) - float(stop_risk) \
            < -limits.daily_loss_pct * equity:
        reasons.append("daily_loss_projected_limit")

    # --- price collar ---------------------------------------------------
    price, reference = intent.get("price"), intent.get("reference_mid")
    if price is None or reference is None or reference <= 0:
        reasons.append("price_collar_blind")
    elif abs(float(price) - float(reference)) / float(reference) * 1e4 \
            > limits.price_collar_bps:
        reasons.append("price_collar_breach")

    # --- message throttle ----------------------------------------------
    messages = account.get("messages_last_minute")
    if messages is None:
        reasons.append("message_rate_blind")
    elif int(messages) >= limits.max_messages_per_minute:
        reasons.append("message_throttle")

    # --- feed / clock ---------------------------------------------------
    feed_age = account.get("feed_age_s")
    if feed_age is None:
        reasons.append("feed_age_blind")
    elif float(feed_age) > limits.max_feed_age_s:
        reasons.append("stale_feed")
    skew = account.get("clock_skew_s")
    if skew is None:
        reasons.append("clock_skew_blind")
    elif abs(float(skew)) > limits.max_clock_skew_s:
        reasons.append("clock_skew_limit")

    # --- book integrity (WP-1 breaks feed this gate) -------------------
    if account.get("reconciliation_breaks"):
        reasons.append("reconciliation_break")
    if int(account.get("unknown_orders") or 0) > 0:
        reasons.append("unknown_order_present")

    return _verdict(account_id, action, reasons, {
        "drawdown_pct": round(drawdown, 6), "ladder_scale": scale,
        "combined_across_accounts": False})


def evaluate_many(pairs: Iterable[Tuple[Dict[str, Any], Dict[str, Any]]],
                  limits: Optional[GateLimits] = None) -> Dict[str, Any]:
    """Judge intents per account; verdicts keyed by account, never summed."""
    out: Dict[str, Any] = {}
    for intent, account in pairs:
        verdict = evaluate(intent, account, limits)
        out[verdict["account_id"]] = verdict
    return {"accounts": out, "combined_across_accounts": False,
            "mode": "shadow", "live_effect": "none"}
