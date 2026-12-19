"""Unified 10-USDT OKX model: one model, access by plan entitlements."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.okx_10usdt_model import okx_10usdt_model_snapshot


def test_unified_model_access_follows_plan_entitlements():
    free = okx_10usdt_model_snapshot(
        licence_reference="", plan="free",
        entitlements=["read_only"], subscription_status="active")
    assert free["availability"] == {
        "audience": "all_okx_users", "unified_model": True,
        "access_by_plan_entitlements": True, "all_plans_equal": False}
    assert free["caller_access"]["plan"] == "free"
    feats = free["caller_access"]["features"]
    assert feats["model_card"]["enabled"] is True
    assert feats["shadow_ledger_view"]["enabled"] is False
    assert feats["shadow_ledger_view"]["locked_reason"] == (
        "requires_can_trade")
    assert feats["api_access"]["enabled"] is False

    starter = okx_10usdt_model_snapshot(
        licence_reference="", plan="starter",
        entitlements=["can_trade"], subscription_status="active")
    sfeats = starter["caller_access"]["features"]
    assert sfeats["model_card"]["enabled"] is True
    assert sfeats["shadow_ledger_view"]["enabled"] is True
    assert sfeats["learning_proposals_view"]["enabled"] is True
    assert sfeats["multi_account_shadow"]["enabled"] is False

    pro = okx_10usdt_model_snapshot(
        licence_reference="", plan="pro",
        entitlements=["can_trade", "can_copy", "multi_account"],
        subscription_status="active")
    pfeats = pro["caller_access"]["features"]
    assert pfeats["multi_account_shadow"]["enabled"] is True
    assert pfeats["copy_shadow"]["enabled"] is True
    assert pfeats["api_access"]["enabled"] is False

    inst = okx_10usdt_model_snapshot(
        licence_reference="", plan="institutional",
        entitlements=["can_trade", "can_copy", "can_manage_risk",
                      "read_only", "multi_account", "api_access",
                      "challenge_management"],
        subscription_status="active")
    assert all(f["enabled"]
               for f in inst["caller_access"]["features"].values())
    assert inst["plan_matrix"]["free"] == ["model_card"]
    assert "api_access" in inst["plan_matrix"]["institutional"]


def test_shadow_licence_and_learning_boundaries_on_every_plan():
    snap = okx_10usdt_model_snapshot(licence_reference="", plan="pro",
                                     entitlements=["can_trade"])
    assert snap["cells"] == ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"]
    assert snap["account_size_usdt"] == 10.0
    assert snap["rules"]["max_leverage"] == 2.0
    assert snap["rules"]["total_risk_cap_pct_equity"] == 1.0
    assert snap["shadow"]["orders"] == "none"
    assert snap["shadow"]["okx_demo_prices_are_market_evidence"] is False
    assert snap["licence_gate"]["state"] == "blocked"
    assert snap["licence_gate"]["reason"] == (
        "perpetual_data_licence_evidence_missing")
    assert snap["learning"]["mode"] == "propose_only"
    assert snap["learning"]["proposal"] is None
    assert snap["clearance"] == "none"
    assert snap["live_consent"] == "none"
    assert snap["execution"] == "none"
    assert snap["live_effect"] == "none"


def test_licence_reference_opens_gate_state_but_never_execution():
    snap = okx_10usdt_model_snapshot(licence_reference="licence-ref-1")
    assert snap["licence_gate"]["state"] == "reference_present"
    assert snap["licence_gate"]["reason"] is None
    assert snap["shadow"]["orders"] == "none"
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
