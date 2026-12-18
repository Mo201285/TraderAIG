"""Tests for the LiveEngine attribution backfill (pre-restart positions).

The backfill restores management meta for open positions whose fills were
recorded under a random UUID ticket: order row (by venue ticket) ->
candidate_id -> decision-ledger record -> board attribution.
"""
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

sys.path.insert(0, ".")
from core.market_plane import MarketPlane
from core.state import CanonicalState, PositionState, TradeDirection
from operations.live_engine import LiveEngine


class _FakeBoard:
    def __init__(self, meta=None):
        self._meta = dict(meta or {})

    def attribution_for(self, position_id):
        return dict(self._meta.get(position_id, {}))

    def attribute_ticket(self, position_id, meta):
        self._meta[position_id] = dict(meta)


class _FakeLedger:
    def __init__(self, by_candidate=None):
        self._by_candidate = by_candidate or {}
        self.load_calls = 0

    def load_from_db(self):
        self.load_calls += 1

    def by_candidate(self, candidate_id):
        return list(self._by_candidate.get(candidate_id, []))


class _FakeAdapter:
    def __init__(self):
        self.connected = True
        self.fetch_candles = MagicMock()

    def account_id(self):
        return "acct-1"

    def sync_positions(self):
        return []

    def sync_account(self):
        return None

    def sync_market(self, symbol):
        pass

    def sync_history(self, days=None):
        pass

    def place_position(self, candidate, decision_kind, **kwargs):
        return None


def _pos(position_id):
    return PositionState(
        position_id=position_id, symbol="BTCUSD",
        direction=TradeDirection.LONG, volume=0.13, entry_price=45000.0,
        current_price=46000.0, sl=44000.0, tp=47000.0, unrealized_pnl=0.0,
        open_time=1000.0)


def _engine(state, board, ledger):
    return LiveEngine(
        symbols=["BTCUSD"], adapter=_FakeAdapter(), account_id="acct-1",
        school_board_ref=board, ledger_ref=ledger, state_ref=state,
        plane=MarketPlane(), history_sync_enabled=False)


def _ladder_meta():
    return {"ladder": [{"price": 44911.33, "fraction": 0.5},
                       {"price": 45400.0, "fraction": 0.5}],
            "school_id": "institutional", "pattern": "absorption",
            "strategy_id": "btcusd:ict_liquidity_sweep_reversal:v3"}


def test_backfill_restores_ladder_from_ledger():
    state = CanonicalState()
    state.add_position(_pos("61496576"))
    board = _FakeBoard()
    record = SimpleNamespace(metadata=dict(_ladder_meta()))
    ledger = _FakeLedger({"cand-1": [record]})
    engine = _engine(state, board, ledger)

    def lookup(account_id, pid):
        return {"candidate_id": "cand-1", "venue_order_ref": pid}

    result = engine._backfill_attribution(order_lookup=lookup)

    assert result["resolved"] == 1
    assert board.attribution_for("61496576")["ladder"][1]["price"] == 45400.0
    # Second cycle: already attributed, no further lookup.
    result2 = engine._backfill_attribution(order_lookup=lookup)
    assert result2["resolved"] == 0


def test_backfill_skips_position_with_no_record():
    state = CanonicalState()
    state.add_position(_pos("manual-1"))
    board = _FakeBoard()
    ledger = _FakeLedger({})
    engine = _engine(state, board, ledger)
    calls = []

    def lookup(account_id, pid):
        calls.append(pid)
        return None

    engine._backfill_attribution(order_lookup=lookup)
    assert board.attribution_for("manual-1") == {}
    # Marked attempted: not looked up again.
    engine._backfill_attribution(order_lookup=lookup)
    assert calls == ["manual-1"]


def test_backfill_retries_a_failed_lookup_next_cycle():
    state = CanonicalState()
    state.add_position(_pos("61496577"))
    board = _FakeBoard()
    ledger = _FakeLedger({})
    engine = _engine(state, board, ledger)
    calls = {"n": 0}

    def lookup(account_id, pid):
        calls["n"] += 1
        raise RuntimeError("db down")

    engine._backfill_attribution(order_lookup=lookup)
    engine._backfill_attribution(order_lookup=lookup)
    assert calls["n"] == 2
    assert board.attribution_for("61496577") == {}
