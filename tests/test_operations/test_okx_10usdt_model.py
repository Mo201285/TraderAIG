"""Unified 10-USDT OKX model: one model, access by plan entitlements."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.okx_10usdt_model import okx_10usdt_model_snapshot


def test_unified_model_access_follows_plan_entitlements():
    free = okx_10usdt_model_snapshot(
        plan="free",
        entitlements=["read_only"], subscription_status="active")
    assert free["availability"] == {
        "audience": "all_okx_users", "unified_model": True,
        "access_by_plan_entitlements": True, "all_plans_equal": False,
        "each_user_own_personal_account_only": True,
        "shared_account": False, "shared_data_service": False}
    assert free["caller_access"]["plan"] == "free"
    feats = free["caller_access"]["features"]
    assert feats["model_card"]["enabled"] is True
    assert feats["shadow_ledger_view"]["enabled"] is False
    assert feats["shadow_ledger_view"]["locked_reason"] == (
        "requires_can_trade")
    assert feats["api_access"]["enabled"] is False

    starter = okx_10usdt_model_snapshot(
        plan="starter",
        entitlements=["can_trade"], subscription_status="active")
    sfeats = starter["caller_access"]["features"]
    assert sfeats["model_card"]["enabled"] is True
    assert sfeats["shadow_ledger_view"]["enabled"] is True
    assert sfeats["learning_proposals_view"]["enabled"] is True
    assert sfeats["multi_account_shadow"]["enabled"] is False

    pro = okx_10usdt_model_snapshot(
        plan="pro",
        entitlements=["can_trade", "can_copy", "multi_account"],
        subscription_status="active")
    pfeats = pro["caller_access"]["features"]
    assert pfeats["multi_account_shadow"]["enabled"] is True
    assert pfeats["copy_shadow"]["enabled"] is True
    assert pfeats["api_access"]["enabled"] is False

    inst = okx_10usdt_model_snapshot(
        plan="institutional",
        entitlements=["can_trade", "can_copy", "can_manage_risk",
                      "read_only", "multi_account", "api_access",
                      "challenge_management"],
        subscription_status="active")
    assert all(f["enabled"]
               for f in inst["caller_access"]["features"].values())
    assert inst["plan_matrix"]["free"] == ["model_card"]
    assert "api_access" in inst["plan_matrix"]["institutional"]


def test_personal_demo_paper_shadow_without_licence_gate():
    snap = okx_10usdt_model_snapshot(plan="pro",
                                     entitlements=["can_trade"])
    assert snap["cells"] == ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"]
    assert snap["account_size_usdt"] == 10.0
    assert snap["rules"]["max_leverage"] == 2.0
    assert snap["rules"]["total_risk_cap_pct_equity"] == 1.0
    summary = snap["personal_account_summary"]
    assert summary["scope"] == "own_personal_okx_account_only"
    assert summary["environment"] == "demo"
    assert summary["mode"] == "paper_shadow"
    assert summary["other_users_included"] is False
    assert snap["shadow"]["state"] == "ready_personal_demo_paper_shadow"
    assert snap["shadow"]["orders"] == "none"
    assert snap["shadow"]["okx_demo_prices_are_market_evidence"] is False
    assert snap["data_use"] == {
        "scope": "personal_own_account_summary",
        "licence_gate": "not_required",
        "reason": "each_user_operates_only_own_personal_okx_account",
        "shared_data_service": False,
        "redistribution": "none"}
    assert "licence_gate" not in snap
    assert snap["learning"]["mode"] == "propose_only"
    assert snap["learning"]["proposal"] is None
    assert snap["clearance"] == "none"
    assert snap["live_consent"] == "none"
    assert snap["execution"] == "none"
    assert snap["live_effect"] == "none"


def test_endpoint_scopes_access_to_caller_plan():
    api = (Path(__file__).resolve().parents[2]
           / "operations" / "api.py").read_text(encoding="utf-8")
    start = api.index('@app.get("/models/okx-10usdt")')
    end = api.index('@app.get("/ops/edge-breadth")', start)
    route = api[start:end]
    assert "_acting_actor()" in route
    assert "effective_entitlements" in route
    assert "plan=user.plan.value" in route
