"""Tests for the mirror venue-candles extension (chart-alerts design §2,
step (a)): the stream key grows from (symbol, timeframe) to
(venue, symbol, timeframe), and each alert's evaluation bar window gains
its own permanent store keyed by alert_id.

Venue bars are never mixed into the canonical plane: the plane owns
Twelve Data bars, venue bars live in the mirror tables only, and the
alert window is the single source of truth for outcome measurement.
"""

import json
import sys
import time

import pytest

sys.path.insert(0, ".")

from operations.live_state import LiveStateClient  # noqa: E402
from operations.mirror import (  # noqa: E402
    MIRROR_ALERT_WINDOW_MAX_BARS,
    MIRROR_VENUE_MAX_SNAPSHOTS,
    alert_window_state,
    append_alert_bars,
    build_alert_window,
    build_venue_candles,
    content_hash,
    timeframe_seconds,
    validate_alert_window,
    validate_venue_candles,
)

TOKEN = "bridge-token-for-tests"


@pytest.fixture()
def api_client():
    from fastapi.testclient import TestClient
    from operations.api import app
    return TestClient(app)


@pytest.fixture(autouse=True)
def _bridge_token(monkeypatch):
    monkeypatch.setenv("TRADERAIG_LIVE_STATE_TOKEN", TOKEN)


@pytest.fixture(autouse=True)
def _clear_mirror_tables():
    """Mirror rows are per-test: a stored snapshot must never leak into
    the next test's "missing" assertion."""
    from sqlalchemy import delete

    from persistence.db import bind_test_session, make_live_session
    from persistence.models import (
        LiveStateSnapshotDB,
        MirrorAlertDB,
        MirrorAlertWindowDB,
        MirrorLabSummaryDB,
        MirrorVenueCandlesDB,
    )

    # Two engines: route tests write through make_live_session, repo
    # tests through bind_test_session (in-memory SQLite). Clear both,
    # or repo rows leak across tests and the next test's count is off.
    for make_session in (make_live_session, bind_test_session):
        session = make_session()
        try:
            for model in (MirrorAlertDB, MirrorAlertWindowDB,
                          MirrorLabSummaryDB, MirrorVenueCandlesDB,
                          LiveStateSnapshotDB):
                session.execute(delete(model))
            session.commit()
        finally:
            session.close()
    yield
    for make_session in (make_live_session, bind_test_session):
        session = make_session()
        try:
            for model in (MirrorAlertDB, MirrorAlertWindowDB,
                          MirrorLabSummaryDB, MirrorVenueCandlesDB,
                          LiveStateSnapshotDB):
                session.execute(delete(model))
            session.commit()
        finally:
            session.close()


@pytest.fixture()
def _persistence(monkeypatch):
    """Turn persistence on: the mirror routes read/write the live store."""
    monkeypatch.setenv("TRADERAIG_PERSIST", "1")


def _auth_headers(token=TOKEN):
    return {"Authorization": "Bearer %s" % token}


def _bars(n=3, start=1796000000.0, step=60.0):
    return [
        {"time": start + i * step, "open": 0.65 + i * 0.0001,
         "high": 0.66 + i * 0.0001, "low": 0.64 + i * 0.0001,
         "close": 0.655 + i * 0.0001, "volume": 10.0, "tick_volume": 5.0}
        for i in range(n)
    ]


def _m15_bars(n=3, start=1796000000.0):
    return _bars(n=n, start=start, step=900.0)


# ---------------------------------------------------------------------------
# Venue key shape: (venue, symbol, timeframe)
# ---------------------------------------------------------------------------


def test_venue_key_accepts_each_venue():
    for venue, symbol, timeframe, bars in (
            ("mt5", "BTCUSD", "M15", _m15_bars()),
            ("match-trader", "AUDUSD", "M1", _bars()),
            ("fundednext-mt5", "AUDUSD", "M1", _bars())):
        payload = build_venue_candles(
            symbol, timeframe, bars, published_by="device",
            collected_at=1796000000.0, venue=venue)
        assert payload["venue"] == venue
        assert payload["symbol"] == symbol
        assert payload["timeframe"] == timeframe
        assert validate_venue_candles(payload) is None


def test_venue_key_defaults_to_mt5_for_the_december_push():
    payload = build_venue_candles(
        "BTCUSD", "M15", _m15_bars(), published_by="device",
        collected_at=1796000000.0)
    assert payload["venue"] == "mt5"
    assert validate_venue_candles(payload) is None


def test_venue_key_rejects_unknown_venue():
    with pytest.raises(ValueError, match="unsupported venue"):
        build_venue_candles("AUDUSD", "M1", _bars(), published_by="device",
                            collected_at=1796000000.0, venue="binance")
    payload = build_venue_candles(
        "AUDUSD", "M1", _bars(), published_by="device",
        collected_at=1796000000.0, venue="match-trader")
    payload = dict(payload, venue="binance")
    payload["content_hash"] = content_hash(payload)
    assert validate_venue_candles(payload) == "unsupported venue: binance"


def test_freshness_rule_is_two_times_timeframe():
    assert timeframe_seconds("M1") == 60
    assert timeframe_seconds("M15") == 900
    assert timeframe_seconds("H1") == 3600
    assert timeframe_seconds("nope") == 900
    for timeframe, step in (("M1", 60.0), ("M15", 900.0), ("H1", 3600.0)):
        payload = build_venue_candles(
            "AUDUSD", timeframe, _bars(step=step), published_by="device",
            collected_at=1796000000.0, venue="match-trader")
        # 2x timeframe rule (design §3.2b): M1 -> 2 min, M15 -> 30 min.
        assert payload["fresh_until"] == 1796000000.0 + 2 * step


# ---------------------------------------------------------------------------
# Alert window: build, validate, append, state
# ---------------------------------------------------------------------------


def test_alert_window_build_and_validate():
    bars = _bars(n=5, step=60.0)
    payload = build_alert_window(
        "audusd:ict_liquidity_sweep_reversal:v1:long:1796000000",
        "match-trader", "AUDUSD", "M1", bars,
        issued_at=1796000300.0, published_by="TAIG-FundingPips-Evaluator",
        collected_at=1796000300.0)
    assert payload["kind"] == "alert-window"
    assert payload["alert_id"].startswith("audusd:")
    assert payload["venue"] == "match-trader"
    assert payload["symbol"] == "AUDUSD"
    assert payload["timeframe"] == "M1"
    assert payload["window_start"] == bars[0]["time"]
    assert payload["window_end"] == bars[-1]["time"]
    assert payload["last_bar_time"] == bars[-1]["time"]
    assert payload["last_close"] == bars[-1]["close"]
    assert payload["fresh_until"] == bars[-1]["time"] + 120.0
    assert validate_alert_window(payload) is None


def test_alert_window_rejects_bad_alert_id_unknown_venue_and_cap():
    bars = _bars(n=3, step=60.0)
    with pytest.raises(ValueError, match="alert_id is required"):
        build_alert_window("", "match-trader", "AUDUSD", "M1", bars,
                           issued_at=1796000300.0, published_by="device")
    with pytest.raises(ValueError, match="unsupported venue"):
        build_alert_window("a:b:c", "binance", "AUDUSD", "M1", bars,
                           issued_at=1796000300.0, published_by="device")
    with pytest.raises(ValueError, match="non-empty list"):
        build_alert_window("a:b:c", "match-trader", "AUDUSD", "M1", [],
                           issued_at=1796000300.0, published_by="device")
    too_many = _bars(n=MIRROR_ALERT_WINDOW_MAX_BARS + 1, step=60.0)
    with pytest.raises(ValueError, match="exceeds"):
        build_alert_window("a:b:c", "match-trader", "AUDUSD", "M1",
                           too_many, issued_at=1796000300.0,
                           published_by="device")


def test_alert_window_append_dedupes_grows_and_refuses():
    window = build_alert_window(
        "audusd:v6:long:1796000000", "match-trader", "AUDUSD", "M1",
        _bars(n=3, step=60.0), issued_at=1796000300.0,
        published_by="device", collected_at=1796000300.0)
    # Re-appending the last stored bar changes nothing (idempotent).
    same = append_alert_bars(window, _bars(n=1, start=1796000120.0,
                                           step=60.0))
    assert same["bars"] == window["bars"]
    assert same["content_hash"] == window["content_hash"]
    # Appending genuinely new bars grows the window and re-hashes it.
    grown = append_alert_bars(window, _bars(n=2, start=1796000180.0,
                                            step=60.0))
    assert len(grown["bars"]) == 5
    assert grown["last_bar_time"] == 1796000180.0 + 60.0
    assert grown["window_end"] == grown["last_bar_time"]
    assert grown["content_hash"] != window["content_hash"]
    assert validate_alert_window(grown) is None
    assert len(window["bars"]) == 3  # pure: the stored window untouched
    # Non-increasing new bars are refused, never stored half-merged.
    with pytest.raises(ValueError, match="strictly increasing"):
        bad = _bars(n=2, start=1796000180.0, step=60.0)
        bad[1]["time"] = bad[0]["time"]
        append_alert_bars(window, bad)
    # An append past the cap is refused, never silently truncated.
    full = build_alert_window(
        "audusd:v6:long:1796000000", "match-trader", "AUDUSD", "M1",
        _bars(n=MIRROR_ALERT_WINDOW_MAX_BARS, step=60.0),
        issued_at=1796000300.0, published_by="device",
        collected_at=1796000300.0)
    with pytest.raises(ValueError, match="exceeds"):
        append_alert_bars(full, _bars(n=1, start=1796000000.0
                                      + MIRROR_ALERT_WINDOW_MAX_BARS * 60.0,
                                      step=60.0))


def test_alert_window_state_fresh_stale_missing():
    last = 1796000000.0
    assert alert_window_state(None, "M1") == "missing"
    assert alert_window_state(last, "M1", now=last + 120.0) == "fresh"
    assert alert_window_state(last, "M1", now=last + 121.0) == "stale"
    assert alert_window_state(last, "M15", now=last + 1800.0) == "fresh"
    assert alert_window_state(last, "M15", now=last + 1801.0) == "stale"


# ---------------------------------------------------------------------------
# Repository: venue isolation, alert-window round trip, no pruning of windows
# ---------------------------------------------------------------------------


def test_repository_venue_isolation():
    from persistence.db import bind_test_session
    from persistence.repositories import MirrorRepository

    repo = MirrorRepository(bind_test_session())
    mt5 = build_venue_candles("AUDUSD", "M15", _m15_bars(),
                              published_by="device",
                              collected_at=1796000000.0, venue="mt5")
    repo.save_venue_candles("AUDUSD", "M15", mt5,
                            received_at=1796000000.0, venue="mt5")
    mt = build_venue_candles("AUDUSD", "M1", _bars(),
                             published_by="device",
                             collected_at=1796000000.0,
                             venue="match-trader")
    repo.save_venue_candles("AUDUSD", "M1", mt,
                            received_at=1796000000.0,
                            venue="match-trader")
    got_mt5 = repo.get_latest_venue_candles("AUDUSD", "M15", venue="mt5")
    assert got_mt5 is not None
    assert got_mt5["payload"]["venue"] == "mt5"
    got_mt = repo.get_latest_venue_candles("AUDUSD", "M1",
                                           venue="match-trader")
    assert got_mt is not None
    assert got_mt["payload"]["venue"] == "match-trader"
    # Same symbol, wrong venue: nothing — keys never leak across venues.
    assert repo.get_latest_venue_candles("AUDUSD", "M1",
                                         venue="mt5") is None
    assert repo.get_latest_venue_candles("AUDUSD", "M15",
                                         venue="match-trader") is None


def test_repository_venue_prune_is_per_venue_key(tmp_path):
    from sqlalchemy import func, select

    from persistence.db import bind_test_session
    from persistence.models import MirrorVenueCandlesDB
    from persistence.repositories import MirrorRepository

    repo = MirrorRepository(bind_test_session())
    for venue in ("mt5", "match-trader"):
        for i in range(MIRROR_VENUE_MAX_SNAPSHOTS + 5):
            payload = build_venue_candles(
                "AUDUSD", "M1", _bars(), published_by="device",
                collected_at=1796000000.0 + i, venue=venue)
            repo.save_venue_candles("AUDUSD", "M1", payload,
                                    received_at=1796000000.0 + i,
                                    venue=venue)
    session = bind_test_session()
    try:
        for venue in ("mt5", "match-trader"):
            count = session.execute(
                select(func.count()).select_from(MirrorVenueCandlesDB)
                .where(MirrorVenueCandlesDB.venue == venue)
                .where(MirrorVenueCandlesDB.symbol == "AUDUSD")
                .where(MirrorVenueCandlesDB.timeframe == "M1")
            ).scalar_one()
            assert count == MIRROR_VENUE_MAX_SNAPSHOTS
    finally:
        session.close()


def test_repository_alert_window_round_trip_upsert_and_no_prune():
    from persistence.db import bind_test_session
    from persistence.repositories import MirrorRepository

    repo = MirrorRepository(bind_test_session())
    alert_id = "audusd:v6:long:1796000000"
    window = build_alert_window(
        alert_id, "match-trader", "AUDUSD", "M1", _bars(n=3, step=60.0),
        issued_at=1796000300.0, published_by="device",
        collected_at=1796000300.0)
    saved = repo.save_alert_window(alert_id, window,
                                   received_at=1796000300.0)
    assert saved["alert_id"] == alert_id
    assert saved["venue"] == "match-trader"
    assert saved["window_start"] == 1796000000.0
    got = repo.get_alert_window(alert_id)
    assert got is not None
    assert got["payload"]["bars"] == window["bars"]
    assert got["payload"]["content_hash"] == window["content_hash"]
    # Appending through the repository grows the stored window.
    grown = repo.append_alert_bars(
        alert_id, _bars(n=2, start=1796000180.0, step=60.0),
        received_at=1796000400.0)
    assert grown is not None
    assert len(grown["payload"]["bars"]) == 5
    # Re-saving the same alert_id replaces the row whole (upsert).
    again = repo.save_alert_window(alert_id, window,
                                   received_at=1796000500.0)
    assert len(again["payload"]["bars"]) == 3
    # Appending to an alert with no window returns None — never creates.
    assert repo.append_alert_bars("no-such-alert", _bars(),
                                  received_at=1796000500.0) is None
    assert repo.get_alert_window("no-such-alert") is None
    # Windows are never pruned: saving many venue rows leaves them.
    for i in range(5):
        payload = build_venue_candles(
            "BTCUSD", "M15", _m15_bars(), published_by="device",
            collected_at=1796000000.0 + i, venue="mt5")
        repo.save_venue_candles("BTCUSD", "M15", payload,
                                received_at=1796000000.0 + i, venue="mt5")
    assert repo.get_alert_window(alert_id) is not None


def test_venue_bars_never_touch_the_lab_summary_store():
    from persistence.db import bind_test_session
    from persistence.repositories import MirrorRepository

    repo = MirrorRepository(bind_test_session())
    payload = build_venue_candles("BTCUSD", "M15", _m15_bars(),
                                  published_by="device",
                                  collected_at=1796000000.0, venue="mt5")
    repo.save_venue_candles("BTCUSD", "M15", payload,
                            received_at=1796000000.0, venue="mt5")
    window = build_alert_window(
        "btcusd:v1:long:1796000000", "mt5", "BTCUSD", "M15",
        _m15_bars(), issued_at=1796000300.0, published_by="device",
        collected_at=1796000300.0)
    repo.save_alert_window("btcusd:v1:long:1796000000", window,
                           received_at=1796000300.0)
    # The lab summary store is a different table: venue pushes leave it
    # empty, so a venue window can never be read back as a lab summary.
    assert repo.get_latest_lab_summary() is None


# ---------------------------------------------------------------------------
# API: venue isolation, alert-window round trip, auth, hash
# ---------------------------------------------------------------------------


def test_api_venue_get_defaults_to_mt5_and_isolates(api_client,
                                                   _persistence):
    mt5 = build_venue_candles("AUDUSD", "M15", _m15_bars(),
                              published_by="device",
                              collected_at=time.time(), venue="mt5")
    resp = api_client.post(
        "/mirror/venue-candles",
        json={"payload": mt5, "received_at": mt5["collected_at"],
              "source": "device"},
        headers=_auth_headers())
    assert resp.status_code == 200, resp.text
    mt = build_venue_candles("AUDUSD", "M1", _bars(),
                             published_by="device",
                             collected_at=time.time(),
                             venue="match-trader")
    resp = api_client.post(
        "/mirror/venue-candles",
        json={"payload": mt, "received_at": mt["collected_at"],
              "source": "device"},
        headers=_auth_headers())
    assert resp.status_code == 200, resp.text
    # No venue param: the December default (mt5) — and no match-trader
    # bars leak into it.
    body = api_client.get(
        "/mirror/venue-candles",
        params={"symbol": "AUDUSD", "timeframe": "M1"}).json()
    assert body["payload"] is None
    assert body["state"] == "missing"
    body = api_client.get(
        "/mirror/venue-candles",
        params={"symbol": "AUDUSD", "timeframe": "M1",
                "venue": "match-trader"}).json()
    assert body["state"] == "fresh"
    assert body["payload"]["venue"] == "match-trader"
    assert len(body["payload"]["bars"]) == 3


def test_api_alert_window_round_trip_append_and_missing(api_client,
                                                      _persistence):
    alert_id = "audusd:v6:long:1796000000"
    now = time.time()
    window = build_alert_window(
        alert_id, "match-trader", "AUDUSD", "M1", _bars(n=3, step=60.0),
        issued_at=now - 60.0, published_by="TAIG-FundingPips-Evaluator",
        collected_at=now - 60.0)
    # The bars end ~now, so the window reads fresh (2x M1 = 2 min).
    window["bars"][-1]["time"] = now - 30.0
    window["bars"][-2]["time"] = now - 90.0
    window["bars"][-3]["time"] = now - 150.0
    window["window_start"] = now - 150.0
    window["last_bar_time"] = now - 30.0
    window["window_end"] = now - 30.0
    window["fresh_until"] = now - 30.0 + 120.0
    window["content_hash"] = content_hash(window)
    assert validate_alert_window(window) is None

    resp = api_client.post(
        "/mirror/alert-window",
        json={"payload": window, "received_at": now, "source": "device"},
        headers=_auth_headers())
    assert resp.status_code == 200, resp.text

    body = api_client.get("/mirror/alert-window",
                          params={"alert_id": alert_id}).json()
    assert body["state"] == "fresh"
    assert len(body["payload"]["bars"]) == 3
    assert body["payload"]["venue"] == "match-trader"

    resp = api_client.post(
        "/mirror/alert-window/append",
        json={"payload": {"alert_id": alert_id,
                          "bars": [{"time": now + 30.0, "open": 0.6551,
                                    "high": 0.6561, "low": 0.6541,
                                    "close": 0.6555, "volume": 10.0,
                                    "tick_volume": 5.0}]},
              "received_at": now, "source": "device"},
        headers=_auth_headers())
    assert resp.status_code == 200, resp.text
    assert resp.json()["bars"] == 4

    body = api_client.get("/mirror/alert-window",
                          params={"alert_id": alert_id}).json()
    assert len(body["payload"]["bars"]) == 4

    # Appending to an alert with no window is a 404, never a creation.
    resp = api_client.post(
        "/mirror/alert-window/append",
        json={"payload": {"alert_id": "no-such-alert",
                          "bars": [{"time": now, "open": 1.0, "high": 1.0,
                                    "low": 1.0, "close": 1.0, "volume": 1.0,
                                    "tick_volume": 1.0}]},
              "received_at": now, "source": "device"},
        headers=_auth_headers())
    assert resp.status_code == 404, resp.text

    body = api_client.get("/mirror/alert-window",
                          params={"alert_id": "no-such-alert"}).json()
    assert body["payload"] is None
    assert body["state"] == "missing"


def test_api_append_accepts_live_state_client_body(api_client,
                                                   _persistence):
    """The outcome job's append reaches the handler.

    The body is built by the real LiveStateClient and replayed
    through the real handler: wrapped in the "payload" envelope,
    the append lands (200) and the bar count grows. Old
    behaviour: the client posted a flat body, so the handler
    refused it with 400 "payload is required" and the outcome
    job failed every append.
    """
    alert_id = "audusd:v6:long:1796000000"
    now = time.time()
    window = build_alert_window(
        alert_id, "match-trader", "AUDUSD", "M1", _bars(n=3, step=60.0),
        issued_at=now - 60.0, published_by="TAIG-FundingPips-Evaluator",
        collected_at=now - 60.0)
    window["bars"][-1]["time"] = now - 30.0
    window["bars"][-2]["time"] = now - 90.0
    window["bars"][-3]["time"] = now - 150.0
    window["window_start"] = now - 150.0
    window["last_bar_time"] = now - 30.0
    window["window_end"] = now - 30.0
    window["fresh_until"] = now - 30.0 + 120.0
    window["content_hash"] = content_hash(window)
    assert validate_alert_window(window) is None
    resp = api_client.post(
        "/mirror/alert-window",
        json={"payload": window, "received_at": now, "source": "device"},
        headers=_auth_headers())
    assert resp.status_code == 200, resp.text

    captured = {}

    class _CapturingResponse:
        def __init__(self, payload):
            self._payload = payload

        def read(self):
            return json.dumps(self._payload).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class _CapturingOpener:
        def open(self, request, timeout=None):
            captured["body"] = json.loads(request.data.decode("utf-8"))
            captured["url"] = request.full_url
            return _CapturingResponse({"ok": True, "bars": 4})

    client = LiveStateClient("https://api.example.invalid", token=TOKEN,
                             opener=_CapturingOpener())
    new_bar = {"time": now + 30.0, "open": 0.6551, "high": 0.6561,
               "low": 0.6541, "close": 0.6555, "volume": 10.0,
               "tick_volume": 5.0}
    assert client.append_alert_window(alert_id, [new_bar]) == {
        "ok": True, "bars": 4}
    assert captured["url"] == (
        "https://api.example.invalid/mirror/alert-window/append")

    resp = api_client.post(
        "/mirror/alert-window/append",
        json=captured["body"],
        headers=_auth_headers())
    assert resp.status_code == 200, resp.text
    assert resp.json()["bars"] == 4

    body = api_client.get("/mirror/alert-window",
                          params={"alert_id": alert_id}).json()
    assert len(body["payload"]["bars"]) == 4


def test_api_append_flat_body_without_payload_wrapper_is_400(
        api_client, _persistence):
    """Control: the old flat append body is still refused 400.

    The envelope requires a "payload" dict; a body with alert_id
    and bars at the top level never reaches the append logic.
    """
    resp = api_client.post(
        "/mirror/alert-window/append",
        json={"alert_id": "audusd:v6:long:1796000000",
              "bars": _bars(), "source": "device"},
        headers=_auth_headers())
    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"] == "payload is required"


def test_api_alert_window_post_without_token_is_401(api_client,
                                                   _persistence):
    window = build_alert_window(
        "audusd:v6:long:1796000000", "match-trader", "AUDUSD", "M1",
        _bars(), issued_at=1796000300.0, published_by="device",
        collected_at=1796000300.0)
    resp = api_client.post(
        "/mirror/alert-window",
        json={"payload": window, "received_at": 1796000300.0,
              "source": "device"})
    assert resp.status_code == 401, resp.text
    resp = api_client.post(
        "/mirror/alert-window/append",
        json={"payload": {"alert_id": "audusd:v6:long:1796000000",
                          "bars": _bars()},
              "received_at": 1796000300.0, "source": "device"})
    assert resp.status_code == 401, resp.text


def test_api_alert_window_post_with_tampered_hash_is_400(api_client,
                                                        _persistence):
    window = build_alert_window(
        "audusd:v6:long:1796000000", "match-trader", "AUDUSD", "M1",
        _bars(), issued_at=1796000300.0, published_by="device",
        collected_at=1796000300.0)
    window = dict(window, venue="fundednext-mt5")
    resp = api_client.post(
        "/mirror/alert-window",
        json={"payload": window, "received_at": 1796000300.0,
              "source": "device"},
        headers=_auth_headers())
    assert resp.status_code == 400, resp.text
