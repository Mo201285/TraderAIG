import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from execution.cex.venues import OKXVenue  # noqa: E402
from scripts import cex_probe as cp  # noqa: E402


def _venue(monkeypatch, responses):
    monkeypatch.setenv("CEX_LIVE_ALLOWED", "0")
    venue = OKXVenue(mode="testnet", api_key="k", api_secret="s",
                     passphrase="p")
    calls = []

    def fake_request(method, url, body=None, headers=None):
        calls.append((method, url, body))
        for marker, payload in responses.items():
            if marker in url:
                return payload
        raise AssertionError(url)

    venue._request = fake_request
    return venue, calls


def test_balances_carry_total_eq_and_per_currency_eq_usd(monkeypatch):
    venue, _ = _venue(monkeypatch, {"/account/balance": {
        "code": "0", "data": [{"totalEq": "61403.56",
                               "adjEq": "59625.35", "details": [
            {"ccy": "BTC", "availEq": "1", "frozenBal": "0",
             "eqUsd": "46729.70"},
            {"ccy": "USDT", "availEq": "5000", "frozenBal": "0",
             "eqUsd": "4995.15"},
            {"ccy": "ETH", "availEq": "1", "frozenBal": "0",
             "eqUsd": "1553.21"}]}]}})
    result = venue.fetch_balances()
    assert result["equity_usd"] == 61403.56
    assert result["adj_equity_usd"] == 59625.35
    assert result["balances"]["BTC"]["eq_usd"] == 46729.70
    # Probe equity is the venue total, not null for multi-currency.
    assert cp._equity_usd(result["balances"], result) == (61403.56, None)


def test_missing_total_eq_stays_unknown_not_summed(monkeypatch):
    venue, _ = _venue(monkeypatch, {"/account/balance": {
        "code": "0", "data": [{"details": [
            {"ccy": "BTC", "availEq": "1", "eqUsd": "46729.70"}]}]}})
    result = venue.fetch_balances()
    assert result["equity_usd"] is None
    assert cp._equity_usd(result["balances"], result)[0] is None


def test_tdmode_cross_for_multi_currency_margin(monkeypatch):
    venue, calls = _venue(monkeypatch, {
        "/account/config": {"code": "0", "data": [
            {"acctLv": "3", "autoLoan": False}]},
        "/trade/order": {"code": "0", "data": [{"ordId": "1"}]}})
    result = venue.place_market_order("BTC-USDT", "buy", 0.001)
    assert result["ok"] is True
    order = [c for c in calls if "/trade/order" in c[1]][0]
    assert order[2]["tdMode"] == "cross"


def test_tdmode_cash_for_spot_level(monkeypatch):
    venue, calls = _venue(monkeypatch, {
        "/account/config": {"code": "0", "data": [
            {"acctLv": "1", "autoLoan": False}]},
        "/trade/order": {"code": "0", "data": [{"ordId": "1"}]}})
    assert venue.place_market_order("BTC-USDT", "buy", 0.001)["ok"]
    order = [c for c in calls if "/trade/order" in c[1]][0]
    assert order[2]["tdMode"] == "cash"


def test_auto_loan_enabled_refuses_before_order(monkeypatch):
    venue, calls = _venue(monkeypatch, {
        "/account/config": {"code": "0", "data": [
            {"acctLv": "3", "autoLoan": True}]}})
    result = venue.place_market_order("BTC-USDT", "buy", 0.001)
    assert result["ok"] is False
    assert "okx_auto_loan_enabled" in result["error"]
    assert not any("/trade/order" in c[1] for c in calls)


def test_config_unavailable_refuses_before_order(monkeypatch):
    venue, calls = _venue(monkeypatch, {
        "/account/config": {"code": "50113", "data": []}})
    result = venue.place_market_order("BTC-USDT", "buy", 0.001)
    assert result["ok"] is False
    assert "okx_account_config_unavailable" in result["error"]
    assert not any("/trade/order" in c[1] for c in calls)
