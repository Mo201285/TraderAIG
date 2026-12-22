"""Unit tests for the CEX device-side probe (read-only, CEX m9).

Covers the backend HTTP client, the public-feed staleness rule, the
bind dry-run's refused/bound reports, the registry read, and the
probe's exit contract. No network beyond a local fake HTTP server;
no live .env, no vault, no engine started.
"""
import json
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace

import pytest

import scripts.cex_probe as cp


def _fixed_now(monkeypatch, epoch):
    """Pin the probe's clock so feed ages are exact."""
    monkeypatch.setattr(
        cp, "_utc_now",
        lambda: datetime.fromtimestamp(epoch, tz=timezone.utc))


# ---------------------------------------------------------------------------
# Backend HTTP client (mirrors the Wednesday probe's worker client)
# ---------------------------------------------------------------------------


def _serve(status, body, raw=False):
    """A one-route fake backend on an ephemeral port. Returns (server, port)."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_GET(self):
            payload = body if raw else json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]


def test_backend_get_returns_200_json():
    server, port = _serve(200, {"venue": "binance", "cycles": 3})
    try:
        result = cp.backend_get("http://127.0.0.1:%d" % port,
                                "/cex/engine", "tok")
        assert result["venue"] == "binance"
        assert result["cycles"] == 3
        assert result["_http_status"] == 200
    finally:
        server.shutdown()


def test_backend_get_returns_401_json_as_payload():
    server, port = _serve(401, {"detail": "unauthenticated"})
    try:
        result = cp.backend_get("http://127.0.0.1:%d" % port,
                                "/cex/engine", "wrong")
        assert result["detail"] == "unauthenticated"
        assert result["_http_status"] == 401
    finally:
        server.shutdown()


def test_backend_get_unreachable_raises_probe_error():
    with pytest.raises(cp.ProbeError):
        cp.backend_get("http://127.0.0.1:1", "/cex/engine", "")


def test_backend_get_invalid_json_raises_probe_error():
    server, port = _serve(200, b"not json", raw=True)
    try:
        with pytest.raises(cp.ProbeError):
            cp.backend_get("http://127.0.0.1:%d" % port, "/cex/engine", "")
    finally:
        server.shutdown()


# ---------------------------------------------------------------------------
# Feed freshness (design section 8.3: two hours maximum for crypto)
# ---------------------------------------------------------------------------


class _FakeVenue:
    def __init__(self, bars):
        self._bars = bars

    def fetch_candles(self, symbol, timeframe, count):
        return list(self._bars)


def _candle(epoch):
    return SimpleNamespace(symbol="BTCUSDT", timeframe="M15", time=epoch,
                           open=1.0, high=1.0, low=1.0, close=1.0,
                           volume=1.0, tick_volume=0.0)


def test_feed_check_fresh_bar_is_not_stale(monkeypatch):
    now = 1780000000.0
    _fixed_now(monkeypatch, now)
    venue = _FakeVenue([_candle(now - 900.0), _candle(now - 60.0)])
    out = cp.feed_check(venue, ["BTCUSDT"], "M15")
    assert out["BTCUSDT"]["available"] is True
    assert out["BTCUSDT"]["stale"] is False
    assert out["BTCUSDT"]["age_s"] == pytest.approx(60.0, abs=1.0)


def test_feed_check_bar_older_than_two_hours_is_stale(monkeypatch):
    now = 1780000000.0
    _fixed_now(monkeypatch, now)
    venue = _FakeVenue([_candle(now - 3 * 3600.0)])
    out = cp.feed_check(venue, ["BTCUSDT"], "M15")
    assert out["BTCUSDT"]["stale"] is True
    assert out["BTCUSDT"]["age_s"] == pytest.approx(3 * 3600.0, abs=1.0)


def test_feed_check_empty_candles_is_stale_not_missing():
    venue = _FakeVenue([])
    out = cp.feed_check(venue, ["BTCUSDT"], "M15")
    assert out["BTCUSDT"]["available"] is False
    assert out["BTCUSDT"]["stale"] is True


def test_feed_check_raising_venue_reports_unavailable():
    class _Raising:
        def fetch_candles(self, *a, **kw):
            raise RuntimeError("venue down")

    out = cp.feed_check(_Raising(), ["BTCUSDT"], "M15")
    assert out["BTCUSDT"]["available"] is False
    assert "venue down" in out["BTCUSDT"]["error"]


# ---------------------------------------------------------------------------
# Registry read
# ---------------------------------------------------------------------------


def _write_registry(tmp_path, profiles):
    path = tmp_path / "config" / "account_profiles.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"version": 1, "profiles": profiles}),
                    encoding="utf-8")
    return tmp_path


def _okx_demo_profile():
    return {
        "venue": "cex", "exchange": "okx", "mode": "testnet",
        "credentials_ref": None, "market_type": "spot",
        "symbols_offered": None, "fees": None, "contract": None,
        "server": None, "login": None, "session": {"mode": "24/7"},
        "limits_provider": None,
        "limits_owner": {"risk_per_trade": 0.01, "daily_loss": 0.03,
                         "max_drawdown": 0.10},
        "sizing_base": {"base": "equity", "risk_per_trade": 0.01,
                        "nominal_cap_pct": 0.06},
        "cleared_file": None, "execution_mode": "advisory",
        "competition_id": None,
    }


def test_load_cex_profiles_reads_cex_only(tmp_path):
    root = _write_registry(tmp_path, {
        "okx-demo": _okx_demo_profile(),
        "december-2026-12": {
            "venue": "mt5", "server": "FTTrading-Server",
            "login": "1556265", "symbols_offered": None,
            "execution_mode": "advisory", "limits_provider": None,
            "limits_owner": {"risk_per_trade": 0.01, "daily_loss": 0.03,
                             "max_drawdown": 0.10},
            "sizing_base": {"base": "equity", "risk_per_trade": 0.01,
                            "nominal_cap_pct": 0.06},
            "cleared_file": None, "session": {
                "start": "2026-12-01T12:00:00Z",
                "end": "2026-12-31T21:00:00Z", "mode": "monitoring-only"},
            "competition_id": None,
        },
    })
    profiles, error = cp.load_cex_profiles(str(root))
    assert error is None
    assert sorted(profiles) == ["okx-demo"]
    assert profiles["okx-demo"].exchange == "okx"


def test_load_cex_profiles_absent_registry_is_an_error_not_a_raise(tmp_path):
    profiles, error = cp.load_cex_profiles(str(tmp_path))
    assert profiles == {}
    assert error is not None
    assert "unreadable" in error


def test_load_cex_profiles_corrupt_registry_is_an_error(tmp_path):
    path = tmp_path / "config" / "account_profiles.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    profiles, error = cp.load_cex_profiles(str(tmp_path))
    assert profiles == {}
    assert error is not None


# ---------------------------------------------------------------------------
# Bind dry-run
# ---------------------------------------------------------------------------


def _fake_profile(name="okx-demo", mode="testnet"):
    return SimpleNamespace(name=name, venue="cex", exchange="okx",
                           mode=mode, market_type="spot",
                           execution_mode="advisory",
                           credentials_ref=None, cleared_file=None)


def test_bind_check_refusal_reports_closed_reasons(monkeypatch):
    from operations.cex_registry_bind import CexBindingError

    def _refuse(profile):
        raise CexBindingError(
            "profile_invalid", "profile invalid",
            reasons=["credentials_ref_required", "cleared_file_required"])

    monkeypatch.setattr(
        "operations.cex_registry_bind.bind_cex_engine", _refuse)
    report = cp.bind_check(_fake_profile())
    assert report["bound"] is False
    assert report["reasons"] == ["credentials_ref_required",
                                 "cleared_file_required"]
    assert report["code"] == "profile_invalid"
    assert report["balances"]["available"] is False
    assert report["balances"]["reason"] == "profile_not_bound"


def test_bind_check_bound_paper_reports_no_account_read(monkeypatch):
    binding = SimpleNamespace(
        as_dict=lambda: {"profile_name": "okx-paper", "mode": "paper",
                         "active_symbols": []})
    engine = SimpleNamespace(_binding=binding, _symbols=[],
                             _venue=SimpleNamespace())
    monkeypatch.setattr(
        "operations.cex_registry_bind.bind_cex_engine",
        lambda profile: engine)
    report = cp.bind_check(_fake_profile(name="okx-paper", mode="paper"))
    assert report["bound"] is True
    assert report["binding"]["profile_name"] == "okx-paper"
    assert report["balances"]["available"] is False
    assert report["balances"]["reason"] == (
        "paper mode has no exchange account read")


def test_bind_check_bound_testnet_reads_balances(monkeypatch):
    binding = SimpleNamespace(
        as_dict=lambda: {"profile_name": "okx-demo", "mode": "testnet",
                         "active_symbols": ["BTC-USDT"]})
    venue = SimpleNamespace(
        fetch_balances=lambda: {"ok": True,
                                "balances": {"USDT": {"free": 5000.0}}})
    engine = SimpleNamespace(_binding=binding, _symbols=["BTC-USDT"],
                             _venue=venue)
    monkeypatch.setattr(
        "operations.cex_registry_bind.bind_cex_engine",
        lambda profile: engine)
    report = cp.bind_check(_fake_profile())
    assert report["bound"] is True
    assert report["symbols"] == ["BTC-USDT"]
    assert report["balances"]["available"] is True
    assert report["balances"]["balances"]["USDT"]["free"] == 5000.0
    # A USDT-only account has a well-defined equity.
    assert report["balances"]["equity_usd"] == 5000.0
    assert report["balances"]["equity_note"] is None


def test_equity_usd_is_none_for_multi_currency_holdings():
    assert cp._equity_usd({"USDT": {"free": 1000.0},
                           "BTC": {"free": 0.5}}) == (
        None, "multi-currency holdings need valuation")


def test_equity_usd_is_zero_for_an_empty_account():
    assert cp._equity_usd({}) == (0.0, None)
    assert cp._equity_usd({"USDT": {"free": 0.0}}) == (0.0, None)


def test_bind_check_failed_balance_read_is_unavailable_not_fatal(monkeypatch):
    binding = SimpleNamespace(as_dict=lambda: {"profile_name": "okx-demo"})
    venue = SimpleNamespace(
        fetch_balances=lambda: {"ok": False, "error": "key revoked"})
    engine = SimpleNamespace(_binding=binding, _symbols=[],
                             _venue=venue)
    monkeypatch.setattr(
        "operations.cex_registry_bind.bind_cex_engine",
        lambda profile: engine)
    report = cp.bind_check(_fake_profile())
    assert report["bound"] is True
    assert report["balances"]["available"] is False
    assert "key revoked" in report["balances"]["error"]


# ---------------------------------------------------------------------------
# probe() end to end (backend + registry + bind + feed all stubbed)
# ---------------------------------------------------------------------------


def _engine_status(**over):
    status = {"venue": "binance", "mode": "paper", "locked": False,
              "live_armed": False, "testnet_armed": False,
              "api_key_set": False, "last_error": "", "paper": True,
              "cycles": 10, "last_cycle_at": "2026-12-09T07:00:00Z",
              "symbols": ["BTCUSDT"], "timeframe": "M15",
              "htf_timeframe": None, "errors": [], "running": True,
              "bound": False}
    status.update(over)
    return status


def _stub_backend(monkeypatch, engine=None, positions=None, gateway=None):
    def _get(base, path, token):
        if path == "/cex/engine":
            if isinstance(engine, Exception):
                raise engine
            return dict(engine or _engine_status())
        if path == "/cex/positions":
            if isinstance(positions, Exception):
                raise positions
            return {"_http_status": 200, "value": positions or []}
        if path == "/cex/status":
            if isinstance(gateway, Exception):
                raise gateway
            return dict(gateway or {"venue": "binance", "mode": "paper",
                                    "gate_live_allowed": False,
                                    "open_orders": 0})
        raise AssertionError("unexpected path %s" % path)

    monkeypatch.setattr(cp, "backend_get", _get)
    monkeypatch.setattr(cp, "service_token", lambda: "tok")


def test_probe_engine_down_is_a_state_not_a_failure(monkeypatch, tmp_path):
    _stub_backend(monkeypatch, engine=cp.ProbeError("connection refused"))
    monkeypatch.setattr(cp, "load_cex_profiles", lambda root: ({}, None))
    result = cp.probe(str(tmp_path), check_feed=False)
    assert result["engine"]["reachable"] is False
    assert "connection refused" in result["engine"]["error"]
    assert result["profiles"] == {}


def test_probe_no_profiles_reports_empty_registry(monkeypatch, tmp_path):
    _stub_backend(monkeypatch)
    monkeypatch.setattr(cp, "load_cex_profiles", lambda root: ({}, None))
    result = cp.probe(str(tmp_path), check_feed=False)
    assert result["registry"]["available"] is True
    assert result["registry"]["profiles"] == []
    assert any("no CEX profile" in n for n in result["notes"])
    assert result["engine"]["reachable"] is True
    assert result["engine"]["running"] is True


def test_probe_unbound_engine_is_noted(monkeypatch, tmp_path):
    _stub_backend(monkeypatch)
    monkeypatch.setattr(cp, "load_cex_profiles", lambda root: ({}, None))
    result = cp.probe(str(tmp_path), check_feed=False)
    assert any("unbound" in n for n in result["notes"])


def test_probe_engine_without_last_cycle_at_is_noted(monkeypatch, tmp_path):
    status = _engine_status()
    del status["last_cycle_at"]
    _stub_backend(monkeypatch, engine=status)
    monkeypatch.setattr(cp, "load_cex_profiles", lambda root: ({}, None))
    result = cp.probe(str(tmp_path), check_feed=False)
    assert any("no last_cycle_at" in n for n in result["notes"])


def test_probe_engine_without_bound_key_is_unbound_not_unknown(
        monkeypatch, tmp_path):
    status = _engine_status()
    del status["bound"]
    _stub_backend(monkeypatch, engine=status)
    monkeypatch.setattr(cp, "load_cex_profiles", lambda root: ({}, None))
    result = cp.probe(str(tmp_path), check_feed=False)
    assert result["engine"]["bound"] is False


def test_probe_bound_profile_carries_binding_evidence(monkeypatch, tmp_path):
    _stub_backend(monkeypatch)
    profile = _fake_profile()
    monkeypatch.setattr(
        cp, "load_cex_profiles", lambda root: ({"okx-demo": profile}, None))

    def _bind(prof):
        return {"bound": True, "reasons": [], "binding": {
                    "profile_name": "okx-demo", "mode": "testnet",
                    "active_symbols": ["BTC-USDT"]},
                "symbols": ["BTC-USDT"],
                "_venue": SimpleNamespace(),
                "balances": {"available": True,
                             "balances": {"USDT": {"free": 5000.0}}}}

    monkeypatch.setattr(cp, "bind_check", _bind)
    monkeypatch.setattr(cp, "_public_venue", lambda name: SimpleNamespace())
    feed_calls = []
    monkeypatch.setattr(cp, "feed_check",
                        lambda venue, syms, tf: feed_calls.append(syms) or {
                            s: {"available": True, "stale": False,
                                "age_s": 60.0} for s in syms})
    result = cp.probe(str(tmp_path), check_feed=True)
    report = result["profiles"]["okx-demo"]
    assert report["bound"] is True
    assert report["binding"]["active_symbols"] == ["BTC-USDT"]
    assert report["balances"]["balances"]["USDT"]["free"] == 5000.0
    assert ["BTC-USDT"] in feed_calls
    assert result["feed"]["BTC-USDT"]["stale"] is False


def test_probe_positions_pass_through(monkeypatch, tmp_path):
    rows = [{"position_id": "p1", "symbol": "BTCUSDT",
             "direction": "long", "volume": 0.01,
             "entry_price": 47000.0, "current_price": 47100.0,
             "sl": 46000.0, "tp": None, "unrealized_pnl": 1.0}]
    _stub_backend(monkeypatch, positions=rows)
    monkeypatch.setattr(cp, "load_cex_profiles", lambda root: ({}, None))
    result = cp.probe(str(tmp_path), check_feed=False)
    assert result["positions"]["ok"] is True
    assert result["positions"]["positions"] == rows


# ---------------------------------------------------------------------------
# Exit contract
# ---------------------------------------------------------------------------


def test_main_returns_zero_on_states(monkeypatch, tmp_path, capsys):
    _stub_backend(monkeypatch)
    monkeypatch.setattr(cp, "load_cex_profiles", lambda root: ({}, None))
    assert cp.main(["--repo-root", str(tmp_path), "--no-feed"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["engine"]["reachable"] is True


def test_main_returns_two_when_probe_raises(monkeypatch, capsys):
    def _boom(*args, **kwargs):
        raise cp.ProbeError("boom")

    monkeypatch.setattr(cp, "probe", _boom)
    assert cp.main(["--repo-root", "C:\\nonexistent"]) == 2
    out = json.loads(capsys.readouterr().out)
    assert "boom" in out["probe_error"]


def test_backend_get_timeout_is_named_timeout_not_unreachable(monkeypatch):
    """A slow-but-alive backend must never read as unreachable."""
    import urllib.error

    def _slow(*args, **kwargs):
        raise urllib.error.URLError(TimeoutError("timed out"))

    monkeypatch.setattr(cp.urllib.request, "urlopen", _slow)
    with pytest.raises(cp.ProbeError) as caught:
        cp.backend_get("http://127.0.0.1:8000", "/cex/engine", "")
    message = str(caught.value)
    assert "timeout" in message
    assert "unreachable" not in message
    assert "not proof backend down" in message
