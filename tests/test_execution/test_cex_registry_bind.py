"""CEX engine registry bind (integration-design §8, joint م8).

(a) the mapping table: one canonical asset -> instrument table in
    contracts, read by the bind and by the lab autogen alike;
(b) derivation: cleared ∩ discovered, through the table only;
(c) discovery: instruments + fees from the exchange, never stored,
    unknown stays unknown;
(d) credentials: the ref becomes three slot names in one place only;
(e) venue construction from the profile (paper/testnet/live, explicit
    keys from the ref);
(f) the bind: profile -> venue -> live gate -> clearance -> discovery
    -> derivation -> engine; live refuses without consent;
(g) the engine's live gates: start() and cycle() refuse a live loop
    without live_armed; paper behaviour unchanged;
(h) the client-side stop: the loop closes a position whose stop the
    feed touched (live only), with proof events; paper never calls it;
(i) the gateway refreshes through the bound venue factory;
(j) an explicit empty symbol list means idle, never the env default.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import operations.cex_engine as cex_engine_mod  # noqa: E402
from core.contracts import Candle, PositionStatus, TradeDirection  # noqa: E402
from core.state import PositionState  # noqa: E402
from execution.cex import venues as venues_mod  # noqa: E402
from execution.cex.gateway import CexGateway  # noqa: E402
from execution.cex.venues import (  # noqa: E402
    BinanceVenue,
    BybitVenue,
    OKXVenue,
)
from operations.account_profile import AccountProfile  # noqa: E402
from operations.cex_engine import CexLiveEngine  # noqa: E402
from operations.cex_registry_bind import (  # noqa: E402
    CexBindingError,
    bind_cex_engine,
    build_bound_venue,
    derive_cex_active_symbols,
    discover_cex_fees,
    discover_cex_instruments,
    require_cex_live_consent,
    resolve_cex_credentials,
)
from research.strategy_lab.contracts import CEX_ASSET_TO_INST  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]

# A valid CEX profile: OKX, paper, advisory, 24/7 — so the null
# cleared file is allowed and no credentials are needed (paper
# never touches the network). Copied from the 7b profile tests.
CEX_BASE = {
    "venue": "cex",
    "server": None,
    "login": None,
    "symbols_offered": None,
    "execution_mode": "advisory",
    "limits_provider": None,
    "limits_owner": {
        "per_trade_pct": 1.0,
        "daily_pct": 3.0,
        "trailing_dd_pct": 10.0,
    },
    "sizing_base": {
        "basis": "equity",
        "risk_per_trade_pct": 1.0,
        "nominal_cap_pct": 6.0,
    },
    "cleared_file": None,
    "session": {"mode": "24/7"},
    "competition_id": None,
    "exchange": "okx",
    "mode": "paper",
    "credentials_ref": None,
    "market_type": "spot",
    "symbols": None,
    "fees": None,
    "contract": None,
}


def _paper_settings(monkeypatch, venue="okx", mode="paper"):
    monkeypatch.setattr(venues_mod, "settings", SimpleNamespace(
        cex=SimpleNamespace(
            mode=mode, live_allowed=False, venue=venue,
            binance_api_key="", binance_api_secret="",
            binance_testnet_key="", binance_testnet_secret="",
            okx_api_key="", okx_api_secret="", okx_passphrase="",
            okx_broker_id="", bybit_api_key="", bybit_api_secret="",
            bybit_testnet_key="", bybit_testnet_secret=""),
    ))


def cex_profile(**overrides):
    data = dict(CEX_BASE)
    data.update(overrides)
    return AccountProfile.from_dict(data, "test-cex")


def _write_cex_cleared(tmp_path, venue="cex"):
    path = tmp_path / "cleared-cex.json"
    path.write_text(json.dumps({"venue": venue, "cleared": []}),
                    encoding="utf-8")
    return str(path)


def _candle(symbol, low, high, close=None):
    return Candle(symbol=symbol, timeframe="M15", time=1700000000.0,
                  open=60000.0, high=high, low=low,
                  close=close if close is not None else 60000.0,
                  volume=1.0, tick_volume=1.0)


def _position(position_id="p1", symbol="BTC-USDT",
              direction=TradeDirection.LONG, sl=59900.0, venue="okx",
              status=PositionStatus.OPEN):
    return PositionState(
        position_id=position_id, symbol=symbol, direction=direction,
        volume=0.01, entry_price=60000.0, current_price=60000.0,
        sl=sl, status=status, strategy_id="s1", venue=venue)


class _FakeVenue:
    """A venue stand-in: discovery, feed, and the live gate."""

    def __init__(self, name="okx", mode="paper", live_armed=False,
                 live_allowed=False, locked=False, instruments=None,
                 fees=None):
        self.name = name
        self.mode = mode
        self.live_armed = live_armed
        self.testnet_armed = (mode == "testnet" and live_armed)
        self.live_allowed = live_allowed
        self.locked = locked
        self.lock_reason = "fake locked" if locked else ""
        self.account_id = ""
        self._instruments = instruments if instruments is not None else [
            {"instId": "BTC-USDT", "baseCcy": "BTC", "quoteCcy": "USDT",
             "minSz": "0.0001", "tickSz": "0.1", "lotSz": "0.0001"},
            {"instId": "ETH-USDT", "baseCcy": "ETH", "quoteCcy": "USDT",
             "minSz": "0.001", "tickSz": "0.01", "lotSz": "0.001"},
        ]
        self._fees = fees if fees is not None else {
            "BTC-USDT": {"ok": True, "symbol": "BTC-USDT",
                         "maker": -0.0002, "taker": 0.0005},
            "ETH-USDT": {"ok": True, "symbol": "ETH-USDT",
                         "maker": -0.0002, "taker": 0.0005},
        }

    @property
    def is_paper_mode(self):
        return self.mode == "paper"

    def health(self):
        return {"venue": self.name, "mode": self.mode,
                "locked": self.locked, "live_armed": self.live_armed,
                "testnet_armed": self.testnet_armed,
                "api_key_set": False, "last_error": ""}

    def fetch_candles(self, symbol, timeframe, count):
        return [_candle(symbol, 59990.0, 60010.0)
                for _ in range(min(count, 3))]

    def fetch_ticker(self, symbol):
        return {"ok": True, "bid": 60000.0, "ask": 60002.0,
                "last": 60001.0}

    def fetch_balances(self):
        return {"ok": True, "balances": {"USD": {"free": 100000.0}}}

    def fetch_instruments(self):
        return list(self._instruments)

    def fetch_trade_fee(self, symbol):
        return dict(self._fees.get(symbol, {"ok": False}))


# ---------------------------------------------------------------------------
# (a) the mapping table
# ---------------------------------------------------------------------------

def test_mapping_table_is_the_single_cex_vocabulary():
    assert CEX_ASSET_TO_INST == {
        "btcusdt": "BTC-USDT",
        "ethusdt": "ETH-USDT",
    }


def test_lab_autogen_reads_the_same_mapping_table():
    spec = importlib.util.spec_from_file_location(
        "run_lab_autogen", REPO_ROOT / "scripts" / "run_lab_autogen.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.CEX_ASSETS == CEX_ASSET_TO_INST


# ---------------------------------------------------------------------------
# (b) derivation
# ---------------------------------------------------------------------------

def test_derive_cleared_and_discovered():
    assert derive_cex_active_symbols(
        cleared=["btcusdt"], discovered=["BTC-USDT", "ETH-USDT"]) == [
            "BTC-USDT"]


def test_derive_follows_discovery_order():
    assert derive_cex_active_symbols(
        cleared=["ethusdt", "btcusdt"],
        discovered=["ETH-USDT", "BTC-USDT"]) == ["ETH-USDT", "BTC-USDT"]


def test_derive_drops_an_asset_with_no_table_entry():
    assert derive_cex_active_symbols(
        cleared=["btcusdt", "xrpusdt"], discovered=["BTC-USDT"]) == [
            "BTC-USDT"]


def test_derive_drops_a_cleared_asset_the_exchange_does_not_list():
    assert derive_cex_active_symbols(
        cleared=["btcusdt", "ethusdt"], discovered=["BTC-USDT"]) == [
            "BTC-USDT"]


def test_derive_empty_cleared_or_discovered_idles():
    assert derive_cex_active_symbols(cleared=[], discovered=["BTC-USDT"]) == []
    assert derive_cex_active_symbols(cleared=["btcusdt"], discovered=[]) == []
    assert derive_cex_active_symbols(cleared=None, discovered=None) == []


def test_derive_dedupes_and_never_raises():
    assert derive_cex_active_symbols(
        cleared=["btcusdt"], discovered=["BTC-USDT", "BTC-USDT"]) == [
            "BTC-USDT"]
    assert derive_cex_active_symbols(cleared=object(), discovered=object()) == []


# ---------------------------------------------------------------------------
# (c) discovery
# ---------------------------------------------------------------------------

def test_okx_fetch_instruments_parses_the_public_list(monkeypatch):
    _paper_settings(monkeypatch)
    venue = OKXVenue(mode="paper")
    venue._request = lambda *a, **kw: {"code": "0", "data": [
        {"instId": "BTC-USDT", "baseCcy": "BTC", "quoteCcy": "USDT",
         "minSz": "0.0001", "tickSz": "0.1", "lotSz": "0.0001"},
        {"instId": "ETH-USDT", "baseCcy": "ETH", "quoteCcy": "USDT",
         "minSz": "0.001", "tickSz": "0.01", "lotSz": "0.001"},
    ]}
    rows = venue.fetch_instruments()
    assert [r["instId"] for r in rows] == ["BTC-USDT", "ETH-USDT"]
    assert rows[0]["baseCcy"] == "BTC"
    assert rows[0]["minSz"] == "0.0001"


def test_okx_fetch_instruments_error_is_empty(monkeypatch):
    _paper_settings(monkeypatch)
    venue = OKXVenue(mode="paper")
    venue._request = lambda *a, **kw: {"error": "venue down"}
    assert venue.fetch_instruments() == []
    venue._request = lambda *a, **kw: {"code": "1", "data": []}
    assert venue.fetch_instruments() == []


def test_okx_fetch_trade_fee_paper_is_unknown(monkeypatch):
    _paper_settings(monkeypatch)
    venue = OKXVenue(mode="paper")
    result = venue.fetch_trade_fee("BTC-USDT")
    assert result["ok"] is False
    assert "paper" in result["error"]


def test_okx_fetch_trade_fee_parses_the_tier(monkeypatch):
    _paper_settings(monkeypatch)
    venue = OKXVenue(mode="testnet")
    venue._request = lambda *a, **kw: {"code": "0", "data": [
        {"instId": "BTC-USDT", "maker": "-0.0002", "taker": "0.0005"}]}
    result = venue.fetch_trade_fee("BTC-USDT")
    # The returned tier is a cost magnitude: the OKX negative sign
    # (fee charged) is interpreted at the adapter boundary, so the
    # maker -0.0002 reads back as 0.0002, never -0.0002.
    assert result == {"ok": True, "symbol": "BTC-USDT",
                      "maker": 0.0002, "taker": 0.0005}


def _okx_venue_with_fee_row(row):
    """A real OKXVenue (testnet) whose transport returns one fee
    row. Explicit dummy keys: no vault read, no network."""
    venue = OKXVenue(mode="testnet", api_key="k", api_secret="s",
                     passphrase="p")
    venue._request = lambda *a, **kw: {"code": "0", "data": [row]}
    return venue


def test_okx_fetch_trade_fee_negative_sign_is_the_magnitude():
    """2026-12-12 live evidence: the signed OKX Demo fee read
    returned maker -0.0008 / taker -0.001 (negative = charged).
    The tier must read back as the 0.08% / 0.10% magnitudes --
    before the fix the negative taker reached the evaluator,
    which treats a negative fee as unknown (FEES_UNKNOWN)."""
    venue = _okx_venue_with_fee_row(
        {"instId": "BTC-USDT", "maker": "-0.0008", "taker": "-0.001"})
    assert venue.fetch_trade_fee("BTC-USDT") == {
        "ok": True, "symbol": "BTC-USDT",
        "maker": 0.0008, "taker": 0.001}


def test_okx_fetch_trade_fee_zero_is_known_zero():
    """A genuine zero fee is known-zero (ok, 0.0), distinct from
    unknown -- including OKX's signed spelling "-0"."""
    venue = _okx_venue_with_fee_row(
        {"instId": "BTC-USDT", "maker": "0", "taker": "0.0"})
    assert venue.fetch_trade_fee("BTC-USDT") == {
        "ok": True, "symbol": "BTC-USDT", "maker": 0.0, "taker": 0.0}
    venue = _okx_venue_with_fee_row(
        {"instId": "BTC-USDT", "maker": "-0", "taker": 0})
    assert venue.fetch_trade_fee("BTC-USDT") == {
        "ok": True, "symbol": "BTC-USDT", "maker": 0.0, "taker": 0.0}


@pytest.mark.parametrize("row", [
    {"instId": "BTC-USDT"},                                  # both missing
    {"instId": "BTC-USDT", "maker": "-0.0008"},              # taker missing
    {"instId": "BTC-USDT", "taker": "-0.001"},               # maker missing
    {"instId": "BTC-USDT", "maker": None, "taker": "-0.001"},
    {"instId": "BTC-USDT", "maker": "", "taker": "-0.001"},
    {"instId": "BTC-USDT", "maker": "abc", "taker": "-0.001"},
    {"instId": "BTC-USDT", "maker": "-0.0008", "taker": "nan"},
    {"instId": "BTC-USDT", "maker": "-0.0008", "taker": "inf"},
    {"instId": "BTC-USDT", "maker": True, "taker": "-0.001"},
    "BTC-USDT",                                              # row not a dict
])
def test_okx_fetch_trade_fee_missing_or_invalid_is_unknown(row):
    """Missing/invalid fees stay unknown (fail-closed): never a
    defaulted zero, never a guessed tier."""
    venue = _okx_venue_with_fee_row(row)
    result = venue.fetch_trade_fee("BTC-USDT")
    assert result["ok"] is False
    assert result["symbol"] == "BTC-USDT"


def test_discover_fees_okx_negative_sign_becomes_magnitude():
    """Discovery over the real OKX adapter: the binding's fees are
    the magnitudes, so nothing downstream ever sees the sign."""
    venue = _okx_venue_with_fee_row(
        {"instId": "BTC-USDT", "maker": "-0.0008", "taker": "-0.001"})
    fees, unknown = discover_cex_fees(venue, ["BTC-USDT"])
    assert fees == {"BTC-USDT": {"maker": 0.0008, "taker": 0.001}}
    assert unknown == ()


@pytest.mark.parametrize("venue_cls", [BinanceVenue, BybitVenue])
def test_other_venues_fetch_trade_fee_unchanged_unknown(venue_cls):
    """The sign interpretation is OKX-only. Binance/Bybit do not
    implement fetch_trade_fee (base contract refuses), so their
    fees stay unknown in discovery -- unchanged behaviour, no
    OKX convention applied to another venue."""
    venue = venue_cls(mode="paper", api_key="k", api_secret="s")
    with pytest.raises(NotImplementedError):
        venue.fetch_trade_fee("BTCUSDT")
    fees, unknown = discover_cex_fees(venue, ["BTCUSDT"])
    assert fees == {}
    assert unknown == ("BTCUSDT",)


def test_discover_instruments_never_raises_and_dedupes():
    class _Raising:
        def fetch_instruments(self):
            raise RuntimeError("venue down")

    assert discover_cex_instruments(_Raising()) == {}
    assert discover_cex_instruments(object()) == {}

    class _Dupes:
        def fetch_instruments(self):
            return [{"instId": "BTC-USDT", "baseCcy": "BTC",
                     "quoteCcy": "USDT", "minSz": "bad",
                     "tickSz": None, "lotSz": "0.0001"},
                    {"instId": "BTC-USDT", "baseCcy": "BTC",
                     "quoteCcy": "USDT"}]

    specs = discover_cex_instruments(_Dupes())
    assert list(specs) == ["BTC-USDT"]
    assert specs["BTC-USDT"]["min_sz"] is None  # unparsable, never defaulted
    assert specs["BTC-USDT"]["lot_sz"] == 0.0001


def test_discover_fees_marks_unknown_instead_of_inventing():
    class _Paper:
        def fetch_trade_fee(self, symbol):
            return {"ok": False, "error": "paper mode has no fee tier"}

    fees, unknown = discover_cex_fees(_Paper(), ["BTC-USDT", "ETH-USDT"])
    assert fees == {}
    assert unknown == ("BTC-USDT", "ETH-USDT")

    class _Raising:
        def fetch_trade_fee(self, symbol):
            raise RuntimeError("venue down")

    _, unknown = discover_cex_fees(_Raising(), ["BTC-USDT"])
    assert unknown == ("BTC-USDT",)


# ---------------------------------------------------------------------------
# (d) credentials
# ---------------------------------------------------------------------------

def test_resolve_credentials_builds_the_three_slots_from_the_ref():
    seen = []
    creds = resolve_cex_credentials(
        "cex.okx.demo", resolver=lambda slot: seen.append(slot) or "v")
    assert creds == {"api_key": "v", "api_secret": "v", "passphrase": "v"}
    assert seen == ["cex.okx.demo_api_key", "cex.okx.demo_api_secret",
                    "cex.okx.demo_passphrase"]


# ---------------------------------------------------------------------------
# (e) venue construction from the profile
# ---------------------------------------------------------------------------

def test_build_bound_venue_paper_needs_no_keys(monkeypatch):
    _paper_settings(monkeypatch)
    venue = build_bound_venue(cex_profile())
    assert venue.name == "okx"
    assert venue.mode == "paper"
    assert venue.account_id == "test-cex"
    assert venue.live_armed is False


def test_build_bound_venue_testnet_passes_explicit_ref_keys(
        monkeypatch, tmp_path):
    _paper_settings(monkeypatch)
    cleared = _write_cex_cleared(tmp_path)
    profile = cex_profile(mode="testnet", credentials_ref="cex.okx.demo",
                          cleared_file=cleared)
    slots = {"cex.okx.demo_api_key": "K", "cex.okx.demo_api_secret": "S",
             "cex.okx.demo_passphrase": "P"}
    venue = build_bound_venue(profile, resolver=lambda s: slots[s])
    assert venue.mode == "testnet"
    assert venue._api_key == "K"
    assert venue._api_secret == "S"
    assert venue._passphrase == "P"
    assert venue.testnet_armed is True


def test_build_bound_venue_refuses_a_non_cex_profile():
    mt5 = AccountProfile.from_dict(
        {"venue": "mt5", "server": "FundedNext-Server3",
         "login": "35609990"}, "test-mt5")
    with pytest.raises(CexBindingError) as excinfo:
        build_bound_venue(mt5)
    assert excinfo.value.code == "profile_not_cex"


def test_build_bound_venue_refuses_an_unsupported_exchange():
    with pytest.raises(CexBindingError) as excinfo:
        build_bound_venue(cex_profile(exchange="bybit"))
    assert excinfo.value.code == "exchange_unknown"


# ---------------------------------------------------------------------------
# (f) the bind
# ---------------------------------------------------------------------------

def test_bind_paper_profile_idles_with_no_cleared_strategy():
    profile = cex_profile()
    engine = bind_cex_engine(profile, venue=_FakeVenue(),
                             cleared=[], instruments={}, fees={})
    assert engine.status()["bound"] is True
    assert engine.status()["profile"] == "test-cex"
    assert engine.status()["exchange"] == "okx"
    assert engine.status()["mode"] == "paper"
    assert engine.status()["market_type"] == "spot"
    assert engine.status()["symbols"] == []
    assert engine._binding.idle is True
    assert engine._binding.cleared_assets == ()
    assert engine._binding.consent_required is False
    assert engine._binding.consent_granted is True


def test_bind_derives_symbols_from_clearance_not_from_env(
        monkeypatch):
    monkeypatch.setenv("CEX_SYMBOLS", "ETHUSDT")
    profile = cex_profile()
    venue = _FakeVenue()
    engine = bind_cex_engine(profile, venue=venue, cleared=["btcusdt"],
                             instruments=discover_cex_instruments(venue))
    assert engine.status()["symbols"] == ["BTC-USDT"]
    assert engine._binding.discovered == ("BTC-USDT", "ETH-USDT")
    assert engine._binding.contracts["BTC-USDT"]["base_ccy"] == "BTC"
    assert engine._binding.fees["BTC-USDT"] == {"maker": -0.0002,
                                                "taker": 0.0005}
    assert engine._binding.fees_unknown == ()


def test_bind_refuses_an_invalid_profile():
    with pytest.raises(CexBindingError) as excinfo:
        bind_cex_engine(cex_profile(market_type="perp"),
                        venue=_FakeVenue(), cleared=[], instruments={},
                        fees={})
    assert excinfo.value.code == "profile_invalid"
    assert excinfo.value.reasons


def test_bind_refuses_a_non_cex_profile():
    mt5 = AccountProfile.from_dict(
        {"venue": "mt5", "server": "FundedNext-Server3",
         "login": "35609990"}, "test-mt5")
    with pytest.raises(CexBindingError) as excinfo:
        bind_cex_engine(mt5, venue=_FakeVenue(), cleared=[],
                        instruments={}, fees={})
    assert excinfo.value.code == "profile_not_cex"


def test_bind_live_refuses_without_consent(monkeypatch, tmp_path):
    _paper_settings(monkeypatch, mode="live")
    cleared = _write_cex_cleared(tmp_path)
    profile = cex_profile(mode="live", credentials_ref="cex.okx",
                          cleared_file=cleared)
    with pytest.raises(CexBindingError) as excinfo:
        bind_cex_engine(profile, cleared=[], instruments={}, fees={},
                        resolver=lambda slot: "")
    assert excinfo.value.code == "cex_live_consent_required"


def test_bind_live_succeeds_when_the_venue_is_armed(tmp_path):
    cleared = _write_cex_cleared(tmp_path)
    profile = cex_profile(mode="live", credentials_ref="cex.okx",
                          cleared_file=cleared)
    venue = _FakeVenue(mode="live", live_armed=True, live_allowed=True)
    engine = bind_cex_engine(profile, venue=venue, cleared=[],
                             instruments={}, fees={})
    assert engine.status()["bound"] is True
    assert engine._binding.consent_required is True
    assert engine._binding.consent_granted is True
    assert engine._binding.live_allowed is True


def test_require_live_consent_gate():
    require_cex_live_consent(cex_profile(), _FakeVenue())
    require_cex_live_consent(
        cex_profile(mode="live"),
        _FakeVenue(mode="live", live_armed=True))
    with pytest.raises(CexBindingError) as excinfo:
        require_cex_live_consent(
            cex_profile(mode="live"), _FakeVenue(mode="live"))
    assert excinfo.value.code == "cex_live_consent_required"


# ---------------------------------------------------------------------------
# (g) the engine's live gates
# ---------------------------------------------------------------------------

def test_start_refuses_a_live_loop_without_consent(monkeypatch):
    _paper_settings(monkeypatch, mode="live")
    fake = _FakeVenue(mode="live", live_armed=False)
    engine = CexLiveEngine(symbols=[], paper=False, venue=fake)
    connects = []
    engine.connect = lambda: connects.append(True) or True
    assert engine.start() is False
    assert connects == []
    assert "cex_live_consent_required" in engine._errors


def test_cycle_refuses_when_consent_drops_mid_run(monkeypatch):
    _paper_settings(monkeypatch, mode="live")
    fake = _FakeVenue(mode="live", live_armed=True)
    engine = CexLiveEngine(symbols=[], paper=False, venue=fake)
    fake.live_armed = False
    assert engine.cycle() == -1
    assert "cex_live_consent_required" in engine._errors


def test_unbound_engine_status_reports_not_bound(monkeypatch):
    _paper_settings(monkeypatch)
    engine = CexLiveEngine(symbols=["BTCUSDT"], paper=True)
    assert engine.status()["bound"] is False


# ---------------------------------------------------------------------------
# (h) the client-side stop
# ---------------------------------------------------------------------------

def _stop_engine(monkeypatch, paper=False):
    _paper_settings(monkeypatch)
    fake = _FakeVenue(mode="paper" if paper else "live",
                      live_armed=not paper)
    engine = CexLiveEngine(symbols=[], paper=paper, venue=fake)
    closes = []
    engine._executor = SimpleNamespace(
        account_id="test-cex",
        close_position=lambda pid: closes.append(pid) or True)
    events = []
    monkeypatch.setattr(cex_engine_mod, "record_proof_event",
                        lambda state, **kw: events.append(kw))
    return engine, closes, events


def test_client_side_stop_closes_a_long_on_wick_touch(monkeypatch):
    engine, closes, events = _stop_engine(monkeypatch)
    engine._apply_client_side_stops(
        {"BTC-USDT": _candle("BTC-USDT", low=59800.0, high=60100.0)},
        positions=[_position()])
    assert closes == ["p1"]
    assert [e["kind"] for e in events] == ["opportunity", "fire"]
    assert all(e["action"] == "stop_loss_hit" for e in events)
    assert events[1]["detail"]["outcome"] == "ok"
    assert events[1]["detail"]["sl"] == 59900.0


def test_client_side_stop_ignores_a_long_above_its_stop(monkeypatch):
    engine, closes, events = _stop_engine(monkeypatch)
    engine._apply_client_side_stops(
        {"BTC-USDT": _candle("BTC-USDT", low=59950.0, high=60100.0)},
        positions=[_position()])
    assert closes == []
    assert events == []


def test_client_side_stop_closes_a_short_on_wick_touch(monkeypatch):
    engine, closes, events = _stop_engine(monkeypatch)
    engine._apply_client_side_stops(
        {"BTC-USDT": _candle("BTC-USDT", low=59800.0, high=60200.0)},
        positions=[_position(direction=TradeDirection.SHORT, sl=60100.0)])
    assert closes == ["p1"]
    assert events[1]["detail"]["trigger_price"] == 60200.0


def test_client_side_stop_ignores_a_short_below_its_stop(monkeypatch):
    engine, closes, events = _stop_engine(monkeypatch)
    engine._apply_client_side_stops(
        {"BTC-USDT": _candle("BTC-USDT", low=59800.0, high=60050.0)},
        positions=[_position(direction=TradeDirection.SHORT, sl=60100.0)])
    assert closes == []
    assert events == []


def test_client_side_stop_observes_a_position_without_a_stop_once(
        monkeypatch):
    engine, closes, events = _stop_engine(monkeypatch)
    pos = _position(sl=None)
    engine._apply_client_side_stops(
        {"BTC-USDT": _candle("BTC-USDT", low=59000.0, high=61000.0)},
        positions=[pos])
    engine._apply_client_side_stops(
        {"BTC-USDT": _candle("BTC-USDT", low=59000.0, high=61000.0)},
        positions=[pos])
    assert closes == []
    assert len(events) == 1
    assert events[0]["kind"] == "observation"
    assert events[0]["detail"] == {"configured": False}


def test_client_side_stop_skips_closed_and_foreign_positions(monkeypatch):
    engine, closes, events = _stop_engine(monkeypatch)
    engine._apply_client_side_stops(
        {"BTC-USDT": _candle("BTC-USDT", low=59000.0, high=61000.0)},
        positions=[_position(position_id="closed",
                             status=PositionStatus.CLOSED),
                   _position(position_id="foreign", venue="binance")])
    assert closes == []
    assert events == []


def test_client_side_stop_records_a_failed_close_and_does_not_raise(
        monkeypatch):
    engine, closes, events = _stop_engine(monkeypatch)
    engine._executor.close_position = lambda pid: (_ for _ in ()).throw(
        RuntimeError("venue down"))
    engine._apply_client_side_stops(
        {"BTC-USDT": _candle("BTC-USDT", low=59800.0, high=60100.0)},
        positions=[_position()])
    assert closes == []
    assert events[1]["kind"] == "fire"
    assert events[1]["detail"]["outcome"] == "failed"


def test_client_side_stop_never_runs_in_paper(monkeypatch):
    engine, closes, events = _stop_engine(monkeypatch, paper=True)
    engine._apply_client_side_stops(
        {"BTC-USDT": _candle("BTC-USDT", low=59800.0, high=60100.0)},
        positions=[_position()])
    assert closes == []
    assert events == []


def test_paper_cycle_never_calls_the_client_side_stop(monkeypatch):
    _paper_settings(monkeypatch)
    from core.market_plane import MarketPlane
    from core.state import state as core_state

    feed = _FakeVenue()
    plane = MarketPlane(min_pull_interval=0.0)
    engine = CexLiveEngine(symbols=["BTCUSDT"], paper=True, plane=plane,
                           poll_seconds=0.0)
    engine._venue = feed
    calls = []
    engine._apply_client_side_stops = lambda latest, positions=None: calls.append(1)
    monkeypatch.setattr(core_state, "get_account",
                        lambda: SimpleNamespace(login=0))
    monkeypatch.setattr(core_state, "set_account", lambda account: None)
    try:
        assert engine.cycle() == 1
        assert calls == []
    finally:
        plane.reset()


# ---------------------------------------------------------------------------
# (i) gateway refresh through the bound factory
# ---------------------------------------------------------------------------

def test_gateway_refresh_rebuilds_through_the_bound_factory(monkeypatch):
    _paper_settings(monkeypatch)
    first = _FakeVenue()
    second = _FakeVenue(mode="testnet")
    gateway = CexGateway(venue=first, account_id="test-cex",
                         venue_factory=lambda: second)
    gateway.refresh()
    assert gateway._venue is second


def test_gateway_refresh_keeps_the_old_venue_when_the_factory_fails(
        monkeypatch):
    _paper_settings(monkeypatch)
    first = _FakeVenue()

    def _boom():
        raise RuntimeError("vault down")

    gateway = CexGateway(venue=first, account_id="test-cex",
                         venue_factory=_boom)
    gateway.refresh()
    assert gateway._venue is first


# ---------------------------------------------------------------------------
# (j) an explicit empty symbol list means idle
# ---------------------------------------------------------------------------

def test_explicit_empty_symbols_stay_idle(monkeypatch):
    _paper_settings(monkeypatch)
    monkeypatch.setenv("CEX_SYMBOLS", "ETHUSDT")
    engine = CexLiveEngine(symbols=[], paper=True)
    assert engine.status()["symbols"] == []
    assert engine.status()["bound"] is False
