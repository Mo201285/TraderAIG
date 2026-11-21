"""OKX daily-bar checks are reproducible and never imply production approval."""

from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from research.equities.daily_validation import (  # noqa: E402
    validate_okx_daily_window,
)
from research.equities.market_data import normalize_equity_bars  # noqa: E402

MARKET_ID = "XAAPL-USDT"
DAY_ONE = 1_699_920_000
SOURCE_URI = (
    "https://www.okx.com/api/v5/market/candles"
    f"?instId={MARKET_ID}&bar=1Dutc&limit=60"
)


def _window(**overrides):
    fields = {
        "source_id": "okx-xstocks-public",
        "provider": "OKX public market API",
        "source_uri": SOURCE_URI,
        "instrument_type": "tokenized_equity",
        "symbol": "AAPL",
        "exchange": "OKX",
        "currency": "USDT",
        "timeframe": "D1",
        "session_timezone": "UTC",
        "price_adjustment": "unknown",
        "fetched_at": DAY_ONE + 4 * 86_400,
        "delayed": None,
        "bars": [
            {"time": DAY_ONE, "open": 100, "high": 105, "low": 99,
             "close": 104, "volume": 12.5},
            {"time": DAY_ONE + 2 * 86_400, "open": 104, "high": 107,
             "low": 103, "close": 106, "volume": 15},
        ],
    }
    fields.update(overrides)
    return normalize_equity_bars(**fields)


def test_daily_report_is_stable_and_does_not_infer_sessions_or_performance():
    first = validate_okx_daily_window(MARKET_ID, _window())
    later_fetch = validate_okx_daily_window(
        MARKET_ID, _window(fetched_at=DAY_ONE + 10 * 86_400))

    assert first["validation_version"] == "okx_utc_daily_integrity_v1"
    assert first["status"] == "structurally_valid"
    assert first["scope"] == "daily_bar_structure_and_provenance_only"
    assert first["bar_count"] == 2
    assert first["first_bar_date"] == "2023-11-14"
    assert first["last_bar_date"] == "2023-11-16"
    assert first["observed_missing_utc_calendar_days"] == 1
    assert first["calendar_gaps_are_observations_only"] is True
    assert first["session_calendar_verified"] is False
    assert first["strategy_performance_validated"] is False
    assert first["content_hash"] == later_fetch["content_hash"]
    assert first["production_asset_eligibility"] == {
        "eligible": False,
        "reason": "tokenized_equity_research_only",
    }
    assert first["read_only"] is True
    assert first["is_authorisation"] is False
    assert first["trade_authority"] == "risk/governor.py"


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("timeframe", "H1", "requires timeframe D1"),
        ("session_timezone", "America/New_York", "requires UTC"),
        ("instrument_type", "listed_equity", "not a tokenized-equity"),
        ("exchange", "NASDAQ", "exchange must be OKX"),
        ("source_id", "other-feed", "not from the OKX"),
        ("currency", "USD", "quote currency"),
    ],
)
def test_daily_validation_rejects_mismatched_metadata(field, value, message):
    with pytest.raises(ValueError, match=message):
        validate_okx_daily_window(MARKET_ID, _window(**{field: value}))


def test_daily_validation_rejects_non_midnight_and_mismatched_source_identity():
    with pytest.raises(ValueError, match="00:00:00 UTC"):
        validate_okx_daily_window(
            MARKET_ID,
            _window(bars=[
                {"time": DAY_ONE + 1, "open": 100, "high": 105, "low": 99,
                 "close": 104, "volume": 12.5},
            ]),
        )
    with pytest.raises(ValueError, match="provenance does not match"):
        validate_okx_daily_window(
            "XMSFT-USDC",
            _window(),
        )


def test_daily_validation_refuses_capture_time_before_latest_bar():
    with pytest.raises(ValueError, match="cannot precede"):
        validate_okx_daily_window(
            MARKET_ID,
            _window(fetched_at=DAY_ONE),
        )
