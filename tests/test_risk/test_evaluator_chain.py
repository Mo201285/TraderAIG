"""Evaluator chain tests (integration-design step 10, design §2/§3.3/§6).

Covers the chain contract only: the canonical recommendation
shape, the venue-scoped cleared-file check, the profile-derived
risk lines, the per-strategy gates in order (offered / open
position / variant hash / venue bars / fresh signal / SL floor /
step-9 sizing / commission net-EV / step-8 check), the alert
event seam, the run record, and both venue adapters behind
fakes. MetaTrader5 is never imported here: the MT5 adapter
takes a fake mt5 module, and the Match-Trader adapter takes
fake rest/mcp callables. The real signal path (genome +
runner) is exercised through RepoSignalBackend.build_variant
with the real recorded hash; fresh_signal is faked wherever a
signal is needed, so these tests do not depend on fabricated
bars triggering the real strategy -- the same split the
FundedNext evaluator tests use.
"""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.account_profile import AccountProfile  # noqa: E402
from operations.evaluator_chain import (  # noqa: E402
    ChainError,
    ChainReasonCode,
    MatchTraderVenueAdapter,
    Mt5VenueAdapter,
    Recommendation,
    RepoSignalBackend,
    VenueContext,
    build_alert_event,
    build_run_record,
    load_cleared,
    load_risk_state,
    measure_stamp_offset,
    next_h1_close_iso,
    record_run,
    risk_line_breach,
    run_chain,
    save_risk_state,
    validate_cleared,
)
from persistence.db import bind_test_session  # noqa: E402
from persistence.repositories import EvaluatorChainRepository  # noqa: E402

NOW_S = 1796670000  # a UTC minute boundary (divisible by 60)
OFFSET_S = 7200
SID = "audusd:ict_liquidity_sweep_reversal:v1"
VARIANT_HASH = "d664bef77ccce0e7"
THIN_MARGIN = ("thin_margin: first in the revocation queue if live "
               "fills show costs above the spread snapshot")


def _spec(point=0.00001, contract=100000, currency="USD",
          vol_min=0.01, vol_max=500.0, vol_step=0.01):
    return SimpleNamespace(
        volume_min=vol_min, volume_max=vol_max, volume_step=vol_step,
        point=point, trade_contract_size=contract,
        currency_profit=currency)


def _bar(ts, close=0.65942):
    return {"time": ts, "open": close, "high": close, "low": close,
            "close": close, "tick_volume": 10, "real_volume": 0}


def _to_void_rows(rows):
    """Convert bar dicts to numpy.void records, as the real terminal
    returns them."""
    import numpy as np

    dtype = [("time", "i8"), ("open", "f8"), ("high", "f8"),
             ("low", "f8"), ("close", "f8"), ("tick_volume", "i8"),
             ("real_volume", "i8"), ("spread", "i4")]
    arr = np.array([(r["time"], r["open"], r["high"], r["low"], r["close"],
                     r["tick_volume"], r["real_volume"], 1) for r in rows],
                   dtype=dtype)
    return list(arr)


class FakeMT5:
    """Minimal MetaTrader5 stand-in. Bars are server-stamped,
    constant (no pattern can fire on them), ending at the forming
    bar."""

    TIMEFRAME_M1 = 1

    def __init__(self, login="35609990", server="FundedNext-Server3",
                 offered=None, ticks=None, positions=None,
                 init_ok=True):
        self._login = login
        self._server = server
        self._offered = offered if offered is not None else {
            "AUDUSD": _spec(), "EURUSD": _spec()}
        self._ticks = ticks if ticks is not None else {
            s: SimpleNamespace(bid=0.65942, ask=0.65943)
            for s in self._offered}
        self._positions = positions or []
        self._init_ok = init_ok
        self.init_paths = []
        self.select_calls = []
        self.copy_calls = []
        # Cold-cache simulation: the first `stale_first_n` bar
        # fetches return a series shifted `stale_shift_s` seconds
        # back (a stale feed that a warmup revives); later fetches
        # are fresh.
        self.stale_first_n = 0
        self.stale_shift_s = 1500

    def initialize(self, path=None):
        self.init_paths.append(path)
        return self._init_ok

    def last_error(self):
        return (1, "Success")

    def account_info(self):
        return SimpleNamespace(login=self._login, server=self._server,
                               balance=100000.0, equity=100000.0)

    def symbols_get(self):
        return tuple(SimpleNamespace(name=name)
                     for name in sorted(self._offered))

    def symbol_info(self, symbol):
        return self._offered.get(symbol)

    def symbol_select(self, symbol, enable):
        self.select_calls.append((symbol, enable))
        return symbol in self._offered or symbol in self._ticks

    def symbol_info_tick(self, symbol):
        return self._ticks.get(symbol)

    def copy_rates_from_pos(self, symbol, timeframe, pos, count):
        self.copy_calls.append((symbol, timeframe, pos, count))
        shift = 0
        if len(self.copy_calls) <= self.stale_first_n:
            shift = self.stale_shift_s
        rows = [_bar(NOW_S + OFFSET_S - shift - (count - 1 - i) * 60)
                for i in range(count)]
        return _to_void_rows(rows)

    def positions_get(self, symbol=None):
        return list(self._positions)

    def shutdown(self):
        pass


class FakeSignal:
    """Fabricated signal backend: the variant is a namespace,
    the observation fires on the last completed bar."""

    def __init__(self, signal=True, sl_dist=0.002,
                 entry_price=0.65942, direction="long"):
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


def _entry(sid=SID, asset="AUDUSD",
           family="ict_liquidity_sweep_reversal", status="active",
           ev_r=0.489, venue="mt5"):
    return {
        "strategy_id": sid, "asset": asset, "family": family,
        "venue": venue, "status": status,
        "cleared_at": "2026-12-07T07:03:00Z",
        "cleared_by": "user",
        "decision": "cleared_with_conditions",
        "condition": THIN_MARGIN,
        "evidence": {
            "ev_r": ev_r, "pf": 2.392, "trades": 37,
            "oos_ev": 1.1401, "walkforward": "4/4",
            "survival": 0.977, "gates_passed": 7,
            "sensitivity": {"ev_r": 0.0345, "pf": 1.0661},
            "verdicts_file": "retest_fundednext_dec7.json",
            "window_utc": "2026-12-01/2026-12-07",
        },
    }


def _cleared_doc(entries, account="35609990", venue="mt5",
                 broker="FundedNext", server="FundedNext-Server3"):
    doc = {"account": account, "venue": venue, "cleared": entries}
    if broker is not None:
        doc["broker"] = broker
    if server is not None:
        doc["server"] = server
    return doc


def _definitions():
    return {"strategies": {
        SID: {"variant_hash": VARIANT_HASH,
              "instrument_type": "forex"}}}


def _account(login="35609990", server="FundedNext-Server3",
             broker="FundedNext", venue="mt5"):
    return {"login": login, "server": server, "broker": broker,
            "venue": venue,
            "terminal_path": "C:/projac/TraderAIG/mt5-dev/terminal64.exe",
            "baseline": 100000.0,
            "commission_per_lot": 3.0,
            "competition_max_lots": {"forex": 5.0, "other": 3.0},
            "max_open_positions": 5}


def _write(tmp_path, name, data):
    path = tmp_path / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _profile(tmp_path, cleared_path, mode="advisory",
             login="35609990", venue="mt5",
             server="FundedNext-Server3"):
    return AccountProfile(
        name="test-chain", venue=venue, server=server, login=login,
        symbols_offered=None, execution_mode=mode,
        limits_provider={"daily_pct": 5.0, "overall_pct": 10.0},
        limits_owner={"per_trade_pct": 1.0, "daily_pct": 3.0,
                      "trailing_dd_pct": 10.0},
        sizing_base={"basis": "equity", "risk_per_trade_pct": 1.0,
                     "nominal_cap_pct": 6.0},
        cleared_file=str(cleared_path),
        session={"mode": "trading",
                 "start": "2026-12-01T00:00:00Z",
                 "end": "2026-12-31T23:59:59Z"},
        competition_id=67)


def _context(equity=100000.0, day_start=100000.0, peak=100000.0,
             start=100000.0, open_symbols=(), open_count=0):
    return VenueContext(
        equity=equity, day_start_equity=day_start,
        peak_equity=peak, start_equity=start,
        open_symbols=tuple(open_symbols), open_count=open_count)


def _run(tmp_path, mt5=None, entries=None,
         risk_state=None, signal=None, adapter=None,
         mode="advisory", now=NOW_S, record=False):
    cleared = _write(
        tmp_path, "cleared.json",
        _cleared_doc(entries if entries is not None
                     else [_entry()]))
    profile = _profile(tmp_path, cleared, mode=mode)
    adapter = adapter or Mt5VenueAdapter(
        mt5=mt5 or FakeMT5(), signal=signal or FakeSignal())
    return run_chain(
        profile=profile, adapter=adapter,
        account=_account(), definitions=_definitions(),
        cleared_path=cleared, risk_state=risk_state,
        now=now, record=record)


# ---------------------------------------------------------------------------
# (a) codes, shape, cleared file, risk lines, helpers
# ---------------------------------------------------------------------------

def test_reason_code_coerce_known_and_unknown():
    assert ChainReasonCode.coerce("sl_below_floor") == (
        ChainReasonCode.SL_BELOW_FLOOR)
    assert ChainReasonCode.coerce("nope") == ChainReasonCode.UNKNOWN
    assert ChainReasonCode.coerce("") == ChainReasonCode.UNKNOWN
    assert ChainReasonCode.coerce(None) == ChainReasonCode.UNKNOWN


def test_recommendation_round_trip_preserves_alert_fields():
    rec = Recommendation(
        strategy_id=SID, symbol="AUDUSD", direction="long",
        entry=0.65942, entry_range=(0.65892, 0.65992),
        entry_bar_time="2026-12-07T18:59:00Z",
        expires_at="2026-12-07T20:00:00Z",
        stop_loss=0.65742, sl_distance=0.002,
        sl_distance_usd_per_lot=200.0, risk_usd=1000.0,
        risk_pct_equity=1.0, take_profit_1=0.66142,
        take_profit_2=0.66342, lots=5.0, volume_min=0.01,
        volume_max=5.0, volume_step=0.01,
        competition_max_lots=5.0, commission_usd=30.0,
        net_ev_usd=459.0, reason={"strategy": SID},
        invalidation="a candle close beyond the stop",
        condition=THIN_MARGIN,
        key=f"{SID}:long:1796669940",
        alert_id=f"{SID}:long:1796669940",
        issued_at="2026-12-07T19:00:00Z",
        bar_window_ref={"venue": "mt5", "symbol": "AUDUSD",
                        "timeframe": "M1", "bars": 300},
        account="35609990", venue="mt5",
        server="FundedNext-Server3",
        broker="FundedNext",
        family="ict_liquidity_sweep_reversal", version="v1",
        variant_hash=VARIANT_HASH, status="open",
        source="evaluator-chain")
    data = rec.to_dict()
    assert data["alert_id"] == data["key"]
    assert data["direction_ar"] == "شراء"
    back = Recommendation.from_dict(data)
    assert back == rec
    assert back.entry_range == (0.65892, 0.65992)


def test_validate_cleared_fundednext_style_ok():
    problems, notes = validate_cleared(
        _cleared_doc([_entry()]), _account())
    assert problems == []
    assert notes == []


def test_validate_cleared_wrong_server_is_a_problem():
    problems, _ = validate_cleared(
        _cleared_doc([_entry()], server="Other-Server"),
        _account())
    assert any("server" in p for p in problems)


def test_validate_cleared_fundingpips_style_venue_only_ok():
    doc = _cleared_doc(
        [_entry(venue="match-trader")], account="101377873",
        venue="match-trader", broker=None, server=None)
    problems, notes = validate_cleared(
        doc, {"login": "101377873", "venue": "match-trader"})
    assert problems == []
    assert notes == []


def test_validate_cleared_other_login_is_a_note_not_a_refusal():
    _problems, notes = validate_cleared(
        _cleared_doc([_entry()]),
        _account(login="99999999"))
    assert len(notes) == 1
    assert "governance to confirm" in notes[0]


def test_validate_cleared_entry_venue_mismatch_is_a_problem():
    entry = _entry()
    entry["venue"] = "match-trader"
    problems, _ = validate_cleared(
        _cleared_doc([entry]), _account())
    assert any("venue" in p for p in problems)


def test_load_cleared_missing_file_is_chain_error(tmp_path):
    with pytest.raises(ChainError) as excinfo:
        load_cleared(tmp_path / "nope.json", _account())
    assert excinfo.value.code == ChainReasonCode.CLEARED_FILE_MISSING


def test_load_cleared_corrupt_file_is_chain_error(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ChainError) as excinfo:
        load_cleared(path, _account())
    assert excinfo.value.code == ChainReasonCode.CLEARED_FILE_INVALID


def test_load_cleared_revoked_entry_is_not_active(tmp_path):
    path = _write(tmp_path, "cleared.json", _cleared_doc(
        [_entry(status="revoked")]))
    active, _doc, _notes = load_cleared(path, _account())
    assert active == []


def test_risk_line_breach_none_when_healthy(tmp_path):
    cleared = _write(tmp_path, "c.json", _cleared_doc([_entry()]))
    profile = _profile(tmp_path, cleared)
    assert risk_line_breach(profile, _context()) is None


def test_risk_line_breach_owner_daily(tmp_path):
    cleared = _write(tmp_path, "c.json", _cleared_doc([_entry()]))
    profile = _profile(tmp_path, cleared)
    breach = risk_line_breach(
        profile, _context(equity=96999.0, day_start=100000.0))
    assert breach is not None
    assert "owner daily" in breach


def test_risk_line_breach_provider_daily(tmp_path):
    cleared = _write(tmp_path, "c.json", _cleared_doc([_entry()]))
    profile = _profile(tmp_path, cleared)
    breach = risk_line_breach(
        profile, _context(equity=96000.0, day_start=100000.0))
    assert breach is not None
    assert "owner daily" in breach  # owner 3% binds before provider 5%


def test_risk_line_breach_trailing(tmp_path):
    cleared = _write(tmp_path, "c.json", _cleared_doc([_entry()]))
    profile = _profile(tmp_path, cleared)
    breach = risk_line_breach(
        profile, _context(equity=90000.0, day_start=90000.0,
                          peak=100000.0))
    assert breach is not None
    assert "trailing" in breach


def test_risk_line_breach_provider_overall_needs_start(tmp_path):
    cleared = _write(tmp_path, "c.json", _cleared_doc([_entry()]))
    profile = _profile(tmp_path, cleared)
    # Equity 89,500 with day-start 89,500: no daily breach, but
    # the trailing floor (90% of peak 100,000) binds first.
    breach = risk_line_breach(
        profile, _context(equity=89500.0, day_start=89500.0,
                          peak=100000.0, start=100000.0))
    assert breach is not None
    assert "trailing" in breach
    # Without a start equity the provider overall line is
    # untestable -- but the trailing line still refuses here.
    breach2 = risk_line_breach(
        profile, _context(equity=95000.0, day_start=95000.0,
                          peak=100000.0, start=None))
    assert breach2 is None


def test_measure_stamp_offset_rounds_to_whole_hours():
    assert measure_stamp_offset(NOW_S + OFFSET_S, NOW_S) == OFFSET_S
    assert measure_stamp_offset(NOW_S + OFFSET_S + 40, NOW_S) == OFFSET_S


def test_next_h1_close_is_a_future_hour_boundary():
    nxt = next_h1_close_iso(NOW_S)
    assert nxt.endswith(":00:00Z")
    assert nxt == "2026-12-07T20:00:00Z"


def test_load_and_save_risk_state_round_trip(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    state = load_risk_state(str(run_dir), "35609990", 100000.0,
                            now=NOW_S)
    assert state["day_start_equity"] == 100000.0
    assert state["peak_equity"] == 100000.0
    state["peak_equity"] = 101000.0
    save_risk_state(str(run_dir), "35609990", state)
    back = load_risk_state(str(run_dir), "35609990", 100500.0,
                           now=NOW_S)
    assert back["day_start_equity"] == 100000.0
    assert back["peak_equity"] == 101000.0  # max kept, not lowered
    # A new UTC day reseeds from live equity.
    back2 = load_risk_state(str(run_dir), "35609990", 99500.0,
                            now=NOW_S + 86400)
    assert back2["day_start_equity"] == 99500.0
    assert back2["peak_equity"] == 99500.0


# ---------------------------------------------------------------------------
# (b) the runner: the positive path and every gate, in order
# ---------------------------------------------------------------------------

def test_run_positive_path_issues_one_recommendation(tmp_path):
    result = _run(tmp_path)
    assert result.global_refusal is None
    assert len(result.recommendations) == 1
    rec = result.recommendations[0]
    assert rec.strategy_id == SID
    assert rec.symbol == "AUDUSD"
    assert rec.direction == "long"
    assert rec.lots == 5.0
    assert rec.risk_usd == 1000.0
    assert rec.commission_usd == 30.0
    assert rec.net_ev_usd == 459.0
    assert rec.key == f"{SID}:long:{NOW_S - 60}"
    assert rec.alert_id == rec.key
    # Step 2 (m10 fork): the last completed bar is NOW_S - 60 --
    # a bar is complete at its close, 60s after it opens. Only
    # the forming bar (NOW_S itself) is dropped, so 299 of the
    # 300 fetched bars remain.
    assert rec.entry_bar_time == "2026-12-07T18:59:00Z"
    assert rec.expires_at == "2026-12-07T20:00:00Z"
    row = result.evaluated[0]
    assert row["signal"] is True
    assert row["recommendation"] is not None
    assert row["refusal_code"] is None
    assert len(result.alert_events) == 1
    assert result.alert_events[0]["status"] == "open"
    assert result.alert_events[0]["alert_id"] == rec.alert_id
    assert result.alert_events[0]["bar_window_ref"]["venue"] == "mt5"
    assert result.alert_events[0]["bar_window_ref"]["bars"] == 299


def test_run_empty_cleared_emits_nothing_and_never_attaches(tmp_path):
    mt5 = FakeMT5()
    result = _run(tmp_path, mt5=mt5, entries=[])
    assert result.recommendations == []
    assert result.cleared_seen == 0
    assert mt5.init_paths == []


def test_run_profile_invalid_refuses_before_any_attach(tmp_path):
    cleared = _write(tmp_path, "c.json", _cleared_doc([_entry()]))
    profile = _profile(tmp_path, cleared, login="<login>")
    mt5 = FakeMT5()
    result = run_chain(
        profile=profile, adapter=Mt5VenueAdapter(mt5=mt5),
        account=_account(), definitions=_definitions(),
        cleared_path=cleared, now=NOW_S, record=False)
    assert result.global_refusal_code == "profile_invalid"
    assert result.recommendations == []
    assert mt5.init_paths == []


def test_run_auto_mode_verifies_but_issues_nothing(tmp_path):
    mt5 = FakeMT5()
    result = _run(tmp_path, mt5=mt5, mode="auto")
    assert result.mode == "auto"
    assert result.recommendations == []
    assert result.cleared_seen == 1
    assert mt5.init_paths == []  # no terminal attach for auto


def test_run_wrong_login_stops_before_evaluation(tmp_path):
    mt5 = FakeMT5(login="99999999")
    with pytest.raises(ChainError) as excinfo:
        _run(tmp_path, mt5=mt5)
    assert excinfo.value.code == ChainReasonCode.WRONG_ACCOUNT


def test_run_wrong_server_stops_before_evaluation(tmp_path):
    mt5 = FakeMT5(server="Other-Server")
    with pytest.raises(ChainError) as excinfo:
        _run(tmp_path, mt5=mt5)
    assert excinfo.value.code == ChainReasonCode.WRONG_SERVER


def test_run_terminal_server_spelling_with_space_is_accepted(tmp_path):
    mt5 = FakeMT5(server="FundedNext-Server 3")
    result = _run(tmp_path, mt5=mt5)
    assert len(result.recommendations) == 1
    assert any("whitespace normalization" in n for n in result.notes)


def test_run_terminal_init_failure_is_chain_error(tmp_path):
    mt5 = FakeMT5(init_ok=False)
    with pytest.raises(ChainError) as excinfo:
        _run(tmp_path, mt5=mt5)
    assert excinfo.value.code == ChainReasonCode.TERMINAL_UNAVAILABLE


def test_run_symbol_not_offered_is_skipped_not_a_failure(tmp_path):
    mt5 = FakeMT5(offered={"EURUSD": _spec()})
    result = _run(tmp_path, mt5=mt5)
    assert result.recommendations == []
    row = result.evaluated[0]
    assert row["refusal_code"] == "symbol_not_offered"
    assert row["skipped_not_offered"] is True


def test_run_variant_hash_drift_refuses(tmp_path):
    defs = _definitions()
    defs["strategies"][SID]["variant_hash"] = "0" * 16
    cleared = _write(tmp_path, "c.json", _cleared_doc([_entry()]))
    profile = _profile(tmp_path, cleared)
    result = run_chain(
        profile=profile,
        adapter=Mt5VenueAdapter(mt5=FakeMT5(), signal=FakeSignal()),
        account=_account(), definitions=defs,
        cleared_path=cleared, now=NOW_S, record=False)
    assert result.recommendations == []
    assert result.evaluated[0]["refusal_code"] == "variant_hash_drift"


def test_run_real_backend_asserts_recorded_hash(tmp_path):
    # The real genome regenerates audusd ict v1 and its hash must
    # equal the recorded live-registry hash.
    backend = RepoSignalBackend()
    variant, problem = backend.build_variant(_entry(), _definitions())
    assert problem is None
    assert variant.variant_hash == VARIANT_HASH
    defs = _definitions()
    defs["strategies"][SID]["variant_hash"] = "0" * 16
    _variant, problem = backend.build_variant(_entry(), defs)
    assert problem is not None
    assert "drift" in problem


def test_run_no_signal_is_a_refusal_not_an_error(tmp_path):
    result = _run(tmp_path, signal=FakeSignal(signal=False))
    assert result.recommendations == []
    assert result.evaluated[0]["refusal_code"] == "no_signal"
    assert result.global_refusal is None


def test_run_sl_below_floor_refused(tmp_path):
    result = _run(tmp_path, signal=FakeSignal(sl_dist=0.00005))
    assert result.recommendations == []
    assert result.evaluated[0]["refusal_code"] == "sl_below_floor"


def test_run_size_below_venue_minimum_refused(tmp_path):
    # A 10-lot venue minimum against a 5.0-lot 1% size: the sizer
    # refuses instead of pushing the size up (step 9, verbatim).
    mt5 = FakeMT5(offered={"AUDUSD": _spec(vol_min=10.0),
                           "EURUSD": _spec()})
    result = _run(tmp_path, mt5=mt5)
    assert result.recommendations == []
    assert result.evaluated[0]["refusal_code"] == "size_refused"


def test_run_commission_kills_the_recommendation(tmp_path):
    entries = [_entry(ev_r=0.001)]
    result = _run(tmp_path, entries=entries)
    assert result.recommendations == []
    assert result.evaluated[0]["refusal_code"] == "commission_kills_ev"


def test_run_risk_line_breach_is_global_refusal(tmp_path):
    # Terminal equity 96,000 against a day that started at
    # 100,000: -4,000 is past the owner 3% daily line.
    class PoorMT5(FakeMT5):
        def account_info(self):
            return SimpleNamespace(login="35609990",
                                   server="FundedNext-Server3",
                                   balance=96000.0, equity=96000.0)

    result = _run(
        tmp_path, mt5=PoorMT5(),
        risk_state={"day_start_equity": 100000.0,
                    "peak_equity": 100000.0})
    assert result.global_refusal is not None
    assert result.global_refusal_code == "risk_line_breach"
    assert result.recommendations == []
    assert all(r["refusal_code"] == "risk_line_breach"
               for r in result.evaluated)


def test_run_open_position_on_symbol_refused(tmp_path):
    mt5 = FakeMT5(positions=[SimpleNamespace(symbol="AUDUSD")])
    result = _run(tmp_path, mt5=mt5)
    assert result.recommendations == []
    assert (result.evaluated[0]["refusal_code"]
            == "position_open_on_symbol")


def test_run_five_open_positions_is_global_refusal(tmp_path):
    positions = [SimpleNamespace(symbol=f"S{i}") for i in range(5)]
    mt5 = FakeMT5(positions=positions)
    result = _run(tmp_path, mt5=mt5)
    assert result.global_refusal_code == "max_positions_open"
    assert result.recommendations == []


def test_run_stale_bars_after_warmup_abort_the_run(tmp_path):
    mt5 = FakeMT5()
    mt5.stale_first_n = 99
    with pytest.raises(ChainError) as excinfo:
        _run(tmp_path, mt5=mt5)
    assert excinfo.value.code == ChainReasonCode.BARS_STALE


def test_run_warmup_revives_a_stale_feed(tmp_path):
    mt5 = FakeMT5()
    mt5.stale_first_n = 1  # first fetch stale, second fresh
    result = _run(tmp_path, mt5=mt5)
    assert len(result.recommendations) == 1
    assert len(mt5.copy_calls) == 2


def test_run_alert_sink_receives_the_event(tmp_path):
    seen = []

    def _collect(event, bars):
        seen.append((event, list(bars)))

    cleared = _write(tmp_path, "c.json", _cleared_doc([_entry()]))
    profile = _profile(tmp_path, cleared)
    result = run_chain(
        profile=profile,
        adapter=Mt5VenueAdapter(mt5=FakeMT5(), signal=FakeSignal()),
        account=_account(), definitions=_definitions(),
        cleared_path=cleared, now=NOW_S, record=False,
        alert_sink=_collect)
    assert len(seen) == 1
    event, bars = seen[0]
    assert event["alert_id"] == result.recommendations[0].alert_id
    # The sink receives the evaluation bars themselves, not a
    # re-fetch: the window must BE the evaluation window.
    assert len(bars) == event["bar_window_ref"]["bars"]
    assert bars


def test_run_failing_alert_sink_is_noted_not_fatal(tmp_path):
    def _boom(_event, _bars):
        raise RuntimeError("mirror down")

    cleared = _write(tmp_path, "c.json", _cleared_doc([_entry()]))
    profile = _profile(tmp_path, cleared)
    result = run_chain(
        profile=profile,
        adapter=Mt5VenueAdapter(mt5=FakeMT5(), signal=FakeSignal()),
        account=_account(), definitions=_definitions(),
        cleared_path=cleared, now=NOW_S, record=False,
        alert_sink=_boom)
    assert len(result.recommendations) == 1
    assert any("alert sink failed" in n for n in result.notes)


def test_run_with_run_dir_writes_and_reuses_risk_state(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    cleared = _write(tmp_path, "c2.json", _cleared_doc([_entry()]))
    profile = _profile(tmp_path, cleared)
    result = run_chain(
        profile=profile,
        adapter=Mt5VenueAdapter(mt5=FakeMT5(), signal=FakeSignal()),
        account=_account(), definitions=_definitions(),
        cleared_path=cleared, run_dir=str(run_dir),
        now=NOW_S, record=False)
    state_path = run_dir / "evaluator_state_35609990.json"
    assert state_path.exists()
    state = json.loads(state_path.read_text(encoding="utf-8"))
    assert state["day_start_equity"] == 100000.0
    assert result.recommendations


def test_build_alert_event_shape():
    rec = Recommendation(
        strategy_id=SID, symbol="AUDUSD", direction="long",
        entry=0.65942, entry_range=(0.65892, 0.65992),
        entry_bar_time="2026-12-07T18:59:00Z",
        expires_at="2026-12-07T20:00:00Z",
        stop_loss=0.65742, sl_distance=0.002,
        sl_distance_usd_per_lot=200.0, risk_usd=1000.0,
        risk_pct_equity=1.0, take_profit_1=0.66142,
        take_profit_2=0.66342, lots=5.0, volume_min=0.01,
        volume_max=5.0, volume_step=0.01,
        competition_max_lots=5.0, commission_usd=30.0,
        net_ev_usd=459.0, reason={"strategy": SID},
        invalidation="a candle close beyond the stop",
        condition=None, key=f"{SID}:long:1796669940",
        alert_id=f"{SID}:long:1796669940",
        issued_at="2026-12-07T19:00:00Z",
        bar_window_ref={"venue": "mt5", "symbol": "AUDUSD",
                        "timeframe": "M1", "bars": 300},
        account="35609990", venue="mt5",
        server="FundedNext-Server3",
        broker="FundedNext",
        family="ict_liquidity_sweep_reversal", version="v1",
        variant_hash=VARIANT_HASH, status="open",
        source="evaluator-chain")
    event = build_alert_event(rec)
    assert event["status"] == "open"
    assert event["alert_id"] == rec.key
    for key in ("strategy_id", "symbol", "direction", "entry_range",
                "stop_loss", "take_profit_1", "take_profit_2",
                "lots", "risk_usd", "entry_bar_time", "issued_at",
                "expires_at", "reason", "invalidation",
                "bar_window_ref", "account", "venue",
                "broker", "family", "version", "variant_hash",
                "status", "source"):
        assert key in event


# ---------------------------------------------------------------------------
# (c) the Match-Trader adapter (injected transport, no repo dependency)
# ---------------------------------------------------------------------------

def _mt_spec():
    return {"symbol": "AUDUSD", "contractSize": 100000,
            "multiplier": 1, "sizeOfOnePoint": 0.00001,
            "volumeMin": 0.01, "volumeMax": 500.0, "volumeStep": 0.01}


def _mt_rest_factory(symbols=None, quotes=None, candles=None):
    def rest(*args, timeout=30):
        if args[0] == "symbols":
            return {"symbols": symbols if symbols is not None
                    else [_mt_spec()]}
        if args[0] == "quotes":
            return {"quotes": quotes if quotes is not None else [
                {"symbol": "AUDUSD", "bid": 0.65942,
                 "ask": 0.65943}]}
        if args[0] == "candles":
            return {"candles": candles if candles is not None else [
                {"timestamp": (NOW_S - (299 - i) * 60) * 1000,
                 "open": 0.65942, "high": 0.65942, "low": 0.65942,
                 "close": 0.65942, "volume": 10}
                for i in range(300)]}
        raise AssertionError(f"unexpected rest call {args}")

    return rest


def _mt_mcp_factory(equity=100000.0, positions=None):
    def mcp(name, args):
        assert name == "get_portfolio_state"
        return {"summary": {"equity": equity, "balance": equity},
                "positions": positions if positions is not None else [],
                "pendingOrders": []}

    return mcp


def _mt_account():
    return {"login": "101377873", "server": "Match-Trader",
            "broker": "Match-Trader", "venue": "match-trader",
            "baseline": 100000.0, "commission_per_lot": 0.0,
            "competition_max_lots": {"forex": 5.0, "other": 3.0},
            "max_open_positions": 5}


def _mt_run(tmp_path, rest=None, mcp=None, entries=None,
            signal=None, account=None):
    cleared = _write(
        tmp_path, "mt-cleared.json",
        _cleared_doc(entries if entries is not None
                     else [_entry(venue="match-trader")],
                     account="101377873", venue="match-trader",
                     broker=None, server=None))
    profile = _profile(tmp_path, cleared, login="101377873",
                       venue="match-trader", server="Match-Trader")
    adapter = MatchTraderVenueAdapter(
        rest=rest or _mt_rest_factory(),
        mcp=mcp or _mt_mcp_factory(),
        signal=signal or FakeSignal())
    return run_chain(
        profile=profile, adapter=adapter,
        account=account or _mt_account(), definitions=_definitions(),
        cleared_path=cleared, now=NOW_S, record=False)


def test_match_trader_positive_path(tmp_path):
    result = _mt_run(tmp_path)
    assert result.global_refusal is None
    assert len(result.recommendations) == 1
    rec = result.recommendations[0]
    assert rec.lots == 5.0
    assert rec.commission_usd == 0.0
    assert rec.net_ev_usd == 489.0
    assert rec.venue == "match-trader"
    assert any("login not verifiable" in n for n in result.notes)
    assert any("binding check" in n for n in result.notes)


def test_match_trader_no_transport_refuses_by_name(tmp_path):
    adapter = MatchTraderVenueAdapter(signal=FakeSignal())
    with pytest.raises(ChainError) as excinfo:
        adapter.connect(_mt_account())
    assert (excinfo.value.code
            == ChainReasonCode.TRANSPORT_UNAVAILABLE)


def test_match_trader_no_signal_backend_refuses_by_name(tmp_path):
    adapter = MatchTraderVenueAdapter(
        rest=_mt_rest_factory(), mcp=_mt_mcp_factory())
    with pytest.raises(ChainError) as excinfo:
        adapter.require_signal()
    assert (excinfo.value.code
            == ChainReasonCode.SIGNAL_BACKEND_UNAVAILABLE)


def test_match_trader_open_position_refused(tmp_path):
    result = _mt_run(
        tmp_path,
        mcp=_mt_mcp_factory(
            positions=[{"symbol": "AUDUSD", "volume": 1.0}]))
    assert result.recommendations == []
    assert (result.evaluated[0]["refusal_code"]
            == "position_open_on_symbol")


def test_match_trader_run_uses_rest_candles_not_cloud(tmp_path):
    seen = []

    def rest(*args, timeout=30):
        seen.append(args[0])
        return _mt_rest_factory()(*args, timeout=timeout)

    result = _mt_run(tmp_path, rest=rest)
    assert "candles" in seen
    assert len(result.recommendations) == 1
    assert result.recommendations[0].bar_window_ref["venue"] == (
        "match-trader")


# ---------------------------------------------------------------------------
# (d) the run record, persisted
# ---------------------------------------------------------------------------

def test_record_run_round_trip_through_repository(tmp_path):
    result = _run(tmp_path)
    record = build_run_record(result)
    session = bind_test_session()
    assert record_run(record, session=session) is True
    repo = EvaluatorChainRepository(session)
    back = repo.get_run(record["run_id"])
    assert back is not None
    assert back["venue"] == "mt5"
    assert back["account_id"] == "35609990"
    assert back["mode"] == "advisory"
    assert back["global_refusal_code"] is None
    assert back["evaluated"] == record["evaluated"]
    assert back["notes"] == record["notes"]
    rows = repo.list_recommendations_for_run(record["run_id"])
    assert len(rows) == 1
    assert rows[0]["strategy_id"] == SID
    assert rows[0]["lots"] == pytest.approx(5.0)
    assert rows[0]["risk_usd"] == pytest.approx(1000.0)
    assert rows[0]["alert_id"] == record["recommendations"][0]["key"]
    assert rows[0]["run_id"] == record["run_id"]
    one = repo.get_recommendation(rows[0]["alert_id"])
    assert one is not None
    assert one["symbol"] == "AUDUSD"
    assert repo.get_recommendation("no-such-alert") is None
    runs = repo.list_for_account("35609990")
    assert len(runs) == 1
    assert runs[0]["run_id"] == record["run_id"]
    assert repo.list_for_account("other-account") == []
    assert repo.get_run("no-such-run") is None


def test_record_run_is_fail_closed_on_persistence_failure(tmp_path):
    class BadSession:
        def merge(self, *args, **kwargs):
            raise RuntimeError("boom")

        def commit(self):
            raise RuntimeError("boom")

    result = _run(tmp_path)
    record = build_run_record(result)
    assert record_run(record, session=BadSession()) is False


def test_save_run_requires_run_id(tmp_path):
    session = bind_test_session()
    with pytest.raises(ValueError):
        EvaluatorChainRepository(session).save_run(
            {"venue": "mt5"})


# ---------------------------------------------------------------------------
# (e) the CLI
# ---------------------------------------------------------------------------

def test_cli_unknown_profile_exits_2(tmp_path, capsys):
    from operations.evaluator_chain import main

    cleared = _write(tmp_path, "c.json", _cleared_doc([_entry()]))
    account_path = _write(tmp_path, "account.json", _account())
    defs_path = _write(tmp_path, "definitions.json", _definitions())
    code = main(["--profile", "no-such-profile",
                 "--adapter", "mt5",
                 "--account-config", str(account_path),
                 "--definitions", str(defs_path),
                 "--cleared-file", str(cleared)])
    assert code == 2
    out = capsys.readouterr().out
    assert "error" in out


def test_cli_match_trader_without_transport_exits_2(tmp_path, capsys):
    from operations.evaluator_chain import main

    cleared = _write(
        tmp_path, "mt-cleared.json",
        _cleared_doc([_entry(venue="match-trader")],
                     account="101377873",
                     venue="match-trader", broker=None,
                     server=None))
    profile = _profile(tmp_path, cleared, login="101377873",
                       venue="match-trader", server="Match-Trader")
    # to_dict() includes the derived dd_rule and watch_cadence for
    # readers, but from_dict() refuses stored copies -- strip them,
    # as a real registry file must.
    entry = profile.to_dict()
    entry.pop("dd_rule", None)
    entry.pop("watch_cadence", None)
    entry.pop("institutional_balance", None)
    registry = {"version": 1, "profiles": {"test-chain": entry}}
    reg_path = _write(tmp_path, "profiles.json", registry)
    account_path = _write(tmp_path, "mt-account.json", _mt_account())
    defs_path = _write(tmp_path, "definitions.json", _definitions())
    code = main([
        "--profile", "test-chain", "--registry", str(reg_path),
        "--adapter", "match-trader",
        "--account-config", str(account_path),
        "--definitions", str(defs_path),
        "--cleared-file", str(cleared)])
    assert code == 2
    out = capsys.readouterr().out
    assert "transport_unavailable" in out


def test_cli_missing_required_args_exits_2():
    from operations.evaluator_chain import main

    with pytest.raises(SystemExit) as excinfo:
        main([])
    assert excinfo.value.code == 2


# ---------------------------------------------------------------------------
# Step (b): the chain's sink pushes the alert window + record
# ---------------------------------------------------------------------------

def test_run_alert_sink_pushes_window_and_record(tmp_path):
    """The sink receives the event + the evaluation bars, and
    the pusher writes exactly those bars as the alert window
    and then the alert record. A refusal in the push is
    noted by the chain, never fatal."""
    from operations.alert_push import AlertPusher

    class _FakeTransport:
        def __init__(self):
            self.windows = []
            self.records = []

        def push_alert_window(self, payload):
            self.windows.append(payload)
            return {"ok": True,
                    "received_at": payload["collected_at"]}

        def push_alert_record(self, payload):
            self.records.append(payload)
            return {"ok": True,
                    "received_at": payload["collected_at"]}

    transport = _FakeTransport()
    pusher = AlertPusher(
        transport,
        state_path=str(tmp_path / "alert_push_state.json"),
        published_by="TAIG-Test-Chain")
    cleared = _write(tmp_path, "c.json", _cleared_doc([_entry()]))
    profile = _profile(tmp_path, cleared)
    result = run_chain(
        profile=profile,
        adapter=Mt5VenueAdapter(mt5=FakeMT5(), signal=FakeSignal()),
        account=_account(), definitions=_definitions(),
        cleared_path=cleared, now=NOW_S, record=False,
        alert_sink=pusher.make_sink())
    assert len(result.recommendations) == 1
    assert len(result.alert_events) == 1
    assert len(pusher.receipts) == 1
    assert pusher.receipts[0]["pushed"] is True
    assert len(transport.windows) == 1
    assert len(transport.records) == 1
    window = transport.windows[0]
    record = transport.records[0]
    event = result.alert_events[0]
    assert window["alert_id"] == event["alert_id"]
    assert record["alert_id"] == event["alert_id"]
    assert len(window["bars"]) == event["bar_window_ref"]["bars"]
    assert record["status"] == "open"
    assert record["venue"] == event["venue"] == "mt5"


# ---------------------------------------------------------------------------
# step 2: the six mandatory fields, the source, the owner overall
# warning, the risk-state-file override, the run equity
# ---------------------------------------------------------------------------

def test_run_recommendation_carries_the_six_step2_fields(tmp_path):
    """Every Recommendation the generalised chain issues carries the
    six step-2 fields, and passes the step-1 schema with them."""
    from operations.recommendation_schema import validate_recommendation

    result = _run(tmp_path)
    assert len(result.recommendations) == 1
    rec = result.recommendations[0]
    assert rec.broker == "FundedNext"
    assert rec.family == "ict_liquidity_sweep_reversal"
    assert rec.version == "v1"
    assert rec.variant_hash == VARIANT_HASH
    assert rec.status == "open"
    assert rec.source == "evaluator-chain"
    problems, _notes = validate_recommendation(rec.to_dict())
    assert problems == []
    back = Recommendation.from_dict(rec.to_dict())
    assert back == rec


def test_run_source_is_threaded_from_the_runner(tmp_path):
    """A runner stamps its own source on every recommendation it
    issues (the FundedNext runner passes
    ``evaluator-chain:fundednext``)."""
    cleared = _write(
        tmp_path, "cleared.json", _cleared_doc([_entry()]))
    profile = _profile(tmp_path, cleared)
    adapter = Mt5VenueAdapter(
        mt5=FakeMT5(), signal=FakeSignal())
    result = run_chain(
        profile=profile, adapter=adapter, account=_account(),
        definitions=_definitions(), cleared_path=cleared,
        now=NOW_S, record=False, source="evaluator-chain:fundednext")
    assert len(result.recommendations) == 1
    assert result.recommendations[0].source == "evaluator-chain:fundednext"


def _warning_profile(tmp_path, cleared):
    import dataclasses

    base = _profile(tmp_path, cleared)
    return dataclasses.replace(
        base, limits_owner={**base.limits_owner,
                            "overall_warning_pct": 7.0})


def test_owner_overall_warning_breach(tmp_path):
    """The owner overall-warning line (7% of start equity): equity
    at or below 93,000 on a 100,000 start breaches; above it does
    not -- and without a start equity the line is untestable, never
    a refusal on its own."""
    cleared = _write(
        tmp_path, "cleared.json", _cleared_doc([_entry()]))
    profile = _warning_profile(tmp_path, cleared)
    breach = risk_line_breach(
        profile, _context(equity=92000.0, day_start=92000.0,
                          peak=100000.0, start=100000.0))
    assert breach is not None
    assert "overall warning" in breach
    assert "93000" in breach
    ok = risk_line_breach(
        profile, _context(equity=94000.0, day_start=94000.0,
                          peak=100000.0, start=100000.0))
    assert ok is None
    untestable = risk_line_breach(
        profile, _context(equity=92000.0, day_start=92000.0,
                          peak=100000.0, start=None))
    assert untestable is None


def test_run_owner_overall_warning_is_a_global_refusal(tmp_path):
    """The warning fires as the run's global refusal (and is named
    in the result), with the day-start/peak from the risk state and
    the start equity from the account baseline."""

    class LowEquityMT5(FakeMT5):
        def account_info(self):
            return SimpleNamespace(
                login=self._login, server=self._server,
                balance=92000.0, equity=92000.0)

    cleared = _write(
        tmp_path, "cleared.json", _cleared_doc([_entry()]))
    profile = _warning_profile(tmp_path, cleared)
    adapter = Mt5VenueAdapter(
        mt5=LowEquityMT5(), signal=FakeSignal())
    result = run_chain(
        profile=profile, adapter=adapter, account=_account(),
        definitions=_definitions(), cleared_path=cleared,
        risk_state={"day_start_equity": 92000.0,
                    "peak_equity": 100000.0},
        now=NOW_S, record=False)
    assert result.recommendations == []
    assert result.global_refusal is not None
    assert "overall warning" in result.global_refusal
    assert result.global_refusal_code == (
        ChainReasonCode.RISK_LINE_BREACH.value)


def test_run_chain_risk_state_file_override(tmp_path):
    """A runner keeps its own risk-state file name: the chain reads
    and writes the override path, and never touches the default
    ``evaluator_state_<login>.json``."""
    cleared = _write(
        tmp_path, "cleared.json", _cleared_doc([_entry()]))
    profile = _profile(tmp_path, cleared)
    adapter = Mt5VenueAdapter(
        mt5=FakeMT5(), signal=FakeSignal())
    custom = tmp_path / "fundednext_evaluator_state_35609990.json"
    result = run_chain(
        profile=profile, adapter=adapter, account=_account(),
        definitions=_definitions(), cleared_path=cleared,
        run_dir=str(tmp_path), risk_state_file=str(custom),
        now=NOW_S, record=False)
    assert len(result.recommendations) == 1
    assert custom.exists()
    assert not (tmp_path / "evaluator_state_35609990.json").exists()
    state = json.loads(custom.read_text(encoding="utf-8"))
    assert state["day_start_equity"] == 100000.0


def test_run_result_carries_equity(tmp_path):
    result = _run(tmp_path)
    assert result.equity == 100000.0


def test_run_empty_cleared_result_has_no_equity(tmp_path):
    result = _run(tmp_path, entries=[])
    assert result.equity is None
