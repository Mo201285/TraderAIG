"""Chart context API endpoint tests (operations/api.py)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from core.contracts import Candle
from research.strategy_lab.contracts import (
    PromotionStage,
    StrategyFamily,
    ValidationReport,
)
from research.strategy_lab.registry import StrategyRegistry

import operations.api as api


def _synthetic(rows: int = 300, base: float = 2500.0) -> list[Candle]:
    return [
        Candle(symbol="XAUUSD", timeframe="M5", time=float(10_000_000 + i),
               open=base + i * 0.1, high=base + i * 0.1 + 1.0,
               low=base + i * 0.1 - 1.0, close=base + i * 0.1 + 0.3,
               volume=10.0, tick_volume=10.0)
        for i in range(rows)
    ]


def _fake_adapter(rows=300) -> SimpleNamespace:
    candles = _synthetic(rows)
    return SimpleNamespace(
        connected=True,
        fetch_candles=lambda s, tf, count: candles,
        status=lambda: {"connected": True, "attach_mode": "script",
                        "last_error": None},
    )


def test_chart_timeframes_lists_symbols_and_tfs(monkeypatch):
    monkeypatch.setattr(api, "mt5_adapter", _fake_adapter())
    body = api.chart_timeframes()
    assert "XAUUSD" in body["symbols"]
    assert "BTCUSD" in body["symbols"]
    assert "EURUSD" in body["symbols"]
    assert "GBPUSD" in body["symbols"]
    assert "ETHUSD" in body["symbols"]
    assert {"M1", "M5", "M15", "H1", "D1"} <= set(body["timeframes"])


def test_chart_context_returns_candles_and_context(monkeypatch):
    monkeypatch.setattr(api, "mt5_adapter", _fake_adapter(300))
    body = api.chart_context(symbol="xauusd", timeframe="M5", bars=300)
    assert body["ok"] is True
    assert body["symbol"] == "XAUUSD"
    assert len(body["candles"]) == 300
    c0 = body["candles"][0]
    assert {"time", "date", "open", "high", "low", "close"} <= set(c0)
    ctx = body["context"]
    assert ctx["regime"].count("/") == 1
    assert isinstance(ctx["support_zones"], list)
    assert isinstance(ctx["resistance_zones"], list)
    assert ctx["context_score"] >= 0
    assert "market_story" in ctx
    assert ctx["technical_indicators"]["method"] == "technical_indicators_v1"
    assert ctx["technical_indicators"]["as_of"] == body["candles"][-1]["time"]
    assert body["mt5_status"]["connected"] is True
    hierarchy = ctx["smc_hierarchy"]
    assert hierarchy["higher_timeframe"] == "M15"
    assert hierarchy["higher"]["timeframe"] == "M15"
    assert hierarchy["current"]["timeframe"] == "M5"
    assert len(hierarchy["drawn_liquidity"]) <= 2
    assert hierarchy["inferred"] is True
    assert hierarchy["live_effect"] == "none"


def test_chart_context_bars_clamped(monkeypatch):
    # Counts are captured per timeframe: chart_context also fetches the
    # higher timeframe (300 bars) whose patterns project onto the
    # selected smaller timeframe, so a single last-count would read the
    # parent fetch instead of the clamped selected-timeframe fetch.
    seen = {}
    fake = _fake_adapter(300)
    orig = fake.fetch_candles
    def capture(s, tf, count):
        seen[tf] = count
        return orig(s, tf, count)
    fake.fetch_candles = capture
    monkeypatch.setattr(api, "mt5_adapter", fake)
    api.chart_context(symbol="XAUUSD", timeframe="M5", bars=99999)
    assert seen["M5"] == 5000
    assert seen["M15"] == 300
    api.chart_context(symbol="XAUUSD", timeframe="H1", bars=10)
    assert seen["H1"] == 50
    assert seen["H4"] == 300


def test_chart_context_no_candles_reports_error(monkeypatch):
    fake = SimpleNamespace(
        connected=True,
        fetch_candles=lambda s, tf, count: [],
        status=lambda: {"connected": True, "attach_mode": "script",
                        "last_error": "copy_rates failed"},
    )
    monkeypatch.setattr(api, "mt5_adapter", fake)
    body = api.chart_context(symbol="XAUUSD", timeframe="M5", bars=300)
    assert body["ok"] is False
    assert body["error"] == "no_candles"
    assert body["candles"] == []
    assert body["context"] is None


def test_chart_context_rejects_unsupported_symbol(monkeypatch):
    monkeypatch.setattr(api, "mt5_adapter", _fake_adapter())
    with pytest.raises(HTTPException) as exc:
        api.chart_context(symbol="SOLUSD", timeframe="M5", bars=100)
    assert exc.value.status_code == 400


def test_chart_external_evidence_reads_recent_source_rows(monkeypatch):
    calls = []

    class Evidence:
        def list_recent(self, **kwargs):
            calls.append(kwargs)
            return [{"source_kind": kwargs["source_kind"],
                     "headline": "reported evidence"}]

    monkeypatch.setattr(api, "_acting_actor", lambda: "operator")
    monkeypatch.setattr("research.evidence_plane.EvidencePlaneService",
                        Evidence)
    body = api.chart_external_evidence("btcusd", limit=3)

    assert body["ok"] is True
    assert body["symbol"] == "BTCUSD"
    assert body["macro_events"][0]["source_kind"] == "macro"
    assert body["sentiment_snapshots"][0]["source_kind"] == "sentiment"
    assert calls == [
        {"source_kind": "macro", "limit": 3},
        {"source_kind": "sentiment",
         "markets": ["BTC", "BTCUSD"], "limit": 3},
    ]
    assert body["is_authorisation"] is False
    assert body["read_only"] is True


def test_chart_external_evidence_requires_principal(monkeypatch):
    monkeypatch.setattr(api, "_acting_actor", lambda: None)
    body = api.chart_external_evidence("XAUUSD", limit=5)
    assert body.status_code == 409
    assert body.body


def test_chart_external_evidence_reports_store_failure(monkeypatch):
    class Evidence:
        def list_recent(self, **kwargs):
            raise RuntimeError("evidence store unavailable")

    monkeypatch.setattr(api, "_acting_actor", lambda: "operator")
    monkeypatch.setattr("research.evidence_plane.EvidencePlaneService",
                        Evidence)
    body = api.chart_external_evidence("XAUUSD", limit=5)
    assert body.status_code == 503
    assert b"store_unavailable" in body.body


def test_chart_context_reconnects_if_disconnected(monkeypatch):
    calls = {"connect": 0}
    fake = SimpleNamespace(
        connected=False,
        _terminal_running=lambda: True,
        fetch_candles=lambda s, tf, count: _synthetic(200),
        status=lambda: {"connected": True, "attach_mode": "script",
                        "last_error": None},
    )

    def connect():
        # A real reconnect flips the adapter to connected, so the
        # higher-timeframe fetch in the same chart_context call does
        # not reconnect a second time.
        calls["connect"] += 1
        fake.connected = True
        return True

    fake.connect = connect
    monkeypatch.setattr(api, "mt5_adapter", fake)
    body = api.chart_context(symbol="XAUUSD", timeframe="M5", bars=200)
    assert body["ok"] is True
    assert calls["connect"] == 1


def _seed_registry(tmp_path) -> None:
    reg = StrategyRegistry(str(tmp_path / "registry.json"))
    rep = ValidationReport(strategy_id="xauusd:ob_mitigation:v3",
                           asset="XAUUSD", samples=300,
                           expected_value=0.05, passed=True)
    rep.regime_concentration = {"sideways/high": 0.03}
    reg.register("xauusd:ob_mitigation:v3", "h",
                 StrategyFamily.OB_MITIGATION, "XAUUSD",
                 initial=PromotionStage.VALIDATED, validation=rep,
                 instrument_type="commodity")
    rep2 = ValidationReport(strategy_id="btcusd:ict_fvg_continuation:v0",
                            asset="BTCUSD", samples=100, passed=False)
    reg.register("btcusd:ict_fvg_continuation:v0", "h",
                 StrategyFamily.ICT_FVG_CONTINUATION, "BTCUSD",
                 initial=PromotionStage.RESEARCH, validation=rep2)


def test_chart_strategies_filters_by_symbol_and_extracts_regimes(monkeypatch,
                                                                 tmp_path):
    _seed_registry(tmp_path)
    monkeypatch.setattr(api, "LAB_DATA_DIR", tmp_path)
    out = api.chart_strategies("XAUUSD")
    assert len(out) == 1
    row = out[0]
    assert row["strategy_id"] == "xauusd:ob_mitigation:v3"
    assert row["stage"] == "validated"
    assert row["by_regime"]["sideways/high"] == pytest.approx(0.03)
    assert row["trades"] == 300
    assert row["passed"] is True


def test_chart_strategies_empty_for_absent_symbol(monkeypatch, tmp_path):
    _seed_registry(tmp_path)
    monkeypatch.setattr(api, "LAB_DATA_DIR", tmp_path)
    assert api.chart_strategies("ETHUSD") == []


def test_plane_bounded_uses_connected_feed_directly(monkeypatch):
    fake = SimpleNamespace(
        connected=True,
        fetch_candles=lambda s, tf, count: _synthetic(50),
    )
    monkeypatch.setattr(api, "mt5_adapter", fake)
    out, prov = api._plane_candles_bounded("XAUUSD", "M5", 50)
    assert len(out) == 50
    assert prov["source"] == "mt5"
    assert prov["timeframe"] == "M5"


def test_plane_bounded_fails_fast_when_terminal_not_running(monkeypatch):
    calls = {"terminal": 0}
    fake = SimpleNamespace(
        connected=False,
        _terminal_running=lambda: calls.__setitem__("terminal", calls["terminal"] + 1),
    )
    monkeypatch.setattr(api, "mt5_adapter", fake)
    out, prov = api._plane_candles_bounded("XAUUSD", "M5", 300, timeout=1.0)
    assert out == []
    assert prov["source"] is None
    assert calls["terminal"] == 1
    assert "terminal64.exe not running" in fake._last_error


def test_plane_bounded_reconnects_in_background_thread(monkeypatch):
    calls = {"connect": 0}
    fake = SimpleNamespace(
        connected=False,
        _terminal_running=lambda: True,
        connect=lambda: calls.__setitem__("connect", calls["connect"] + 1),
        fetch_candles=lambda s, tf, count: _synthetic(120),
    )
    monkeypatch.setattr(api, "mt5_adapter", fake)
    out, prov = api._plane_candles_bounded("XAUUSD", "M15", 120, timeout=5.0)
    assert len(out) == 120
    assert prov["source"] == "mt5"
    assert calls["connect"] >= 1


def test_chart_context_serves_the_shared_plane_window(monkeypatch):
    """The chart and the decision pipeline must see the same bars from the
    same source — the plane is one read path, not two."""
    from core.market_plane import market_plane

    fake = SimpleNamespace(
        connected=True,
        fetch_candles=lambda s, tf, count: _synthetic(120),
        status=lambda: {"connected": True, "attach_mode": "script",
                        "last_error": None},
    )
    monkeypatch.setattr(api, "mt5_adapter", fake)
    body = api.chart_context(symbol="XAUUSD", timeframe="M5", bars=120)
    assert body["ok"] is True
    assert body["provenance"]["source"] == "mt5"
    # the same window object the plane holds is what the chart rendered
    plane_window = market_plane.window("XAUUSD", "M5")
    assert plane_window is not None
    assert body["provenance"]["version"] == plane_window.version
    assert len(body["candles"]) == 120


def test_market_quote_endpoint_reports_honest_absence(monkeypatch):
    body = api.market_quote(symbol="NOSUCH")
    assert body["ok"] is False
    assert body["quote"] is None
    assert body["freshness"] == "missing"
    assert body["source"] is None
    assert body["age_seconds"] is None


def test_market_quote_endpoint_reports_real_age_and_source(monkeypatch):
    from core.market_plane import market_plane
    from core.state import MarketState
    import time as _time

    now = _time.time()
    market_plane.publish_quote(
        MarketState(symbol="XAUUSD", bid=2000.0, ask=2000.5, spread=0.5,
                    last_price=2000.25, last_tick_time=now - 3.0),
        source="mt5")
    body = api.market_quote(symbol="xauusd")
    assert body["ok"] is True
    assert body["source"] == "mt5"
    assert body["freshness"] == "fresh"
    assert 2.0 <= body["age_seconds"] <= 10.0
    assert body["derived"] is False
    assert body["quote"]["bid"] == 2000.0


def test_market_data_endpoint_returns_provenance_and_last_bar_snapshot(monkeypatch):
    from core.market_plane import market_plane
    from core.state import MarketState
    import time as _time

    now = _time.time()
    monkeypatch.setattr(api, "mt5_adapter", SimpleNamespace(
        connected=True,
        fetch_candles=lambda s, tf, count: [
            Candle(symbol="XAUUSD", timeframe="M15", time=now - 300 * i,
                   open=2000.0 + i, high=2001.0 + i, low=1999.0 + i,
                   close=2000.5 + i, volume=5.0, tick_volume=9.0)
            for i in range(10)],
        status=lambda: {"connected": True, "attach_mode": "script",
                        "last_error": None}))
    market_plane.publish_quote(
        MarketState(symbol="XAUUSD", bid=2000.0, ask=2000.5, spread=0.5,
                    last_price=2000.5, last_tick_time=now),
        source="mt5")
    body = api.market_data(symbol="XAUUSD", timeframe="M15", limit=10)
    assert body["ok"] is True
    assert body["source"] == "mt5"
    assert body["version"] >= 1
    assert len(body["candles"]) == 10
    snap = body["last_bar_snapshot"]
    assert snap is not None
    assert snap["bid"] == 2000.0 and snap["ask"] == 2000.5
    assert snap["close"] == 2009.5


def test_market_feeds_endpoint_is_honest_when_idle():
    body = api.market_feeds()
    assert body["ok"] is True
    assert body["summary"]["live"] is False
    assert body["windows"] == []


def test_market_data_without_symbol_lists_known_symbols(monkeypatch):
    from core.market_plane import market_plane
    from core.state import MarketState
    import time as _time

    market_plane.publish_quote(
        MarketState(symbol="XAUUSD", bid=1.0, ask=1.0, last_price=1.0,
                    last_tick_time=_time.time()), source="mt5")
    body = api.market_data()
    assert body["ok"] is True
    assert "XAUUSD" in body["symbols"]


def _timeline_candles(rows: int = 60, base: float = 2000.0) -> list[Candle]:
    out = [
        Candle(symbol="XAUUSD", timeframe="M5", time=float(10_000_000 + i),
               open=base + (i % 2) * 0.02, high=base + (i % 2) * 0.02 + 0.05,
               low=base + (i % 2) * 0.02 - 0.05, close=base + (i % 2) * 0.02 + 0.01,
               volume=1.0, tick_volume=1.0)
        for i in range(rows)
    ]
    # A sweep above the range high that fails to hold -> a structural event.
    out.append(Candle(symbol="XAUUSD", timeframe="M5", time=float(10_000_000 + rows),
                      open=base, high=base + 3.5, low=base - 0.03, close=base,
                      volume=1.0, tick_volume=1.0))
    return out


def test_chart_events_returns_timeline_and_provenance(monkeypatch):
    fake = SimpleNamespace(
        connected=True,
        fetch_candles=lambda s, tf, count: _timeline_candles(),
        status=lambda: {"connected": True, "attach_mode": "script",
                        "last_error": None},
    )
    monkeypatch.setattr(api, "mt5_adapter", fake)
    body = api.chart_events(symbol="xauusd", timeframe="M5", bars=100)
    assert body["ok"] is True
    assert body["symbol"] == "XAUUSD"
    assert body["count"] == len(body["events"])
    assert body["count"] >= 1
    assert body["provenance"]["source"] == "mt5"
    for e in body["events"]:
        assert {"id", "type", "side", "time", "price", "text_en", "text_ar"} <= set(e)
        assert e["type"] in {"sweep", "displacement", "fvg", "retrace"}


def test_chart_events_rejects_unsupported_symbol(monkeypatch):
    monkeypatch.setattr(api, "mt5_adapter", _fake_adapter())
    with pytest.raises(HTTPException) as exc:
        api.chart_events(symbol="SOLUSD", timeframe="M5", bars=100)
    assert exc.value.status_code == 400


def test_chart_events_no_candles_reports_error(monkeypatch):
    fake = SimpleNamespace(
        connected=True,
        fetch_candles=lambda s, tf, count: [],
        status=lambda: {"connected": True, "attach_mode": "script",
                        "last_error": "copy_rates failed"},
    )
    monkeypatch.setattr(api, "mt5_adapter", fake)
    body = api.chart_events(symbol="XAUUSD", timeframe="M5", bars=300)
    assert body["ok"] is False
    assert body["error"] == "no_candles"
    assert body["events"] == []
    assert body["count"] == 0
