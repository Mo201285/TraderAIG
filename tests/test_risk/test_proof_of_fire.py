"""Management proof-of-fire counters (integration-design step 3).

Four counters, fires vs opportunities, per day per management type
and per strategy: TP2 partial, time-stop, breakeven move, stop-loss
hit (user-adopted scope 2026-12-08; registry step_down is out of
scope -- a monthly governance demotion, a different loop).

(a) the recorder: complete events by construction, deterministic
    ids, fail-closed recording (a raising state never breaks a tick);
(b) the manager wiring: opportunity + fire once per position per path,
    including the observed-after-restart path and the no-time-stop
    observation;
(c) the venue close reason: MT5 deal reason -> durable close_reason,
    and the stop-hit split (after TP2 / nothing fired / unknown);
(d) the reader: day aggregation + the markdown section the daily
    review pastes in, including the honest empty day.
"""
from __future__ import annotations

import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.contracts import Candle, TradeDirection  # noqa: E402
from core.state import CanonicalState, PositionState  # noqa: E402
from execution.trade_persistence import persist_mt5_deal  # noqa: E402
from operations.management_proof import (  # noqa: E402
    aggregate_day,
    build_proof_event,
    deal_close_reason,
    deal_close_reason_raw,
    interpret_stored_close_reason,
    is_stop_hit,
    previous_utc_day,
    record_proof_event,
    render_markdown,
    utc_day_bounds,
)
from operations.position_manager import PositionManager  # noqa: E402
from persistence.db import bind_test_session  # noqa: E402
from persistence.repositories import ManagementProofRepository  # noqa: E402
from persistence.repositories_trades import TradeDealRepository  # noqa: E402

ACCOUNT = "1556265"
STRATEGY_V3 = "btcusd:ict_liquidity_sweep_reversal:v3"
STRATEGY_V1 = "btcusd:ict_liquidity_sweep_reversal:v1"
DAY = "2026-12-07"


def _uid(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


class _StubAdapter:
    """MT5 adapter double: every management call answers as told."""

    def __init__(self, *, modify_ok=True, partial_ok=True, close_ok=True):
        self.modify_ok = modify_ok
        self.partial_ok = partial_ok
        self.close_ok = close_ok
        self.modifies = []
        self.partials = []
        self.closes = []

    def modify_position(self, position_id, **kwargs):
        self.modifies.append((position_id, kwargs))
        return self.modify_ok

    def close_partial(self, position_id, volume):
        self.partials.append((position_id, volume))
        return self.partial_ok

    def close_position(self, position_id, price):
        self.closes.append((position_id, price))
        return self.close_ok


class _Attribution:
    def __init__(self, meta):
        self._meta = meta

    def attribution_for(self, ticket):
        return dict(self._meta)


def _meta(**overrides):
    meta = {
        "strategy_id": STRATEGY_V3,
        "ladder": [{"price": 48000.0}, {"price": 49000.0}],
        "time_stop_seconds": 3600,
    }
    meta.update(overrides)
    return meta


def _position(position_id, *, volume=0.14, entry=47000.0, sl=46000.0,
              open_time=1000000.0, account_id=ACCOUNT):
    return PositionState(
        position_id=position_id, symbol="BTCUSD",
        direction=TradeDirection.LONG, volume=volume,
        entry_price=entry, current_price=entry, sl=sl, tp=50000.0,
        account_id=account_id, strategy_id=STRATEGY_V3,
        open_time=open_time)


def _candle(*, time=1000100.0, open_=47000.0, high=47100.0, low=46900.0,
            close=47000.0):
    return Candle(symbol="BTCUSD", timeframe="M15", time=time, open=open_,
                  high=high, low=low, close=close, volume=10.0,
                  tick_volume=10.0)


def _manager(state, adapter, *, paper=False):
    return PositionManager(adapter=adapter, paper=paper, ledger_path=None,
                           state_ref=state)


def _events(state, action=None, kind=None):
    rows = list(state.risk.management_proof_events)
    if action is not None:
        rows = [r for r in rows if r["action"] == action]
    if kind is not None:
        rows = [r for r in rows if r["kind"] == kind]
    return rows


_CORRECT_RAW = {"client": 0, "mobile": 1, "web": 2, "expert": 3,
                "sl": 4, "tp": 5, "so": 6, "rollover": 7,
                "vmargin": 8, "split": 9}


def _deal(*, position_ref, reason=None, kind="exit", executed_at,
          strategy_id=STRATEGY_V3, symbol="BTCUSD", deal_id=None,
          raw="auto"):
    # Default fixture rows are post-fix era: correct label + raw code.
    # Pass raw=None explicitly to model a pre-fix inverted-label row.
    if raw == "auto":
        raw = _CORRECT_RAW.get(reason)
    return {
        "deal_id": deal_id or _uid("deal"),
        "account_id": ACCOUNT,
        "venue": "mt5",
        "venue_position_ref": position_ref,
        "symbol": symbol,
        "side": "sell",
        "deal_kind": kind,
        "qty": 0.07,
        "price": 46000.0,
        "fee": 0.0,
        "swap": 0.0,
        "pnl": -100.0,
        "executed_at": executed_at,
        "close_reason": reason,
        "close_reason_raw": raw,
        "strategy_id": strategy_id,
    }


def _event(*, position_id, action, kind, recorded_at, strategy_id=STRATEGY_V3,
           outcome="ok", account_id=ACCOUNT):
    detail = {"outcome": outcome} if kind == "fire" else {}
    return build_proof_event(
        account_id=account_id, symbol="BTCUSD", strategy_id=strategy_id,
        position_id=position_id, action=action, kind=kind, detail=detail,
        recorded_at=recorded_at)


# ---------------------------------------------------------------------------
# (a) recorder + reason mapping
# ---------------------------------------------------------------------------


def test_build_proof_event_is_complete_and_deterministic():
    event = build_proof_event(
        account_id=ACCOUNT, symbol="BTCUSD", strategy_id=STRATEGY_V3,
        position_id="T1", action="tp2", kind="opportunity",
        detail={"tp2_price": 49000.0}, recorded_at=1700000000.0)
    for field in ("event_id", "account_id", "symbol", "strategy_id",
                  "position_id", "action", "kind", "recorded_at", "detail"):
        assert field in event
    assert event["event_id"] == f"{ACCOUNT}:tp2:opportunity:T1"
    assert event["strategy_id"] == STRATEGY_V3
    assert event["detail"] == {"tp2_price": 49000.0}
    again = build_proof_event(
        account_id=ACCOUNT, symbol="BTCUSD", strategy_id=STRATEGY_V3,
        position_id="T1", action="tp2", kind="opportunity",
        detail={"tp2_price": 49000.0}, recorded_at=1700000000.0)
    assert again["event_id"] == event["event_id"]


def test_build_proof_event_unknown_strategy_stays_none():
    event = build_proof_event(account_id=ACCOUNT, symbol="BTCUSD",
                              strategy_id="", position_id="T1",
                              action="tp2", kind="fire")
    assert event["strategy_id"] is None


def test_record_proof_event_is_fail_closed_without_recorder():
    state = SimpleNamespace()  # no record_management_event at all
    event = record_proof_event(state, account_id=ACCOUNT, symbol="BTCUSD",
                               position_id="T1", action="tp2", kind="fire",
                               detail={"outcome": "ok"})
    assert event is not None
    assert event["action"] == "tp2"


def test_record_proof_event_is_fail_closed_when_recorder_raises():
    class _Raising:
        def record_management_event(self, event):
            raise RuntimeError("boom")

    event = record_proof_event(_Raising(), account_id=ACCOUNT,
                               symbol="BTCUSD", position_id="T1",
                               action="tp2", kind="fire",
                               detail={"outcome": "ok"})
    assert event is not None  # the caller never sees the failure


def test_deal_close_reason_mapping():
    # Full MT5 ENUM_DEAL_REASON enumeration (2026-12-23 fix; the old
    # map inverted these and this test pinned the inversion).
    expected = {0: "client", 1: "mobile", 2: "web", 3: "expert",
                4: "sl", 5: "tp", 6: "so", 7: "rollover",
                8: "vmargin", 9: "split"}
    for raw, label in expected.items():
        assert deal_close_reason(raw) == label
        assert deal_close_reason(str(raw)) == label
        assert deal_close_reason_raw(raw) == raw
    # Reported but unlisted: kept and named, never dropped/guessed.
    assert deal_close_reason(99) == "unknown_99"
    assert deal_close_reason_raw(99) == 99
    # Unreported / unparseable: unknown, never a guessed reason.
    for bad in (None, "", True, "sl", object()):
        assert deal_close_reason(bad) is None
        assert deal_close_reason_raw(bad) is None


def test_interpret_stored_close_reason_eras():
    # Post-fix rows: raw code authoritative.
    assert interpret_stored_close_reason(
        {"close_reason": "sl", "close_reason_raw": 4}) == "sl"
    assert interpret_stored_close_reason(
        {"close_reason": "so", "close_reason_raw": 6}) == "so"
    assert interpret_stored_close_reason(
        {"close_reason": "tp", "close_reason_raw": 5}) == "tp"
    assert interpret_stored_close_reason(
        {"close_reason": "unknown_99",
         "close_reason_raw": 99}) == "unknown_99"
    # Pre-fix rows (inverted label, raw NULL): translated at read
    # time, stored row untouched.
    legacy = {"so": "sl", "vmargin": "so", "rollover": "tp",
              "tp": "expert", "expert": "client", "manual": "mobile",
              "sl": "web", "split": "rollover"}
    for stored, meaning in legacy.items():
        assert interpret_stored_close_reason(
            {"close_reason": stored, "close_reason_raw": None}) == meaning
    assert interpret_stored_close_reason(
        {"close_reason": None, "close_reason_raw": None}) is None
    # Stop-hit in both eras; TP/expert/unknown are not hits.
    assert is_stop_hit({"close_reason": "so", "close_reason_raw": None})
    assert is_stop_hit(
        {"close_reason": "vmargin", "close_reason_raw": None})
    assert is_stop_hit({"close_reason": "sl", "close_reason_raw": 4})
    assert is_stop_hit({"close_reason": "so", "close_reason_raw": 6})
    assert not is_stop_hit(
        {"close_reason": "rollover", "close_reason_raw": None})
    assert not is_stop_hit(
        {"close_reason": "tp", "close_reason_raw": None})
    assert not is_stop_hit(
        {"close_reason": "unknown_99", "close_reason_raw": 99})


# ---------------------------------------------------------------------------
# (b) manager wiring
# ---------------------------------------------------------------------------


def test_tp2_and_breakeven_fire_once_across_ticks():
    state = CanonicalState()
    pos = _position("T1")
    state.update_position(pos)
    adapter = _StubAdapter()
    manager = _manager(state, adapter)
    candle = _candle(high=49500.0, close=49000.0)
    manager.tick({"BTCUSD": candle}, _Attribution(_meta()))
    manager.tick({"BTCUSD": candle}, _Attribution(_meta()))
    assert len(_events(state, "tp2", "opportunity")) == 1
    fires = _events(state, "tp2", "fire")
    assert len(fires) == 1
    assert fires[0]["detail"]["outcome"] == "ok"
    assert len(_events(state, "breakeven", "opportunity")) == 1
    assert len(_events(state, "breakeven", "fire")) == 1
    assert adapter.partials == [("T1", 0.07)]
    # No time-stop: elapsed 100s < 3600s, and the position HAS a
    # time-stop configured, so no observation either.
    assert _events(state, "time_stop") == []


def test_time_stop_opportunity_and_fire():
    state = CanonicalState()
    pos = _position("T1")
    state.update_position(pos)
    adapter = _StubAdapter()
    manager = _manager(state, adapter)
    candle = _candle(time=1004000.0, high=47600.0, close=47500.0)
    manager.tick({"BTCUSD": candle}, _Attribution(_meta()))
    assert len(_events(state, "time_stop", "opportunity")) == 1
    fires = _events(state, "time_stop", "fire")
    assert len(fires) == 1
    assert fires[0]["detail"]["outcome"] == "ok"
    assert fires[0]["detail"]["elapsed"] == pytest.approx(4000.0)
    assert adapter.closes == [("T1", 47500.0)]
    assert _events(state, "tp2") == []
    assert _events(state, "breakeven") == []


def test_no_time_stop_configured_is_observed_once():
    state = CanonicalState()
    pos = _position("T1")
    state.update_position(pos)
    adapter = _StubAdapter()
    manager = _manager(state, adapter)
    meta = _meta(ladder=[], time_stop_seconds=None)
    candle = _candle()
    manager.tick({"BTCUSD": candle}, _Attribution(meta))
    manager.tick({"BTCUSD": candle}, _Attribution(meta))
    observations = _events(state, "time_stop", "observation")
    assert len(observations) == 1
    assert observations[0]["detail"] == {"configured": False}
    assert _events(state, "time_stop", "opportunity") == []
    assert _events(state, "time_stop", "fire") == []


def test_failed_breakeven_modify_is_a_missed_fire():
    state = CanonicalState()
    pos = _position("T1")
    state.update_position(pos)
    adapter = _StubAdapter(modify_ok=False)
    manager = _manager(state, adapter)
    candle = _candle(high=48600.0, close=48500.0)
    manager.tick({"BTCUSD": candle}, _Attribution(_meta()))
    fires = _events(state, "breakeven", "fire")
    assert len(fires) == 1
    assert fires[0]["detail"]["outcome"] == "failed"
    day_start, day_end = utc_day_bounds(DAY)
    events = [dict(e, recorded_at=day_start + 3600.0)
              for e in state.risk.management_proof_events]
    agg = aggregate_day(events, [], day_start=day_start, day_end=day_end)
    assert agg["actions"]["breakeven"]["opportunities"] == 1
    assert agg["actions"]["breakeven"]["fires"] == 0
    assert agg["actions"]["breakeven"]["missed"] == 1
    assert agg["actions"]["breakeven"]["missed_positions"] == ["T1"]


def test_observed_after_restart_records_both():
    state = CanonicalState()
    pos = _position("T1", volume=0.07, sl=47000.0)
    state.update_position(pos)
    adapter = _StubAdapter()
    manager = _manager(state, adapter)
    # A restart cleared the flags, but the ledger remembers the entry
    # volume: the half is gone and the stop already sits at entry.
    manager._managed["T1"] = {"entry_volume": 0.14}
    candle = _candle()
    manager.tick({"BTCUSD": candle}, _Attribution(_meta()))
    tp2_fires = _events(state, "tp2", "fire")
    assert len(tp2_fires) == 1
    assert tp2_fires[0]["detail"]["outcome"] == "observed"
    assert len(_events(state, "tp2", "opportunity")) == 1
    be_fires = _events(state, "breakeven", "fire")
    assert len(be_fires) == 1
    assert be_fires[0]["detail"]["outcome"] == "observed"


def test_tp2_skipped_when_volume_too_small_to_halve():
    state = CanonicalState()
    pos = _position("T1", volume=0.005)
    state.update_position(pos)
    adapter = _StubAdapter()
    manager = _manager(state, adapter)
    candle = _candle(high=49500.0, close=49000.0)
    manager.tick({"BTCUSD": candle}, _Attribution(_meta()))
    fires = _events(state, "tp2", "fire")
    assert len(fires) == 1
    assert fires[0]["detail"]["outcome"] == "skipped_volume_too_small"
    assert adapter.partials == []
    day_start, day_end = utc_day_bounds(DAY)
    events = [dict(e, recorded_at=day_start + 3600.0)
              for e in state.risk.management_proof_events]
    agg = aggregate_day(events, [], day_start=day_start, day_end=day_end)
    assert agg["actions"]["tp2"]["missed"] == 1


def test_recording_failure_never_breaks_a_tick():
    state = CanonicalState()
    pos = _position("T1")
    state.update_position(pos)
    adapter = _StubAdapter()
    manager = _manager(state, adapter)

    def _boom(event):
        raise RuntimeError("storage is down")

    state.record_management_event = _boom
    candle = _candle(high=49500.0, close=49000.0)
    manager.tick({"BTCUSD": candle}, _Attribution(_meta()))
    # The tick completed and the management still applied.
    assert adapter.partials == [("T1", 0.07)]
    assert adapter.modifies != []


# ---------------------------------------------------------------------------
# (c) venue close reason + stop-hit split
# ---------------------------------------------------------------------------


def test_persist_mt5_deal_captures_close_reason(monkeypatch):
    import persistence.repositories_trades as trades_repo

    # The write path goes through make_live_session; point it at the
    # in-memory test engine so the write and the read share one store.
    monkeypatch.setattr(trades_repo, "make_live_session",
                        lambda: bind_test_session())
    account = _uid("acct")
    deal = SimpleNamespace(
        ticket=987001, type=1, entry=1, order=555, position_id=4242,
        symbol="BTCUSD", volume=0.07, price=46000.0, commission=0.0,
        swap=0.0, profit=-100.0, time=1796000000.0, currency="USD",
        reason=4)
    assert persist_mt5_deal(
        deal, account_id=account, strategy_id=STRATEGY_V3,
        server_utc_offset_seconds=3600.0,
        offset_source="measured_tick") is True
    rows = TradeDealRepository(bind_test_session()).list_deals(
        account, limit=10)
    assert len(rows) == 1
    assert rows[0]["close_reason"] == "sl"
    assert rows[0]["close_reason_raw"] == 4
    assert rows[0]["venue_time_raw"] == 1796000000.0
    assert rows[0]["executed_at"] == 1796000000.0 - 3600.0
    assert rows[0]["executed_at_clock_source"] == \
        "venue_server_converted_utc"
    assert rows[0]["server_utc_offset_seconds"] == 3600.0
    assert rows[0]["offset_source"] == "measured_tick"
    assert rows[0]["venue_position_ref"] == "4242"


def test_persist_mt5_deal_without_reason_stays_unknown(monkeypatch):
    import persistence.repositories_trades as trades_repo

    monkeypatch.setattr(trades_repo, "make_live_session",
                        lambda: bind_test_session())
    account = _uid("acct")
    deal = SimpleNamespace(
        ticket=987002, type=1, entry=1, order=556, position_id=4243,
        symbol="BTCUSD", volume=0.07, price=46000.0, commission=0.0,
        swap=0.0, profit=-100.0, time=1796000000.0, currency="USD")
    assert persist_mt5_deal(deal, account_id=account,
                            strategy_id=STRATEGY_V3) is True
    rows = TradeDealRepository(bind_test_session()).list_deals(
        account, limit=10)
    assert len(rows) == 1
    assert rows[0]["close_reason"] is None
    assert rows[0]["close_reason_raw"] is None
    # No measured offset supplied: raw server epoch kept numerically
    # and NAMED unmeasurable, never silently passed off as UTC.
    assert rows[0]["venue_time_raw"] == 1796000000.0
    assert rows[0]["executed_at"] == 1796000000.0
    assert rows[0]["executed_at_clock_source"] == \
        "venue_server_raw_offset_unmeasurable"
    assert rows[0]["server_utc_offset_seconds"] is None
    assert rows[0]["offset_source"] == "offset_unmeasurable"


def test_stop_hit_split_distinguishes_prior_fires():
    day_start, day_end = utc_day_bounds(DAY)
    base = day_start + 3600.0
    events = [
        _event(position_id="P1", action="tp2", kind="opportunity",
               recorded_at=base),
        _event(position_id="P1", action="tp2", kind="fire",
               recorded_at=base + 60.0),
        _event(position_id="P1", action="breakeven", kind="opportunity",
               recorded_at=base),
        _event(position_id="P1", action="breakeven", kind="fire",
               recorded_at=base + 60.0),
        _event(position_id="P3", action="tp2", kind="opportunity",
               recorded_at=base),
    ]
    deals = [
        _deal(position_ref="P1", reason="sl", executed_at=base + 3600.0),
        _deal(position_ref="P2", reason="sl", executed_at=base + 3700.0),
        _deal(position_ref="P3", reason="tp", executed_at=base + 3800.0),
        _deal(position_ref="P4", reason=None, executed_at=base + 3900.0),
    ]
    agg = aggregate_day(events, deals, day_start=day_start, day_end=day_end)
    stop = agg["stop_loss_hit"]
    assert stop["exits"] == 4
    assert stop["hits"] == 2
    assert stop["hit_rate"] == pytest.approx(0.5)
    assert stop["after_tp2"] == 1
    assert stop["after_breakeven"] == 1
    assert stop["nothing_fired"] == 1
    assert stop["unknown_reason"] == 1
    assert agg["actions"]["tp2"]["opportunities"] == 2
    assert agg["actions"]["tp2"]["fires"] == 1
    assert agg["actions"]["tp2"]["missed"] == 1
    assert agg["actions"]["tp2"]["missed_positions"] == ["P3"]


def test_repository_round_trip_and_day_filter():
    session = bind_test_session()
    repo = ManagementProofRepository(session)
    day_start, day_end = utc_day_bounds(DAY)
    event = _event(position_id=_uid("P"), action="tp2", kind="fire",
                   recorded_at=day_start + 100.0)
    repo.save(event)
    repo.save(event)  # idempotent: one row, not two
    rows = repo.list_for_day(day_start, day_end)
    assert [r for r in rows if r["event_id"] == event["event_id"]]
    assert repo.list_for_day(day_start - 86400.0, day_start) == []
    assert repo.list_by_position(event["position_id"])[0]["event_id"] \
        == event["event_id"]


def test_list_exits_filters_by_day_kind_and_account():
    session = bind_test_session()
    repo = TradeDealRepository(session)
    day_start, day_end = utc_day_bounds(DAY)
    account = _uid("acct")
    other = _uid("acct")
    repo.append_deal(_deal(
        position_ref="PX1", reason="sl", kind="exit",
        executed_at=day_start + 100.0, deal_id=f"{account}-d1")
        | {"account_id": account})
    repo.append_deal(_deal(
        position_ref="PX2", reason="sl", kind="entry",
        executed_at=day_start + 200.0, deal_id=f"{account}-d2")
        | {"account_id": account})
    repo.append_deal(_deal(
        position_ref="PX3", reason="sl", kind="exit",
        executed_at=day_start + 300.0, deal_id=f"{account}-d3")
        | {"account_id": other})
    repo.append_deal(_deal(
        position_ref="PX4", reason="sl", kind="exit",
        executed_at=day_start - 100.0, deal_id=f"{account}-d4")
        | {"account_id": account})
    exits = repo.list_exits(day_start, day_end, account_id=account)
    assert [e["venue_position_ref"] for e in exits] == ["PX1"]
    assert exits[0]["close_reason"] == "sl"
    assert exits[0]["close_reason_raw"] == 4
    # The day before holds only the PX4 deal (executed 100s before midnight).
    prev = repo.list_exits(day_start - 86400.0, day_start, account_id=account)
    assert [e["venue_position_ref"] for e in prev] == ["PX4"]


# ---------------------------------------------------------------------------
# (d) reader: aggregation + markdown
# ---------------------------------------------------------------------------


def test_by_strategy_rollup():
    day_start, day_end = utc_day_bounds(DAY)
    base = day_start + 3600.0
    events = [
        _event(position_id="P1", action="tp2", kind="opportunity",
               recorded_at=base, strategy_id=STRATEGY_V3),
        _event(position_id="P1", action="tp2", kind="fire",
               recorded_at=base + 60.0, strategy_id=STRATEGY_V3),
        _event(position_id="P2", action="tp2", kind="opportunity",
               recorded_at=base, strategy_id=STRATEGY_V1),
    ]
    deals = [_deal(position_ref="P1", reason="sl", executed_at=base + 3600.0,
                   strategy_id=STRATEGY_V3)]
    agg = aggregate_day(events, deals, day_start=day_start, day_end=day_end)
    by_strategy = agg["by_strategy"]
    assert by_strategy[STRATEGY_V3]["tp2"] == {
        "opportunities": 1, "fires": 1, "missed": 0}
    assert by_strategy[STRATEGY_V3]["stop_hits"] == 1
    assert by_strategy[STRATEGY_V1]["tp2"] == {
        "opportunities": 1, "fires": 0, "missed": 1}
    assert by_strategy[STRATEGY_V1]["stop_hits"] == 0


def test_render_markdown_section():
    day_start, day_end = utc_day_bounds(DAY)
    base = day_start + 3600.0
    events = [
        _event(position_id="P1", action="tp2", kind="opportunity",
               recorded_at=base),
        _event(position_id="P1", action="tp2", kind="fire",
               recorded_at=base + 60.0),
        build_proof_event(
            account_id=ACCOUNT, symbol="BTCUSD", strategy_id=STRATEGY_V3,
            position_id="P2", action="time_stop", kind="observation",
            detail={"configured": False}, recorded_at=base),
    ]
    deals = [_deal(position_ref="P1", reason="sl", executed_at=base + 3600.0)]
    agg = aggregate_day(events, deals, day_start=day_start, day_end=day_end)
    text = render_markdown(agg, date_label=DAY)
    assert "## Management proof-of-fire — 2026-12-07 (UTC)" in text
    assert "| TP2 partial | 1 | 1 | 0 | 100% |" in text
    assert "Positions with no time-stop configured: 1" in text
    assert "Stop-loss hits: 1 of 1 exits (100%)" in text
    assert "nothing fired before: 0" in text
    assert STRATEGY_V3 in text


def test_render_markdown_empty_day_is_honest():
    day_start, day_end = utc_day_bounds(DAY)
    agg = aggregate_day([], [], day_start=day_start, day_end=day_end)
    text = render_markdown(agg, date_label=DAY)
    assert "nothing to count, not a measured zero" in text
    assert "TP2 partial" not in text


def test_day_bounds_and_previous_day():
    start, end = utc_day_bounds("2026-12-07")
    assert end - start == 86400.0
    assert start == 1796601600.0
    assert previous_utc_day(
        datetime(2026, 12, 8, 1, 0, tzinfo=timezone.utc)) == "2026-12-07"
    with pytest.raises(ValueError):
        utc_day_bounds("not-a-date")
