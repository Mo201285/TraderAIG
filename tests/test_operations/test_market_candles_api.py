"""Tests for GET /market/candles (cloud market-data feed endpoint).

The endpoint authenticates with the same bridge token as the live-state
routes (503 unconfigured, 401 invalid) and serves the cloud candle
service. The service is stubbed; no network and no live key.
"""
import sys

import pytest

sys.path.insert(0, ".")

from operations.cloud_candles import CloudCandlesError  # noqa: E402

TOKEN = "test-bridge-token"
PAYLOAD = {
    "symbol": "EURUSD", "timeframe": "M15",
    "candles": [{"time": 1796000000.0, "open": 1.0990, "high": 1.1010,
                 "low": 1.0980, "close": 1.1000, "volume": 123.0}],
    "cached": False, "credits_used_today": 1, "daily_credit_budget": 5000,
}


@pytest.fixture()
def api_client():
    from fastapi.testclient import TestClient
    from operations.api import app
    return TestClient(app)


@pytest.fixture(autouse=True)
def _bridge_token(monkeypatch):
    monkeypatch.setenv("TRADERAIG_LIVE_STATE_TOKEN", TOKEN)


@pytest.fixture()
def service(monkeypatch):
    """A stub candle service behind the endpoint's getter."""
    state = {"result": dict(PAYLOAD), "error": None}

    class _StubService:
        def candles(self, symbol, timeframe="M15", count=300):
            if state["error"] is not None:
                raise state["error"]
            return dict(state["result"])

    monkeypatch.setattr(
        "operations.cloud_candles.get_cloud_candle_service",
        lambda: _StubService())
    return state


def _auth_headers(token=TOKEN):
    return {"Authorization": "Bearer %s" % token}


def test_candles_served_with_bridge_token(api_client, service):
    resp = api_client.get(
        "/market/candles",
        params={"symbol": "EURUSD", "timeframe": "M15", "count": 300},
        headers=_auth_headers())

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["source"] == "twelvedata"
    assert body["served_by"] == "cloud"
    assert body["symbol"] == "EURUSD"
    assert body["cached"] is False
    assert body["credits_used_today"] == 1
    assert len(body["candles"]) == 1


def test_missing_token_is_401(api_client, service):
    resp = api_client.get(
        "/market/candles", params={"symbol": "EURUSD"})

    assert resp.status_code == 401, resp.text


def test_wrong_token_is_401(api_client, service):
    resp = api_client.get(
        "/market/candles", params={"symbol": "EURUSD"},
        headers=_auth_headers("not-the-token"))

    assert resp.status_code == 401, resp.text


def test_unconfigured_bridge_is_503(api_client, service, monkeypatch):
    monkeypatch.delenv("TRADERAIG_LIVE_STATE_TOKEN", raising=False)

    resp = api_client.get(
        "/market/candles", params={"symbol": "EURUSD"},
        headers=_auth_headers())

    assert resp.status_code == 503, resp.text


def test_caller_error_is_400(api_client, service):
    service["error"] = ValueError("unknown timeframe 'XX'")

    resp = api_client.get(
        "/market/candles", params={"symbol": "EURUSD", "timeframe": "XX"},
        headers=_auth_headers())

    assert resp.status_code == 400, resp.text


def test_invalid_symbol_is_404(api_client, service):
    service["error"] = CloudCandlesError(
        "no Twelve Data mapping for symbol 'US30'", 404)

    resp = api_client.get(
        "/market/candles", params={"symbol": "US30"},
        headers=_auth_headers())

    assert resp.status_code == 404, resp.text


def test_budget_spent_is_503(api_client, service):
    service["error"] = CloudCandlesError(
        "Twelve Data daily credit budget spent", 503)

    resp = api_client.get(
        "/market/candles", params={"symbol": "EURUSD"},
        headers=_auth_headers())

    assert resp.status_code == 503, resp.text
