"""Tests for the cloud mirror (design §3): lab summary, venue candles,
health rollup modes, the plane publisher, and the one-way guarantee.

The mirror is display-only: the device pushes snapshots, the cloud
stores and shows them with provenance. The cloud NEVER governs from
these snapshots, and there is no write path from the cloud back to the
device anywhere in this section.
"""
import json
import sys
import time

import pytest

sys.path.insert(0, ".")

from operations.mirror import (  # noqa: E402
    MIRROR_VENUE_MAX_SNAPSHOTS,
    build_alert_window,
    build_lab_summary,
    build_venue_candles,
    content_hash,
    mirror_state,
    validate_alert_window,
    validate_lab_summary,
    validate_venue_candles,
)

TOKEN = "test-bridge-token"


@pytest.fixture()
def api_client(monkeypatch):
    """Health details are gated now: the fixture carries the machine
    token so the health assertions below read the full payload, as an
    operator would (same pattern as test_system_health.py)."""
    from fastapi.testclient import TestClient
    from operations.api import app
    monkeypatch.setenv("AUTH_SERVICE_TOKEN", "machine-token-value")
    return TestClient(app, headers={"X-Service-Token": "machine-token-value"})


@pytest.fixture(autouse=True)
def _bridge_token(monkeypatch):
    monkeypatch.setenv("TRADERAIG_LIVE_STATE_TOKEN", TOKEN)


@pytest.fixture(autouse=True)
def _clear_mirror_tables():
    """Mirror rows are per-test: a stored snapshot must never leak into
    the next test's "missing" assertion."""
    from sqlalchemy import delete

    from persistence.db import make_live_session
    from persistence.models import (
        LiveStateSnapshotDB,
        MirrorLabSummaryDB,
        MirrorVenueCandlesDB,
    )

    session = make_live_session()
    try:
        for model in (MirrorLabSummaryDB, MirrorVenueCandlesDB,
                      LiveStateSnapshotDB):
            session.execute(delete(model))
        session.commit()
    finally:
        session.close()
    yield
    session = make_live_session()
    try:
        for model in (MirrorLabSummaryDB, MirrorVenueCandlesDB,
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


def _registry_file(tmp_path, entries):
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    return path


def _paper_entry(strategy_id, asset="BTCUSD", family="ict_liquidity_sweep_reversal"):
    return {
        "strategy_id": strategy_id,
        "asset": asset,
        "family": family,
        "stage": "paper",
        "variant_hash": "abc123",
        "validation": {
            "expected_value": 0.36, "profit_factor": 1.69, "oos_ev": 0.21,
            "samples": 44, "walkforward_wins": 3, "walkforward_folds": 4,
            "monte_carlo_survival": 0.92, "win_rate": 0.55,
        },
    }


def _venue_bars(n=3, start=1796000000.0):
    return [
        {"time": start + i * 900.0, "open": 90000.0 + i, "high": 90100.0 + i,
         "low": 89900.0 + i, "close": 90050.0 + i, "volume": 10.0,
         "tick_volume": 5.0}
        for i in range(n)
    ]


# ---------------------------------------------------------------------------
# Lab summary: fidelity to the registry, hash, validation
# ---------------------------------------------------------------------------


def test_lab_summary_matches_the_registry_it_describes(tmp_path):
    entries = [
        _paper_entry("btcusd:ict_liquidity_sweep_reversal:v1"),
        _paper_entry("btcusd:ict_liquidity_sweep_reversal:v3"),
        {"strategy_id": "eurusd:fvg:v2", "asset": "EURUSD",
         "family": "fvg", "stage": "research", "variant_hash": "def456"},
    ]
    path = _registry_file(tmp_path, entries)
    raw = path.read_bytes()

    payload = build_lab_summary(path, published_by="TAIG-LiveState-Push-Lab",
                                collected_at=1796000000.0)

    assert payload["kind"] == "lab-summary"
    assert payload["source"] == "device"
    assert payload["registry"]["entries"] == 3
    assert payload["registry"]["bytes"] == len(raw)
    import hashlib
    assert payload["registry"]["sha256"] == hashlib.sha256(raw).hexdigest()
    assert payload["registry"]["stages"] == {"paper": 2, "research": 1}
    assert payload["registry"]["assets"] == {"BTCUSD": 2, "EURUSD": 1}
    assert [p["strategy_id"] for p in payload["paper"]] == [
        "btcusd:ict_liquidity_sweep_reversal:v1",
        "btcusd:ict_liquidity_sweep_reversal:v3"]
    assert payload["paper"][0]["validation"]["profit_factor"] == 1.69
    assert validate_lab_summary(payload) is None


def test_lab_summary_never_carries_the_full_registry(tmp_path):
    entries = [_paper_entry(f"sym:family:v{i}") for i in range(5)]
    path = _registry_file(tmp_path, entries)

    payload = build_lab_summary(path, published_by="device",
                                collected_at=1796000000.0)

    # The summary is counts + the paper list + the hash. No entry outside
    # the paper list is present, and no raw registry bytes are carried.
    assert len(payload["paper"]) == 5
    assert "entries" not in payload or isinstance(
        payload["registry"]["entries"], int)
    assert payload["registry"]["entries"] == 5
    assert json.dumps(payload) != json.dumps(entries)


def test_lab_summary_tamper_is_detected(tmp_path):
    path = _registry_file(tmp_path, [_paper_entry("btcusd:v1")])
    payload = build_lab_summary(path, published_by="device",
                                collected_at=1796000000.0)
    payload["registry"]["entries"] = 999

    assert validate_lab_summary(payload) == (
        "content_hash does not match the payload")


def test_lab_summary_rejects_wrong_kind_and_missing_fields(tmp_path):
    path = _registry_file(tmp_path, [_paper_entry("btcusd:v1")])
    payload = build_lab_summary(path, published_by="device",
                                collected_at=1796000000.0)

    wrong_kind = dict(payload, kind="venue-candles")
    wrong_kind["content_hash"] = content_hash(wrong_kind)
    assert validate_lab_summary(wrong_kind) == "kind must be lab-summary"

    no_hash = dict(payload)
    del no_hash["content_hash"]
    assert validate_lab_summary(no_hash) == "content_hash is required"

    assert validate_lab_summary({"schema": 99}) == "unsupported mirror schema"
    assert validate_lab_summary("not a dict") == "payload must be an object"


def test_mirror_state_fresh_stale_missing():
    now = 1796000000.0
    assert mirror_state(None, now=now) == "missing"
    assert mirror_state(now - 60, now=now) == "fresh"
    assert mirror_state(now - 301, now=now) == "stale"
    # A future timestamp is never trusted as fresh (same rule as the
    # live-state snapshots: snapshot_is_fresh refuses the future).
    assert mirror_state(now + 60, now=now) == "stale"


# ---------------------------------------------------------------------------
# Venue candles: build, validate, never mixed with the plane
# ---------------------------------------------------------------------------


def test_venue_candles_build_and_validate():
    payload = build_venue_candles(
        "BTCUSD", "M15", _venue_bars(), published_by="TAIG-LiveState-Push-Venue",
        collected_at=1796000000.0, fetched_at=1796000900.0)

    assert payload["kind"] == "venue-candles"
    assert payload["venue"] == "mt5"
    assert payload["symbol"] == "BTCUSD"
    assert payload["timeframe"] == "M15"
    assert payload["last_bar_time"] == 1796000000.0 + 2 * 900.0
    assert payload["last_close"] == 90052.0
    # 2x timeframe rule (M15 -> 30 min).
    assert payload["fresh_until"] == 1796000000.0 + 1800.0
    assert validate_venue_candles(payload) is None


def test_venue_candles_reject_non_increasing_bars_and_empty():
    bars = _venue_bars()
    bars[1]["time"] = bars[0]["time"]
    payload = build_venue_candles("BTCUSD", "M15", bars,
                                  published_by="device",
                                  collected_at=1796000000.0)
    assert validate_venue_candles(payload) == (
        "bar times must be strictly increasing")

    payload = build_venue_candles("BTCUSD", "M15", [],
                                  published_by="device",
                                  collected_at=1796000000.0)
    assert validate_venue_candles(payload) == "bars must be a non-empty list"


def test_venue_candles_accept_candle_objects():
    from core.contracts import Candle

    candles = [Candle(symbol="BTCUSD", timeframe="M15",
                      time=1796000000.0 + i * 900.0, open=1.0, high=2.0,
                      low=0.5, close=1.5, volume=3.0, tick_volume=1.0)
               for i in range(2)]
    payload = build_venue_candles("BTCUSD", "M15", candles,
                                  published_by="device",
                                  collected_at=1796000000.0)
    assert validate_venue_candles(payload) is None
    assert len(payload["bars"]) == 2


# ---------------------------------------------------------------------------
# Repository: save/get/prune venue payloads to the bounded cap
# ---------------------------------------------------------------------------


def test_mirror_repository_prunes_venue_to_cap(tmp_path):
    from persistence.db import bind_test_session
    from persistence.repositories import MirrorRepository

    repo = MirrorRepository(bind_test_session())
    for i in range(MIRROR_VENUE_MAX_SNAPSHOTS + 5):
        payload = build_venue_candles(
            "BTCUSD", "M15", _venue_bars(), published_by="device",
            collected_at=1796000000.0 + i)
        repo.save_venue_candles("BTCUSD", "M15", payload,
                                received_at=1796000000.0 + i)
    latest = repo.get_latest_venue_candles("BTCUSD", "M15")
    assert latest is not None
    assert latest["payload"]["collected_at"] == 1796000000.0 + MIRROR_VENUE_MAX_SNAPSHOTS + 4

    from sqlalchemy import func, select

    from persistence.models import MirrorVenueCandlesDB
    session = bind_test_session()
    count = session.execute(
        select(func.count()).select_from(MirrorVenueCandlesDB)).scalar_one()
    assert count == MIRROR_VENUE_MAX_SNAPSHOTS


def test_mirror_repository_latest_lab_summary(tmp_path):
    from persistence.db import bind_test_session
    from persistence.repositories import MirrorRepository

    path = _registry_file(tmp_path, [_paper_entry("btcusd:v1")])
    first = build_lab_summary(path, published_by="device",
                              collected_at=1796000000.0)
    second = build_lab_summary(path, published_by="device",
                               collected_at=1796000100.0)
    repo = MirrorRepository(bind_test_session())
    repo.save_lab_summary(first, received_at=1796000000.0)
    repo.save_lab_summary(second, received_at=1796000100.0)

    latest = repo.get_latest_lab_summary()
    assert latest is not None
    assert latest["payload"]["collected_at"] == 1796000100.0
    assert latest["received_at"] == 1796000100.0


# ---------------------------------------------------------------------------
# HTTP: POST/GET round-trips, auth, provenance, one-way guarantee
# ---------------------------------------------------------------------------


def test_mirror_lab_summary_round_trip(api_client, _persistence, tmp_path):
    path = _registry_file(tmp_path, [_paper_entry("btcusd:v1")])
    payload = build_lab_summary(path, published_by="TAIG-LiveState-Push-Lab",
                                collected_at=time.time())

    resp = api_client.post(
        "/mirror/lab-summary",
        json={"payload": payload, "received_at": payload["collected_at"],
              "source": "device"},
        headers=_auth_headers())
    assert resp.status_code == 200, resp.text
    assert resp.json()["ok"] is True

    got = api_client.get("/mirror/lab-summary")
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["ok"] is True
    assert body["state"] == "fresh"
    assert body["payload"]["registry"]["entries"] == 1
    assert "TAIG-LiveState-Push-Lab" in body["provenance"]
    assert "device" in body["provenance"]


def test_mirror_lab_summary_get_before_any_push_is_missing(
        api_client, _persistence):
    body = api_client.get("/mirror/lab-summary").json()
    assert body["ok"] is True
    assert body["payload"] is None
    assert body["state"] == "missing"
    assert "no lab summary published yet" in body["provenance"]


def test_mirror_venue_candles_round_trip(api_client, _persistence):
    payload = build_venue_candles(
        "BTCUSD", "M15", _venue_bars(), published_by="TAIG-LiveState-Push-Venue",
        collected_at=time.time())

    resp = api_client.post(
        "/mirror/venue-candles",
        json={"payload": payload, "received_at": payload["collected_at"],
              "source": "device"},
        headers=_auth_headers())
    assert resp.status_code == 200, resp.text

    got = api_client.get("/mirror/venue-candles",
                         params={"symbol": "BTCUSD", "timeframe": "M15"})
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["state"] == "fresh"
    assert len(body["payload"]["bars"]) == 3
    assert body["payload"]["venue"] == "mt5"
    assert "TAIG-LiveState-Push-Venue" in body["provenance"]


def test_mirror_venue_candles_get_unknown_symbol_is_missing(
        api_client, _persistence):
    body = api_client.get("/mirror/venue-candles",
                          params={"symbol": "EURUSD",
                                  "timeframe": "M15"}).json()
    assert body["payload"] is None
    assert body["state"] == "missing"


def test_mirror_post_without_bridge_token_is_401(api_client, _persistence,
                                                 tmp_path):
    path = _registry_file(tmp_path, [_paper_entry("btcusd:v1")])
    payload = build_lab_summary(path, published_by="device",
                                collected_at=time.time())
    resp = api_client.post(
        "/mirror/lab-summary",
        json={"payload": payload, "source": "device"})
    assert resp.status_code == 401, resp.text

    resp = api_client.post(
        "/mirror/venue-candles",
        json={"payload": build_venue_candles(
            "BTCUSD", "M15", _venue_bars(), published_by="device",
            collected_at=time.time()), "source": "device"})
    assert resp.status_code == 401, resp.text


def test_mirror_post_with_wrong_token_is_401(api_client, _persistence,
                                             tmp_path):
    path = _registry_file(tmp_path, [_paper_entry("btcusd:v1")])
    payload = build_lab_summary(path, published_by="device",
                                collected_at=time.time())
    resp = api_client.post(
        "/mirror/lab-summary",
        json={"payload": payload, "source": "device"},
        headers=_auth_headers("not-the-token"))
    assert resp.status_code == 401, resp.text


# ---------------------------------------------------------------------------
# Mirror alert POSTs under enforcement: the December bridge's token
# ---------------------------------------------------------------------------
#
# The five alert POSTs are device-authenticated routes: with enforcement on,
# a valid bridge token must reach the handler -- the middleware must not
# refuse it with 401 for want of a session. The handler itself still
# authenticates the token, and the mirror GETs stay session-gated. These
# tests flip enforcement on explicitly: the test process default is off
# (tests/conftest.py sets TRADERAIG_AUTH=0), so without it the middleware
# never runs and the old behaviour would pass unnoticed.


ALERT_POST_ROUTES = (
    "/mirror/alert-window",
    "/mirror/alert-window/append",
    "/mirror/alert",
    "/mirror/alert/outcome",
    "/mirror/alert/revoke",
)


def _bare_client():
    """A client with no credential at all: exactly what the bridge sends
    is added per request (Authorization: Bearer <bridge token>)."""
    from fastapi.testclient import TestClient

    from operations.api import app

    return TestClient(app)


def _enforce(monkeypatch):
    monkeypatch.setenv("TRADERAIG_AUTH", "1")


@pytest.mark.parametrize("route", ALERT_POST_ROUTES)
def test_mirror_alert_post_reaches_handler_under_enforcement(
        monkeypatch, route):
    """A valid bridge token reaches the handler for every alert POST.

    The envelope is empty, so the handler refuses it with 400 -- but a 400
    proves the middleware let the request through: on the old scope the
    same request was refused 401 for want of a session before the handler
    ever saw it.
    """
    _enforce(monkeypatch)
    resp = _bare_client().post(
        route,
        json={"payload": {}, "received_at": time.time(),
              "source": "device"},
        headers=_auth_headers())
    assert resp.status_code == 400, resp.text


def test_mirror_alert_window_round_trip_under_enforcement(
        monkeypatch, _persistence):
    """End to end: a real window push lands with enforcement on."""
    _enforce(monkeypatch)
    now = time.time()
    alert_id = "btcusd:v3:long:%d" % int(now)
    bars = [
        {"time": now - 1800.0 + i * 900.0, "open": 46000.0 + i,
         "high": 46100.0 + i, "low": 45900.0 + i, "close": 46050.0 + i,
         "volume": 10.0, "tick_volume": 5.0}
        for i in range(3)
    ]
    window = build_alert_window(
        alert_id, "mt5", "BTCUSD", "M15", bars,
        issued_at=now - 1800.0, published_by="device",
        collected_at=now - 1800.0)
    assert validate_alert_window(window) is None
    resp = _bare_client().post(
        "/mirror/alert-window",
        json={"payload": window, "received_at": now, "source": "device"},
        headers=_auth_headers())
    assert resp.status_code == 200, resp.text


def test_mirror_alert_post_with_wrong_token_is_401_under_enforcement(
        monkeypatch):
    """The exemption opens the route to the bridge token, not to anyone."""
    _enforce(monkeypatch)
    resp = _bare_client().post(
        "/mirror/alert",
        json={"payload": {}, "received_at": time.time(),
              "source": "device"},
        headers=_auth_headers("not-the-token"))
    assert resp.status_code == 401, resp.text


def test_mirror_alert_get_stays_session_gated_under_enforcement(
        monkeypatch):
    """Mirror GETs are reads: the bridge token alone must not open them."""
    _enforce(monkeypatch)
    resp = _bare_client().get(
        "/mirror/alert", params={"alert_id": "nope"},
        headers=_auth_headers())
    assert resp.status_code == 401, resp.text


def test_unrelated_post_stays_refused_under_enforcement(monkeypatch):
    """The scope widened by exactly five routes: any other POST still
    refuses a bare bridge token."""
    _enforce(monkeypatch)
    resp = _bare_client().post(
        "/mt5/connect", json={},
        headers=_auth_headers())
    assert resp.status_code == 401, resp.text


def test_mirror_post_with_tampered_hash_is_400(api_client, _persistence,
                                               tmp_path):
    path = _registry_file(tmp_path, [_paper_entry("btcusd:v1")])
    payload = build_lab_summary(path, published_by="device",
                                collected_at=time.time())
    payload["registry"]["entries"] = 999
    resp = api_client.post(
        "/mirror/lab-summary",
        json={"payload": payload, "source": "device"},
        headers=_auth_headers())
    assert resp.status_code == 400, resp.text
    assert "content_hash" in resp.text

    # Nothing was stored: the GET still reports missing.
    body = api_client.get("/mirror/lab-summary").json()
    assert body["payload"] is None
    assert body["state"] == "missing"


def test_mirror_post_without_persistence_is_503(api_client, tmp_path):
    """Persistence off (the harness default): the POST refuses, 503."""
    path = _registry_file(tmp_path, [_paper_entry("btcusd:v1")])
    payload = build_lab_summary(path, published_by="device",
                                collected_at=time.time())
    resp = api_client.post(
        "/mirror/lab-summary",
        json={"payload": payload, "source": "device"},
        headers=_auth_headers())
    assert resp.status_code == 503, resp.text


def test_mirror_has_no_write_back_to_the_device(api_client):
    """One-way guarantee: no mirror route writes anything device-ward.

    The route table carries no mirror route that accepts a command,
    a grant, a start/stop, or any payload the device would act on.
    The only mirror POSTs are device-pushed snapshots (lab-summary,
    venue-candles, the sanitized account-trips window, the sanitized
    execution-telemetry batch, the alert window with its bar append, the alert
    record, the alert outcome -- a settled record, never a command --
    and the alert revocation -- a revoked record, never a command),
    and there is no GET that mutates (the register feed is a read).
    """
    from operations.api import app

    mirror_routes = {
        (method, route.path)
        for route in app.routes
        for method in (getattr(route, "methods", None) or set())
        if getattr(route, "path", "").startswith("/mirror/")
    }
    assert mirror_routes == {
        ("POST", "/mirror/lab-summary"),
        ("GET", "/mirror/lab-summary"),
        ("POST", "/mirror/venue-candles"),
        ("POST", "/mirror/account-trips"),
        ("POST", "/mirror/execution-telemetry"),
        ("GET", "/mirror/venue-candles"),
        ("POST", "/mirror/alert-window"),
        ("POST", "/mirror/alert-window/append"),
        ("GET", "/mirror/alert-window"),
        ("POST", "/mirror/alert"),
        ("POST", "/mirror/alert/outcome"),
        ("POST", "/mirror/alert/revoke"),
        ("GET", "/mirror/alert"),
        ("GET", "/mirror/alerts"),
        ("GET", "/mirror/register"),
    }


def test_mirror_module_carries_no_governance(api_client):
    """The cloud NEVER governs: no step_down, no evaluation, no ReviewLoop.

    The check walks the module's AST and inspects identifiers (names,
    attributes, imports) only: string literals -- including the module
    docstring, which *names* the forbidden concepts to say they are
    absent -- are never code, so they must not trip the scan.
    """
    import ast
    import pathlib

    path = (pathlib.Path(__file__).resolve().parent.parent.parent
            / "operations" / "mirror.py")
    tree = ast.parse(path.read_text(encoding="utf-8"))
    identifiers = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            identifiers.add(node.id)
        elif isinstance(node, ast.Attribute):
            identifiers.add(node.attr)
        elif isinstance(node, ast.Import):
            identifiers.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            identifiers.add(node.module or "")
    joined = "\n".join(sorted(identifiers))
    for forbidden in ("step_down", "ReviewLoop", "evaluate", "governance",
                      "promot", "demot"):
        assert forbidden not in joined, forbidden


# ---------------------------------------------------------------------------
# Health rollup: by-design-off components report "by design", the rollup
# counts only active-mode components
# ---------------------------------------------------------------------------


def test_health_by_design_components_carry_mode(api_client):
    body = api_client.get("/system/health").json()
    comps = body["components"]
    for label in ("ai", "dspy", "execution"):
        assert comps[label]["mode"] == "by-design-off", label
        assert "by design" in comps[label]["detail"], label
        assert comps[label]["status"] in (
            "Healthy", "Degraded", "Disconnected", "Error")
    assert comps["market_data"]["mode"] == "active"
    assert "mirror" in body
    assert body["mirror"]["state"] == "missing"
    assert body["mirror"]["last_device_snapshot_at"] is None


def test_health_overall_counts_only_active_components(api_client, monkeypatch):
    """With persistence on and a fresh plane window, the overall badge is
    Healthy even though execution/ai/dspy are by-design-off."""
    from core.market_plane import market_plane
    from core.contracts import Candle

    monkeypatch.setenv("TRADERAIG_PERSIST", "1")
    now = time.time()
    market_plane.publish_candles(
        "EURUSD", "M15",
        [Candle(symbol="EURUSD", timeframe="M15", time=now, open=1.1,
                high=1.11, low=1.09, close=1.1, volume=10.0,
                tick_volume=0.0)],
        source="twelvedata")
    body = api_client.get("/system/health").json()
    assert body["overall"] == "Healthy", body["components"]
    assert body["ok"] is True


def test_health_mirror_line_reports_a_fresh_snapshot(api_client, monkeypatch):
    """A recent live-state snapshot makes the mirror line fresh."""
    from persistence.db import make_live_session
    from persistence.repositories import LiveStateRepository

    monkeypatch.setenv("TRADERAIG_PERSIST", "1")
    session = make_live_session()
    try:
        LiveStateRepository(session).save_snapshot(
            "1556265", {"account_id": "1556265"}, received_at=time.time())
    finally:
        session.close()
    mirror = api_client.get("/system/health").json()["mirror"]
    assert mirror["state"] == "fresh"
    assert mirror["last_device_snapshot_at"] is not None
    assert mirror["age_seconds"] is not None
    assert mirror["age_seconds"] < 300


# ---------------------------------------------------------------------------
# Plane publisher: a /market/candles fetch publishes with zero extra credits
# ---------------------------------------------------------------------------


def test_market_candles_publishes_into_the_plane(api_client, monkeypatch):
    """The fetch already happened: the endpoint reuses its bars for the
    plane, so the plane gets the window at zero extra Twelve Data cost."""
    from core.market_plane import market_plane

    now = time.time()
    bars = [{"time": now - 900.0 * (2 - i), "open": 1.0990 + i * 0.0001,
             "high": 1.1010, "low": 1.0980, "close": 1.1000 + i * 0.0001,
             "volume": 123.0} for i in range(3)]

    class _StubService:
        def candles(self, symbol, timeframe="M15", count=300):
            return {"symbol": "EURUSD", "timeframe": "M15",
                    "candles": bars, "cached": False,
                    "credits_used_today": 1, "daily_credit_budget": 5000}

    monkeypatch.setattr(
        "operations.cloud_candles.get_cloud_candle_service",
        lambda: _StubService())
    resp = api_client.get(
        "/market/candles",
        params={"symbol": "EURUSD", "timeframe": "M15", "count": 300},
        headers=_auth_headers())
    assert resp.status_code == 200, resp.text

    window = market_plane.window("EURUSD", "M15")
    assert window is not None
    assert window.source == "twelvedata"
    assert window.bars[-1].close == pytest.approx(1.1002)
    assert len(window.bars) == 3


def test_market_candles_cache_hit_spends_no_credit():
    """Service level: a cached window re-serves without spending a credit."""
    from operations.cloud_candles import CloudCandleService

    class _FakeClient:
        def __init__(self):
            self.calls = []

        def has_api_key(self):
            return True

        def time_series(self, symbol, interval="1day", outputsize=30):
            self.calls.append((symbol, interval, outputsize))
            return [{"datetime": "2026-12-06 12:00:00", "open": "1.0990",
                     "high": "1.1010", "low": "1.0980", "close": "1.1000",
                     "volume": "123.0"}]

    client = _FakeClient()
    service = CloudCandleService(client=client)
    first = service.candles("EURUSD", timeframe="M15", count=300)
    assert first["credits_used_today"] == 1
    second = service.candles("EURUSD", timeframe="M15", count=300)
    assert second["cached"] is True
    assert second["credits_used_today"] == 1
    assert len(client.calls) == 1


# ---------------------------------------------------------------------------
# SOURCE_PRIORITY: the unified ranks (cloud/twelvedata above mt5)
# ---------------------------------------------------------------------------


def test_source_priority_ranks_cloud_above_mt5():
    from core.market_plane import SOURCE_PRIORITY, source_rank

    assert source_rank("cloud") == 115
    assert source_rank("twelvedata") == 110
    assert source_rank("mt5") == 100
    assert SOURCE_PRIORITY["cloud"] > SOURCE_PRIORITY["twelvedata"]
    assert SOURCE_PRIORITY["twelvedata"] > SOURCE_PRIORITY["mt5"]


def test_mirror_venue_candles_latest_read_uses_stream_index(_persistence):
    """Latest-window reads must not scan every retained mirror payload."""
    from sqlalchemy import text

    from persistence.db import _test_engine

    with _test_engine.connect() as conn:
        plan = conn.execute(text(
            "EXPLAIN QUERY PLAN SELECT * FROM mirror_venue_candles "
            "WHERE venue = 'mt5' AND symbol = 'BTCUSD' "
            "AND timeframe = 'M15' ORDER BY id DESC LIMIT 1")).all()
    assert any("ix_mirror_venue_candles_stream" in str(row) for row in plan)


def test_venue_candles_carry_clock_provenance_when_labelled():
    bars = _venue_bars()
    for bar in bars:
        bar["clock_source"] = "venue_server_raw"
        bar["server_utc_offset_seconds"] = 3600.0
    payload = build_venue_candles(
        "BTCUSD", "M15", bars, published_by="device",
        collected_at=1796000000.0)
    assert validate_venue_candles(payload) is None
    assert payload["bars"][0]["clock_source"] == "venue_server_raw"
    assert payload["bars"][0]["server_utc_offset_seconds"] == 3600.0
    # Unlabelled legacy bars stay unlabelled, never invented.
    plain = build_venue_candles(
        "BTCUSD", "M15", _venue_bars(), published_by="device",
        collected_at=1796000000.0)
    assert "clock_source" not in plain["bars"][0]
