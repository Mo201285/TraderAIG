"""WP-3 hard gate + WP-4 kill: every veto, risk-reducing, drill."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.hard_gate import (  # noqa: E402
    GateLimits, evaluate, evaluate_many, ladder_scale)
from operations.kill_switch import KillSwitch  # noqa: E402


def _account(**over):
    base = {
        "account_id": "acct-a", "equity": 100_000.0,
        "peak_equity": 100_000.0, "daily_pnl": 0.0,
        "gross_notional": 0.0, "net_notional": 0.0, "margin_used": 0.0,
        "reconciliation_breaks": [], "unknown_orders": 0,
        "feed_age_s": 1.0, "clock_skew_s": 0.5,
        "messages_last_minute": 1,
    }
    base.update(over)
    return base


def _intent(**over):
    base = {
        "action": "open", "symbol": "BTCUSD", "side": "buy",
        "notional": 10_000.0, "stop_risk_amount": 500.0,
        "margin_required": 1_000.0, "price": 100.0,
        "reference_mid": 100.0, "manual": False,
    }
    base.update(over)
    return base


def test_clean_intent_passes_shadow():
    v = evaluate(_intent(), _account())
    assert v["would_block"] is False and v["reasons"] == []
    assert v["allowed"] is True and v["live_effect"] == "none"


def test_each_exposure_veto_by_name():
    assert "order_notional_limit" in evaluate(
        _intent(notional=150_000.0), _account())["reasons"]
    assert "gross_notional_limit" in evaluate(
        _intent(), _account(gross_notional=195_000.0))["reasons"]
    assert "net_notional_limit" in evaluate(
        _intent(), _account(net_notional=95_000.0))["reasons"]
    # A sell against a long net reduces it: no net veto.
    assert "net_notional_limit" not in evaluate(
        _intent(side="sell"), _account(net_notional=95_000.0))["reasons"]
    assert "margin_at_risk_limit" in evaluate(
        _intent(margin_required=60_000.0), _account())["reasons"]


def test_risk_template_and_ladder_vetoes():
    assert "stop_risk_limit" in evaluate(
        _intent(stop_risk_amount=1_500.0), _account())["reasons"]
    assert "daily_loss_limit" in evaluate(
        _intent(), _account(daily_pnl=-3_500.0))["reasons"]
    assert "daily_loss_projected_limit" in evaluate(
        _intent(stop_risk_amount=900.0),
        _account(daily_pnl=-2_500.0))["reasons"]
    # 6% drawdown halves the 1% budget: 0.8% stop risk now vetoes.
    v = evaluate(_intent(stop_risk_amount=800.0),
                 _account(equity=94_000.0))
    assert "drawdown_ladder_limit" in v["reasons"]
    assert v["ladder_scale"] == 0.5
    assert ladder_scale(0.0, GateLimits()) == 1.0
    assert ladder_scale(0.08, GateLimits()) == 0.25
    # 10% trailing: hard veto regardless of size.
    assert "trailing_drawdown_limit" in evaluate(
        _intent(stop_risk_amount=1.0),
        _account(equity=90_000.0))["reasons"]


def test_market_and_book_vetoes():
    assert "price_collar_breach" in evaluate(
        _intent(price=101.0), _account())["reasons"]  # 100bps > 50
    assert "message_throttle" in evaluate(
        _intent(), _account(messages_last_minute=60))["reasons"]
    assert "stale_feed" in evaluate(
        _intent(), _account(feed_age_s=31.0))["reasons"]
    assert "clock_skew_limit" in evaluate(
        _intent(), _account(clock_skew_s=-6.0))["reasons"]
    assert "reconciliation_break" in evaluate(
        _intent(),
        _account(reconciliation_breaks=["fill_mismatch:x"]))["reasons"]
    assert "unknown_order_present" in evaluate(
        _intent(), _account(unknown_orders=1))["reasons"]


def test_blindness_vetoes_by_name_never_passes():
    assert evaluate(_intent(), _account(equity=None))["reasons"] == \
        ["account_equity_blind"]
    cases = [
        (_intent(margin_required=None), _account(),
         "margin_requirement_blind"),
        (_intent(stop_risk_amount=None), _account(), "stop_risk_blind"),
        (_intent(reference_mid=None), _account(), "price_collar_blind"),
        (_intent(), _account(peak_equity=None), "peak_equity_blind"),
        (_intent(), _account(daily_pnl=None), "daily_pnl_blind"),
        (_intent(), _account(messages_last_minute=None),
         "message_rate_blind"),
        (_intent(), _account(feed_age_s=None), "feed_age_blind"),
        (_intent(), _account(clock_skew_s=None), "clock_skew_blind"),
    ]
    for intent, account, reason in cases:
        assert reason in evaluate(intent, account)["reasons"], reason


def test_risk_reducing_and_manual_never_blocked():
    broken = _account(equity=50_000.0, daily_pnl=-9_000.0,
                      unknown_orders=3, feed_age_s=999.0,
                      reconciliation_breaks=["x"])
    for action in ("close", "reduce", "cancel", "edit_sl_tp"):
        v = evaluate(_intent(action=action), broken)
        assert v["would_block"] is False, action
    v = evaluate(_intent(manual=True), broken)
    assert v["would_block"] is False and v["manual_untouched"] is True


def test_live_mode_refused_and_accounts_never_combined():
    try:
        evaluate(_intent(), _account(), mode="live")
        raise AssertionError("live mode must be refused")
    except ValueError as exc:
        assert "hard_gate_mode_refused:live" in str(exc)
    out = evaluate_many([
        (_intent(), _account()),
        (_intent(), _account(account_id="acct-b", unknown_orders=1)),
    ])
    assert out["combined_across_accounts"] is False
    assert out["accounts"]["acct-a"]["would_block"] is False
    assert out["accounts"]["acct-b"]["would_block"] is True


# --- WP-4 kill -----------------------------------------------------------

def _orders():
    return [{"id": "o1"}, {"id": "o2"},
            {"id": "m1", "manual": True}]


def test_drill_passes_within_budget_manual_untouched():
    ks = KillSwitch("acct-a")
    r = ks.run_drill("operator", _orders(),
                     {"o1": 120.0, "o2": 900.0})
    assert r["drill_passed"] is True and r["state"] == "halted"
    assert r["cancelled"] == ["o1", "o2"]
    assert r["manual_untouched"] == ["m1"]
    assert r["unknown_state"] == [] and r["drill_ms"] <= 5000
    assert r["close_reduce_allowed"] is True
    assert r["audit_valid"] is True and r["live_effect"] == "none"


def test_drill_fails_on_unknown_or_over_budget():
    ks = KillSwitch("acct-a")
    r = ks.run_drill("operator", _orders(), {"o1": 100.0})  # o2 no ack
    assert r["drill_passed"] is False and r["unknown_state"] == ["o2"]
    ks2 = KillSwitch("acct-b")
    r2 = ks2.run_drill("operator", [{"id": "o9", "state": "unknown"}],
                       {"o9": 10.0})
    assert r2["drill_passed"] is False and r2["unknown_state"] == ["o9"]
    ks3 = KillSwitch("acct-c")
    r3 = ks3.run_drill("operator", [{"id": "o7"}], {"o7": 6000.0})
    assert r3["drill_passed"] is False and r3["unknown_state"] == ["o7"]


def test_halted_blocks_new_risk_only():
    ks = KillSwitch("acct-a")
    ks.run_drill("operator", [], {})
    assert ks.check("open")["would_block"] is True
    assert ks.check("add")["would_block"] is True
    for action in ("close", "reduce", "cancel", "edit_sl_tp"):
        assert ks.check(action)["would_block"] is False, action
    assert ks.check("open", manual=True)["would_block"] is False
    assert ks.check("open")["allowed"] is True  # shadow


def test_agent_may_request_halt_never_orders_limits_keys_approve():
    ks = KillSwitch("acct-a")
    assert ks.request_halt("agent", "anomaly")["permitted"] is True
    assert ks.state == "halt_requested"
    for action in ("place_order", "modify_limits", "hold_keys",
                   "approve", "resume"):
        assert ks.attempt("agent", action)["permitted"] is False, action
    refused = [r["action"] for r in ks.audit
               if r["action"].startswith("refused:")]
    assert len(refused) == 5 and ks.verify_audit() is True
    # Agent cannot resume even its own requested halt; governance can.
    assert ks.resume("agent", "ok")["permitted"] is False
    assert ks.resume("governance", "reviewed")["permitted"] is True
    assert ks.state == "normal"


def test_audit_tamper_detected_and_illegal_transition_refused():
    ks = KillSwitch("acct-a")
    ks.request_halt("operator", "drill")
    ks.audit[0]["detail"] = "tampered"
    assert ks.verify_audit() is False
    ks2 = KillSwitch("acct-b")
    try:
        ks2._transition("operator", "halted", "skip halting")
        raise AssertionError("illegal transition must be refused")
    except ValueError as exc:
        assert "kill_transition_refused" in str(exc)
