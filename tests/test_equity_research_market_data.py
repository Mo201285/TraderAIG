"""Provider-neutral equity bars are research inputs, never live authority."""

from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from research.equities.market_data import normalize_equity_bars  # noqa: E402


def _normalize(**overrides):
    fields = {
        "source_id": "nasdaq-daily-bars",
        "provider": "Example market data provider",
        "source_uri": "https://data.example.test/AAPL",
        "instrument_type": "listed_equity",
        "symbol": "aapl",
        "exchange": "nasdaq",
        "currency": "usd",
        "timeframe": "D1",
        "session_timezone": "America/New_York",
        "price_adjustment": "split_adjusted",
        "fetched_at": 1_798_000_000,
        "delayed": None,
        "bars": [
            {
                "time": "2026-11-03T21:00:00Z",
                "open": 100,
                "high": 105,
                "low": 99,
                "close": 104,
                "volume": 1200,
            },
            {
                "time": "2026-11-04T21:00:00Z",
                "open": 104,
                "high": 107,
                "low": 103,
                "close": 106,
                "volume": 1500,
            },
        ],
    }
    fields.update(overrides)
    return normalize_equity_bars(**fields)


def test_normalizes_equity_bars_with_provenance_and_authority_boundary():
    window = _normalize()

    assert window.symbol == "AAPL"
    assert window.exchange == "NASDAQ"
    assert window.currency == "USD"
    assert window.timeframe == "D1"
    assert window.bars[0].volume == 1200
    assert not hasattr(window.bars[0], "tick_volume")
    assert window.data_as_of == window.bars[-1].time
    payload = window.as_dict()
    assert payload["instrument_type"] == "listed_equity"
    assert payload["delayed"] is None
    assert payload["is_authorisation"] is False
    assert payload["trade_authority"] == "risk/governor.py"
    assert "grants_trade_permission" not in payload


@pytest.mark.parametrize("currency", ["USDT", "USDC"])
def test_accepts_okx_stablecoin_quote_currency(currency):
    assert _normalize(currency=currency).currency == currency


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("source_id", "Nasdaq Data", "canonical lowercase slug"),
        ("source_uri", "http://data.example.test/AAPL", "HTTPS"),
        ("symbol", "AAPL;BUY", "ticker format"),
        ("instrument_type", "equity", "instrument_type must be one of"),
        ("currency", "US", "three-letter"),
        ("timeframe", "D2", "unsupported timeframe"),
        ("session_timezone", "", "session_timezone is required"),
        ("price_adjustment", "", "price_adjustment is required"),
        ("delayed", "no", "delayed must"),
    ],
)
def test_rejects_missing_or_ambiguous_instrument_metadata(
    field, value, message
):
    with pytest.raises(ValueError, match=message):
        _normalize(**{field: value})


@pytest.mark.parametrize(
    ("bar", "message"),
    [
        ({"open": 10, "high": 9, "low": 8, "close": 9, "volume": 1},
         "bars\\[0\\]\\.time"),
        ({"time": "2026-11-04T21:00:00", "open": 10, "high": 11,
          "low": 9, "close": 10, "volume": 1}, "include a timezone"),
        ({"time": 1_798_000_000, "open": 10, "high": 9, "low": 8,
          "close": 10, "volume": 1}, "inconsistent OHLC"),
        ({"time": 1_798_000_000, "open": 10, "high": 11, "low": 9,
          "close": 10, "volume": -1}, "cannot be negative"),
        ({"time": 1_798_000_000, "open": 10, "high": 11, "low": 9,
          "close": 10}, r"bars\[0\]\.volume"),
    ],
)
def test_rejects_incomplete_or_invalid_bars(bar, message):
    with pytest.raises(ValueError, match=message):
        _normalize(bars=[bar])


def test_rejects_duplicate_or_out_of_order_bars():
    bars = [
        {"time": 100, "open": 10, "high": 11, "low": 9,
         "close": 10, "volume": 1},
        {"time": 100, "open": 10, "high": 11, "low": 9,
         "close": 10, "volume": 1},
    ]
    with pytest.raises(ValueError, match="strictly increasing"):
        _normalize(bars=bars)


def test_does_not_claim_ticker_syntax_proves_exchange_listing():
    window = _normalize(symbol="NOTREAL", instrument_type="tokenized_equity")
    assert window.symbol == "NOTREAL"
    assert window.as_dict()["instrument_type"] == "tokenized_equity"
