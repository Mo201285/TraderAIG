from pathlib import Path
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.api import app  # noqa: E402
from research.equities.market_data import normalize_equity_bars  # noqa: E402
from research.equities.okx import OkxMarketDataError  # noqa: E402

PRINCIPAL = "okx-equity-route-principal"
MARKET_ID = "XAAPL-USDT"


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setattr(
        "operations.api.identity.principal_user_id", lambda: PRINCIPAL)
    return TestClient(app)


class FakeOKX:
    def list_instruments(self):
        return [{
            "market_id": MARKET_ID,
            "symbol": "AAPL",
            "quote_currency": "USDT",
            "state": "live",
            "tick_size": "0.01",
            "lot_size": "0.001",
            "listed_at": "1700000000000",
        }]

    def fetch_window(self, market_id, timeframe="D1", limit=100):
        if market_id != MARKET_ID:
            raise ValueError("market_id is not a live OKX X-stock spot instrument")
        return normalize_equity_bars(
            source_id="okx-xstocks-public",
            provider="OKX public market API",
            source_uri="https://www.okx.com/api/v5/market/candles",
            instrument_type="tokenized_equity",
            symbol="AAPL",
            exchange="OKX",
            currency="USDT",
            timeframe=timeframe,
            session_timezone="UTC",
            price_adjustment="unknown",
            fetched_at=1700000100,
            bars=[{
                "time": 1700000000,
                "open": 100,
                "high": 102,
                "low": 99,
                "close": 101,
                "volume": 12,
            }],
        )


def test_routes_require_an_acting_principal(monkeypatch):
    monkeypatch.setattr("operations.api.identity.principal_user_id", lambda: None)
    client = TestClient(app)

    response = client.get("/research/equities/okx/instruments")

    assert response.status_code == 409
    assert response.json()["reason"] == "no_principal"


def test_instruments_and_candles_are_read_only(client, monkeypatch):
    monkeypatch.setattr(
        "operations.api._okx_equity_market_data", lambda: FakeOKX())

    instruments = client.get("/research/equities/okx/instruments")
    candles = client.get(
        "/research/equities/okx/candles",
        params={"inst_id": MARKET_ID, "timeframe": "D1", "limit": 60},
    )

    assert instruments.status_code == 200
    assert instruments.json()["instruments"][0]["market_id"] == MARKET_ID
    assert instruments.json()["read_only"] is True
    assert instruments.json()["is_authorisation"] is False
    assert candles.status_code == 200
    body = candles.json()
    assert body["market_id"] == MARKET_ID
    assert body["window"]["bars"][0]["volume"] == 12
    assert body["window"]["currency"] == "USDT"
    assert body["read_only"] is True
    assert body["is_authorisation"] is False


def test_invalid_market_request_is_400(client, monkeypatch):
    monkeypatch.setattr(
        "operations.api._okx_equity_market_data", lambda: FakeOKX())

    response = client.get(
        "/research/equities/okx/candles",
        params={"inst_id": "AAPL-USDT"},
    )

    assert response.status_code == 400
    assert response.json()["reason"] == "invalid_market_request"


def test_provider_failure_is_502_not_an_empty_success(client, monkeypatch):
    class FailedOKX:
        def list_instruments(self):
            raise OkxMarketDataError("upstream unavailable")

    monkeypatch.setattr(
        "operations.api._okx_equity_market_data", lambda: FailedOKX())

    response = client.get("/research/equities/okx/instruments")

    assert response.status_code == 502
    assert response.json()["reason"] == "provider_unavailable"
