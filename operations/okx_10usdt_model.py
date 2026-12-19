"""Unified 10-USDT OKX perpetual model surface (2026-12-20).

One unified model integrated into the site for every OKX user, with
access according to each user's plan entitlements -- plans are NOT
equal (Mohamed's correction, 2026-12-20).  The sealed research model
(H1 Donchian-20 + EMA50, isolated margin, <=2x, total risk incl. fees
and adverse funding <= 1% of a 10-USDT account) runs in shadow with
learning propose-only; what a user may see/use of it follows their
plan's entitlements:

* free (read_only): the model card, rules and shadow summary.
* starter (can_trade): + shadow ledger and learning-proposal views.
* pro (+can_copy, multi_account): + multi-account shadow and copy
  shadow views.
* institutional (all entitlements): + API access and risk-management
  view.

Hard boundaries, stated in the payload itself:

* No order, clearance, live consent or execution path exists here, on
  any plan.  Demo first; any real activation stays behind a qualified
  shadow measurement, the live-stream simulation gate, a governance
  decision and separate live consent.
* Each user operates only their own personal OKX account and sees
  only their own account summary (Mohamed, 2026-12-20): there is no
  shared account, no shared data service and no shared-data licence
  gate on the personal demo paper/shadow summary.  OKX Demo prices
  are a separate environment and are never labelled market evidence
  for promotion or clearance.
* Learning proposes only: no governance review is even proposed
  before 30 closed shadow trades without liquidation/risk breach,
  and a proposal promotes, clears and executes nothing.
"""

from __future__ import annotations

from typing import Dict, Iterable, Optional

MODEL_ID = "okx-10usdt-perpetual-donchian-h1"
CELLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT")

# Feature -> entitlement that unlocks it.  The model is one; access is
# per plan, never plan-equal.
FEATURE_ENTITLEMENTS = {
    "model_card": "read_only",
    "shadow_ledger_view": "can_trade",
    "learning_proposals_view": "can_trade",
    "multi_account_shadow": "multi_account",
    "copy_shadow": "can_copy",
    "risk_management_view": "can_manage_risk",
    "api_access": "api_access",
}

PLAN_MATRIX = {
    "free": ["model_card"],
    "starter": ["model_card", "shadow_ledger_view",
                "learning_proposals_view"],
    "pro": ["model_card", "shadow_ledger_view",
            "learning_proposals_view", "multi_account_shadow",
            "copy_shadow"],
    "institutional": sorted(FEATURE_ENTITLEMENTS),
}


def okx_10usdt_model_snapshot(
        plan: Optional[str] = None,
        entitlements: Iterable[str] = (),
        subscription_status: Optional[str] = None) -> Dict:
    """The unified model surface, scoped to the caller's plan.

    The summary is the caller's own personal OKX account only; no
    other user's account, data or summary is ever included.
    """
    held = set(entitlements)
    # Any active trading entitlement also reads the card: read_only is
    # the free tier's only entitlement, higher plans replace it.
    if held & {"can_trade", "multi_account", "api_access"}:
        held.add("read_only")
    features = {
        name: {
            "entitlement": entitlement,
            "enabled": entitlement in held,
            "locked_reason": (None if entitlement in held else
                              f"requires_{entitlement}"),
        }
        for name, entitlement in FEATURE_ENTITLEMENTS.items()
    }
    return {
        "ok": True,
        "model_id": MODEL_ID,
        "venue": "okx",
        "environment": "demo_first",
        "availability": {
            "audience": "all_okx_users",
            "unified_model": True,
            "access_by_plan_entitlements": True,
            "all_plans_equal": False,
            "each_user_own_personal_account_only": True,
            "shared_account": False,
            "shared_data_service": False,
        },
        "caller_access": {
            "plan": plan,
            "subscription_status": subscription_status,
            "entitlements": sorted(held),
            "features": features,
        },
        "plan_matrix": PLAN_MATRIX,
        "account_size_usdt": 10.0,
        "cells": list(CELLS),
        "rules": {
            "timeframe": "H1",
            "signal": "donchian_20_breakout_ema50_slope",
            "entry": "next_h1_open",
            "stop": "max(1.0_atr14, 0.60pct_entry); above 1.20pct refused",
            "target_r": 1.5,
            "time_exit_bars": 8,
            "max_entries_per_day": 2,
            "max_open_positions": 1,
            "cooldown_bars": 4,
            "margin": "isolated",
            "max_leverage": 2.0,
            "total_risk_cap_pct_equity": 1.0,
            "daily_loss_halt_pct": 3.0,
            "trailing_drawdown_halt_pct": 10.0,
            "max_funding_settlements": 1,
        },
        "personal_account_summary": {
            "scope": "own_personal_okx_account_only",
            "environment": "demo",
            "mode": "paper_shadow",
            "account_size_usdt": 10.0,
            "closed_trades": 0,
            "orders": "none",
            "other_users_included": False,
        },
        "shadow": {
            "state": "ready_personal_demo_paper_shadow",
            "mode": "paper_shadow",
            "closed_trades": 0,
            "orders": "none",
            "okx_demo_prices_are_market_evidence": False,
        },
        "data_use": {
            "scope": "personal_own_account_summary",
            "licence_gate": "not_required",
            "reason": "each_user_operates_only_own_personal_okx_account",
            "shared_data_service": False,
            "redistribution": "none",
        },
        "learning": {
            "mode": "propose_only",
            "closed_shadow_trades": 0,
            "governance_review_threshold": 30,
            "proposal": None,
        },
        "clearance": "none",
        "live_consent": "none",
        "execution": "none",
        "live_effect": "none",
    }
