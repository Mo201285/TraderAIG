"""CEX evaluator tests (integration-design §8.6, joint م10).

Covers the CEX venue adapter and the step-10 chain run on it:
exchange discovery (OKX instruments/fees via the m8 venue
factory shape), OKX-bars-only evaluation (no Twelve Data / cloud
fallback anywhere), the long-only spot rule, the SL floor on the
live book, step-9 measure-mode sizing, the step-8 check on a
24/7 session, commission net-EV with unknown fees as an unknown,
the live-consent gate, and the alert event + sink. The exchange
is always a fake: no network, no credentials, no engine. The
real signal path (genome + runner) is exercised through
RepoSignalBackend.build_variant with a real generated BTCUSDT
variant; fresh_signal is faked wherever a signal is needed, so
these tests do not depend on fabricated bars triggering the real
strategy -- the same split the FundedNext evaluator tests use.
"""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from execution.cex.venues import OKXVenue  # noqa: E402
from operations.account_profile import AccountProfile  # noqa: E402
from operations.cex_evaluator import (  # noqa: E402
    build_cex_account,
    main,
    run_cex_evaluation,
)
from operations.evaluator_chain import (  # noqa: E402
    ChainError,
    ChainReasonCode,
    CexVenueAdapter,
    RepoSignalBackend,
    SpotLongOnlySignalBackend,
    run_chain,
)
from operations.manual_pretrade_check import _check_session  # noqa: E402
from operations.position_sizing import compute_size  # noqa: E402

NOW_S = 1796670000  # a UTC minute boundary (divisible by 60)
SID = "btcusdt:ict_liquidity_sweep_reversal:v1"
VARIANT_HASH = "cex-test-variant-hash-001"
BTC_PRICE = 90000.0
THIN_MARGIN = ("thin_margin: first in the revocation queue if live "
               "fills show costs above the spread snapshot")


class FakeOKXVenue:
    """Minimal OKX venue stand-in: public history candles, a
    public ticker, balances, and a fee tier. Bars are constant
    (no pattern can fire on them), ending at the forming bar."""

    def __init__(self, mode="paper", live_armed=False,
                 instruments=None, bar_count=300, bar_shift_s=0,
                 ticker=None, balances=None, fees=None):
        self.mode = mode
        self.live_armed = live_armed
        self._instruments = instruments if instruments is not None else [
            {"instId": "BTC-USDT", "baseCcy": "BTC",
             "quoteCcy": "USDT", "minSz": "0.00001",
             "tickSz": "0.1", "lotSz": "0.00001"},
            {"instId": "ETH-USDT", "baseCcy": "ETH",
             "quoteCcy": "USDT", "minSz": "0.0001",
             "tickSz": "0.01", "lotSz": "0.0001"},
        ]
        self._bar_count = bar_count
        self._bar_shift_s = bar_shift_s
        self._ticker = ticker
        self._balances = balances
        self._fees = fees
        self.fetch_instruments_calls = []
        self.fetch_history_calls = []
        self.fetch_ticker_calls = []
        self.fetch_balances_calls = []
        self.fetch_trade_fee_calls = []

    def fetch_instruments(self):
        self.fetch_instruments_calls.append(1)
        return [dict(row) for row in self._instruments]

    def fetch_history_candles(self, symbol, timeframe="M1",
                              count=300):
        self.fetch_history_calls.append((symbol, timeframe, count))
        rows = []
        for i in range(min(count, self._bar_count)):
            ts = NOW_S - self._bar_shift_s - (count - 1 - i) * 60
            rows.append(SimpleNamespace(
                time=ts, open=BTC_PRICE, high=BTC_PRICE,
                low=BTC_PRICE, close=BTC_PRICE, tick_volume=10,
                volume=0.0))
        return rows

    def fetch_ticker(self, symbol):
        self.fetch_ticker_calls.append(symbol)
        if self._ticker is not None:
            return dict(self._ticker)
        return {"ok": True, "symbol": symbol,
                "bid": BTC_PRICE - 1.0, "ask": BTC_PRICE + 1.0}

    def fetch_balances(self):
        self.fetch_balances_calls.append(1)
        if self._balances is not None:
            return dict(self._balances)
        return {"ok": True, "balances": {
            "USDT": {"free": 100000.0, "locked": 0.0}}}

    def fetch_trade_fee(self, symbol):
        self.fetch_trade_fee_calls.append(symbol)
        if self._fees is not None:
            return dict(self._fees)
        return {"ok": True, "symbol": symbol,
                "maker": 0.0006, "taker": 0.0008}


class FakeSignal:
    """Fabricated signal backend: the variant is a namespace, the
    observation fires on the last completed bar."""

    def __init__(self, signal=True, sl_dist=1000.0,
                 entry_price=BTC_PRICE, direction="long"):
        self.signal = signal
        self.sl_dist = sl_dist
        self.entry_price = entry_price
        self.direction = direction

    def build_variant(self, entry, definitions):
        snap = (definitions.get("strategies") or {}).get(
            entry["strategy_id"])
        if snap is None:
            return None, (f"no definition snapshot for "
                          f"{entry['strategy_id']}")
        if snap.get("variant_hash") != VARIANT_HASH:
            return None, (f"variant_hash drift for "
                          f"{entry['strategy_id']}: regenerated "
                          f"{VARIANT_HASH} != recorded "
                          f"{snap['variant_hash']}")
        return SimpleNamespace(
            strategy_id=entry["strategy_id"],
            asset=entry["asset"].upper(),
            variant_hash=VARIANT_HASH), None

    def fresh_signal(self, variant, candles):
        if not self.signal:
            return None, "no signal on the last completed bar"
        return SimpleNamespace(
            direction=self.direction,
            entry_price=self.entry_price,
            sl_dist=self.sl_dist,
            entry_time=candles[-1].time), None


def _entry(sid=SID, asset="BTCUSDT",
           family="ict_liquidity_sweep_reversal", status="active",
           ev_r=0.489, venue="cex"):
    return {
        "strategy_id": sid, "asset": asset, "family": family,
        "venue": venue, "status": status,
        "cleared_at": "2026-12-09T11:38:00Z",
        "cleared_by": "user",
        "decision": "cleared_with_conditions",
        "condition": THIN_MARGIN,
        "evidence": {
            "ev_r": ev_r, "pf": 2.392, "trades": 37,
            "oos_ev": 1.1401, "walkforward": "4/4",
            "survival": 0.977, "gates_passed": 7,
            "sensitivity": {"ev_r": 0.0345, "pf": 1.0661},
            "verdicts_file": "retest_cex_dec9.json",
            "window_utc": "2026-12-01/2026-12-09",
        },
    }


def _cleared_doc(entries, account="test-cex", venue="cex",
                 broker="okx", server=None):
    doc = {"account": account, "venue": venue, "cleared": entries}
    if broker is not None:
        doc["broker"] = broker
    if server is not None:
        doc["server"] = server
    return doc


def _definitions():
    return {"strategies": {
        SID: {"variant_hash": VARIANT_HASH,
              "instrument_type": "crypto"}}}


def _write(tmp_path, name, data):
    path = tmp_path / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _profile(tmp_path, cleared_path, execution_mode="advisory",
             profile_mode="paper", credentials_ref=None):
    return AccountProfile(
        name="test-cex", venue="cex", server=None, login=None,
        symbols_offered=None, execution_mode=execution_mode,
        limits_provider=None,
        limits_owner={"per_trade_pct": 1.0, "daily_pct": 3.0,
                      "trailing_dd_pct": 10.0},
        sizing_base={"basis": "equity", "risk_per_trade_pct": 1.0,
                     "nominal_cap_pct": 6.0},
        cleared_file=str(cleared_path),
        session={"mode": "24/7"}, competition_id=None,
        exchange="okx", mode=profile_mode,
        credentials_ref=credentials_ref, market_type="spot",
        symbols=None, fees=None, contract=None)


def _adapter(venue=None, profile=None, signal=None,
             paper_equity=100000.0, binding=None):
    return CexVenueAdapter(
        venue=venue or FakeOKXVenue(),
        profile=profile,
        signal=signal if signal is not None else FakeSignal(),
        paper_equity=paper_equity, binding=binding)


def _setup(tmp_path, entries=None, *, execution_mode="advisory",
           profile_mode="paper", credentials_ref=None,
           venue=None, signal=None, risk_state=None,
           paper_equity=100000.0):
    cleared = _write(
        tmp_path, "cleared.json",
        _cleared_doc(entries if entries is not None else [_entry()]))
    profile = _profile(tmp_path, cleared,
                       execution_mode=execution_mode,
                       profile_mode=profile_mode,
                       credentials_ref=credentials_ref)
    venue = venue or FakeOKXVenue(mode=profile_mode)
    adapter = _adapter(venue=venue, profile=profile, signal=signal,
                       paper_equity=paper_equity)
    account = build_cex_account(profile, paper_equity=paper_equity)
    return SimpleNamespace(
        cleared=cleared, profile=profile, venue=venue,
        adapter=adapter, account=account,
        definitions=_definitions(), risk_state=risk_state)


def _run(tmp_path, entries=None, **kwargs):
    setup = _setup(tmp_path, entries, **kwargs)
    return run_chain(
        profile=setup.profile, adapter=setup.adapter,
        account=setup.account, definitions=setup.definitions,
        cleared_path=setup.cleared, risk_state=setup.risk_state,
        now=NOW_S, record=False,
        source="evaluator-chain:cex"), setup


# ---------------------------------------------------------------------------
# (a) the adapter: discovery, bars, spread, balances, fees
# ---------------------------------------------------------------------------

def test_adapter_venue_is_cex():
    assert CexVenueAdapter.venue == "cex"


def test_discover_offered_maps_table_and_normalizes_spec():
    adapter = _adapter()
    offered = adapter.discover_offered()
    assert set(offered) == {"BTCUSDT", "ETHUSDT"}
    spec = offered["BTCUSDT"]
    assert spec["instId"] == "BTC-USDT"
    assert spec["volumeMin"] == 0.00001
    assert spec["volumeStep"] == 0.00001
    assert spec["volumeMax"] is None
    assert spec["contractSize"] == 1.0
    assert spec["tick"] == 0.1
    assert spec["base_ccy"] == "BTC"
    assert spec["quote_ccy"] == "USDT"


def test_discover_offered_skips_non_usdt_quote():
    venue = FakeOKXVenue(instruments=[
        {"instId": "BTC-USDT", "baseCcy": "BTC",
         "quoteCcy": "USDC", "minSz": "0.00001",
         "tickSz": "0.1", "lotSz": "0.00001"}])
    adapter = _adapter(venue=venue)
    assert adapter.discover_offered() == {}
    assert any("USDC" in note for note in adapter._discovery_notes)


def test_discover_offered_skips_unparsable_spec():
    venue = FakeOKXVenue(instruments=[
        {"instId": "BTC-USDT", "baseCcy": "BTC",
         "quoteCcy": "USDT", "minSz": None,
         "tickSz": "0.1", "lotSz": "0.00001"}])
    adapter = _adapter(venue=venue)
    assert adapter.discover_offered() == {}
    assert any("unparsable" in note
               for note in adapter._discovery_notes)


def test_discover_offered_empty_raises():
    adapter = _adapter(venue=FakeOKXVenue(instruments=[]))
    with pytest.raises(ChainError) as excinfo:
        adapter.discover_offered()
    assert excinfo.value.code == (
        ChainReasonCode.SYMBOLS_UNDISCOVERED.value)


def test_fetch_bars_converts_and_drops_forming():
    adapter = _adapter()
    bars, offset = adapter.fetch_bars("BTCUSDT", now_s=NOW_S)
    assert offset == 0  # OKX times are real UTC: no MT5 offset
    # 300 rows, the 60s forming margin (step 2, m10 fork)
    # drops the forming bar only.
    assert len(bars) == 299
    assert bars[0].time < bars[-1].time
    assert bars[-1].time == NOW_S - 60
    assert bars[-1].close == BTC_PRICE


def test_fetch_bars_too_few():
    adapter = _adapter(venue=FakeOKXVenue(bar_count=10))
    with pytest.raises(ChainError) as excinfo:
        adapter.fetch_bars("BTCUSDT", now_s=NOW_S)
    assert excinfo.value.code == ChainReasonCode.BARS_TOO_FEW.value


def test_fetch_bars_empty_raises():
    adapter = _adapter(venue=FakeOKXVenue(bar_count=0))
    with pytest.raises(ChainError) as excinfo:
        adapter.fetch_bars("BTCUSDT", now_s=NOW_S)
    assert excinfo.value.code == (
        ChainReasonCode.BARS_UNAVAILABLE.value)


def test_fetch_bars_stale_raises():
    adapter = _adapter(venue=FakeOKXVenue(bar_shift_s=1500))
    with pytest.raises(ChainError) as excinfo:
        adapter.fetch_bars("BTCUSDT", now_s=NOW_S)
    assert excinfo.value.code == ChainReasonCode.BARS_STALE.value


def test_spread_snapshot_ok():
    adapter = _adapter()
    snap = adapter.spread_snapshot("BTCUSDT")
    assert snap["bid"] == BTC_PRICE - 1.0
    assert snap["ask"] == BTC_PRICE + 1.0
    assert snap["spread"] == 2.0
    assert snap["tick"] == 0.1
    assert snap["spec"]["instId"] == "BTC-USDT"


def test_spread_snapshot_bad_ticker_raises():
    venue = FakeOKXVenue(ticker={"ok": False, "error": "no data",
                                 "symbol": "BTC-USDT"})
    adapter = _adapter(venue=venue)
    with pytest.raises(ChainError) as excinfo:
        adapter.spread_snapshot("BTCUSDT")
    assert excinfo.value.code == ChainReasonCode.FEED_UNKNOWN.value


def test_spread_snapshot_crossed_book_raises():
    venue = FakeOKXVenue(ticker={"ok": True, "symbol": "BTC-USDT",
                                 "bid": BTC_PRICE + 1.0,
                                 "ask": BTC_PRICE - 1.0})
    adapter = _adapter(venue=venue)
    with pytest.raises(ChainError) as excinfo:
        adapter.spread_snapshot("BTCUSDT")
    assert excinfo.value.code == ChainReasonCode.FEED_UNKNOWN.value


def test_usd_per_lot_usdt_is_one():
    adapter = _adapter()
    value, problem = adapter.usd_per_lot(
        "BTCUSDT", {"quote_ccy": "USDT"})
    assert value == 1.0
    assert problem is None


def test_usd_per_lot_non_usdt_unknown():
    adapter = _adapter()
    value, problem = adapter.usd_per_lot(
        "BTCUSDT", {"quote_ccy": "USDC"})
    assert value is None
    assert "USDC" in (problem or "")


def test_live_context_testnet_equity_and_open():
    venue = FakeOKXVenue(mode="testnet", balances={
        "ok": True,
        "balances": {
            "USDT": {"free": 100000.0, "locked": 0.0},
            "BTC": {"free": 0.5, "locked": 0.0},
        },
    })
    adapter = _adapter(venue=venue)
    adapter.discover_offered()
    ctx = adapter.live_context()
    # USDT 100,000 + 0.5 BTC marked at the ticker mid (90,000).
    assert ctx.equity == pytest.approx(145000.0)
    assert ctx.open_symbols == ("BTCUSDT",)
    assert ctx.open_count == 1


def test_live_context_marks_base_holdings():
    venue = FakeOKXVenue(mode="testnet", balances={
        "ok": True,
        "balances": {
            "USDT": {"free": 100000.0, "locked": 0.0},
            "ETH": {"free": 2.0, "locked": 0.0},
        },
    })
    adapter = _adapter(venue=venue)
    adapter.discover_offered()
    ctx = adapter.live_context()
    # USDT 100,000 + 2.0 ETH marked at the ticker mid (90,000 in
    # the fake -- the point is the marking, not the price).
    assert ctx.equity == pytest.approx(280000.0)


def test_live_context_unvalued_currency_equity_unknown():
    venue = FakeOKXVenue(mode="testnet", balances={
        "ok": True,
        "balances": {
            "USDT": {"free": 100000.0, "locked": 0.0},
            "SOL": {"free": 5.0, "locked": 0.0},
        },
    })
    adapter = _adapter(venue=venue)
    adapter.discover_offered()
    ctx = adapter.live_context()
    assert ctx.equity is None
    assert any("cannot value SOL" in note for note in ctx.notes)


def _okb_venue(ticker):
    """OKX-shaped venue listing OKB-USDT beside the cleared pair.

    OKB is the venue's own token sitting in the demo balance
    (2026-12-22 audit): it is not in the CEX strategy vocabulary,
    so discovery never offers it -- but equity still has to value
    the holding or every risk line refuses as unknown.
    """
    return FakeOKXVenue(
        mode="testnet",
        instruments=[
            {"instId": "BTC-USDT", "baseCcy": "BTC",
             "quoteCcy": "USDT", "minSz": "0.00001",
             "tickSz": "0.1", "lotSz": "0.00001"},
            {"instId": "ETH-USDT", "baseCcy": "ETH",
             "quoteCcy": "USDT", "minSz": "0.0001",
             "tickSz": "0.01", "lotSz": "0.0001"},
            {"instId": "OKB-USDT", "baseCcy": "OKB",
             "quoteCcy": "USDT", "minSz": "0.001",
             "tickSz": "0.01", "lotSz": "0.001"},
        ],
        ticker=ticker,
        balances={
            "ok": True,
            "balances": {
                "USDT": {"free": 1000.0, "locked": 0.0},
                "OKB": {"free": 2.0, "locked": 0.0},
            },
        })


def test_live_context_values_okb_at_live_ticker():
    venue = _okb_venue({"ok": True, "symbol": "OKB-USDT",
                        "bid": 49.0, "ask": 51.0})
    adapter = _adapter(venue=venue)
    offered = adapter.discover_offered()
    # Valuation must not widen the offered/cleared vocabulary.
    assert "OKBUSDT" not in offered
    assert set(offered) == {"BTCUSDT", "ETHUSDT"}
    ctx = adapter.live_context()
    # USDT 1,000 + 2.0 OKB marked at the OKB-USDT mid (50.0).
    assert ctx.equity == pytest.approx(1100.0)
    assert "OKB-USDT" in venue.fetch_ticker_calls
    # An OKB holding is equity, not an open strategy position.
    assert ctx.open_symbols == ()
    assert ctx.open_count == 0
    assert any("OKB" in note and "valuation only" in note
               for note in ctx.notes)


def test_live_context_okb_ticker_unreadable_equity_unknown():
    """If OKB cannot be priced, equity is a named unknown -- the
    holding is never silently valued at zero (which would report
    the USDT leg alone as if it were the whole equity)."""
    venue = _okb_venue({"ok": False, "error": "ticker unavailable"})
    adapter = _adapter(venue=venue)
    adapter.discover_offered()
    ctx = adapter.live_context()
    assert ctx.equity is None
    assert any("cannot value OKB" in note for note in ctx.notes)


def test_live_context_okb_crossed_book_equity_unknown():
    venue = _okb_venue({"ok": True, "symbol": "OKB-USDT",
                        "bid": 51.0, "ask": 49.0})
    adapter = _adapter(venue=venue)
    adapter.discover_offered()
    ctx = adapter.live_context()
    assert ctx.equity is None
    assert any("cannot value OKB" in note for note in ctx.notes)


def test_live_context_balances_unreadable():
    adapter = _adapter(venue=FakeOKXVenue(
        mode="testnet",
        balances={"ok": False, "error": "auth failed"}))
    adapter.discover_offered()
    ctx = adapter.live_context()
    assert ctx.equity is None
    assert any("unreadable" in note for note in ctx.notes)


def test_live_context_paper_seed():
    adapter = _adapter(venue=FakeOKXVenue(mode="paper"),
                       paper_equity=50000.0)
    ctx = adapter.live_context()
    assert ctx.equity == 50000.0
    assert ctx.open_symbols == ()
    assert any("paper_equity seed" in note for note in ctx.notes)


def test_live_context_paper_without_seed_raises():
    adapter = _adapter(venue=FakeOKXVenue(mode="paper"),
                       paper_equity=None)
    with pytest.raises(ChainError) as excinfo:
        adapter.live_context()
    assert excinfo.value.code == (
        ChainReasonCode.TERMINAL_UNAVAILABLE.value)


def test_connect_no_venue_no_factory_raises():
    adapter = CexVenueAdapter(signal=FakeSignal())
    with pytest.raises(ChainError) as excinfo:
        adapter.connect({"login": "test-cex"})
    assert excinfo.value.code == (
        ChainReasonCode.TRANSPORT_UNAVAILABLE.value)


def test_connect_live_without_consent_raises(tmp_path):
    cleared = _write(tmp_path, "cleared.json",
                     _cleared_doc([_entry()]))
    profile = _profile(tmp_path, cleared, profile_mode="live",
                       credentials_ref="cex.okx")
    adapter = _adapter(
        venue=FakeOKXVenue(mode="live", live_armed=False),
        profile=profile)
    with pytest.raises(ChainError) as excinfo:
        adapter.connect({"login": "test-cex"})
    assert excinfo.value.code == (
        ChainReasonCode.CEX_LIVE_CONSENT_REQUIRED.value)


def test_connect_live_armed_passes(tmp_path):
    cleared = _write(tmp_path, "cleared.json",
                     _cleared_doc([_entry()]))
    profile = _profile(tmp_path, cleared, profile_mode="live",
                       credentials_ref="cex.okx")
    adapter = _adapter(
        venue=FakeOKXVenue(mode="live", live_armed=True),
        profile=profile)
    info = adapter.connect({"login": "test-cex"})
    assert info["login"] == "test-cex"


def test_commission_for_taker_math():
    adapter = _adapter()
    assert adapter.commission_for("BTCUSDT", "crypto", 1.0,
                                  BTC_PRICE) == pytest.approx(144.0)


def test_commission_for_unknown_fee_returns_none():
    venue = FakeOKXVenue(
        fees={"ok": False, "error": "no tier", "symbol": "BTC-USDT"})
    adapter = _adapter(venue=venue)
    assert adapter.commission_for("BTCUSDT", "crypto", 1.0,
                                  BTC_PRICE) is None


def test_commission_for_binding_fees_used_without_venue_call():
    def _boom(symbol):
        raise AssertionError("venue fee read must not happen")

    venue = FakeOKXVenue()
    venue.fetch_trade_fee = _boom
    binding = SimpleNamespace(
        fees={"BTC-USDT": {"maker": 0.0006, "taker": 0.0005}})
    adapter = _adapter(venue=venue, binding=binding)
    assert adapter.commission_for("BTCUSDT", "crypto", 1.0,
                                  BTC_PRICE) == pytest.approx(90.0)
    assert venue.fetch_trade_fee_calls == []


def test_commission_for_zero_taker_is_zero():
    venue = FakeOKXVenue(
        fees={"ok": True, "symbol": "BTC-USDT",
              "maker": 0.0, "taker": 0.0})
    adapter = _adapter(venue=venue)
    assert adapter.commission_for("BTCUSDT", "crypto", 1.0,
                                  BTC_PRICE) == 0.0


def test_instrument_type_defaults_crypto():
    adapter = _adapter()
    assert adapter.instrument_type(SID, {"strategies": {}}) == "crypto"
    assert adapter.instrument_type(
        SID, {"strategies": {SID: {"instrument_type": "crypto"}}}
    ) == "crypto"


def test_spot_long_only_blocks_short():
    backend = SpotLongOnlySignalBackend(FakeSignal(direction="short"))
    obs, problem = backend.fresh_signal(
        SimpleNamespace(), [_bar_row(NOW_S - 60)])
    assert obs is None
    assert "no short side" in (problem or "")


def test_spot_long_only_passes_long():
    backend = SpotLongOnlySignalBackend(FakeSignal(direction="long"))
    obs, problem = backend.fresh_signal(
        SimpleNamespace(), [_bar_row(NOW_S - 60)])
    assert problem is None
    assert obs.direction == "long"


def _bar_row(ts):
    return SimpleNamespace(time=ts, open=BTC_PRICE, high=BTC_PRICE,
                           low=BTC_PRICE, close=BTC_PRICE,
                           volume=0.0, tick_volume=10)


def test_repo_backend_builds_real_btcusdt_variant():
    from research.strategy_lab.contracts import StrategyFamily
    from research.strategy_lab.genome import generate_variants

    variants = generate_variants(
        StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL, "BTCUSDT")
    assert len(variants) >= 1
    variant = variants[0]
    entry = {"strategy_id": variant.strategy_id,
             "asset": "btcusdt",
             "family": "ict_liquidity_sweep_reversal"}
    definitions = {"strategies": {
        variant.strategy_id: {"variant_hash": variant.variant_hash}}}
    built, problem = RepoSignalBackend().build_variant(
        entry, definitions)
    assert problem is None
    assert built.variant_hash == variant.variant_hash


# ---------------------------------------------------------------------------
# (b) the chain on CEX: the happy path and every fail-closed refusal
# ---------------------------------------------------------------------------

def test_chain_happy_path_recommendation_numbers(tmp_path):
    """equity 100k, entry 90,000, SL 1,000 away, 1.0 lot, risk
    1,000, taker 0.0008 -> commission 144, gross EV 0.489R = 489,
    net EV 345."""
    result, _ = _run(tmp_path)
    assert result.mode == "advisory"
    assert result.global_refusal is None
    assert result.cleared_seen == 1
    assert len(result.recommendations) == 1
    rec = result.recommendations[0]
    assert rec.symbol == "BTCUSDT"
    assert rec.direction == "long"
    assert rec.entry == pytest.approx(BTC_PRICE)
    assert rec.stop_loss == pytest.approx(BTC_PRICE - 1000.0)
    assert rec.sl_distance == pytest.approx(1000.0)
    assert rec.take_profit_1 == pytest.approx(BTC_PRICE + 1000.0)
    assert rec.take_profit_2 == pytest.approx(BTC_PRICE + 2000.0)
    assert rec.lots == pytest.approx(1.0)
    assert rec.risk_usd == pytest.approx(1000.0)
    assert rec.commission_usd == pytest.approx(144.0)
    assert rec.net_ev_usd == pytest.approx(345.0)
    assert rec.alert_id == rec.key
    assert rec.bar_window_ref["venue"] == "cex"
    assert rec.bar_window_ref["bars"] == 299
    assert rec.source == "evaluator-chain:cex"
    assert rec.account == "test-cex"
    assert rec.venue == "cex"
    row = result.evaluated[0]
    assert row["signal"] is True
    assert row["recommendation"] is not None
    assert row["refusal_code"] is None
    assert len(result.alert_events) == 1
    assert result.alert_events[0]["symbol"] == "BTCUSDT"


def test_chain_empty_cleared_file_completes_with_nothing(tmp_path):
    result, setup = _run(tmp_path, [])
    assert result.mode == "advisory"
    assert result.recommendations == []
    assert result.cleared_seen == 0
    assert result.global_refusal is None
    assert setup.venue.fetch_instruments_calls == []
    assert setup.venue.fetch_history_calls == []


def test_chain_cleared_file_re_read_at_run_time(tmp_path):
    setup = _setup(tmp_path)
    first = run_chain(
        profile=setup.profile, adapter=setup.adapter,
        account=setup.account, definitions=setup.definitions,
        cleared_path=setup.cleared, now=NOW_S, record=False)
    assert len(first.recommendations) == 1
    _write(tmp_path, "cleared.json", _cleared_doc([]))
    second = run_chain(
        profile=setup.profile, adapter=setup.adapter,
        account=setup.account, definitions=setup.definitions,
        cleared_path=setup.cleared, now=NOW_S, record=False)
    assert second.recommendations == []
    assert second.cleared_seen == 0


def test_chain_auto_mode_never_touches_exchange(tmp_path):
    result, setup = _run(tmp_path, execution_mode="auto")
    assert result.mode == "auto"
    assert result.recommendations == []
    assert result.cleared_seen == 1
    assert setup.venue.fetch_instruments_calls == []
    assert setup.venue.fetch_history_calls == []


def test_chain_fees_unknown_refuses_with_fees_unknown(tmp_path):
    venue = FakeOKXVenue(
        fees={"ok": False, "error": "no tier", "symbol": "BTC-USDT"})
    result, _ = _run(tmp_path, venue=venue)
    assert result.recommendations == []
    row = result.evaluated[0]
    assert row["refusal_code"] == (
        ChainReasonCode.FEES_UNKNOWN.value)
    assert "fees unknown" in row["refusal_reason"]
    assert "net EV" in row["refusal_reason"]


def _real_okx_venue(fee_row):
    """A real OKXVenue (testnet) for the fee read, with the
    instrument/bar/ticker/balance reads stubbed from the fake.
    Only ``fetch_trade_fee`` runs for real, over a stubbed
    transport returning ``fee_row`` -- explicit dummy keys, no
    vault read, no network."""
    fake = FakeOKXVenue(mode="testnet")
    venue = OKXVenue(mode="testnet", api_key="k", api_secret="s",
                     passphrase="p")
    venue.fetch_instruments = fake.fetch_instruments
    venue.fetch_history_candles = fake.fetch_history_candles
    venue.fetch_ticker = fake.fetch_ticker
    venue.fetch_balances = fake.fetch_balances
    venue._request = lambda *a, **kw: {"code": "0", "data": [fee_row]}
    return venue


def test_chain_okx_negative_fee_sign_net_ev_numbers(tmp_path):
    """The 2026-12-12 live OKX tier (maker -0.0008, taker -0.001,
    negative = charged) through the real adapter: taker magnitude
    0.10% on 1.0 lot at 90,000 -> round-trip commission
    2 x 0.001 x 1.0 x 90,000 = 180; gross EV 0.489R x 1,000 risk
    = 489; net EV 309. Before the fix this refused FEES_UNKNOWN."""
    venue = _real_okx_venue(
        {"instId": "BTC-USDT", "maker": "-0.0008", "taker": "-0.001"})
    result, _ = _run(tmp_path, venue=venue)
    assert result.global_refusal is None
    assert len(result.recommendations) == 1
    rec = result.recommendations[0]
    assert rec.lots == pytest.approx(1.0)
    assert rec.risk_usd == pytest.approx(1000.0)
    assert rec.commission_usd == pytest.approx(180.0)
    assert rec.net_ev_usd == pytest.approx(309.0)


def test_chain_okx_missing_fee_still_refuses_fees_unknown(tmp_path):
    """A fee row with no taker is unknown, not zero: the chain
    still refuses FEES_UNKNOWN (fail-closed preserved)."""
    venue = _real_okx_venue(
        {"instId": "BTC-USDT", "maker": "-0.0008"})
    result, _ = _run(tmp_path, venue=venue)
    assert result.recommendations == []
    row = result.evaluated[0]
    assert row["refusal_code"] == (
        ChainReasonCode.FEES_UNKNOWN.value)


def test_chain_negative_fee_outside_okx_boundary_still_refuses(
        tmp_path):
    """Sign interpretation lives only at the OKX adapter boundary.
    A negative taker arriving from any other source (here a fake
    venue bypassing the adapter) is still unknown to the
    evaluator -- the fix is not a silent bypass downstream."""
    venue = FakeOKXVenue(
        fees={"ok": True, "symbol": "BTC-USDT",
              "maker": -0.0008, "taker": -0.001})
    result, _ = _run(tmp_path, venue=venue)
    assert result.recommendations == []
    row = result.evaluated[0]
    assert row["refusal_code"] == (
        ChainReasonCode.FEES_UNKNOWN.value)


def test_chain_live_without_consent_refuses(tmp_path):
    with pytest.raises(ChainError) as excinfo:
        _run(tmp_path, profile_mode="live",
             credentials_ref="cex.okx")
    assert excinfo.value.code == (
        ChainReasonCode.CEX_LIVE_CONSENT_REQUIRED.value)


def test_chain_live_armed_evaluates(tmp_path):
    venue = FakeOKXVenue(mode="live", live_armed=True)
    result, _ = _run(tmp_path, profile_mode="live",
                     credentials_ref="cex.okx", venue=venue)
    assert result.mode == "advisory"
    assert len(result.recommendations) == 1


def test_chain_trailing_breach_aborts_run(tmp_path):
    result, _ = _run(
        tmp_path, paper_equity=89000.0,
        risk_state={"day_start_equity": 89000.0,
                    "peak_equity": 100000.0})
    assert result.recommendations == []
    assert result.global_refusal_code == (
        ChainReasonCode.RISK_LINE_BREACH.value)
    assert "trailing" in (result.global_refusal or "")
    assert all(row["refusal_code"] == (
        ChainReasonCode.RISK_LINE_BREACH.value)
        for row in result.evaluated)


def test_chain_open_position_skips_symbol(tmp_path):
    venue = FakeOKXVenue(mode="testnet", balances={
        "ok": True,
        "balances": {
            "USDT": {"free": 10000.0, "locked": 0.0},
            "BTC": {"free": 1.0, "locked": 0.0},
        },
    })
    result, _ = _run(tmp_path, profile_mode="testnet",
                     credentials_ref="cex.okx.demo", venue=venue)
    assert result.recommendations == []
    row = result.evaluated[0]
    assert row["refusal_code"] == (
        ChainReasonCode.POSITION_OPEN_ON_SYMBOL.value)
    assert "already open" in row["refusal_reason"]


def test_chain_sl_below_floor_refuses(tmp_path):
    # Spread is 2.0, tick 0.1: the floor is max(4.0, 1.0) = 4.0.
    # An SL 1.0 away from entry is below the floor.
    result, _ = _run(tmp_path,
                     signal=FakeSignal(sl_dist=1.0))
    assert result.recommendations == []
    row = result.evaluated[0]
    assert row["refusal_code"] == (
        ChainReasonCode.SL_BELOW_FLOOR.value)
    assert "below the live floor" in row["refusal_reason"]


def test_chain_commission_kills_ev(tmp_path):
    # SL 10 away: the 1% target sizes 100 lots, commission
    # 100 x 144 = 14,400 swamps the 489 gross EV.
    result, _ = _run(tmp_path,
                     signal=FakeSignal(sl_dist=10.0))
    assert result.recommendations == []
    row = result.evaluated[0]
    assert row["refusal_code"] == (
        ChainReasonCode.COMMISSION_KILLS_EV.value)
    assert "net EV after commission" in row["refusal_reason"]


def test_chain_short_signal_refused_on_spot(tmp_path):
    signal = SpotLongOnlySignalBackend(
        FakeSignal(direction="short"))
    result, _ = _run(tmp_path, signal=signal)
    assert result.recommendations == []
    row = result.evaluated[0]
    assert row["refusal_code"] == ChainReasonCode.NO_SIGNAL.value
    assert "no short side" in row["refusal_reason"]


def test_chain_wrong_venue_entry_refuses_file(tmp_path):
    entry = _entry()
    entry["venue"] = "mt5"
    with pytest.raises(ChainError) as excinfo:
        _run(tmp_path, [entry])
    assert excinfo.value.code == (
        ChainReasonCode.CLEARED_FILE_INVALID.value)


def test_chain_stale_bars_abort_run(tmp_path):
    venue = FakeOKXVenue(bar_shift_s=1500)
    with pytest.raises(ChainError) as excinfo:
        _run(tmp_path, venue=venue)
    assert excinfo.value.code == ChainReasonCode.BARS_STALE.value


def test_chain_alert_sink_receives_event_and_bars(tmp_path):
    received = []

    def sink(event, bars):
        received.append((event, bars))

    setup = _setup(tmp_path)
    result = run_chain(
        profile=setup.profile, adapter=setup.adapter,
        account=setup.account, definitions=setup.definitions,
        cleared_path=setup.cleared, now=NOW_S, record=False,
        alert_sink=sink)
    assert len(received) == 1
    event, bars = received[0]
    assert event["symbol"] == "BTCUSDT"
    assert len(bars) == 299
    assert result.alert_events == [event]


def test_chain_nominal_cap_recorded_not_enforced(tmp_path):
    # The sizer records the 6% nominal cap (6,000 / 90,000 = 0.067
    # lots) and that the risk-sized 1.0 lot exceeds it -- and the
    # chain still issues the 1.0-lot recommendation: the cap is
    # recorded, never enforced (the step-9 governance fork).
    decision = compute_size(
        account_id="test-cex", symbol="BTCUSDT", strategy_id=SID,
        equity=100000.0, peak=100000.0,
        sl_distance_usd_per_lot=1000.0, price=BTC_PRICE,
        contract_size=1.0, volume_min=0.00001, volume_max=None,
        volume_step=0.00001, mode="measure")
    assert decision.ok is True
    assert decision.lots == pytest.approx(1.0)
    assert decision.risk_usd == pytest.approx(1000.0)
    assert decision.nominal_cap_lots == pytest.approx(
        6000.0 / 90000.0, abs=1e-3)  # the sizer rounds to 4dp
    assert decision.nominal_cap_exceeded is True
    result, _ = _run(tmp_path)
    assert result.recommendations[0].lots == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# (c) the step-8 check on a 24/7 session (the gap م10 found)
# ---------------------------------------------------------------------------

def test_check_session_24_7_always_open(tmp_path):
    cleared = _write(tmp_path, "cleared.json",
                     _cleared_doc([_entry()]))
    profile = _profile(tmp_path, cleared)
    assert _check_session(profile, NOW_S) == []


def test_check_session_24_7_with_window_is_malformed(tmp_path):
    profile = AccountProfile(
        name="test-cex", venue="cex", session={
            "mode": "24/7", "start": "2026-12-09T00:00:00Z",
            "end": "2026-12-10T00:00:00Z"})
    reasons = _check_session(profile, NOW_S)
    assert len(reasons) == 1
    assert reasons[0].code == "session_malformed"


# ---------------------------------------------------------------------------
# (d) the evaluator entry points: build_cex_account, run_cex_evaluation
# ---------------------------------------------------------------------------

def test_build_cex_account_maps_profile(tmp_path):
    cleared = _write(tmp_path, "cleared.json",
                     _cleared_doc([_entry()]))
    profile = _profile(tmp_path, cleared, profile_mode="testnet",
                       credentials_ref="cex.okx.demo")
    account = build_cex_account(profile)
    assert account["login"] == "test-cex"
    assert account["server"] is None
    assert account["broker"] == "okx"
    assert account["venue"] == "cex"
    assert account["exchange"] == "okx"
    assert account["mode"] == "testnet"


def test_run_cex_evaluation_rejects_non_cex_profile(tmp_path):
    from dataclasses import replace

    cleared = _write(tmp_path, "cleared.json",
                     _cleared_doc([_entry()]))
    profile = _profile(tmp_path, cleared)
    mt5_profile = replace(profile, venue="mt5")
    with pytest.raises(ChainError) as excinfo:
        run_cex_evaluation(
            profile=mt5_profile, cleared_path=cleared,
            definitions=_definitions(), now=NOW_S, record=False)
    assert excinfo.value.code == (
        ChainReasonCode.PROFILE_INVALID.value)


def test_run_cex_evaluation_lazy_bind_empty_cleared(tmp_path):
    """Empty cleared file: the run completes with no
    recommendation and the venue is never touched."""
    setup = _setup(tmp_path, [])
    venue = FakeOKXVenue()
    result = run_cex_evaluation(
        profile=setup.profile, cleared_path=setup.cleared,
        definitions=setup.definitions, now=NOW_S, record=False,
        venue=venue, signal=FakeSignal(),
        paper_equity=100000.0)
    assert result.mode == "advisory"
    assert result.recommendations == []
    assert venue.fetch_instruments_calls == []
    assert venue.fetch_history_calls == []


def test_run_cex_evaluation_happy_path(tmp_path):
    setup = _setup(tmp_path)
    result = run_cex_evaluation(
        profile=setup.profile, cleared_path=setup.cleared,
        definitions=setup.definitions, now=NOW_S, record=False,
        venue=setup.venue,
        signal=SpotLongOnlySignalBackend(FakeSignal()),
        paper_equity=100000.0)
    assert result.mode == "advisory"
    assert len(result.recommendations) == 1
    assert result.recommendations[0].net_ev_usd == pytest.approx(
        345.0)
    assert result.recorded is False


def test_run_cex_evaluation_load_cleared_missing_file(tmp_path):
    setup = _setup(tmp_path)
    with pytest.raises(ChainError) as excinfo:
        run_cex_evaluation(
            profile=setup.profile,
            cleared_path=tmp_path / "no-such-file.json",
            definitions=setup.definitions, now=NOW_S, record=False,
            venue=setup.venue, signal=FakeSignal(),
            paper_equity=100000.0)
    assert excinfo.value.code == (
        ChainReasonCode.CLEARED_FILE_MISSING.value)


# ---------------------------------------------------------------------------
# (e) CLI
# ---------------------------------------------------------------------------

def _cli_files(tmp_path):
    cleared = _write(tmp_path, "cleared.json",
                     _cleared_doc([_entry()]))
    definitions = _write(tmp_path, "definitions.json",
                         _definitions())
    registry = _write(tmp_path, "registry.json", {
        "version": 1, "profiles": {
            "test-cex": {
                "venue": "cex", "server": None, "login": None,
                "symbols_offered": None,
                "execution_mode": "advisory",
                "limits_provider": None,
                "limits_owner": {"per_trade_pct": 1.0,
                                 "daily_pct": 3.0,
                                 "trailing_dd_pct": 10.0},
                "sizing_base": {"basis": "equity",
                                "risk_per_trade_pct": 1.0,
                                "nominal_cap_pct": 6.0},
                "cleared_file": str(cleared),
                "session": {"mode": "24/7"},
                "competition_id": None,
                "exchange": "okx", "mode": "paper",
                "credentials_ref": None, "market_type": "spot",
                "symbols": None, "fees": None,
                "contract": None}}})
    return cleared, definitions, registry


def test_cli_happy_path_exits_0(tmp_path, monkeypatch):
    import operations.cex_evaluator as cex_evaluator_module

    cleared, definitions, registry = _cli_files(tmp_path)
    fake_adapter = CexVenueAdapter(
        venue=FakeOKXVenue(),
        signal=SpotLongOnlySignalBackend(FakeSignal()),
        paper_equity=100000.0)
    monkeypatch.setattr(
        cex_evaluator_module, "CexVenueAdapter",
        lambda **kwargs: fake_adapter)
    exit_code = main([
        "--profile", "test-cex",
        "--registry", str(registry),
        "--cleared-file", str(cleared),
        "--definitions", str(definitions),
        "--run-dir", str(tmp_path / "run"),
        "--paper-equity", "100000",
        "--now", str(NOW_S),
        "--no-record",
    ])
    assert exit_code == 0
    assert (tmp_path / "run" / "evaluator_state_test-cex.json"
            ).exists()


def test_cli_unknown_profile_exits_2(tmp_path):
    cleared, definitions, registry = _cli_files(tmp_path)
    exit_code = main([
        "--profile", "nope",
        "--registry", str(registry),
        "--cleared-file", str(cleared),
        "--definitions", str(definitions),
        "--no-record",
    ])
    assert exit_code == 2


def test_cli_missing_registry_exits_2(tmp_path):
    cleared, definitions, _ = _cli_files(tmp_path)
    exit_code = main([
        "--profile", "test-cex",
        "--registry", str(tmp_path / "nope.json"),
        "--cleared-file", str(cleared),
        "--definitions", str(definitions),
        "--no-record",
    ])
    assert exit_code == 2


def test_cli_missing_definitions_exits_2(tmp_path):
    cleared, _, registry = _cli_files(tmp_path)
    exit_code = main([
        "--profile", "test-cex",
        "--registry", str(registry),
        "--cleared-file", str(cleared),
        "--definitions", str(tmp_path / "nope.json"),
        "--no-record",
    ])
    assert exit_code == 2


def test_cli_missing_profile_arg_exits_2(tmp_path):
    _, _, registry = _cli_files(tmp_path)
    with pytest.raises(SystemExit) as excinfo:
        main(["--registry", str(registry)])
    assert excinfo.value.code == 2
