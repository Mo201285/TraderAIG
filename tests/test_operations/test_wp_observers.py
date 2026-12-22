"""WP observer wiring: existing measurements -> WP-1..WP-5, shadow."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.wp_observers import observe_account, observe_many, read_jsonl

NOW = datetime(2026, 12, 22, 3, 0, tzinfo=timezone.utc)


def _attempt(**over):
    base = {
        "attempt_id": "o1", "account_id": "a1", "venue": "mt5",
        "symbol": "BTCUSD", "side": "buy", "quantity": 0.1,
        "strategy_id": "v3", "state": "filled",
        "venue_order_id": "V1",
        "quote": {"bid": 100.0, "ask": 100.2},
        "submit_quote": {"bid": 100.1, "ask": 100.3},
        "fills": [{"price": 100.35, "quantity": 0.1}],
        "decision_time": (NOW - timedelta(seconds=2)).isoformat(),
        "submit_time": (NOW - timedelta(seconds=1)).isoformat(),
        "ack_time": (NOW - timedelta(milliseconds=1500)).isoformat(),
    }
    base.update(over)
    return base


def _records(**over):
    base = {
        "telemetry_attempts": [_attempt()],
        "venue_orders": [{"venue_order_id": "V1", "symbol": "BTCUSD",
                          "side": "buy", "filled_quantity": 0.1,
                          "state": "filled"}],
        "account_snapshot": {
            "equity": 100000.0, "peak_equity": 100000.0,
            "daily_pnl": 0.0, "gross_notional": 0.0,
            "net_notional": 0.0, "margin_used": 0.0,
            "clock_skew_s": 0.5, "messages_last_minute": 1,
            "feed_age_s": 2.0},
        "gate_intents": [{
            "action": "open", "symbol": "BTCUSD", "side": "buy",
            "notional": 1000.0, "stop_risk_amount": 500.0,
            "margin_required": 100.0, "price": 100.2,
            "reference_mid": 100.1}],
        "trading_windows": [{
            "account_id": "a1", "would_block": False,
            "recorded_at": (NOW - timedelta(seconds=60)).isoformat()}],
        "brightfunded": [{
            "account_id": "a1", "would_block": True,
            "recorded_at": (NOW - timedelta(seconds=120)).isoformat()}],
        "funding": [{
            "account_id": "a1", "actual_fee": None,
            "recorded_at": (NOW - timedelta(seconds=30)).isoformat()}],
        "identity": [{"account_id": "a1", "connected": True,
                      "account_matches": True}],
        "backend_probes": [{"ok": True, "latency_ms": 120.0},
                           {"ok": False, "latency_ms": 10000.0}],
        "kill_drill": {
            "open_orders": [{"id": "x1"}, {"id": "m1", "manual": True}],
            "ack_ms": {"x1": 300.0}},
    }
    base.update(over)
    return base


def test_full_observation_feeds_all_five_shadow_only():
    out = observe_account("a1", _records(), now=NOW)
    assert out["allowed"] is True and out["live_effect"] == "none"
    assert out["combined_across_accounts"] is False
    assert out["wp1_ledger"]["reconciliation"]["reconciled"] is True
    assert out["wp1_ledger"]["new_risk"]["would_block"] is False
    assert out["wp2_tca"]["decomposed"][0]["account_id"] == "a1"
    # MT5 commission absence stays a named gap, never zero.
    assert "commission_not_exposed_by_mt5_api" in \
        out["wp2_tca"]["decomposed"][0]["unknown"]
    assert "actual_account_fees_unavailable_named_null" in out["gaps"]
    assert out["wp3_hard_gate"]["verdicts"][0]["would_block"] is False
    assert out["wp4_kill"]["drill"]["drill_passed"] is True
    assert out["wp4_kill"]["drill"]["manual_untouched"] == ["m1"]
    slo = {r["name"]: r for r in out["wp5_slo"]["slos"]}
    assert slo["intent_to_ack_latency"]["total"] == 1
    assert slo["backend_probe_response"]["good"] == 1
    assert slo["backend_probe_response"]["total"] == 2
    assert slo["unknown_state_orders"]["status"] == "within_budget"
    # Break age has no age evidence: insufficient, never success.
    assert slo["reconciliation_break_age"]["status"] == \
        "insufficient_data"
    assert out["sources"]["brightfunded_would_block"] == 1


def test_missing_everything_is_named_never_zero_or_success():
    out = observe_account("a1", {}, now=NOW)
    assert out["wp1_ledger"]["reconciliation"]["status"] == \
        "insufficient_data"
    assert out["wp3_hard_gate"]["status"] == "insufficient_data"
    assert out["wp4_kill"]["drill"]["status"] == "insufficient_data"
    assert all(r["status"] == "insufficient_data"
               for r in out["wp5_slo"]["slos"])
    assert "insufficient_data:telemetry_attempts" in out["gaps"]
    assert out["allowed"] is True and out["live_effect"] == "none"


def test_unknown_order_and_identity_mismatch_would_block_and_request():
    records = _records(
        telemetry_attempts=[_attempt(state="unknown", fills=[],
                                     venue_order_id=None)],
        venue_orders=[],
        identity=[{"account_id": "a1", "connected": True,
                   "account_matches": False}],
        kill_drill=None)
    out = observe_account("a1", records, now=NOW)
    assert out["wp1_ledger"]["new_risk"]["would_block"] is True
    assert out["wp1_ledger"]["close_reduce"]["would_block"] is False
    assert out["wp3_hard_gate"]["verdicts"][0]["would_block"] is True
    assert "unknown_order_present" in \
        out["wp3_hard_gate"]["verdicts"][0]["reasons"]
    kill = out["wp4_kill"]
    assert kill["state"] == "halt_requested"
    assert kill["open"]["would_block"] is True
    assert kill["close"]["would_block"] is False
    assert kill["manual_open"]["would_block"] is False
    assert kill["audit_valid"] is True
    slo = {r["name"]: r for r in out["wp5_slo"]["slos"]}
    assert slo["unknown_state_orders"]["status"] == "breached"


def test_foreign_records_excluded_and_accounts_never_combined():
    records = _records()
    records["telemetry_attempts"] = [
        _attempt(), _attempt(attempt_id="o2", account_id="a2")]
    out = observe_many({"a1": records, "a2": {}}, now=NOW)
    assert out["combined_across_accounts"] is False
    assert out["accounts"]["a1"]["wp1_ledger"]["orders"] == 1
    assert "foreign_record_excluded:telemetry_attempts" in \
        out["accounts"]["a1"]["gaps"]
    assert out["accounts"]["a2"]["wp1_ledger"]["orders"] == 0


def test_manual_intent_never_judged_by_gate():
    records = _records(gate_intents=[{
        "action": "open", "manual": True, "notional": 10 ** 9}])
    out = observe_account("a1", records, now=NOW)
    verdict = out["wp3_hard_gate"]["verdicts"][0]
    assert verdict["would_block"] is False
    assert verdict["manual_untouched"] is True


def test_read_jsonl_tail_and_missing_file(tmp_path):
    path = tmp_path / "shadow.jsonl"
    path.write_text('{"a": 1}\nnot json\n{"a": 2}\n', encoding="utf-8")
    assert read_jsonl(path) == [{"a": 1}, {"a": 2}]
    assert read_jsonl(path, limit=1) == [{"a": 2}]
    assert read_jsonl(tmp_path / "absent.jsonl") == []
