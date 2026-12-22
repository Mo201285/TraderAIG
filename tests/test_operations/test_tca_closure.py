"""WP-2 TCA closure: decomposition, unknowns, per-account cards."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.tca import (  # noqa: E402
    cost_realisation, decompose_attempt, scorecards,
    weekly_review_markdown)


def _attempt(**over):
    base = {
        "attempt_id": "a1", "account_id": "acct-a",
        "venue": "mt5", "symbol": "BTCUSD", "side": "buy",
        "action": "open",
        "decision_time": "2026-12-21T10:00:00Z",
        "submit_time": "2026-12-21T10:00:01Z",
        "quote": {"bid": 99.9, "ask": 100.1},
        "submit_quote": {"bid": 100.0, "ask": 100.2},
        "quantity": 1.0,
        "fills": [{"price": 100.3, "quantity": 1.0,
                   "fill_time": "2026-12-21T10:00:02Z"}],
        "regime": "trend",
    }
    base.update(over)
    return base


def test_decomposition_identity_and_named_mt5_commission_gap():
    row = decompose_attempt(_attempt())
    comp = row["components_bps"]
    assert abs(comp["total_price_bps"] - (
        comp["delay_bps"] + comp["spread_bps"]
        + comp["execution_bps"])) < 1e-9
    assert comp["delay_bps"] > 0 and comp["execution_bps"] > 0
    assert "commission_not_exposed_by_mt5_api" in row["unknown"]
    assert "fees_bps" not in comp  # named gap, never zero
    assert row["live_effect"] == "none"
    assert row["hour_utc"] == 10


def test_sell_side_signs():
    row = decompose_attempt(_attempt(
        side="sell",
        fills=[{"price": 99.7, "quantity": 1.0,
                "fill_time": "2026-12-21T10:00:02Z"}]))
    assert row["components_bps"]["total_price_bps"] > 0


def test_missing_submit_quote_names_split_unknown():
    row = decompose_attempt(_attempt(submit_quote=None))
    assert "total_price_bps" in row["components_bps"]
    assert "delay_bps" not in row["components_bps"]
    assert any("split" in u for u in row["unknown"])


def test_close_and_cex_with_fees_and_funding():
    row = decompose_attempt(_attempt(
        action="close", venue="okx", symbol="BTC-USDT-SWAP",
        fills=[{"price": 100.3, "quantity": 1.0, "fee": 0.05,
                "fee_currency": "USDT",
                "fill_time": "2026-12-21T10:00:02Z"}],
        funding_swap=0.02))
    comp = row["components_bps"]
    assert comp["fees_bps"] > 0 and comp["funding_swap_bps"] > 0
    assert row["complete"] is True
    assert row["known_total_bps"] > comp["total_price_bps"]


def test_modify_without_fill_is_named_not_zero():
    row = decompose_attempt(_attempt(action="modify", fills=[]))
    assert row["components_bps"] == {}
    assert any("modify_no_fill" in u for u in row["unknown"])
    assert row["known_total_bps"] is None


def test_scorecards_never_combine_accounts():
    rows = [decompose_attempt(_attempt()),
            decompose_attempt(_attempt(
                attempt_id="b1", account_id="acct-b"))]
    cards = scorecards(rows)
    assert cards["combined_across_accounts"] is False
    assert set(cards["accounts"]) == {"acct-a", "acct-b"}
    for entry in cards["accounts"].values():
        assert entry["scorecards"][0]["attempts"] == 1


def test_cost_realisation_tolerance_and_incomplete():
    complete = _attempt(
        venue="okx",
        fills=[{"price": 100.3, "quantity": 1.0, "fee": 0.05,
                "fee_currency": "USDT",
                "fill_time": "2026-12-21T10:00:02Z"}],
        funding_swap=0.0, assumed_cost_bps=100.0)
    verdict = cost_realisation([decompose_attempt(complete)])
    assert verdict["accounts"]["acct-a"]["verdict"] == \
        "within_tolerance"
    incomplete = _attempt(assumed_cost_bps=100.0)  # MT5 commission gap
    verdict = cost_realisation([decompose_attempt(incomplete)])
    assert verdict["accounts"]["acct-a"]["verdict"] == \
        "insufficient_data"


def test_weekly_review_artifact():
    text = weekly_review_markdown(
        [decompose_attempt(_attempt())], "2026-W52")
    assert "live_effect: none" in text
    assert "acct-a" in text
    assert "commission_not_exposed_by_mt5_api" in text
