"""Bybit demo + live registration (2026-12-19).

Both accounts are registered with empty clearance and no keys.
Demo references only the demo credential set; live is triple
locked (live mode + CEX_LIVE_ALLOWED + live keys) and the bind
refuses it without live consent. No order is placed anywhere
in this file: venue reads are mocked at _request.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from operations import account_profile as ap  # noqa: E402
from operations.cex_evaluator import build_cex_account  # noqa: E402
from operations.cex_registry_bind import (  # noqa: E402
    CexBindingError,
    build_bound_venue,
    derive_cex_active_symbols,
    require_cex_live_consent,
)
from execution.cex.venues import BybitVenue, VenueLockedError  # noqa: E402
from research.strategy_lab.contracts import cex_asset_to_inst  # noqa: E402


def _profile(name):
    return ap.load_profile(name, ap.DEFAULT_REGISTRY_PATH)


def _variant(profile, **changes):
    import dataclasses
    return dataclasses.replace(profile, **changes)


def test_shipped_bybit_profiles_validate_with_empty_clearance():
    for name, mode, ref in (
            ("bybit-demo", "testnet", "cex.bybit.demo"),
            ("bybit-live", "live", "cex.bybit")):
        profile = _profile(name)
        assert profile.exchange == "bybit"
        assert profile.mode == mode
        assert profile.credentials_ref == ref
        assert profile.execution_mode == "advisory"
        assert profile.validate().ok, profile.validate().codes()
        cleared = json.loads(
            (ap.DEFAULT_REGISTRY_PATH.parent
             / profile.cleared_file).read_text(encoding="utf-8"))
        assert cleared["cleared"] == []
        assert cleared["exchange"] == "bybit"
        assert cleared["mode"] == mode


def test_bybit_demo_refuses_live_or_okx_credential_sets(tmp_path):
    demo = _profile("bybit-demo")
    for ref in ("cex.bybit", "cex.okx.demo", "cex.bybit.demolition"):
        bad = _variant(demo, credentials_ref=ref)
        assert "credentials_ref_wrong_mode" in bad.validate().codes()
    live = _profile("bybit-live")
    bad = _variant(live, credentials_ref="cex.bybit.demo")
    assert "credentials_ref_wrong_mode" in bad.validate().codes()


def test_demo_clearance_never_transfers_to_live():
    live = _profile("bybit-live")
    swapped = _variant(
        live, cleared_file="clearance/bybit-demo.json")
    assert "cleared_file_mode_mismatch" in swapped.validate().codes()


def test_build_bound_venue_demo_resolves_demo_slots_only():
    slots = {"cex.bybit.demo_api_key": "DK",
             "cex.bybit.demo_api_secret": "DS",
             "cex.bybit.demo_passphrase": ""}
    venue = build_bound_venue(
        _profile("bybit-demo"), resolver=lambda s: slots[s])
    assert venue.name == "bybit"
    assert venue.mode == "testnet"
    assert venue._base == BybitVenue.BASE_TEST
    assert venue.testnet_armed is True
    assert venue.live_armed is False


def test_live_is_triple_locked_without_keys_or_consent():
    from core.config import settings
    assert settings.cex.live_allowed is False
    venue = build_bound_venue(
        _profile("bybit-live"), resolver=lambda s: "")
    assert venue.mode == "live"
    assert venue._base == BybitVenue.BASE_MAIN
    assert venue.live_armed is False
    assert venue.locked is True
    with pytest.raises(CexBindingError) as excinfo:
        require_cex_live_consent(_profile("bybit-live"), venue)
    assert excinfo.value.code == "cex_live_consent_required"
    with pytest.raises(VenueLockedError):
        venue.place_market_order("BTCUSDT", "buy", 0.001)


def test_asset_table_is_exchange_native():
    assert cex_asset_to_inst("bybit") == {
        "btcusdt": "BTCUSDT", "ethusdt": "ETHUSDT"}
    assert cex_asset_to_inst("okx")["btcusdt"] == "BTC-USDT"
    assert cex_asset_to_inst("kraken") == {}
    active = derive_cex_active_symbols(
        cleared=["btcusdt"], discovered=["BTCUSDT", "ETHUSDT"],
        asset_to_inst=cex_asset_to_inst("bybit"))
    assert active == ["BTCUSDT"]
    # Empty clearance derives nothing: the registered accounts idle.
    assert derive_cex_active_symbols(
        cleared=[], discovered=["BTCUSDT"],
        asset_to_inst=cex_asset_to_inst("bybit")) == []


def test_evaluator_account_names_bybit():
    account = build_cex_account(_profile("bybit-demo"))
    assert account["broker"] == "bybit"
    assert account["exchange"] == "bybit"
    assert account["mode"] == "testnet"


def _venue(monkeypatch, replies, mode="testnet"):
    venue = BybitVenue(mode=mode, api_key="K", api_secret="S")
    calls = []

    def fake_request(method, url, body=None, headers=None):
        calls.append(url)
        return replies.pop(0)

    monkeypatch.setattr(venue, "_request", fake_request)
    return venue, calls


def test_fetch_instruments_normalizes_spot_rows(monkeypatch):
    venue, _ = _venue(monkeypatch, [{
        "retCode": 0,
        "result": {"nextPageCursor": "", "list": [{
            "symbol": "BTCUSDT", "baseCoin": "BTC",
            "quoteCoin": "USDT", "status": "Trading",
            "lotSizeFilter": {"minOrderQty": "0.000001",
                              "basePrecision": "0.000001"},
            "priceFilter": {"tickSize": "0.01"}}]}}])
    rows = venue.fetch_instruments()
    assert rows == [{
        "instId": "BTCUSDT", "baseCcy": "BTC", "quoteCcy": "USDT",
        "minSz": "0.000001", "tickSz": "0.01",
        "lotSz": "0.000001"}]


def test_fetch_trade_fee_positive_fraction_and_unknown(monkeypatch):
    venue, _ = _venue(monkeypatch, [{
        "retCode": 0,
        "result": {"list": [{"makerFeeRate": "0.001",
                             "takerFeeRate": "0.001"}]}}])
    assert venue.fetch_trade_fee("BTC-USDT") == {
        "ok": True, "symbol": "BTCUSDT",
        "maker": 0.001, "taker": 0.001}
    keyless = BybitVenue(mode="testnet", api_key="", api_secret="")
    assert keyless.fetch_trade_fee("BTCUSDT")["ok"] is False


def test_fetch_history_candles_pages_backward(monkeypatch):
    def page(start_ms, n):
        return {"retCode": 0, "result": {"list": [
            [str(start_ms - i * 60000), "1", "2", "0.5", "1.5", "10"]
            for i in range(n)]}}

    venue, calls = _venue(monkeypatch, [
        page(1_700_000_000_000, 1000),
        page(1_700_000_000_000 - 1000 * 60000, 500)])
    rows = venue.fetch_history_candles("BTCUSDT", "M1", 1500)
    assert len(rows) == 1500
    assert rows[0].time < rows[-1].time
    assert "end=" in calls[1]
