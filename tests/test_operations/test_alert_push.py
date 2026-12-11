"""Tests for chart-alerts step (b): the alert event + watch push.

The evaluator chain builds the alert event and hands it to the sink
with the evaluation bars; the pusher writes the evaluation window and
then the alert record to the mirror, edge-triggered once per alert_id.
The push is display-only: it never orders, never touches a live
account. Readiness (§10.4) is computed live at display time and is
never stored in the record.
"""

import json
import sys
import urllib.error
from datetime import datetime, timezone

import pytest

sys.path.insert(0, ".")

from operations.alert_push import (  # noqa: E402
    AlertPushError,
    AlertPusher,
    check_window_matches_event,
    compute_readiness,
    validate_alert_event,
)
from operations.evaluator_chain import VenueBar  # noqa: E402
from operations.live_state import (  # noqa: E402
    LiveStateClient,
    LiveStateError,
)
from operations.mirror import (  # noqa: E402
    build_alert_record,
    build_alert_window,
    validate_alert_record,
    validate_alert_window,
)

TOKEN = "bridge-token-for-tests"
BASE = 1796700000  # 2026-12-08T03:20:00Z, a minute boundary


def _iso(epoch):
    return datetime.fromtimestamp(float(epoch), tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def _bars(n=300, start=None, step=60.0):
    """Evaluation bars as VenueBar objects, ending one minute before issue."""
    first = BASE - n * 60 if start is None else start
    return [
        VenueBar(time=float(first + i * step), open=0.6565, high=0.6566,
                 low=0.6564, close=0.6565, tick_volume=5.0, volume=10.0)
        for i in range(n)
    ]


def _bar_dicts(n=300, start=None, step=60.0):
    return [
        {"time": bar.time, "open": bar.open, "high": bar.high,
         "low": bar.low, "close": bar.close, "volume": bar.volume,
         "tick_volume": bar.tick_volume}
        for bar in _bars(n=n, start=start, step=step)
    ]


def _event(**overrides):
    bars = _bars()
    event = {
        "strategy_id": "audusd:ict_liquidity_sweep_reversal:v1",
        "symbol": "AUDUSD",
        "direction": "long",
        "entry": 0.6565,
        "entry_range": [0.656493, 0.656547],
        "entry_bar_time": _iso(bars[-1].time),
        "expires_at": _iso(BASE + 3600),
        "stop_loss": 0.65641,
        "sl_distance": 0.00009,
        "sl_distance_usd_per_lot": 9.0,
        "risk_usd": 1000.0,
        "risk_pct_equity": 1.0,
        "take_profit_1": 0.65659,
        "take_profit_2": 0.65668,
        "lots": 5.0,
        "volume_min": 0.01,
        "volume_max": 5.0,
        "volume_step": 0.01,
        "competition_max_lots": 5.0,
        "commission_usd": 30.0,
        "net_ev_usd": 459.0,
        "reason": {
            "strategy": "audusd:ict_liquidity_sweep_reversal:v1",
            "family": "ict_liquidity_sweep_reversal",
            "decision": "cleared_with_conditions",
            "expected_value_r": 0.489, "profit_factor": 2.392,
            "trades": 37, "oos_ev_r": 1.1401,
            "walkforward": "4/4", "survival": 0.977,
            "gates_passed": 7,
            "sensitivity_ev_r": 0.0345, "sensitivity_pf": 1.0661,
        },
        "invalidation": ("a candle close beyond the stop loss 0.656410, "
                         "or the daily loss line breached before entry, "
                         "or expiry at " + _iso(BASE + 3600)),
        "condition": "thin margin: sensitivity EV +0.0345R",
        "key": "audusd:ict_liquidity_sweep_reversal:v1:long:%d"
               % int(bars[-1].time),
        "issued_at": _iso(BASE),
        "bar_window_ref": {
            "venue": "match-trader", "symbol": "AUDUSD",
            "timeframe": "M1", "from": _iso(bars[0].time),
            "to": _iso(bars[-1].time), "bars": len(bars),
        },
        "account": "101377873",
        "venue": "match-trader",
        "server": "Match-Trader",
        "status": "open",
    }
    event["alert_id"] = event["key"]
    event.update(overrides)
    return event


class _FakeTransport:
    """Records pushes; optionally fails the window or the record once."""

    def __init__(self, fail_window=False, fail_record_once=False):
        self.window_calls = []
        self.record_calls = []
        self.fail_window = fail_window
        self.fail_record_once = fail_record_once

    def push_alert_window(self, payload):
        self.window_calls.append(payload)
        if self.fail_window:
            raise RuntimeError("mirror down")
        return {"ok": True, "received_at": payload["collected_at"] + 1.0}

    def push_alert_record(self, payload):
        self.record_calls.append(payload)
        if self.fail_record_once:
            self.fail_record_once = False
            raise RuntimeError("mirror down")
        return {"ok": True, "received_at": payload["collected_at"] + 2.0}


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
    from sqlalchemy import delete

    from persistence.db import bind_test_session, make_live_session
    from persistence.models import (
        LiveStateSnapshotDB,
        MirrorAlertDB,
        MirrorAlertWindowDB,
        MirrorLabSummaryDB,
        MirrorVenueCandlesDB,
    )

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
    monkeypatch.setenv("TRADERAIG_PERSIST", "1")


def _auth_headers(token=TOKEN):
    return {"Authorization": "Bearer %s" % token}


# ---------------------------------------------------------------------------
# Alert record: build + validate (mirror payload)
# ---------------------------------------------------------------------------


def test_alert_record_build_and_validate_round_trip():
    event = _event()
    assert validate_alert_event(event) is None
    record = build_alert_record(event, published_by="TAIG-Test-Pusher",
                                collected_at=BASE)
    assert record["kind"] == "alert"
    assert record["status"] == "open"
    assert record["alert_id"] == event["alert_id"]
    assert record["venue"] == "match-trader"
    assert record["symbol"] == "AUDUSD"
    assert record["timeframe"] == "M1"
    assert record["entry_range"] == [0.656493, 0.656547]
    assert record["bar_window_ref"] == event["bar_window_ref"]
    # The record carries the recommendation, never a stored readiness:
    # readiness is computed live at display time (§10.4).
    assert "ready" not in record and "readiness" not in record
    assert validate_alert_record(record) is None


def test_alert_record_rejects_bad_venue_status_and_ref_mismatch():
    event = _event()
    with pytest.raises(ValueError, match="unsupported venue"):
        build_alert_record(_event(venue="venue-x"),
                           published_by="device", collected_at=BASE)
    with pytest.raises(ValueError, match="status must be open"):
        build_alert_record(_event(status="won"),
                           published_by="device", collected_at=BASE)
    ref = dict(event["bar_window_ref"], venue="mt5")
    with pytest.raises(ValueError, match="bar_window_ref venue"):
        build_alert_record(_event(bar_window_ref=ref),
                           published_by="device", collected_at=BASE)
    with pytest.raises(ValueError, match="entry_range"):
        build_alert_record(_event(entry_range=[0.6566, 0.6565]),
                           published_by="device", collected_at=BASE)


def test_alert_record_rejects_tampered_hash():
    record = build_alert_record(_event(), published_by="device",
                                collected_at=BASE)
    record = dict(record, venue="fundednext-mt5")
    assert validate_alert_record(record) is not None
    assert "content_hash" in (validate_alert_record(record) or "")


def test_alert_event_validation_rejects_key_mismatch_and_bad_direction():
    assert validate_alert_event(_event(alert_id="other")) is not None
    assert validate_alert_event(_event(direction="sideways")) is not None
    assert validate_alert_event(_event(status="entered")) is not None
    assert validate_alert_event("not an event") is not None
    assert validate_alert_event(_event(lots=0)) is not None


# ---------------------------------------------------------------------------
# Alert window vs event: the window must BE the evaluation window
# ---------------------------------------------------------------------------


def test_window_match_accepts_the_evaluation_window():
    event = _event()
    window = build_alert_window(
        event["alert_id"], "match-trader", "AUDUSD", "M1", _bars(),
        issued_at=BASE, published_by="device", collected_at=BASE)
    assert validate_alert_window(window) is None
    assert check_window_matches_event(event, window) is None


def test_window_match_refuses_count_and_time_mismatch():
    event = _event()
    window = build_alert_window(
        event["alert_id"], "match-trader", "AUDUSD", "M1", _bars(),
        issued_at=BASE, published_by="device", collected_at=BASE)
    ref = dict(event["bar_window_ref"], bars=299)
    assert check_window_matches_event(_event(bar_window_ref=ref),
                                      window) is not None
    ref = dict(event["bar_window_ref"],
               **{"from": _iso(BASE - 300 * 60 + 60)})
    assert check_window_matches_event(_event(bar_window_ref=ref),
                                      window) is not None


def test_window_match_refuses_bars_after_issue_and_stale_bars():
    # Bars shifted one minute forward, with the ref matching them: the
    # last bar opens at issue time (the forming bar) — it is not an
    # evaluation bar.
    shifted = _bars(start=BASE - 300 * 60 + 60)
    key = ("audusd:ict_liquidity_sweep_reversal:v1:long:%d"
           % int(shifted[-1].time))
    ref = {"venue": "match-trader", "symbol": "AUDUSD", "timeframe": "M1",
           "from": _iso(shifted[0].time), "to": _iso(shifted[-1].time),
           "bars": len(shifted)}
    event = _event(key=key, alert_id=key,
                   entry_bar_time=_iso(shifted[-1].time),
                   bar_window_ref=ref)
    window = build_alert_window(
        event["alert_id"], "match-trader", "AUDUSD", "M1", shifted,
        issued_at=BASE, published_by="device", collected_at=BASE)
    assert "after issued_at" in (
        check_window_matches_event(event, window) or "")
    # Bars shifted ten minutes back, with the ref matching them: the
    # evaluation itself was stale at issue time.
    shifted = _bars(start=BASE - 300 * 60 - 600)
    key = ("audusd:ict_liquidity_sweep_reversal:v1:long:%d"
           % int(shifted[-1].time))
    ref = {"venue": "match-trader", "symbol": "AUDUSD", "timeframe": "M1",
           "from": _iso(shifted[0].time), "to": _iso(shifted[-1].time),
           "bars": len(shifted)}
    stale_event = _event(key=key, alert_id=key,
                         entry_bar_time=_iso(shifted[-1].time),
                         bar_window_ref=ref)
    window = build_alert_window(
        stale_event["alert_id"], "match-trader", "AUDUSD", "M1", shifted,
        issued_at=BASE, published_by="device", collected_at=BASE)
    assert "stale" in (check_window_matches_event(stale_event, window)
                        or "")


# ---------------------------------------------------------------------------
# Repository: alert records are permanent (the register never prunes)
# ---------------------------------------------------------------------------


def test_repository_alert_record_round_trip_and_no_prune(_persistence):
    from persistence.repositories import MirrorRepository

    repo = MirrorRepository()
    record = build_alert_record(_event(), published_by="device",
                                collected_at=BASE)
    entry = repo.save_alert_record(record["alert_id"], record,
                                   received_at=BASE + 1)
    assert entry["alert_id"] == record["alert_id"]
    assert entry["status"] == "open"
    assert entry["payload"] == record
    assert entry["content_hash"] == record["content_hash"]
    stored = repo.get_alert_record(record["alert_id"])
    assert stored is not None
    assert stored["status"] == "open"
    assert stored["payload"]["alert_id"] == record["alert_id"]
    # Re-saving the same alert (a retry) upserts; nothing is pruned.
    record2 = build_alert_record(
        _event(status="open"), published_by="device",
        collected_at=BASE + 5)
    repo.save_alert_record(record2["alert_id"], record2,
                           received_at=BASE + 6)
    assert repo.get_alert_record(record["alert_id"]) is not None


def test_repository_alert_list_filters_and_newest_first(_persistence):
    from persistence.repositories import MirrorRepository

    repo = MirrorRepository()
    first = build_alert_record(_event(), published_by="device",
                               collected_at=BASE)
    second_event = _event()
    second_event["alert_id"] = second_event["key"] = (
        second_event["key"] + ":2")
    second_event["entry_bar_time"] = _iso(BASE - 60 + 60)
    second = build_alert_record(second_event, published_by="device",
                                collected_at=BASE + 60)
    repo.save_alert_record(first["alert_id"], first, received_at=BASE + 1)
    repo.save_alert_record(second["alert_id"], second,
                           received_at=BASE + 61)
    listed = repo.list_alert_records()
    assert [row["alert_id"] for row in listed] == [
        second["alert_id"], first["alert_id"]]
    assert repo.list_alert_records(statuses=["open"]) == listed
    assert repo.list_alert_records(statuses=["won"]) == []
    assert repo.list_alert_records(statuses=["open", "won"]) == listed


# ---------------------------------------------------------------------------
# API routes
# ---------------------------------------------------------------------------


def test_api_alert_record_round_trip_and_list(api_client, _persistence):
    record = build_alert_record(_event(), published_by="device",
                                collected_at=BASE)
    resp = api_client.post(
        "/mirror/alert",
        json={"payload": record, "received_at": record["collected_at"],
              "source": "device"},
        headers=_auth_headers())
    assert resp.status_code == 200, resp.text
    assert resp.json()["ok"] is True
    resp = api_client.get("/mirror/alert",
                          params={"alert_id": record["alert_id"]},
                          headers=_auth_headers())
    assert resp.status_code == 200, resp.text
    assert resp.json()["payload"]["alert_id"] == record["alert_id"]
    assert resp.json()["state"] == "open"
    resp = api_client.get("/mirror/alerts",
                          params={"status": "open,entered"})
    assert resp.status_code == 200, resp.text
    assert [row["alert_id"] for row in resp.json()["alerts"]] == [
        record["alert_id"]]
    assert resp.json()["count"] == 1
    resp = api_client.get("/mirror/alerts", params={"status": "won"})
    assert resp.json()["alerts"] == []


def test_api_alert_record_post_without_token_is_401(api_client):
    record = build_alert_record(_event(), published_by="device",
                                collected_at=BASE)
    resp = api_client.post(
        "/mirror/alert",
        json={"payload": record, "received_at": record["collected_at"],
              "source": "device"})
    assert resp.status_code == 401


def test_api_alert_record_post_with_tampered_hash_is_400(api_client):
    record = build_alert_record(_event(), published_by="device",
                                collected_at=BASE)
    record = dict(record, venue="fundednext-mt5")
    resp = api_client.post(
        "/mirror/alert",
        json={"payload": record, "received_at": record["collected_at"],
              "source": "device"},
        headers=_auth_headers())
    assert resp.status_code == 400, resp.text


def test_api_alert_get_unknown_is_missing(api_client):
    resp = api_client.get("/mirror/alert", params={"alert_id": "nope"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["state"] == "missing"
    assert resp.json()["payload"] is None


# ---------------------------------------------------------------------------
# Client: LiveStateClient alert methods
# ---------------------------------------------------------------------------


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def read(self):
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeOpener:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def open(self, request, timeout=None):
        self.requests.append(request)
        return _FakeResponse(self.responses.pop(0))


def test_client_push_alert_window_and_record():
    opener = _FakeOpener([{"ok": True, "received_at": 1234567.0},
                          {"ok": True, "received_at": 1234567.0}])
    client = LiveStateClient("https://api.example.invalid",
                             token=TOKEN, timeout=5, opener=opener)
    window = build_alert_window(
        _event()["alert_id"], "match-trader", "AUDUSD", "M1", _bars(),
        issued_at=BASE, published_by="device", collected_at=BASE)
    record = build_alert_record(_event(), published_by="device",
                                collected_at=BASE)
    assert client.push_alert_window(window) == {
        "ok": True, "received_at": 1234567.0}
    assert client.push_alert_record(record) == {
        "ok": True, "received_at": 1234567.0}
    assert [c.full_url for c in opener.requests] == [
        "https://api.example.invalid/mirror/alert-window",
        "https://api.example.invalid/mirror/alert",
    ]
    assert opener.requests[0].get_header("Authorization") == (
        "Bearer %s" % TOKEN)
    body = json.loads(opener.requests[0].data.decode("utf-8"))
    assert body["source"] == "device"
    assert body["payload"]["alert_id"] == window["alert_id"]
    assert len(body["payload"]["bars"]) == 300


def test_client_append_alert_window_wraps_payload():
    """The outcome job's append carries the mirror envelope.

    Old behaviour: append_alert_window posted a flat body
    (alert_id, bars, source) with no "payload" wrapper, so the
    handler's _mirror_envelope refused it with 400 "payload is
    required" and the outcome job failed every append. Like every
    other push method, it now wraps the content in "payload".
    """
    opener = _FakeOpener([{"ok": True, "bars": 302}])
    client = LiveStateClient("https://api.example.invalid", token=TOKEN,
                             timeout=5, opener=opener)
    bars = _bar_dicts(n=2)
    assert client.append_alert_window(_event()["alert_id"], bars) == {
        "ok": True, "bars": 302}
    assert [c.full_url for c in opener.requests] == [
        "https://api.example.invalid/mirror/alert-window/append",
    ]
    assert opener.requests[0].get_header("Authorization") == (
        "Bearer %s" % TOKEN)
    body = json.loads(opener.requests[0].data.decode("utf-8"))
    assert body["source"] == "device"
    assert body["payload"]["alert_id"] == _event()["alert_id"]
    assert body["payload"]["bars"] == bars



# ---------------------------------------------------------------------------
# Client: mirror reads use the cloud service token
# ---------------------------------------------------------------------------


class _MiddlewareOpener:
    """Fake cloud middleware for mirror reads.

    GET /mirror/* returns 200 only when the X-Service-Token header
    carries the expected cloud service token; anything else is refused
    401, exactly as the live cloud refused the bridge Bearer token.
    """

    def __init__(self, expected_service_token, responses):
        self.expected = expected_service_token
        self.responses = list(responses)
        self.requests = []

    def open(self, request, timeout=None):
        self.requests.append(request)
        headers = {k.lower(): v for k, v in request.headers.items()}
        clean = request.full_url.split("?")[0]
        if "/mirror/" in clean and request.get_method() == "GET":
            if headers.get("x-service-token") != self.expected:
                raise urllib.error.HTTPError(
                    request.full_url, 401, "Unauthorized", {}, None)
        return _FakeResponse(self.responses.pop(0))


def _headers(request):
    return {k.lower(): v for k, v in request.headers.items()}


SERVICE_TOKEN = "fake-cloud-service-token"


def test_client_fetch_alerts_uses_cloud_service_token():
    """Mirror reads authenticate with the cloud service token.

    Old behaviour: LiveStateClient sent only the bridge Bearer token
    on every call, GETs included, so the cloud refused
    GET /mirror/alerts with 401 "malformed session token" and the
    outcome job could not read the register at all. Mirror GETs now
    carry X-Service-Token; the Bearer token is not sent on them.
    """
    opener = _MiddlewareOpener(SERVICE_TOKEN, [
        {"alerts": [{"alert_id": "audusd:v1:long:1796000000"}]}])
    client = LiveStateClient("https://api.example.invalid",
                             token=TOKEN, timeout=5, opener=opener,
                             service_token=SERVICE_TOKEN)
    assert client.fetch_alerts(statuses=("open", "entered")) == {
        "alerts": [{"alert_id": "audusd:v1:long:1796000000"}]}
    assert [c.full_url for c in opener.requests] == [
        "https://api.example.invalid/mirror/alerts?status=open,entered",
    ]
    headers = _headers(opener.requests[0])
    assert headers.get("x-service-token") == SERVICE_TOKEN
    assert "authorization" not in headers


def test_client_fetch_alert_window_uses_cloud_service_token():
    opener = _MiddlewareOpener(SERVICE_TOKEN, [
        {"state": "open", "payload": {"alert_id": "a1", "bars": []}}])
    client = LiveStateClient("https://api.example.invalid",
                             token=TOKEN, timeout=5, opener=opener,
                             service_token=SERVICE_TOKEN)
    assert client.fetch_alert_window("a1") == {
        "state": "open", "payload": {"alert_id": "a1", "bars": []}}
    assert [c.full_url for c in opener.requests] == [
        "https://api.example.invalid/mirror/alert-window?alert_id=a1",
    ]
    headers = _headers(opener.requests[0])
    assert headers.get("x-service-token") == SERVICE_TOKEN
    assert "authorization" not in headers


def test_client_mirror_get_without_service_token_fails_clearly():
    """A mirror GET without the service token fails before any call.

    Old behaviour: the client sent the bridge Bearer token and the
    cloud refused it 401, so the outcome job failed with a bare
    "refused with HTTP 401". The missing token is now named.
    """
    calls = []

    class _NoCallOpener:
        def open(self, request, timeout=None):
            calls.append(request)
            raise AssertionError("no network call must be attempted")

    client = LiveStateClient("https://api.example.invalid",
                             token=TOKEN, timeout=5, opener=_NoCallOpener())
    with pytest.raises(LiveStateError,
                       match="TRADERAIG_CLOUD_SERVICE_TOKEN"):
        client.fetch_alerts(statuses=("open", "entered"))
    assert calls == []


def test_client_post_still_uses_bridge_bearer_with_service_token():
    """Control: POSTs keep the bridge Bearer token.

    The service token is for mirror reads only; the alert POSTs keep
    the exemption the 401 fix added, authenticated by the bridge
    token, and never gain an X-Service-Token header.
    """
    opener = _FakeOpener([{"ok": True, "received_at": 1234567.0}])
    client = LiveStateClient("https://api.example.invalid",
                             token=TOKEN, timeout=5, opener=opener,
                             service_token=SERVICE_TOKEN)
    record = build_alert_record(_event(), published_by="device",
                                collected_at=BASE)
    assert client.push_alert_record(record) == {
        "ok": True, "received_at": 1234567.0}
    headers = _headers(opener.requests[0])
    assert headers.get("authorization") == "Bearer %s" % TOKEN
    assert "x-service-token" not in headers


def test_client_pending_requests_get_still_uses_bridge_bearer():
    """Control: non-mirror GETs keep the bridge Bearer token.

    GET /live-state/grant-requests/pending is a device route in
    LIVE_STATE_DEVICE_ROUTES; it authenticates with the bridge token
    today and must not switch to the service token.
    """
    opener = _FakeOpener([{"requests": []}])
    client = LiveStateClient("https://api.example.invalid",
                             token=TOKEN, timeout=5, opener=opener,
                             service_token=SERVICE_TOKEN)
    assert client.fetch_pending_requests() == []
    headers = _headers(opener.requests[0])
    assert headers.get("authorization") == "Bearer %s" % TOKEN
    assert "x-service-token" not in headers

# ---------------------------------------------------------------------------
# Pusher: edge-triggered, once per alert_id, fail-closed, partial retry
# ---------------------------------------------------------------------------


def _pusher(tmp_path, transport=None):
    return AlertPusher(
        transport or _FakeTransport(),
        state_path=str(tmp_path / "alert_push_state.json"),
        published_by="TAIG-Test-Pusher")


def test_pusher_happy_path_pushes_window_then_record(tmp_path):
    transport = _FakeTransport()
    pusher = _pusher(tmp_path, transport)
    event = _event()
    receipt = pusher.push(event, _bars())
    assert receipt["pushed"] is True
    assert receipt["skipped"] is None
    assert receipt["window_bars"] == 300
    assert receipt["alert_id"] == event["alert_id"]
    assert [w["alert_id"] for w in transport.window_calls] == [
        event["alert_id"]]
    assert [r["alert_id"] for r in transport.record_calls] == [
        event["alert_id"]]
    assert len(transport.window_calls[0]["bars"]) == 300
    assert transport.record_calls[0]["status"] == "open"
    assert transport.window_calls[0]["collected_at"] == (
        transport.record_calls[0]["collected_at"])
    # The sink is the chain's seam: a second call returns the skip
    # receipt, it never re-pushes.
    assert pusher.make_sink()(event, _bars())["pushed"] is False


def test_pusher_second_push_skips_already_pushed(tmp_path):
    transport = _FakeTransport()
    pusher = _pusher(tmp_path, transport)
    event = _event()
    assert pusher.push(event, _bars())["pushed"] is True
    receipt = pusher.push(event, _bars())
    assert receipt["pushed"] is False
    assert receipt["skipped"] == "already_pushed"
    assert len(transport.window_calls) == 1
    assert len(transport.record_calls) == 1
    # The skip survives a fresh pusher on the same state file.
    pusher2 = _pusher(tmp_path, transport)
    assert pusher2.push(event, _bars())["pushed"] is False


def test_pusher_refuses_invalid_event_and_wrong_window(tmp_path):
    transport = _FakeTransport()
    pusher = _pusher(tmp_path, transport)
    with pytest.raises(AlertPushError, match="event_invalid"):
        pusher.push(_event(status="won"), _bars())
    with pytest.raises(AlertPushError, match="window_mismatch"):
        pusher.push(_event(), _bars(n=299))
    with pytest.raises(AlertPushError, match="window_mismatch"):
        pusher.push(_event(), [])
    assert transport.window_calls == []
    assert transport.record_calls == []


def test_pusher_window_failure_pushes_no_record_and_retries(tmp_path):
    transport = _FakeTransport(fail_window=True)
    pusher = _pusher(tmp_path, transport)
    with pytest.raises(AlertPushError, match="transport_failed"):
        pusher.push(_event(), _bars())
    assert transport.record_calls == []
    transport.fail_window = False
    receipt = pusher.push(_event(), _bars())
    assert receipt["pushed"] is True
    assert len(transport.window_calls) == 2
    assert len(transport.record_calls) == 1


def test_pusher_record_failure_marks_window_only_then_retries(tmp_path):
    transport = _FakeTransport(fail_record_once=True)
    pusher = _pusher(tmp_path, transport)
    with pytest.raises(AlertPushError, match="transport_failed"):
        pusher.push(_event(), _bars())
    assert len(transport.window_calls) == 1
    assert len(transport.record_calls) == 1
    # Retry pushes the record only: the window is already on the mirror.
    receipt = pusher.push(_event(), _bars())
    assert receipt["pushed"] is True
    assert len(transport.window_calls) == 1
    assert len(transport.record_calls) == 2


def test_pusher_corrupt_state_refuses(tmp_path):
    state_path = tmp_path / "alert_push_state.json"
    state_path.write_text("{not json", encoding="utf-8")
    with pytest.raises(AlertPushError, match="push state unreadable"):
        _pusher(tmp_path, _FakeTransport())
    state_path.write_text(json.dumps({"schema": 99, "pushed": {}}),
                          encoding="utf-8")
    with pytest.raises(AlertPushError, match="unknown schema"):
        _pusher(tmp_path, _FakeTransport())


def test_pusher_from_env_missing_bridge_refuses(monkeypatch, tmp_path):
    monkeypatch.delenv("TRADERAIG_LIVE_STATE_CLOUD_URL", raising=False)
    monkeypatch.delenv("TRADERAIG_LIVE_STATE_TOKEN", raising=False)
    with pytest.raises(AlertPushError, match="transport_unconfigured"):
        AlertPusher.from_env(
            published_by="TAIG-Test",
            state_path=str(tmp_path / "alert_push_state.json"))


def test_pusher_state_file_is_schema_1_and_never_pruned(tmp_path):
    transport = _FakeTransport()
    pusher = _pusher(tmp_path, transport)
    pusher.push(_event(), _bars())
    state = json.loads(
        (tmp_path / "alert_push_state.json").read_text(encoding="utf-8"))
    assert state["schema"] == 1
    assert state["pushed"][_event()["alert_id"]]["window_received_at"] > 0
    assert state["pushed"][_event()["alert_id"]]["record_received_at"] > 0


# ---------------------------------------------------------------------------
# Readiness (§10.4): computed live, never stored, never an order
# ---------------------------------------------------------------------------


def test_readiness_all_green_is_ready():
    event = _event()
    readiness = compute_readiness(
        event, now=BASE + 600, bars_after_issue=[], risk_lines_ok=True,
        position_open=False, invalidated=False)
    assert readiness["ready"] is True
    assert readiness["failed"] == []


def test_readiness_entry_touch_blocks_and_pre_issue_bars_do_not_count():
    event = _event()
    # A bar before issue that touches the entry range does not count:
    # the alert did not exist yet.
    before = [{"time": BASE - 60, "open": 0.6565, "high": 0.6566,
               "low": 0.6565, "close": 0.6565, "volume": 10.0,
               "tick_volume": 5.0}]
    readiness = compute_readiness(
        event, now=BASE + 600, bars_after_issue=before,
        risk_lines_ok=True, position_open=False, invalidated=False)
    assert readiness["ready"] is True
    # A bar after issue whose wick overlaps the entry range counts.
    touched = [{"time": BASE + 60, "open": 0.6565, "high": 0.6566,
                "low": 0.6565, "close": 0.6565, "volume": 10.0,
                "tick_volume": 5.0}]
    readiness = compute_readiness(
        event, now=BASE + 600, bars_after_issue=touched,
        risk_lines_ok=True, position_open=False, invalidated=False)
    assert readiness["ready"] is False
    assert readiness["failed"] == ["entry_touched"]
    # A bar after issue that never reaches the range does not count.
    missed = [{"time": BASE + 60, "open": 0.6566, "high": 0.6567,
               "low": 0.6566, "close": 0.6566, "volume": 10.0,
               "tick_volume": 5.0}]
    readiness = compute_readiness(
        event, now=BASE + 600, bars_after_issue=missed,
        risk_lines_ok=True, position_open=False, invalidated=False)
    assert readiness["ready"] is True


def test_readiness_each_condition_blocks_alone():
    event = _event()
    cases = [
        (dict(now=BASE + 3700), "expired"),
        (dict(invalidated=True), "invalidated"),
        (dict(position_open=True), "position_open"),
        (dict(risk_lines_ok=False), "risk_line_breach"),
    ]
    base = dict(now=BASE + 600, bars_after_issue=[], risk_lines_ok=True,
                position_open=False, invalidated=False)
    for kwargs, missing in cases:
        call = dict(base)
        call.update(kwargs)
        readiness = compute_readiness(event, **call)
        assert readiness["ready"] is False
        assert readiness["failed"] == [missing]


def test_readiness_never_stored_in_the_record():
    record = build_alert_record(_event(), published_by="device",
                                collected_at=BASE)
    assert "ready" not in record
    assert "readiness" not in record
    assert "conditions" not in record
