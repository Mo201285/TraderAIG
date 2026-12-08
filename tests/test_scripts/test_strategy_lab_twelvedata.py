"""Twelve Data research adapter tests (RESEARCH pipeline).

All Twelve Data calls are mocked: no live key and no network are needed.
The fake client below is a test fixture.
"""
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest

import scripts.strategy_lab_run as slr
from operations.twelvedata_client import TwelveDataError


def _epoch(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(
        tzinfo=timezone.utc).timestamp()


# Newest-first, as the real API returns them.
TWELVEDATA_BARS = [
    {"datetime": "2026-12-01 00:00:00", "open": "1.0888", "high": "1.09031",
     "low": "1.08781", "close": "1.08847", "volume": "1234"},
    {"datetime": "2026-11-30 00:00:00", "open": "1.0938", "high": "1.09453",
     "low": "1.08643", "close": "1.08883", "volume": "2345"},
    {"datetime": "2026-11-29 00:00:00", "open": "1.0943", "high": "1.09573",
     "low": "1.08802", "close": "1.09386"},
]


class FakeClient:
    """Fake Twelve Data client: records calls, serves canned bars."""

    def __init__(self, bars=None, fail_with=None):
        self.bars = list(TWELVEDATA_BARS if bars is None else bars)
        self.fail_with = fail_with
        self.seen = []

    def time_series(self, symbol, interval="1day", outputsize=30):
        self.seen.append((symbol, interval, outputsize))
        if self.fail_with is not None:
            raise self.fail_with
        return self.bars[:outputsize]


@pytest.fixture
def fake_client(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(
        "operations.twelvedata_client.TwelveDataClient",
        lambda *a, **k: client,
    )
    return client


def test_load_twelvedata_maps_bars_to_chronological_candles(fake_client):
    candles = slr.load_twelvedata("EURUSD", 3)
    assert fake_client.seen == [("EURUSD", "1min", 3)]
    assert len(candles) == 3
    # Chronological: oldest first, newest last.
    assert candles[0].time == _epoch("2026-11-29 00:00:00")
    assert candles[-1].time == _epoch("2026-12-01 00:00:00")
    assert candles[0].symbol == "EURUSD"
    assert candles[0].timeframe == "M1"
    assert candles[0].open == 1.0943
    assert candles[0].close == 1.09386
    assert candles[0].volume == 1.0  # forex bars carry no volume
    assert candles[0].tick_volume == 1.0
    assert candles[-1].volume == 1234.0


def test_load_twelvedata_daily_interval_maps_to_d1(fake_client):
    candles = slr.load_twelvedata("EURUSD", 3, interval="1day")
    assert candles[0].timeframe == "D1"
    assert fake_client.seen == [("EURUSD", "1day", 3)]


def test_load_twelvedata_api_failure_raises_instead_of_inventing(monkeypatch):
    monkeypatch.setattr(
        "operations.twelvedata_client.TwelveDataClient",
        lambda *a, **k: FakeClient(fail_with=TwelveDataError("no key")),
    )
    with pytest.raises(RuntimeError, match="Twelve Data returned no candles"):
        slr.load_twelvedata("EURUSD", 3)


def test_load_twelvedata_empty_series_raises(monkeypatch):
    monkeypatch.setattr(
        "operations.twelvedata_client.TwelveDataClient",
        lambda *a, **k: FakeClient(bars=[]),
    )
    with pytest.raises(RuntimeError, match="no candles for EURUSD"):
        slr.load_twelvedata("EURUSD", 3)


def test_load_twelvedata_rejects_bad_interval(fake_client):
    with pytest.raises(ValueError, match="unsupported Twelve Data interval"):
        slr.load_twelvedata("EURUSD", 3, interval="3min")


def test_load_candles_dispatches_twelvedata(monkeypatch):
    seen = {}

    def fake_load(symbol, count, interval="1min"):
        seen.update(symbol=symbol, count=count, interval=interval)
        return []

    monkeypatch.setattr(slr, "load_twelvedata", fake_load)
    slr.load_candles("twelvedata", "EURUSD", 100, interval="1day")
    assert seen == {"symbol": "EURUSD", "count": 100, "interval": "1day"}


def test_load_candles_twelvedata_rejects_start_pos(monkeypatch):
    monkeypatch.setattr(slr, "load_twelvedata", lambda *a, **k: [])
    with pytest.raises(ValueError, match="start_pos is supported only"):
        slr.load_candles("twelvedata", "EURUSD", 100, start_pos=10)


def test_run_all_skips_a_failed_asset_and_continues(tmp_path, monkeypatch):
    real_load = slr.load_candles

    def fake_load(source, symbol, count, csv_path=None, start_pos=0,
                  interval="1min", timeframe="M1"):
        if symbol == "XAUUSD":
            raise RuntimeError("Twelve Data returned no candles for XAUUSD")
        return real_load("synthetic", symbol, count)

    monkeypatch.setattr(slr, "load_candles", fake_load)
    summary = slr.run_all(source="twelvedata", count=150, output_dir=tmp_path,
                          assets=["xauusd", "eurusd"])
    assert summary["assets"]["xauusd"]["error"] == \
        "Twelve Data returned no candles for XAUUSD"
    assert summary["assets"]["xauusd"]["trades"] == 0
    # The other asset ran through the full pipeline instead of aborting.
    assert "error" not in summary["assets"]["eurusd"]
    assert summary["assets"]["eurusd"]["bar_count"] == 150


def test_cli_accepts_twelvedata_source(tmp_path, monkeypatch):
    monkeypatch.setattr(
        slr, "load_twelvedata",
        lambda symbol, count, interval="1min": slr.generate_synthetic(symbol, count),
    )
    rc = slr.main(["--source", "twelvedata", "--count", "150",
                   "--assets", "eurusd", "--output-dir", str(tmp_path),
                   "--quiet"])
    assert rc == 0
    assert (tmp_path / "results.json").exists()
