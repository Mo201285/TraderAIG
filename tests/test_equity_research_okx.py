from urllib.parse import parse_qs, urlparse

import pytest

from research.equities.okx import (
    OKXPublicMarketData,
    OkxMarketDataError,
)


def _instrument(inst_id="XAAPL-USDT", base="XAAPL", quote="USDT", state="live"):
    return {
        "instId": inst_id,
        "baseCcy": base,
        "quoteCcy": quote,
        "state": state,
        "tickSz": "0.01",
        "lotSz": "0.001",
        "listTime": "1700000000000",
    }


def _candle(timestamp, *, confirm="1", close="101"):
    return [
        str(timestamp), "100", "102", "99", close, "12.5",
        "1250", "1250", confirm,
    ]


def test_instrument_catalog_only_exposes_live_x_stock_spot_pairs():
    def request(url):
        assert url.endswith("/public/instruments?instType=SPOT")
        return {
            "code": "0",
            "data": [
                _instrument(),
                _instrument("AAPL-USDT", "AAPL"),
                _instrument("XTSLA-USDT", "XTSLA", state="suspend"),
                _instrument("XNVDA-USD", "XNVDA", quote="USD"),
                _instrument("XMSFT-USDC", "XMSFT", quote="USDC"),
            ],
        }

    instruments = OKXPublicMarketData(request).list_instruments()

    assert [row["market_id"] for row in instruments] == [
        "XAAPL-USDT", "XMSFT-USDC"]
    assert instruments[0]["symbol"] == "AAPL"
    assert instruments[0]["quote_currency"] == "USDT"


def test_empty_catalog_is_a_real_empty_result():
    provider = OKXPublicMarketData(lambda _url: {"code": "0", "data": []})

    assert provider.list_instruments() == []


def test_window_uses_only_confirmed_bars_and_preserves_quote_volume():
    calls = []

    def request(url):
        calls.append(url)
        parsed = urlparse(url)
        params = parse_qs(parsed.query)
        if parsed.path.endswith("/public/instruments"):
            return {"code": "0", "data": [_instrument()]}
        assert params["instId"] == ["XAAPL-USDT"]
        assert params["bar"] == ["1Dutc"]
        return {
            "code": "0",
            "data": [
                _candle(1700000060000, close="102"),
                _candle(1700000120000, confirm="0", close="999"),
                _candle(1700000000000, close="100"),
            ],
        }

    window = OKXPublicMarketData(request).fetch_window(
        "xaapl-usdt", timeframe="D1", limit=60)

    assert len(window.bars) == 2
    assert [bar.close for bar in window.bars] == [100.0, 102.0]
    assert [bar.volume for bar in window.bars] == [12.5, 12.5]
    assert window.symbol == "AAPL"
    assert window.currency == "USDT"
    assert window.instrument_type == "tokenized_equity"
    assert window.delayed is None
    assert len(calls) == 2


def test_window_refuses_unlisted_instruments_before_requesting_candles():
    calls = []
    provider = OKXPublicMarketData(
        lambda url: calls.append(url) or {"code": "0", "data": []})

    with pytest.raises(ValueError, match="not a live"):
        provider.fetch_window("XAAPL-USDT")

    assert len(calls) == 1


@pytest.mark.parametrize(
    ("market_id", "timeframe", "limit"),
    [
        ("AAPL-USDT", "D1", 60),
        ("XAAPL-USDT", "D2", 60),
        ("XAAPL-USDT", "D1", 301),
        ("XAAPL-USDT", "D1", True),
    ],
)
def test_window_rejects_invalid_request_without_network(
    market_id, timeframe, limit
):
    provider = OKXPublicMarketData(
        lambda _url: pytest.fail("invalid inputs must not make a request"))

    with pytest.raises(ValueError):
        provider.fetch_window(market_id, timeframe, limit)


def test_provider_errors_are_explicit():
    provider = OKXPublicMarketData(
        lambda _url: {"code": "51001", "msg": "unknown instrument", "data": []})

    with pytest.raises(OkxMarketDataError, match="rejected"):
        provider.list_instruments()


def test_malformed_confirmed_candles_fail_closed():
    def request(url):
        if "/public/instruments?" in url:
            return {"code": "0", "data": [_instrument()]}
        return {"code": "0", "data": [_candle(1700000000000, close="NaN")]}

    provider = OKXPublicMarketData(request)
    with pytest.raises(OkxMarketDataError, match="validation"):
        provider.fetch_window("XAAPL-USDT")
