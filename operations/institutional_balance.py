"""Institutional-balance shadow layer: allocator, model files, decay monitor.

This module is the first build of the institutional-balance design
(``files/institutional-balance/design.md`` sections 2.4d, 3.4c, 5 and 6,
phase 0).  It is deliberately **shadow / propose-only**:

* the allocator computes the risk-budget shares and size multipliers it
  *would* propose inside step-9 sizing and the owner's 1% per-trade cap,
  records would-be versus actual, and changes no live size;
* per-strategy model files are generated views over clearance, registry
  and register-outcome data -- never a second hand-maintained truth;
* the alpha-decay monitor emits proposed lessons only.  It never demotes
  a strategy, edits a clearance file, or moves a registry stage.

Governance stays device-side and human: learning proposes, governance
decides.  Bounded allocator authority is a later promotion, gated by the
pre-registered acceptance criteria in :data:`PROMOTION_CRITERIA` and a
governance decision; nothing in this build can grant it.

The 6% nominal cap is untouched here.  It remains computed and recorded
by ``operations.position_sizing`` exactly as before; this module's
portfolio envelope is the cover the design asks for, and whether the
nominal cap is then removed or defined-and-enforced is decided at
promotion time (design section 7, fork 4), not silently in a shadow
build.

Unified model: :func:`attachment_for_account` derives the same shadow
attachment for every account -- December MT5, FundingPips match-trader,
FundedNext advisory MT5, CEX profiles, and every future registration --
from venue/execution facts alone.  It is derived at read time, never
stored, so existing accounts and new registrations carry the approach by
construction with no per-account patch and no opt-out copy to drift.
Manual-only venues receive the same shadow approach as advisory: the
allocator proposes, the human executes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

__all__ = [
    "AllocatorPolicy",
    "DEFAULT_POLICY",
    "PROMOTION_CRITERIA",
    "DECAY_THRESHOLDS",
    "attachment_for_account",
    "posterior_ev",
    "propose_allocation",
    "strategies_from_clearance",
    "build_model_files",
    "assess_decay",
    "propose_decay_lessons",
    "record_decay_lessons",
    "run_shadow_for_account",
    "write_shadow_artifacts",
    "main",
]

SCHEMA = "institutional_balance_shadow.v1"

#: Owner envelope constants.  These mirror the standing owner policy
#: (1% per trade / 3% daily / 10% trailing drawdown); the allocator may
#: propose inside them, never widen them.
OWNER_PER_TRADE_CAP_PCT = 1.0
OWNER_DAILY_CAP_PCT = 3.0
OWNER_TRAILING_CAP_PCT = 10.0
MAX_SLOTS = 5.0

#: Pre-registered promotion criteria (design section 5.6).  Written here,
#: before any shadow evidence exists, so the shadow period cannot move
#: its own goalposts.  All five must hold, and governance must still
#: decide; meeting them makes the allocator a candidate, not an authority.
PROMOTION_CRITERIA: Tuple[Dict[str, str], ...] = (
    {
        "id": "risk_adjusted_superiority",
        "statement": (
            "Proposed allocation beats the actual fixed allocation on "
            "risk-adjusted return after cost, on the same stream, over "
            "the declared shadow window."
        ),
    },
    {
        "id": "drawdown_not_worse",
        "statement": (
            "Counterfactual maximum drawdown of the proposed allocation "
            "is no worse than the actual allocation's."
        ),
    },
    {
        "id": "survives_best_week_removal",
        "statement": (
            "Superiority survives removing the allocator's best week."
        ),
    },
    {
        "id": "envelope_never_breached",
        "statement": (
            "No shadow proposal in the whole window breached the "
            "governance envelope; the decision record is the witness."
        ),
    },
    {
        "id": "breadth_named_honestly",
        "statement": (
            "At effective breadth 1 the allocator is reported as a size "
            "multiplier for one strategy, not as portfolio allocation."
        ),
    },
)

#: Declared decay thresholds (design section 3.4c).  Design values for
#: shadow measurement, not governance decisions: crossing one proposes,
#: governance disposes.
DECAY_THRESHOLDS: Dict[str, float] = {
    "min_independent_signals": 20,
    "alert_decay_ratio_below": 0.5,
    "propose_share_reduction_live_ev_at_or_below": 0.0,
    "propose_withdrawal_review_pf_below": 1.0,
}

#: Registry/onboarding venue vocabulary mapped onto the profile/clearance
#: vocabulary, so one attachment derivation serves both account systems.
_VENUE_ALIASES = {
    "mt5": "mt5",
    "match-trader": "match-trader",
    "matchtrader": "match-trader",
    "cex": "cex",
    "okx": "cex",
    "binance": "cex",
    "bybit": "cex",
    "fundednext-mt5": "mt5",
}


@dataclass(frozen=True)
class AllocatorPolicy:
    """Declared shadow-allocator defaults (design section 7 forks).

    The fork recommendations are adopted as build defaults: shadow-first
    authority, a small exploration floor with a declared cost cap,
    weekly reallocation with a +/-25% change cap, and volatility
    targeting measured in shadow as a size multiplier clipped under the
    1% cap.  Meta-labeling is not in this build.
    """

    kelly_fraction: float = 0.25
    prior_shrinkage: float = 0.5
    prior_strength: float = 10.0
    min_live_signals: int = 20
    exploration_floor_share: float = 0.02
    exploration_cost_cap_share: float = 0.10
    max_share_when_breadth_above_one: float = 0.60
    weekly_change_cap: float = 0.25
    cadence_days: int = 7
    vol_multiplier_min: float = 0.5
    vol_multiplier_max: float = 1.5
    max_input_age_days: float = 8.0


DEFAULT_POLICY = AllocatorPolicy()


def _now_iso(now: Optional[datetime] = None) -> str:
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat()


def _parse_time(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            moment = datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    elif isinstance(value, str) and value.strip():
        text = value.strip().replace("Z", "+00:00")
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _finite(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _round(value: Optional[float], digits: int = 6) -> Optional[float]:
    return None if value is None else round(float(value), digits)


def normalize_venue(venue: Any) -> Optional[str]:
    """Map either account system's venue word onto the unified one."""
    if not isinstance(venue, str):
        return None
    return _VENUE_ALIASES.get(venue.strip().lower())


def attachment_for_account(
    account: Optional[Dict[str, Any]] = None,
    *,
    venue: Any = None,
    execution_mode: Any = None,
    plan: Any = None,
    entitlements: Optional[Iterable[Any]] = None,
) -> Dict[str, Any]:
    """Derive the unified institutional-balance attachment for an account.

    The same derivation serves a DB account row, an Account Profile, and
    a bare venue/execution pair, so existing accounts and every future
    registration carry the approach by construction.  Shadow recording is
    enabled on every plan (it is read/propose only); bounded authority --
    a later promotion, never this build -- additionally requires the
    ``can_manage_risk`` entitlement (institutional plan today) and a
    governance decision under the pre-registered criteria.
    """
    row = account or {}
    raw_venue = venue if venue is not None else row.get("venue")
    unified_venue = normalize_venue(raw_venue)
    mode = execution_mode
    if mode is None:
        mode = row.get("execution_mode")
    mode_text = str(mode).strip().lower() if mode else None
    manual_advisory = (
        mode_text == "advisory" or unified_venue == "match-trader"
    )
    entitlement_values = {
        str(getattr(item, "value", item)).strip().lower()
        for item in (entitlements or ())
    }
    plan_text = str(getattr(plan, "value", plan) or "").strip().lower()
    bounded_eligible = (
        plan_text == "institutional"
        or "can_manage_risk" in entitlement_values
    )
    return {
        "schema": SCHEMA,
        "mode": "shadow",
        "authority": "propose_only",
        "venue": unified_venue,
        "venue_as_registered": raw_venue,
        "execution_mode": mode_text,
        "manual_advisory": manual_advisory,
        "components": {
            "shadow_allocator": {
                "enabled": True,
                "mode": "shadow",
                "cadence": "weekly",
                "live_effect": "none",
            },
            "model_files": {
                "enabled": True,
                "mode": "generated_view",
                "review_cadence": "weekly",
            },
            "alpha_decay_monitor": {
                "enabled": True,
                "mode": "descriptive_propose_only",
                "automatic_demotion": False,
            },
        },
        "activation": {
            "shadow_enabled_all_plans": True,
            "bounded_authority_enabled": False,
            "bounded_authority_eligible_by_plan": bounded_eligible,
            "bounded_authority_requires": [
                "can_manage_risk entitlement",
                "pre-registered promotion criteria met in shadow",
                "governance decision",
            ],
            "promotion_criteria": [c["id"] for c in PROMOTION_CRITERIA],
        },
        "envelope": {
            "per_trade_cap_pct": OWNER_PER_TRADE_CAP_PCT,
            "daily_cap_pct": OWNER_DAILY_CAP_PCT,
            "trailing_dd_cap_pct": OWNER_TRAILING_CAP_PCT,
            "max_slots": MAX_SLOTS,
        },
    }


def _live_stats(strategy: Dict[str, Any]) -> Dict[str, Any]:
    """Normalise live outcome evidence for one strategy.

    Accepts either an R sequence (``live_rs``) or an aggregate from the
    register day rows (``live_n``/``alerts_entered``, ``live_total_r`` /
    ``total_r``, gross win/loss R).  Counts are entered independent
    signals as supplied by the caller; mirror trips must already have
    been de-duplicated by the caller, exactly as the learning link does.
    """
    rs = strategy.get("live_rs")
    if isinstance(rs, (list, tuple)):
        values = [v for v in (_finite(item) for item in rs) if v is not None]
        n = len(values)
        total = sum(values)
        mean = total / n if n else None
        variance = None
        if n >= 2 and mean is not None:
            variance = sum((v - mean) ** 2 for v in values) / (n - 1)
        gross_win = sum(v for v in values if v > 0)
        gross_loss = -sum(v for v in values if v < 0)
        wins = sum(1 for v in values if v > 0)
        losses = sum(1 for v in values if v < 0)
        return {
            "n": n, "total_r": total, "mean_r": mean,
            "variance_r": variance, "gross_win_r": gross_win,
            "gross_loss_r": gross_loss, "wins": wins, "losses": losses,
            "rs": values,
        }
    n_value = _finite(
        strategy.get("live_n", strategy.get("alerts_entered")))
    n = int(n_value) if n_value is not None and n_value > 0 else 0
    total = _finite(strategy.get("live_total_r", strategy.get("total_r")))
    gross_win = _finite(strategy.get("gross_win_r"))
    gross_loss = _finite(strategy.get("gross_loss_r"))
    wins = _finite(strategy.get("wins", strategy.get("won")))
    losses = _finite(strategy.get("losses", strategy.get("lost")))
    return {
        "n": n,
        "total_r": total if total is not None else 0.0,
        "mean_r": (total / n) if (n and total is not None) else None,
        "variance_r": _finite(strategy.get("live_variance_r")),
        "gross_win_r": gross_win,
        "gross_loss_r": gross_loss,
        "wins": int(wins) if wins is not None else None,
        "losses": int(losses) if losses is not None else None,
        "rs": None,
    }


def _documented_ev(strategy: Dict[str, Any]) -> Tuple[Optional[float], Optional[float]]:
    """Documented EV and its sensitivity twin, from clearance evidence."""
    evidence = strategy.get("evidence")
    evidence = evidence if isinstance(evidence, dict) else {}
    documented = _finite(
        strategy.get("documented_ev_r", evidence.get("ev_r")))
    sensitivity = evidence.get("sensitivity")
    sensitivity = sensitivity if isinstance(sensitivity, dict) else {}
    sensitivity_ev = _finite(
        strategy.get("sensitivity_ev_r", sensitivity.get("ev_r")))
    return documented, sensitivity_ev


def posterior_ev(
    *,
    documented_ev_r: Optional[float],
    live_n: int,
    live_mean_r: Optional[float],
    live_variance_r: Optional[float] = None,
    cost_r: Optional[float] = None,
    policy: AllocatorPolicy = DEFAULT_POLICY,
) -> Dict[str, Any]:
    """Bayesian posterior over true EV (R), disciplined by uncertainty.

    The prior is the documented validation EV shrunk toward zero --
    lab evidence is structurally optimistic -- with a declared
    pseudo-count strength.  Live register outcomes update it.  The
    returned mean is net of the declared per-trade cost when one is
    supplied.  A strategy with no live evidence keeps a wide posterior,
    so uncertainty itself sizes it small; that is the point.
    """
    # Prior and live evidence are both put on a net-of-cost basis before
    # updating, so shrinkage is not double-counted with the full cost.
    documented_net = (
        documented_ev_r - (cost_r or 0.0)
        if documented_ev_r is not None else None
    )
    prior_mean = (
        policy.prior_shrinkage * documented_net
        if documented_net is not None else 0.0
    )
    prior_precision = max(policy.prior_strength, 0.0)
    variance = live_variance_r
    if variance is None or variance <= 0:
        variance = 1.0
    data_precision = (live_n / variance) if live_n > 0 else 0.0
    precision = prior_precision + data_precision
    if precision <= 0:
        mean = prior_mean
        uncertainty = 1.0
    else:
        data_mean = (
            live_mean_r - (cost_r or 0.0)
            if live_mean_r is not None else prior_mean
        )
        mean = (
            prior_precision * prior_mean + data_precision * data_mean
        ) / precision
        uncertainty = math.sqrt(1.0 / precision)
    net_mean = mean
    return {
        "prior_mean_r": _round(prior_mean),
        "prior_strength": policy.prior_strength,
        "live_n": int(live_n),
        "live_mean_r": _round(live_mean_r),
        "posterior_mean_r": _round(mean),
        "posterior_uncertainty_r": _round(uncertainty),
        "cost_r": _round(cost_r),
        "net_posterior_mean_r": _round(net_mean),
        "return_variance_r": _round(variance),
    }


def _ladder_multiplier(trailing_dd_pct: float) -> float:
    """Step-9 drawdown ladder, mirrored for envelope computation."""
    if trailing_dd_pct < 5.0:
        return 1.0
    if trailing_dd_pct < 7.0:
        return 0.5
    if trailing_dd_pct < 10.0:
        return 0.25
    return 0.0


def _decision_id(account_key: str, as_of: str, strategy_ids: Sequence[str]) -> str:
    material = "|".join([account_key, as_of, *sorted(strategy_ids)])
    return "alloc-" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:12]


def propose_allocation(
    *,
    account: Dict[str, Any],
    strategies: Sequence[Dict[str, Any]],
    equity: Optional[float],
    trailing_dd_pct: Optional[float],
    daily_loss_pct: float = 0.0,
    as_of: Optional[Any] = None,
    inputs_observed_at: Optional[Any] = None,
    previous: Optional[Dict[str, Any]] = None,
    policy: AllocatorPolicy = DEFAULT_POLICY,
) -> Dict[str, Any]:
    """Compute one weekly shadow allocation proposal.  Pure and inert.

    Returns a decision record: proposed per-strategy risk-budget shares
    and size multipliers that *would* apply inside step-9 sizing and the
    1% cap, beside the actual sizing they are compared against.  Nothing
    here is read by any sizing or execution path in this build.

    Fail-closed: an unidentified account, unknown equity/drawdown, a
    breached daily/trailing line, stale inputs, or no active cleared
    strategy yields ``ok=False`` with named reasons and no proposal --
    never an invented weight.  Revoked strategies are pinned to zero by
    clearance state, not by allocator judgement.
    """
    as_of_dt = _parse_time(as_of) or datetime.now(timezone.utc)
    as_of_iso = _now_iso(as_of_dt)
    account_key = str(
        account.get("account_id")
        or account.get("login")
        or account.get("venue_login")
        or account.get("name")
        or ""
    ).strip()
    reasons: List[str] = []
    unknowns: List[str] = []

    if not account_key:
        reasons.append("account_unidentified")
    equity_value = _finite(equity)
    if equity_value is None or equity_value <= 0:
        reasons.append("equity_unknown")
    dd_value = _finite(trailing_dd_pct)
    if dd_value is None or dd_value < 0:
        reasons.append("trailing_dd_unknown")
        dd_value = None
    elif dd_value >= OWNER_TRAILING_CAP_PCT:
        reasons.append("trailing_dd_stop")
    daily_value = _finite(daily_loss_pct)
    if daily_value is None or daily_value < 0:
        reasons.append("daily_loss_unknown")
        daily_value = None
    elif daily_value >= OWNER_DAILY_CAP_PCT:
        reasons.append("daily_loss_stop")

    observed_dt = _parse_time(inputs_observed_at)
    if inputs_observed_at is not None:
        if observed_dt is None:
            reasons.append("inputs_observed_at_invalid")
        elif (as_of_dt - observed_dt).total_seconds() > (
                policy.max_input_age_days * 86400):
            reasons.append("inputs_stale")

    previous_shares: Dict[str, float] = {}
    if isinstance(previous, dict):
        for item in previous.get("allocations") or ():
            if isinstance(item, dict) and item.get("strategy_id"):
                share = _finite(item.get("share_fraction"))
                if share is not None:
                    previous_shares[str(item["strategy_id"])] = share
        previous_at = _parse_time(previous.get("as_of"))
        if previous_at is not None:
            age_days = (as_of_dt - previous_at).total_seconds() / 86400.0
            if 0 <= age_days < policy.cadence_days:
                reasons.append("cadence_not_due")

    prepared: List[Dict[str, Any]] = []
    for raw in strategies or ():
        if not isinstance(raw, dict):
            continue
        strategy_id = str(raw.get("strategy_id") or "").strip()
        if not strategy_id:
            unknowns.append("strategy_without_id_skipped")
            continue
        status = str(raw.get("status") or "active").strip().lower()
        prepared.append({
            "raw": raw,
            "strategy_id": strategy_id,
            "venue": normalize_venue(raw.get("venue"))
            or raw.get("venue"),
            "status": status,
            "active": status == "active",
        })
    active = [item for item in prepared if item["active"]]
    if not active:
        reasons.append("no_active_cleared_strategies")

    base_record: Dict[str, Any] = {
        "schema": SCHEMA,
        "kind": "shadow_allocation_decision",
        "decision_id": _decision_id(
            account_key, as_of_iso,
            [item["strategy_id"] for item in prepared]),
        "as_of": as_of_iso,
        "account": account_key or None,
        "mode": "shadow",
        "authority": "propose_only",
        "live_effect": "none",
        "cadence_days": policy.cadence_days,
        "promotion_criteria": [c["id"] for c in PROMOTION_CRITERIA],
        "nominal_cap_note": (
            "6% nominal cap remains computed+recorded by step-9 sizing; "
            "remove-if-covered vs define+enforce is decided at "
            "promotion time, not in this shadow build."
        ),
    }
    if reasons:
        return {
            **base_record,
            "ok": False,
            "reasons": reasons,
            "unknowns": unknowns,
            "allocations": [],
        }

    assert equity_value is not None and dd_value is not None
    assert daily_value is not None
    ladder = _ladder_multiplier(dd_value)
    envelope_pct = min(
        MAX_SLOTS * OWNER_PER_TRADE_CAP_PCT,
        max(0.0, OWNER_TRAILING_CAP_PCT - dd_value),
    ) * ladder
    if envelope_pct <= 0:
        return {
            **base_record,
            "ok": False,
            "reasons": ["risk_envelope_empty"],
            "unknowns": unknowns,
            "allocations": [],
        }

    scored: List[Dict[str, Any]] = []
    for item in prepared:
        raw = item["raw"]
        stats = _live_stats(raw)
        documented, sensitivity_ev = _documented_ev(raw)
        cost = _finite(raw.get("cost_r"))
        cost_source = "declared"
        if cost is None:
            if documented is not None and sensitivity_ev is not None:
                cost = max(0.0, documented - sensitivity_ev)
                cost_source = "sensitivity_gap_proxy"
            else:
                cost = None
                cost_source = "unknown"
                unknowns.append(
                    f"cost_unknown:{item['strategy_id']}")
        posterior = posterior_ev(
            documented_ev_r=documented,
            live_n=stats["n"],
            live_mean_r=stats["mean_r"],
            live_variance_r=stats["variance_r"],
            cost_r=cost,
            policy=policy,
        )
        net_mean = posterior["net_posterior_mean_r"] or 0.0
        uncertainty = posterior["posterior_uncertainty_r"] or 1.0
        variance = posterior["return_variance_r"] or 1.0
        # Fractional-Kelly logic disciplined by uncertainty: the weight
        # grows with the posterior mean and shrinks with both return
        # variance and estimation uncertainty.  A non-positive net mean
        # earns no weight beyond the exploration floor.
        score = 0.0
        if item["active"] and net_mean > 0:
            score = (
                policy.kelly_fraction * net_mean
                / (variance + uncertainty ** 2)
            )
        scored.append({
            **item,
            "stats": stats,
            "documented_ev_r": documented,
            "sensitivity_ev_r": sensitivity_ev,
            "cost_r": cost,
            "cost_source": cost_source,
            "posterior": posterior,
            "score": score,
        })

    total_score = sum(item["score"] for item in scored)
    active_count = len(active)
    floor_each = policy.exploration_floor_share
    floor_eligible = [
        item for item in scored
        if item["active"] and item["stats"]["n"] < policy.min_live_signals
    ]
    if floor_eligible:
        floor_each = min(
            floor_each,
            policy.exploration_cost_cap_share / len(floor_eligible),
        )
    share_cap = (
        1.0 if active_count <= 1
        else policy.max_share_when_breadth_above_one
    )

    for item in scored:
        if not item["active"]:
            share = 0.0
        else:
            share = (
                item["score"] / total_score if total_score > 0 else 0.0
            )
            if item in floor_eligible:
                share = max(share, floor_each)
        # Weekly change cap against the previous shadow decision.
        previous_share = previous_shares.get(item["strategy_id"])
        if item["active"] and previous_share is not None and previous_share > 0:
            low = previous_share * (1.0 - policy.weekly_change_cap)
            high = previous_share * (1.0 + policy.weekly_change_cap)
            share = min(max(share, low), high)
        declared_cap = _finite(item["raw"].get("share_cap"))
        cap = share_cap
        if declared_cap is not None:
            cap = min(cap, max(0.0, declared_cap))
        item["share_cap_fraction"] = cap
        item["share_fraction"] = min(share, cap)

    total_share = sum(item["share_fraction"] for item in scored)
    if total_share > 1.0:
        # Scale down only: unused envelope is a legitimate outcome, the
        # budget is a ceiling, not a spending target.
        for item in scored:
            item["share_fraction"] /= total_share
        total_share = 1.0

    allocations: List[Dict[str, Any]] = []
    for item in scored:
        raw = item["raw"]
        share = item["share_fraction"]
        realized_vol = _finite(raw.get("realized_vol"))
        target_vol = _finite(raw.get("target_vol"))
        if realized_vol and realized_vol > 0 and target_vol and target_vol > 0:
            vol_multiplier = min(
                max(target_vol / realized_vol, policy.vol_multiplier_min),
                policy.vol_multiplier_max,
            )
            vol_source = "measured_shadow"
        else:
            vol_multiplier = 1.0
            vol_source = "unknown_neutral"
            if item["active"]:
                unknowns.append(
                    f"volatility_unknown:{item['strategy_id']}")
        relative = share * active_count if item["active"] else 0.0
        size_multiplier = min(relative * vol_multiplier, 1.0)
        if not item["active"]:
            size_multiplier = 0.0
        actual_multiplier = _finite(raw.get("actual_size_multiplier"))
        actual_risk_pct = _finite(raw.get("actual_risk_pct"))
        if actual_risk_pct is None:
            actual_risk_pct = OWNER_PER_TRADE_CAP_PCT
        would_be_risk_pct = min(
            OWNER_PER_TRADE_CAP_PCT, actual_risk_pct * size_multiplier)
        allocations.append({
            "strategy_id": item["strategy_id"],
            "venue": item["venue"],
            "status": item["status"],
            "share_fraction": _round(share),
            "share_cap_fraction": _round(item["share_cap_fraction"]),
            "risk_budget_pct_of_equity": _round(share * envelope_pct),
            "risk_budget_usd": _round(
                share * envelope_pct / 100.0 * equity_value, 2),
            "size_multiplier": _round(size_multiplier),
            "volatility_multiplier_shadow": _round(vol_multiplier),
            "volatility_source": vol_source,
            "actual_size_multiplier": _round(actual_multiplier),
            "actual_risk_pct": _round(actual_risk_pct),
            "would_be_risk_pct": _round(would_be_risk_pct),
            "exploration_floor_eligible": bool(item in floor_eligible),
            "exploration_floor_applied": bool(
                item in floor_eligible
                and abs(share - floor_each) < 1e-12),
            "documented_ev_r": _round(item["documented_ev_r"]),
            "sensitivity_ev_r": _round(item["sensitivity_ev_r"]),
            "cost_r": _round(item["cost_r"]),
            "cost_source": item["cost_source"],
            "live_n": item["stats"]["n"],
            "live_mean_r": _round(item["stats"]["mean_r"]),
            "posterior": item["posterior"],
        })

    return {
        **base_record,
        "ok": True,
        "reasons": [],
        "unknowns": unknowns,
        "equity": _round(equity_value, 2),
        "trailing_dd_pct": _round(dd_value),
        "daily_loss_pct": _round(daily_value),
        "ladder_multiplier": ladder,
        "envelope_pct_of_equity": _round(envelope_pct),
        "envelope_usd": _round(envelope_pct / 100.0 * equity_value, 2),
        "allocated_share_fraction": _round(total_share),
        "unallocated_share_fraction": _round(max(0.0, 1.0 - total_share)),
        "effective_breadth_note": (
            "breadth_1_size_multiplier_only" if active_count <= 1
            else "correlation_not_yet_measured"
        ),
        "allocations": allocations,
    }


def _outcome_groups(
    outcome_rows: Optional[Sequence[Dict[str, Any]]] = None,
    outcome_records: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[Tuple[str, str, str], Dict[str, Any]]:
    """Group register outcomes by (account, strategy, venue).

    Day rows come from the learning link's durable table shape; records
    are settled alert payloads with ``outcome.r``.  Accounts are never
    combined: each group is one account's evidence.
    """
    groups: Dict[Tuple[str, str, str], Dict[str, Any]] = {}

    def bucket(account: str, strategy: str, venue: str) -> Dict[str, Any]:
        key = (account, strategy, venue)
        return groups.setdefault(key, {
            "account": account, "strategy_id": strategy, "venue": venue,
            "n": 0, "total_r": 0.0, "gross_win_r": 0.0,
            "gross_loss_r": 0.0, "wins": 0, "losses": 0, "rs": [],
        })

    for row in outcome_rows or ():
        if not isinstance(row, dict):
            continue
        account = str(row.get("account_id") or row.get("account") or "")
        strategy = str(row.get("strategy_id") or "")
        venue = normalize_venue(row.get("venue")) or str(row.get("venue") or "")
        if not account or not strategy:
            continue
        group = bucket(account, strategy, venue)
        n = _finite(row.get("alerts_entered", row.get("live_n")))
        total = _finite(row.get("total_r", row.get("live_total_r")))
        group["n"] += int(n) if n else 0
        group["total_r"] += total or 0.0
        group["gross_win_r"] += _finite(row.get("gross_win_r")) or 0.0
        group["gross_loss_r"] += _finite(row.get("gross_loss_r")) or 0.0
        wins = _finite(row.get("won", row.get("wins")))
        losses = _finite(row.get("lost", row.get("losses")))
        group["wins"] += int(wins) if wins else 0
        group["losses"] += int(losses) if losses else 0

    for record in outcome_records or ():
        if not isinstance(record, dict):
            continue
        payload = record.get("payload")
        if isinstance(payload, dict):
            record = payload
        outcome = record.get("outcome")
        if not isinstance(outcome, dict):
            continue
        r_value = _finite(outcome.get("r"))
        if r_value is None:
            continue
        account = str(record.get("account") or record.get("account_id") or "")
        strategy = str(record.get("strategy_id") or "")
        venue = normalize_venue(record.get("venue")) or str(
            record.get("venue") or "")
        if not account or not strategy:
            continue
        group = bucket(account, strategy, venue)
        group["n"] += 1
        group["total_r"] += r_value
        group["rs"].append(r_value)
        if r_value > 0:
            group["gross_win_r"] += r_value
            group["wins"] += 1
        elif r_value < 0:
            group["gross_loss_r"] += -r_value
            group["losses"] += 1
    return groups


def _live_summary(group: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not group or not group.get("n"):
        return {
            "n": 0, "total_r": 0.0, "ev_r": None, "pf": None,
            "win_rate": None, "max_drawdown_r": None,
            "state": "no_live_evidence",
        }
    n = int(group["n"])
    total = float(group["total_r"])
    gross_win = float(group.get("gross_win_r") or 0.0)
    gross_loss = float(group.get("gross_loss_r") or 0.0)
    wins = int(group.get("wins") or 0)
    losses = int(group.get("losses") or 0)
    drawdown = None
    rs = group.get("rs") or []
    if rs:
        peak = 0.0
        running = 0.0
        worst = 0.0
        for value in rs:
            running += value
            peak = max(peak, running)
            worst = max(worst, peak - running)
        drawdown = worst
    return {
        "n": n,
        "total_r": _round(total),
        "ev_r": _round(total / n),
        "pf": _round(gross_win / gross_loss) if gross_loss > 0 else None,
        "win_rate": _round(wins / (wins + losses))
        if (wins + losses) else None,
        "max_drawdown_r": _round(drawdown),
        "state": "measured",
    }


def assess_decay(
    *,
    documented_ev_r: Optional[float],
    live: Dict[str, Any],
    thresholds: Dict[str, float] = DECAY_THRESHOLDS,
) -> Dict[str, Any]:
    """Descriptive decay assessment.  Proposes; never demotes."""
    n = int(live.get("n") or 0)
    live_ev = _finite(live.get("ev_r"))
    live_pf = _finite(live.get("pf"))
    ratio = None
    if documented_ev_r and documented_ev_r > 0 and live_ev is not None:
        ratio = live_ev / documented_ev_r
    enough = n >= int(thresholds["min_independent_signals"])
    alerts: List[str] = []
    proposals: List[str] = []
    if enough and ratio is not None and ratio < thresholds[
            "alert_decay_ratio_below"]:
        alerts.append("decay_ratio_below_alert_threshold")
    if enough and live_ev is not None and live_ev <= thresholds[
            "propose_share_reduction_live_ev_at_or_below"]:
        proposals.append("propose_share_reduction")
    if enough and live_pf is not None and live_pf < thresholds[
            "propose_withdrawal_review_pf_below"]:
        proposals.append("propose_withdrawal_review")
    if not enough:
        state = "insufficient_live_evidence"
    elif proposals:
        state = "decay_proposal"
    elif alerts:
        state = "decay_alert"
    else:
        state = "within_declared_thresholds"
    return {
        "state": state,
        "documented_ev_r": _round(documented_ev_r),
        "live_ev_r": _round(live_ev),
        "live_pf": _round(live_pf),
        "live_n": n,
        "decay_ratio": _round(ratio),
        "alerts": alerts,
        "proposals": proposals,
        "thresholds": dict(thresholds),
        "automatic_action": "none",
    }


def _entry_accounts(entry: Dict[str, Any]) -> List[str]:
    accounts = entry.get("_accounts") or entry.get("accounts")
    if isinstance(accounts, (list, tuple)) and accounts:
        return [str(item) for item in accounts]
    account = entry.get("_account") or entry.get("account")
    return [str(account)] if account else []


def build_model_files(
    clearance_entries: Sequence[Dict[str, Any]],
    *,
    registry_entries: Optional[Sequence[Dict[str, Any]]] = None,
    outcome_rows: Optional[Sequence[Dict[str, Any]]] = None,
    outcome_records: Optional[Sequence[Dict[str, Any]]] = None,
    history: Optional[Sequence[Dict[str, Any]]] = None,
    owner: str = "",
    review_cadence: str = "weekly",
    generated_at: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """Generate one model-risk file per cleared strategy scope.

    Built fresh from clearance entries (the governed baseline), registry
    entries (stage/validation) and register outcomes (live evidence).
    Nothing is hand-maintained here, so the file cannot drift from its
    sources; regenerating is the maintenance.
    """
    generated = _now_iso(_parse_time(generated_at))
    registry_by_id = {
        str(item.get("strategy_id")): item
        for item in (registry_entries or ())
        if isinstance(item, dict) and item.get("strategy_id")
    }
    groups = _outcome_groups(outcome_rows, outcome_records)
    files: List[Dict[str, Any]] = []
    seen = set()
    for entry in clearance_entries or ():
        if not isinstance(entry, dict):
            continue
        strategy_id = str(entry.get("strategy_id") or "")
        if not strategy_id:
            continue
        venue = normalize_venue(entry.get("_venue") or entry.get("venue")) \
            or entry.get("venue")
        accounts = _entry_accounts(entry)
        source_file = entry.get("_source_file") or entry.get("source_file")
        key = (strategy_id, str(venue), tuple(accounts), str(source_file))
        if key in seen:
            continue
        seen.add(key)
        evidence = entry.get("evidence")
        evidence = evidence if isinstance(evidence, dict) else {}
        sensitivity = evidence.get("sensitivity")
        sensitivity = sensitivity if isinstance(sensitivity, dict) else {}
        documented_ev = _finite(evidence.get("ev_r"))
        registry = registry_by_id.get(strategy_id, {})
        live_by_account: Dict[str, Any] = {}
        decay_by_account: Dict[str, Any] = {}
        for account in accounts:
            group = groups.get((account, strategy_id, str(venue)))
            summary = _live_summary(group)
            live_by_account[account] = summary
            decay_by_account[account] = assess_decay(
                documented_ev_r=documented_ev, live=summary)
        entry_history = [
            dict(item) for item in (history or ())
            if isinstance(item, dict)
            and str(item.get("strategy_id") or "") == strategy_id
        ]
        entry_history.append({
            "event": "clearance_adopted",
            "at": entry.get("cleared_at"),
            "by": entry.get("cleared_by"),
            "decision": entry.get("decision"),
            "condition": entry.get("condition"),
        })
        if entry.get("status") == "revoked":
            entry_history.append({
                "event": "clearance_revoked",
                "at": entry.get("revoked_at"),
                "reason": entry.get("revocation_reason"),
            })
        files.append({
            "schema": SCHEMA,
            "kind": "strategy_model_file",
            "generated_at": generated,
            "strategy_id": strategy_id,
            "asset": entry.get("asset"),
            "family": entry.get("family"),
            "venue": venue,
            "account_scope": accounts,
            "status": entry.get("status"),
            "decision": entry.get("decision"),
            "condition": entry.get("condition"),
            "owner": owner or entry.get("cleared_by") or "",
            "review_cadence": review_cadence,
            "clearance_evidence": {
                "source_file": source_file,
                "verdicts_file": evidence.get("verdicts_file"),
                "verdicts_sha256": evidence.get("verdicts_sha256"),
                "window_utc": evidence.get("window_utc"),
                "cleared_at": entry.get("cleared_at"),
                "cleared_by": entry.get("cleared_by"),
                "revoked_at": entry.get("revoked_at"),
                "revocation_reason": entry.get("revocation_reason"),
            },
            "documented_validation": {
                "trades": evidence.get("trades"),
                "win_rate": evidence.get("win_rate"),
                "ev_r": documented_ev,
                "pf": evidence.get("pf"),
                "max_drawdown_r": evidence.get("max_drawdown_r"),
                "oos_ev": evidence.get("oos_ev"),
                "walkforward": evidence.get("walkforward"),
                "survival": evidence.get("survival"),
                "gates_passed": evidence.get("gates_passed"),
                "sensitivity_ev_r": _finite(sensitivity.get("ev_r")),
                "sensitivity_pf": _finite(sensitivity.get("pf")),
                "sensitivity_core_ok": sensitivity.get("core_ok"),
            },
            "registry": {
                "stage": registry.get("stage")
                or evidence.get("registry_stage"),
                "variant_hash": registry.get("variant_hash"),
                "validation": registry.get("validation"),
                "live_performance": registry.get("live_performance"),
            },
            "live_by_account": live_by_account,
            "decay_by_account": decay_by_account,
            "limits": {
                "share_cap_fraction": None,
                "per_trade_cap_pct": OWNER_PER_TRADE_CAP_PCT,
                "stop_conditions": [
                    "decay thresholds in DECAY_THRESHOLDS propose; "
                    "governance decides",
                    "clearance revocation pins allocator share to zero",
                ],
            },
            "promotion_demotion_history": entry_history,
        })
    return files


def strategies_from_clearance(
    clearance_entries: Sequence[Dict[str, Any]],
    *,
    account: str,
    outcome_rows: Optional[Sequence[Dict[str, Any]]] = None,
    outcome_records: Optional[Sequence[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Allocator strategy inputs for one account from clearance+register."""
    groups = _outcome_groups(outcome_rows, outcome_records)
    strategies: List[Dict[str, Any]] = []
    for entry in clearance_entries or ():
        if not isinstance(entry, dict):
            continue
        if account not in _entry_accounts(entry):
            continue
        strategy_id = str(entry.get("strategy_id") or "")
        venue = normalize_venue(entry.get("_venue") or entry.get("venue")) \
            or entry.get("venue")
        group = groups.get((account, strategy_id, str(venue))) or {}
        strategies.append({
            "strategy_id": strategy_id,
            "venue": venue,
            "status": entry.get("status") or "active",
            "evidence": entry.get("evidence") or {},
            "live_rs": group.get("rs") or None,
            "live_n": group.get("n") or 0,
            "live_total_r": group.get("total_r") or 0.0,
            "gross_win_r": group.get("gross_win_r"),
            "gross_loss_r": group.get("gross_loss_r"),
            "won": group.get("wins"),
            "lost": group.get("losses"),
        })
    return strategies


def propose_decay_lessons(
    model_files: Sequence[Dict[str, Any]],
    *,
    day: str,
    recorded_at: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """Draft proposed lessons for crossed decay thresholds.

    Mirrors the learning link's shape: deterministic lesson id including
    account/strategy/venue, full numbers in evidence refs, a governance
    question as the pending decision, status always ``proposed``.
    """
    from operations.learning_core import build_lesson

    drafts: List[Dict[str, Any]] = []
    for model in model_files or ():
        if not isinstance(model, dict):
            continue
        strategy_id = str(model.get("strategy_id") or "")
        venue = str(model.get("venue") or "")
        for account, decay in (model.get("decay_by_account") or {}).items():
            if not isinstance(decay, dict):
                continue
            proposals = decay.get("proposals") or []
            alerts = decay.get("alerts") or []
            if not proposals and not alerts:
                continue
            statement = (
                f"Alpha decay check {strategy_id} on {venue} account "
                f"{account}: live EV {decay.get('live_ev_r')}R on "
                f"{decay.get('live_n')} entered signals vs documented "
                f"{decay.get('documented_ev_r')}R "
                f"(decay ratio {decay.get('decay_ratio')}, "
                f"live PF {decay.get('live_pf')}); "
                f"alerts={alerts} proposals={proposals}. "
                "No automatic action was taken."
            )
            material = "|".join(
                [str(day), str(account), strategy_id, venue, statement])
            lesson_id = "lesson-" + hashlib.sha256(
                material.encode("utf-8")).hexdigest()[:12]
            drafts.append(build_lesson(
                day=str(day),
                statement=statement,
                strategy_id=strategy_id,
                account_id=str(account),
                evidence_refs={
                    "kind": "alpha_decay_assessment",
                    "venue": venue,
                    "decay": decay,
                    "clearance_evidence": model.get("clearance_evidence"),
                },
                pending_decision=(
                    "Governance: reduce this strategy's risk-budget share, "
                    "open a withdrawal review, or keep it unchanged? "
                    "The monitor proposes only."
                ),
                owner=str(model.get("owner") or ""),
                source="alpha_decay",
                recorded_at=recorded_at,
                lesson_id=lesson_id,
            ))
    return drafts


def record_decay_lessons(
    drafts: Sequence[Dict[str, Any]],
    *,
    store: Any = None,
    session: Any = None,
) -> Dict[str, Any]:
    """Record decay lesson drafts fail-closed, per draft.

    A store or an explicit live session is required: without one the
    drafts are reported skipped rather than silently written to a test
    store.  Recording a proposal changes no clearance, stage, or size.
    """
    if store is None and session is None:
        return {
            "recorded": 0,
            "skipped": [{
                "lesson_id": str((draft or {}).get("lesson_id") or "") or None,
                "reason": "store_unconfigured",
            } for draft in drafts or []],
        }
    if store is None:
        from persistence.repositories import LearningLessonRepository

        try:
            store = LearningLessonRepository(session)
        except Exception:  # noqa: BLE001 - fail-closed by design
            return {
                "recorded": 0,
                "skipped": [{
                    "lesson_id": str(
                        (draft or {}).get("lesson_id") or "") or None,
                    "reason": "record_failed: the store could not be opened",
                } for draft in drafts or []],
            }
    recorded = 0
    skipped: List[Dict[str, Any]] = []
    for draft in drafts or []:
        lesson_id = str((draft or {}).get("lesson_id") or "")
        try:
            store.save(dict(draft))
            recorded += 1
        except Exception:  # noqa: BLE001 - fail-closed by design
            skipped.append({
                "lesson_id": lesson_id or None,
                "reason": "record_failed: the draft was not stored",
            })
    return {"recorded": recorded, "skipped": skipped}


def run_shadow_for_account(
    *,
    account: Dict[str, Any],
    clearance_entries: Sequence[Dict[str, Any]],
    equity: Optional[float],
    trailing_dd_pct: Optional[float],
    daily_loss_pct: float = 0.0,
    registry_entries: Optional[Sequence[Dict[str, Any]]] = None,
    outcome_rows: Optional[Sequence[Dict[str, Any]]] = None,
    outcome_records: Optional[Sequence[Dict[str, Any]]] = None,
    history: Optional[Sequence[Dict[str, Any]]] = None,
    as_of: Optional[Any] = None,
    inputs_observed_at: Optional[Any] = None,
    previous: Optional[Dict[str, Any]] = None,
    plan: Any = None,
    entitlements: Optional[Iterable[Any]] = None,
    policy: AllocatorPolicy = DEFAULT_POLICY,
) -> Dict[str, Any]:
    """One shadow pass for any account, by the unified model.

    The same function serves December, FundingPips, FundedNext, CEX and
    a fresh registration with no cleared strategies yet (attachment
    present, allocation fail-closed with a named reason, no model files
    invented).  Manual-only accounts get the identical bundle as
    advisory proposals for the human who executes.
    """
    account_key = str(
        account.get("account_id")
        or account.get("login")
        or account.get("venue_login")
        or account.get("name")
        or ""
    ).strip()
    attachment = attachment_for_account(
        account, plan=plan, entitlements=entitlements)
    scoped_entries = [
        entry for entry in (clearance_entries or ())
        if isinstance(entry, dict)
        and account_key in _entry_accounts(entry)
    ]
    model_files = build_model_files(
        scoped_entries,
        registry_entries=registry_entries,
        outcome_rows=outcome_rows,
        outcome_records=outcome_records,
        history=history,
        generated_at=as_of,
    )
    strategies = strategies_from_clearance(
        scoped_entries,
        account=account_key,
        outcome_rows=outcome_rows,
        outcome_records=outcome_records,
    )
    allocation = propose_allocation(
        account=account,
        strategies=strategies,
        equity=equity,
        trailing_dd_pct=trailing_dd_pct,
        daily_loss_pct=daily_loss_pct,
        as_of=as_of,
        inputs_observed_at=inputs_observed_at,
        previous=previous,
        policy=policy,
    )
    day = _now_iso(_parse_time(as_of))[:10]
    decay_lessons = propose_decay_lessons(model_files, day=day)
    return {
        "schema": SCHEMA,
        "kind": "shadow_bundle",
        "account": account_key or None,
        "attachment": attachment,
        "model_files": model_files,
        "allocation": allocation,
        "decay_lesson_proposals": decay_lessons,
        "live_effect": "none",
    }


def write_shadow_artifacts(
    bundle: Dict[str, Any], output_dir: Any,
) -> Dict[str, Any]:
    """Write a shadow bundle to an explicit directory.  Nothing else.

    Model files land one JSON per strategy scope; the allocation
    decision and decay proposals land beside them.  The caller chooses
    the directory; this function never writes into live config.
    """
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    written: List[str] = []
    for model in bundle.get("model_files") or ():
        strategy = str(model.get("strategy_id") or "unknown")
        venue = str(model.get("venue") or "unknown")
        scope = "-".join(model.get("account_scope") or ["unscoped"])
        name = f"model-{strategy.replace(':', '_')}-{venue}-{scope}.json"
        path = root / name
        path.write_text(
            json.dumps(model, indent=2, sort_keys=True, default=str),
            encoding="utf-8")
        written.append(str(path))
    for filename, payload in (
        ("shadow-allocation.json", bundle.get("allocation")),
        ("decay-lesson-proposals.json",
         bundle.get("decay_lesson_proposals")),
        ("attachment.json", bundle.get("attachment")),
    ):
        path = root / filename
        path.write_text(
            json.dumps(payload, indent=2, sort_keys=True, default=str),
            encoding="utf-8")
        written.append(str(path))
    return {"written": written}


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Shadow CLI: read clearance files, print/write a shadow bundle.

    Read-only against live state.  Equity and drawdown are explicit
    inputs -- the CLI never guesses them from a live engine.
    """
    parser = argparse.ArgumentParser(
        description="Institutional-balance shadow allocator (propose-only)")
    parser.add_argument("--account", required=True)
    parser.add_argument("--venue", default=None)
    parser.add_argument("--execution-mode", default=None)
    parser.add_argument("--equity", type=float, default=None)
    parser.add_argument("--trailing-dd-pct", type=float, default=None)
    parser.add_argument("--daily-loss-pct", type=float, default=0.0)
    parser.add_argument("--outcomes-json", default=None,
                        help="JSON list of register outcome day rows")
    parser.add_argument("--output-dir", default=None)
    args = parser.parse_args(argv)

    from operations.clearance_index import load_clearance_index

    index = load_clearance_index()
    entries = list(index.active_entries) + list(index.revoked_entries)
    outcome_rows = None
    if args.outcomes_json:
        outcome_rows = json.loads(
            Path(args.outcomes_json).read_text(encoding="utf-8"))
    account: Dict[str, Any] = {"account_id": args.account}
    if args.venue:
        account["venue"] = args.venue
    if args.execution_mode:
        account["execution_mode"] = args.execution_mode
    bundle = run_shadow_for_account(
        account=account,
        clearance_entries=entries,
        equity=args.equity,
        trailing_dd_pct=args.trailing_dd_pct,
        daily_loss_pct=args.daily_loss_pct,
        outcome_rows=outcome_rows,
    )
    if args.output_dir:
        bundle["artifacts"] = write_shadow_artifacts(
            bundle, args.output_dir)
    print(json.dumps(bundle, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
