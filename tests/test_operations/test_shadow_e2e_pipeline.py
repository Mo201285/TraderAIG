import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest

from operations.shadow_e2e_pipeline import STAGES, run_many, run_shadow_pipeline

ACCOUNT = {"account_id": "acct-shadow-1", "alias": "shadow-a", "equity": 1000.0,
           "peak_equity": 1000.0, "daily_pnl": 0.0, "gross_notional": 0.0,
           "net_notional": 0.0, "margin_used": 0.0,
           "reconciliation_breaks": [], "unknown_orders": 0,
           "feed_age_s": 1.0, "clock_skew_s": 0.0,
           "messages_last_minute": 0}
PROPOSAL = {"strategy_id": "BF1", "mechanism": "pullback continuation",
            "sealed_sha256": "b563986d"}
CANDLES = [{"known_at": "2026-12-22T16:00:00Z", "close": 1.0700},
           {"known_at": "2026-12-22T17:00:00Z", "close": 1.07083}]
INTENT = {"intent_id": "i1", "action": "open", "symbol": "EURUSD",
          "side": "buy", "quantity": 0.02, "notional": 2141.0 / 100,
          "stop_risk_amount": 5.0, "margin_required": 10.0,
          "price": 1.07083, "reference_mid": 1.0708}
FILL = {"price": 1.07083, "fee": None, "commission": None,
        "decision_quote": {"bid": 1.07078, "ask": 1.07083},
        "submit_quote": {"bid": 1.07078, "ask": 1.07083}}
LEARNING = {"trade_ref": "virtual-i1", "strategy_id": "BF1",
            "symbol": "EURUSD"}


def _run(**over):
    kw = dict(account=dict(ACCOUNT), proposal=dict(PROPOSAL),
              candles=list(CANDLES), intent=dict(INTENT),
              virtual_fill=dict(FILL), learning_evidence=dict(LEARNING),
              decision_ts="2026-12-22T17:01:00Z")
    kw.update(over)
    return run_shadow_pipeline(**kw)


def test_full_chain_all_stages_shadow_only():
    r = _run()
    assert [s["stage"] for s in r["stages"]] == list(STAGES)
    assert all(s["live_effect"] == "none" for s in r["stages"])
    assert len(r["audit_chain"]) == len(STAGES)
    gov = r["stages"][3]
    assert gov["approve_enabled"] is False  # simulation pending
    assert gov["decision_recorded"] is False
    assert gov["clearance_granted"] is False
    assert r["stages"][5]["pre_governance"] is True
    assert r["stages"][6]["reconcile"]["reconciled"] is True
    payload = r["stages"][8]["payload"]
    assert "315246986" not in str(payload)


def test_passed_simulation_enables_approval_only():
    r = _run(simulation_evidence={"passed": True, "checks": ["ok"]})
    assert r["stages"][2]["status"] == "gate_passed"
    assert r["stages"][3]["approve_enabled"] is True
    assert r["stages"][3]["clearance_granted"] is False


def test_risk_gate_would_block_stops_virtual_fill():
    bad = dict(INTENT, stop_risk_amount=500.0)
    r = _run(intent=bad)
    assert r["stages"][4]["status"] == "would_block"
    assert r["stages"][5]["status"] == "would_block"
    assert r["stages"][6]["status"] == "insufficient_data"


def test_lookahead_and_missing_data_named():
    r = _run(decision_ts="2026-12-22T16:30:00Z")
    assert r["stages"][0]["status"] == "blocked"
    r2 = _run(candles=[])
    assert r2["stages"][0]["status"] == "insufficient_data"


def test_cloud_governance_refused_and_accounts_never_combined():
    with pytest.raises(ValueError, match="cloud_never_governs"):
        _run(origin="cloud_governance")
    out = run_many([
        dict(account=dict(ACCOUNT), proposal=dict(PROPOSAL),
             candles=list(CANDLES), intent=dict(INTENT)),
        dict(account={**ACCOUNT, "account_id": "acct-shadow-2"},
             proposal=dict(PROPOSAL), candles=list(CANDLES),
             intent=dict(INTENT)),
    ])
    assert set(out["accounts"]) == {"acct-shadow-1", "acct-shadow-2"}
    assert out["combined_totals"] is None
