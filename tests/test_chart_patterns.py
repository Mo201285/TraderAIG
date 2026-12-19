"""Chart pattern overlays + MT5-primary source selection.

Display only: overlays are inferred from the displayed candles,
``live_effect`` is ``none``, and TwelveData is the named fallback
when the MT5 venue mirror is missing or stale.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.contracts import Candle  # noqa: E402
from intelligence.chart_patterns import (  # noqa: E402
    build_chart_patterns,
    candlestick_badge,
    geometric_overlays,
    harmonic_overlays,
)

BASE = 1767225600.0


def _c(i, o, h, l, c):
    return Candle(symbol="EURUSD", timeframe="M15", time=BASE + i * 900,
                  open=o, high=h, low=l, close=c,
                  volume=10.0, tick_volume=10.0)


def _series(points, tail=4):
    coords = [(6 + i * 6, price, kind) for i, (price, kind)
              in enumerate(points)]
    total = coords[-1][0] + tail + 1
    closes = []
    for i in range(total):
        if i < coords[0][0]:
            start = coords[0][1] + (1.0 if coords[0][2] == "low"
                                    else -1.0)
            closes.append(start + (coords[0][1] - start) * i / 6)
            continue
        for (i0, p0, _), (i1, p1, _) in zip(coords, coords[1:]):
            if i0 <= i <= i1:
                closes.append(p0 + (p1 - p0) * (i - i0) / (i1 - i0))
                break
        else:
            step = -0.2 if coords[-1][2] == "high" else 0.2
            closes.append(coords[-1][1] + step * (i - coords[-1][0]))
    pivot_at = {i: (price, kind) for i, price, kind in coords}
    candles = []
    for i, close in enumerate(closes):
        high, low = close + 0.01, close - 0.01
        if i in pivot_at:
            price, kind = pivot_at[i]
            if kind == "high":
                high = price
            else:
                low = price
        candles.append(Candle(
            symbol="EURUSD", timeframe="H1", time=BASE + i * 3600,
            open=close, high=high, low=low, close=close,
            volume=10.0, tick_volume=10.0))
    return candles


def test_ascending_triangle_overlay_has_coordinates_and_state():
    candles = [_c(i, 100, 101, 99, 100) for i in range(20)]
    # Last 12: flat top at 110, rising lows.
    for j in range(12):
        low = 100 + j * 0.5
        candles.append(_c(20 + j, low + 2, 110, low, low + 3))
    overlays = geometric_overlays(candles)
    tri = [o for o in overlays if o["kind"] == "ascending_triangle"]
    assert tri and tri[0]["state"] == "forming"
    assert tri[0]["inferred"] is True
    assert tri[0]["live_effect"] == "none"
    roles = {line["role"] for line in tri[0]["lines"]}
    assert roles == {"resistance", "support"}
    for line in tri[0]["lines"]:
        assert len(line["points"]) == 2
        assert line["points"][0]["time"] < line["points"][1]["time"]


def test_rectangle_overlay_zone_and_broken_state():
    candles = [_c(i, 100, 101, 99, 100) for i in range(12)]
    overlays = geometric_overlays(candles)
    rect = [o for o in overlays if o["kind"] == "rectangle_range"]
    assert rect and rect[0]["zone"] == {
        "top": 101, "bottom": 99, "role": "range"}
    assert rect[0]["state"] == "forming"
    candles[-1] = _c(11, 100, 104, 99, 103.5)
    rect = [o for o in geometric_overlays(candles)
            if o["kind"] == "rectangle_range"]
    assert rect and rect[0]["state"] == "broken"


def test_bat_overlay_points_prz_and_labels():
    candles = _series([(100, "low"), (110, "high"), (105.5, "low"),
                       (108.28, "high"), (101.14, "low")])
    overlays = harmonic_overlays(candles)
    bat = [o for o in overlays if o["kind"] == "bat"]
    assert bat and bat[0]["family"] == "harmonic"
    assert [p["label"] for p in bat[0]["points"]] == \
        ["X", "A", "B", "C", "D"]
    assert bat[0]["zone"]["role"] == "prz"
    assert bat[0]["zone"]["bottom"] < bat[0]["zone"]["top"]
    assert len(bat[0]["lines"]) == 4


def test_head_shoulders_overlay_neckline_line():
    candles = _series([(100, "low"), (108, "high"), (102, "low"),
                       (112, "high"), (102, "low"), (108, "high"),
                       (96, "low")], tail=8)
    overlays = harmonic_overlays(candles)
    hs = [o for o in overlays if o["kind"] == "head_shoulders"]
    assert hs and hs[0]["family"] == "head_shoulders"
    assert any(line["role"] == "neckline" for line in hs[0]["lines"])
    assert [p["label"] for p in hs[0]["points"]] == \
        ["LS", "T1", "HEAD", "T2", "RS"]


def test_candlestick_badge_pin_bar_and_engulfing():
    candles = [_c(i, 100, 101, 99, 100) for i in range(10)]
    candles.append(_c(10, 100, 100.4, 96, 100.3))   # long lower wick
    badge = candlestick_badge(candles)
    assert {"kind": "pin_bar", "direction": "long"} in badge["patterns"]
    candles[-1] = _c(10, 98, 103, 97.5, 102.5)      # engulfs prev range
    badge = candlestick_badge(candles)
    assert {"kind": "bullish_engulfing", "direction": "long"} \
        in badge["patterns"]
    assert badge["inferred"] is True and badge["live_effect"] == "none"


def test_build_chart_patterns_shape():
    candles = [_c(i, 100, 101, 99, 100) for i in range(30)]
    payload = build_chart_patterns(candles)
    assert payload["inferred"] is True
    assert payload["live_effect"] == "none"
    assert isinstance(payload["patterns"], list)
    assert "candlestick" in payload


def _fake_candles(n=60):
    return [_c(i, 100, 101, 99, 100.5) for i in range(n)]


def test_chart_candles_mt5_mirror_primary_when_fresh(monkeypatch):
    import operations.api as api

    monkeypatch.setattr(
        api, "_mirror_chart_candles",
        lambda s, tf, b: (_fake_candles(),
                          {"source": "device_mirror",
                           "freshness": "fresh", "age_seconds": 30.0}))
    monkeypatch.setattr(
        api, "_plane_candles_bounded",
        lambda s, tf, b: (_ for _ in ()).throw(
            AssertionError("plane must not be read")))
    candles, prov = api._chart_candles("EURUSD", "M15", 300)
    assert candles and prov["primary_source"] == "mt5_venue"
    assert prov["fallback_reason"] is None
    assert prov["last_close"] == 100.5
    price = api._chart_live_price(candles, prov)
    assert price["price"] == 100.5 and price["is_tick"] is False
    assert price["source"] == "mt5_venue"


def test_chart_candles_twelvedata_fallback_named_when_mirror_stale(
        monkeypatch):
    import operations.api as api

    monkeypatch.setattr(
        api, "_mirror_chart_candles",
        lambda s, tf, b: (_fake_candles(),
                          {"source": "device_mirror",
                           "freshness": "stale", "age_seconds": 9999.0}))
    monkeypatch.setattr(
        api, "_plane_candles_bounded",
        lambda s, tf, b: (_fake_candles(),
                          {"source": "twelvedata", "freshness": "fresh"}))
    candles, prov = api._chart_candles("EURUSD", "M15", 300)
    assert candles and prov["source"] == "twelvedata"
    assert prov["fallback_reason"] == "mt5_mirror_stale"


def test_chart_candles_stale_mirror_last_resort_labelled(monkeypatch):
    import operations.api as api

    monkeypatch.setattr(
        api, "_mirror_chart_candles",
        lambda s, tf, b: (_fake_candles(),
                          {"source": "device_mirror",
                           "freshness": "stale", "age_seconds": 9999.0}))
    monkeypatch.setattr(
        api, "_plane_candles_bounded",
        lambda s, tf, b: ([], {"source": None, "freshness": "missing"}))
    candles, prov = api._chart_candles("EURUSD", "M15", 300)
    assert candles and prov["freshness"] == "stale"
    assert prov["fallback_reason"] == "plane_empty_stale_mirror"
