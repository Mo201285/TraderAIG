"""Per-account growth ledger + baseline fix + 61489176 settlement
(integration-design step 4).

(a) the day's ledger row: equity, realised/unrealised P&L, trips,
    profit factor, drawdown vs peak, milestone + target progress,
    per-strategy rollup, and the unknown list (a field the evidence
    does not establish is None, never a guessed zero);
(b) the 61489176 settlement: realised derived from the venue exit
    deals, the independent price check, reconcile verdicts, and the
    settle itself (dry-run default, apply, idempotent re-run);
(c) the baseline fix: `updated_at` advances on a real update instead
    of staying frozen at seed time;
(d) the ledger repository: round-trip, upsert-by-(account, day),
    and the fail-closed `record_day`;
(e) the MT5 sync restore: the durable row's realised_pnl survives a
    restart rebuild (the terminal reports only unrealised profit);
(f) the fleet rollup and the markdown section the daily review
    pastes in, including the honest empty day.
"""
from __future__ import annotations

import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import update

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import execution.mt5_adapter as adapter_mod  # noqa: E402
from core.contracts import TradeDirection  # noqa: E402
from core.state import CanonicalState, PositionState, state  # noqa: E402
from execution.mt5_adapter import MT5Adapter  # noqa: E402
from operations.growth_ledger import (  # noqa: E402
    compute_day_ledger,
    derive_position_realized_from_deals,
    fleet_day_summary,
    price_check_position_realized,
    reconcile_position_realized,
    record_day,
    render_markdown,
    settle_position_realized,
    utc_day_bounds,
)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models import ChallengeBaselineDB  # noqa: E402
from persistence.repositories import (  # noqa: E402
    ChallengeRepository,
    GrowthLedgerRepository,
)
from persistence.repositories_trades import (  # noqa: E402
    TradeDealRepository,
    TradePositionRepository,
)

ACCOUNT = "1556265"
STRATEGY_V3 = "btcusd:ict_liquidity_sweep_reversal:v3"
STRATEGY_V1 = "btcusd:ict_liquidity_sweep_reversal:v1"
DAY = "2026-12-06"
TICKET = "61489176"


def _uid(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


@pytest.fixture(autouse=True)
def _reset_canonical_state():
    """Hermetic tests: never bleed canonical positions into other files
    via the module-global singleton `state`."""
    state.__dict__.clear()
    state.__dict__.update(CanonicalState().__dict__)
    yield
    state.__dict__.clear()
    state.__dict__.update(CanonicalState().__dict__)


def _day_bounds():
    return utc_day_bounds(DAY)


def _deal(*, deal_id, kind, pnl, qty, price, side, at, fee=0.0, swap=0.0,
          account=ACCOUNT, ticket=TICKET):
    return {
        "deal_id": deal_id, "account_id": account,
        "venue_position_ref": ticket, "symbol": "BTCUSD", "side": side,
        "deal_kind": kind, "qty": qty, "price": price, "fee": fee,
        "swap": swap, "pnl": pnl, "executed_at": at,
    }


def _trip(*, trip_id, net, strategy=STRATEGY_V3, at, status="closed"):
    return {
        "round_trip_id": trip_id, "account_id": ACCOUNT, "symbol": "BTCUSD",
        "strategy_id": strategy, "status": status, "net_pnl": net,
        "closed_at": at,
    }


def _position_row(*, realized=0.0, account=ACCOUNT, ticket=TICKET):
    return {
        "position_id": ticket, "account_id": account, "venue": "mt5",
        "venue_position_ref": ticket, "symbol": "BTCUSD", "side": "buy",
        "status": "open", "volume": 0.07, "entry_price": 44905.5,
        "current_price": 46647.3, "realized_pnl": realized,
        "unrealised_pnl": 139.93, "swap": -2.78,
        "strategy_id": STRATEGY_V3,
    }


# ---------------------------------------------------------------------------
# (a) the day's ledger row
# ---------------------------------------------------------------------------


def test_basic_day_counts_everything():
    day_start, day_end = _day_bounds()
    deals = [
        _deal(deal_id="d-win", kind="exit", pnl=200.0, qty=0.07,
              price=47000.0, side="sell", at=day_start + 3600),
        _deal(deal_id="d-loss", kind="exit", pnl=-50.0, qty=0.07,
              price=46000.0, side="sell", at=day_start + 7200),
    ]
    trips = [
        _trip(trip_id="rt-win", net=200.0, at=day_start + 3600),
        _trip(trip_id="rt-loss", net=-50.0, at=day_start + 7200),
        _trip(trip_id="rt-be", net=0.0, strategy=STRATEGY_V1,
              at=day_start + 10800),
    ]
    row = compute_day_ledger(
        ACCOUNT, DAY, deals=deals, round_trips=trips,
        day_start=day_start, day_end=day_end,
        start_equity=100000.0, equity_start=101000.0,
        equity_end=101150.0, equity_peak=101200.0)
    assert row["realised_pnl_day"] == pytest.approx(150.0)
    assert (row["trips"], row["wins"], row["losses"],
            row["breakevens"]) == (3, 1, 1, 1)
    assert row["profit_factor"] == pytest.approx(4.0)
    assert row["trailing_dd_pct"] == pytest.approx(0.05)
    assert row["static_dd_pct"] == pytest.approx(-1.15)
    assert row["target_progress_pct"] == pytest.approx(0.23)
    assert row["milestone_reached"] is None
    assert row["milestone_next"] == "+50%"
    assert row["per_strategy"][STRATEGY_V3]["trips"] == 2
    assert row["per_strategy"][STRATEGY_V3]["net_pnl"] == pytest.approx(150.0)
    assert row["per_strategy"][STRATEGY_V3]["profit_factor"] == pytest.approx(4.0)
    assert row["per_strategy"][STRATEGY_V1]["breakevens"] == 1
    assert row["unrealised_pnl_day"] is None
    assert row["unknown"] == ["unrealised_pnl_day", "independent_signals",
                              "feed_health_pct", "evaluator_coverage_pct"]


def test_empty_day_is_honest_not_zero():
    day_start, day_end = _day_bounds()
    row = compute_day_ledger(
        ACCOUNT, DAY, deals=[], round_trips=[],
        day_start=day_start, day_end=day_end,
        start_equity=100000.0, equity_start=101000.0,
        equity_end=101000.0, equity_peak=101000.0)
    assert row["trips"] == 0
    assert row["realised_pnl_day"] == 0.0  # no exits: measured zero
    assert row["profit_factor"] is None
    assert row["milestone_reached"] is None


def test_milestone_ladder_and_target_progress():
    day_start, day_end = _day_bounds()
    row = compute_day_ledger(
        ACCOUNT, DAY, deals=[], round_trips=[],
        day_start=day_start, day_end=day_end,
        start_equity=100000.0, equity_start=100000.0,
        equity_end=155000.0, equity_peak=155000.0)
    assert row["milestone_reached"] == "+50%"
    assert row["milestone_next"] == "+100%"
    assert row["target_progress_pct"] == pytest.approx(11.0)


def test_target_reached_caps_progress_at_100():
    day_start, day_end = _day_bounds()
    row = compute_day_ledger(
        ACCOUNT, DAY, deals=[], round_trips=[],
        day_start=day_start, day_end=day_end,
        start_equity=100000.0, equity_start=100000.0,
        equity_end=600000.0, equity_peak=600000.0)
    assert row["milestone_reached"] == "+500%"
    assert row["milestone_next"] is None
    assert row["target_progress_pct"] == pytest.approx(100.0)


def test_incomplete_deal_evidence_makes_realised_unknown():
    day_start, day_end = _day_bounds()
    deals = [_deal(deal_id="d-bad", kind="exit", pnl=None, qty=0.07,
                   price=47000.0, side="sell", at=day_start + 3600)]
    row = compute_day_ledger(
        ACCOUNT, DAY, deals=deals, round_trips=[],
        day_start=day_start, day_end=day_end,
        start_equity=100000.0, equity_end=100000.0)
    assert row["realised_pnl_day"] is None
    assert "realised_pnl_day" in row["unknown"]


def test_deals_and_trips_outside_the_day_are_ignored():
    day_start, day_end = _day_bounds()
    deals = [_deal(deal_id="d-next", kind="exit", pnl=999.0, qty=0.07,
                   price=47000.0, side="sell", at=day_end + 60)]
    trips = [_trip(trip_id="rt-next", net=999.0, at=day_end + 60)]
    row = compute_day_ledger(
        ACCOUNT, DAY, deals=deals, round_trips=trips,
        day_start=day_start, day_end=day_end,
        start_equity=100000.0, equity_end=100000.0)
    assert row["realised_pnl_day"] == 0.0
    assert row["trips"] == 0


def test_profit_factor_undefined_without_losses():
    day_start, day_end = _day_bounds()
    trips = [_trip(trip_id="rt-win", net=120.0, at=day_start + 3600)]
    row = compute_day_ledger(
        ACCOUNT, DAY, deals=[], round_trips=trips,
        day_start=day_start, day_end=day_end,
        start_equity=100000.0, equity_end=100120.0)
    assert row["profit_factor"] is None
    assert row["per_strategy"][STRATEGY_V3]["profit_factor"] is None


def test_unattributed_strategy_bucket():
    day_start, day_end = _day_bounds()
    trips = [_trip(trip_id="rt-x", net=10.0, strategy="",
                   at=day_start + 3600)]
    row = compute_day_ledger(
        ACCOUNT, DAY, deals=[], round_trips=trips,
        day_start=day_start, day_end=day_end,
        start_equity=100000.0, equity_end=100010.0)
    assert row["per_strategy"]["unattributed"]["trips"] == 1


def test_equity_above_peak_is_a_negative_drawdown():
    day_start, day_end = _day_bounds()
    row = compute_day_ledger(
        ACCOUNT, DAY, deals=[], round_trips=[],
        day_start=day_start, day_end=day_end,
        start_equity=100000.0, equity_start=101200.0,
        equity_end=101500.0, equity_peak=101200.0)
    assert row["trailing_dd_pct"] == pytest.approx(-0.3)


def test_unknown_equities_stay_unknown():
    day_start, day_end = _day_bounds()
    row = compute_day_ledger(
        ACCOUNT, DAY, deals=[], round_trips=[],
        day_start=day_start, day_end=day_end)
    assert row["trailing_dd_pct"] is None
    assert row["static_dd_pct"] is None
    assert row["target_progress_pct"] is None
    assert row["milestone_reached"] is None
    assert row["milestone_next"] is None
    for name in ("start_equity", "equity_start", "equity_end",
                 "equity_peak"):
        assert name in row["unknown"]


# ---------------------------------------------------------------------------
# (b) the 61489176 settlement
# ---------------------------------------------------------------------------


def test_derive_61489176_from_exit_deals():
    day_start, _ = _day_bounds()
    entry = _deal(deal_id="49398001", kind="entry", pnl=0.0, qty=0.14,
                  price=44905.5, side="buy", at=day_start + 100)
    exit_deal = _deal(deal_id="49398813", kind="exit", pnl=121.93,
                      qty=0.07, price=46647.3, side="sell",
                      at=day_start + 200)
    total, evidence = derive_position_realized_from_deals([entry, exit_deal])
    assert total == pytest.approx(121.93)
    assert evidence == ["49398813"]


def test_derive_refuses_incomplete_evidence():
    day_start, _ = _day_bounds()
    exit_deal = _deal(deal_id="d-bad", kind="exit", pnl=None, qty=0.07,
                      price=46647.3, side="sell", at=day_start + 200)
    total, _ = derive_position_realized_from_deals([exit_deal])
    assert total is None


def test_derive_no_exits_is_a_measured_zero():
    day_start, _ = _day_bounds()
    entry = _deal(deal_id="49398001", kind="entry", pnl=0.0, qty=0.14,
                  price=44905.5, side="buy", at=day_start + 100)
    total, evidence = derive_position_realized_from_deals([entry])
    assert total == 0.0
    assert evidence == []


def test_price_check_reproduces_the_deal_pnl():
    day_start, _ = _day_bounds()
    entry = [_deal(deal_id="49398001", kind="entry", pnl=0.0, qty=0.14,
                   price=44905.5, side="buy", at=day_start + 100)]
    exits = [_deal(deal_id="49398813", kind="exit", pnl=121.93, qty=0.07,
                   price=46647.3, side="sell", at=day_start + 200)]
    check = price_check_position_realized(entry, exits, contract_size=1.0)
    assert check is not None
    assert check["expected"] == pytest.approx(121.93)
    assert check["actual"] == pytest.approx(121.93)
    assert check["agrees"] is True


def test_price_check_not_applicable_with_two_entries():
    day_start, _ = _day_bounds()
    entries = [
        _deal(deal_id="e1", kind="entry", pnl=0.0, qty=0.07,
              price=44905.5, side="buy", at=day_start + 100),
        _deal(deal_id="e2", kind="entry", pnl=0.0, qty=0.07,
              price=45000.0, side="buy", at=day_start + 150),
    ]
    exits = [_deal(deal_id="x1", kind="exit", pnl=60.0, qty=0.07,
                   price=46000.0, side="sell", at=day_start + 200)]
    assert price_check_position_realized(entries, exits,
                                         contract_size=1.0) is None


def test_price_check_names_a_disagreement():
    day_start, _ = _day_bounds()
    entry = [_deal(deal_id="e1", kind="entry", pnl=0.0, qty=0.14,
                   price=44905.5, side="buy", at=day_start + 100)]
    exits = [_deal(deal_id="x1", kind="exit", pnl=999.0, qty=0.07,
                   price=46647.3, side="sell", at=day_start + 200)]
    check = price_check_position_realized(entry, exits, contract_size=1.0)
    assert check is not None
    assert check["agrees"] is False
    assert check["expected"] == pytest.approx(121.93)
    assert check["actual"] == pytest.approx(999.0)


def test_reconcile_needs_settlement_for_61489176():
    day_start, _ = _day_bounds()
    deals = [
        _deal(deal_id="49398001", kind="entry", pnl=0.0, qty=0.14,
              price=44905.5, side="buy", at=day_start + 100),
        _deal(deal_id="49398813", kind="exit", pnl=121.93, qty=0.07,
              price=46647.3, side="sell", at=day_start + 200),
    ]
    record = reconcile_position_realized(
        _position_row(realized=0.0), deals, contract_size=1.0)
    assert record["needs_settlement"] is True
    assert record["stored_realized"] == pytest.approx(0.0)
    assert record["derived_realized"] == pytest.approx(121.93)
    assert record["delta"] == pytest.approx(121.93)
    assert record["evidence_deal_ids"] == ["49398813"]
    assert record["price_check"]["agrees"] is True


def test_reconcile_already_settled_is_a_noop():
    day_start, _ = _day_bounds()
    deals = [_deal(deal_id="49398813", kind="exit", pnl=121.93, qty=0.07,
                   price=46647.3, side="sell", at=day_start + 200)]
    record = reconcile_position_realized(_position_row(realized=121.93),
                                         deals)
    assert record["needs_settlement"] is False
    assert record["price_check"] is None  # no contract size: not run


def test_reconcile_incomplete_evidence_refuses():
    day_start, _ = _day_bounds()
    deals = [_deal(deal_id="d-bad", kind="exit", pnl=None, qty=0.07,
                   price=46647.3, side="sell", at=day_start + 200)]
    record = reconcile_position_realized(_position_row(realized=0.0), deals)
    assert record["needs_settlement"] is False
    assert "incomplete" in record["reason"]


def _seed_61489176(session, account):
    """Durable 61489176 shape: stored realized 0.0, one TP2 exit deal
    of +121.93. The ticket is unique per call: the test session is
    shared, and a position id belongs to exactly one account, so two
    tests seeding the same ticket with different accounts would trip
    the repository's no-move rule. Returns the ticket."""
    ticket = _uid("pos")
    TradePositionRepository(session).save_position(
        _position_row(realized=0.0, account=account, ticket=ticket))
    day_start, _ = _day_bounds()
    for deal in (
        _deal(deal_id="49398001", kind="entry", pnl=0.0, qty=0.14,
              price=44905.5, side="buy", at=day_start + 100,
              account=account, ticket=ticket),
        _deal(deal_id="49398813", kind="exit", pnl=121.93, qty=0.07,
              price=46647.3, side="sell", at=day_start + 200,
              account=account, ticket=ticket),
    ):
        TradeDealRepository(session).append_deal({
            **deal, "venue_deal_ref": f"mt5:{deal['deal_id']}",
        })
    return ticket


def test_settle_dry_run_changes_nothing_then_applies():
    session = bind_test_session()
    account = _uid("settle-acct")
    ticket = _seed_61489176(session, account)

    dry = settle_position_realized(ticket, session=session, dry_run=True,
                                   contract_size=1.0)
    assert dry["needs_settlement"] is True
    assert dry["applied"] is False
    stored = TradePositionRepository(session).get_position(ticket)
    assert stored["realized_pnl"] == pytest.approx(0.0)

    applied = settle_position_realized(ticket, session=session,
                                       dry_run=False, contract_size=1.0)
    assert applied["applied"] is True
    assert applied["derived_realized"] == pytest.approx(121.93)
    stored = TradePositionRepository(session).get_position(ticket)
    assert stored["realized_pnl"] == pytest.approx(121.93)
    assert stored["symbol"] == "BTCUSD"  # read-modify-write: intact
    assert stored["status"] == "open"

    again = settle_position_realized(ticket, session=session,
                                     dry_run=False, contract_size=1.0)
    assert again["needs_settlement"] is False
    assert again["applied"] is False


def test_settle_missing_position_refuses():
    session = bind_test_session()
    record = settle_position_realized(_uid("no-such-ticket"),
                                      session=session, dry_run=False)
    assert record["applied"] is False
    assert record["needs_settlement"] is False
    assert "no durable position row" in record["reason"]


# ---------------------------------------------------------------------------
# (c) the baseline fix
# ---------------------------------------------------------------------------


def test_baseline_updated_at_advances_on_a_real_update():
    session = bind_test_session()
    account = _uid("baseline-acct")
    repo = ChallengeRepository(session)
    repo.save_baseline({
        "account_id": account, "start_equity": 100000.0,
        "equity_low": 99284.47, "equity_peak": 101364.94,
        "day_start_equity": 101162.45, "day_epoch": 20795,
        "trading_days": 6, "origin": "declared",
        "seeded_at": 1764713420.0,
    })
    # Freeze the stamp at the seed time, the live bug's shape.
    session.execute(update(ChallengeBaselineDB).where(
        ChallengeBaselineDB.account_id == account
    ).values(updated_at=1764713420.0))
    session.commit()
    session.expire_all()
    assert session.get(ChallengeBaselineDB, account).updated_at == 1764713420.0

    repo.save_baseline({
        "account_id": account, "start_equity": 100000.0,
        "equity_low": 99007.02, "equity_peak": 101364.94,
        "day_start_equity": 101162.45, "day_epoch": 20796,
        "trading_days": 7, "origin": "declared",
        "seeded_at": 1764713420.0,
    })
    session.expire_all()
    updated = session.get(ChallengeBaselineDB, account).updated_at
    assert updated > 1764713420.0
    assert session.get(ChallengeBaselineDB, account).equity_low == pytest.approx(99007.02)


# ---------------------------------------------------------------------------
# (d) the ledger repository
# ---------------------------------------------------------------------------


def _computed_row(account, day, realized=150.0):
    """A computed row whose realised P&L is genuinely the sum of one
    exit deal (not an overridden field)."""
    day_start, day_end = utc_day_bounds(day)
    deals = [_deal(deal_id=f'd-{day}-{realized}', kind='exit', pnl=realized,
                   qty=0.07, price=47000.0, side='sell',
                   at=day_start + 3600, account=account)]
    return compute_day_ledger(
        account, day, deals=deals, round_trips=[],
        day_start=day_start, day_end=day_end,
        start_equity=100000.0, equity_start=101000.0,
        equity_end=101000.0 + realized, equity_peak=101200.0)


def test_ledger_repo_round_trip_and_fleet_read():
    session = bind_test_session()
    repo = GrowthLedgerRepository(session)
    account_a = _uid("ledger-a")
    account_b = _uid("ledger-b")
    repo.save_day(_computed_row(account_a, "2026-12-06", realized=150.0))
    repo.save_day(_computed_row(account_b, "2026-12-06", realized=-50.0))
    repo.save_day(_computed_row(account_a, "2026-12-07", realized=20.0))

    row = repo.get_day(account_a, "2026-12-06")
    assert row is not None
    assert row["realised_pnl_day"] == pytest.approx(150.0)
    assert row["target_ratio"] == pytest.approx(6.0)
    assert row["trailing_dd_budget_pct"] == pytest.approx(10.0)

    history = repo.list_for_account(account_a)
    assert [r["day"] for r in history] == ["2026-12-06", "2026-12-07"]

    fleet = repo.list_for_day("2026-12-06")
    assert {r["account_id"] for r in fleet} == {account_a, account_b}
    assert repo.get_day(account_a, "2026-12-05") is None


def test_ledger_repo_upsert_rewrites_the_same_day():
    session = bind_test_session()
    repo = GrowthLedgerRepository(session)
    account = _uid("ledger-upsert")
    repo.save_day(_computed_row(account, "2026-12-06", realized=150.0))
    repo.save_day(_computed_row(account, "2026-12-06", realized=175.0))
    assert repo.get_day(account, "2026-12-06")["realised_pnl_day"] == pytest.approx(175.0)
    assert len(repo.list_for_account(account)) == 1


def test_record_day_is_fail_closed():
    session = bind_test_session()
    assert record_day({"day": "2026-12-06"}, session=session) is False
    account = _uid("ledger-record")
    assert record_day(_computed_row(account, "2026-12-06"),
                       session=session) is True
    assert GrowthLedgerRepository(session).get_day(
        account, "2026-12-06") is not None


# ---------------------------------------------------------------------------
# (e) the MT5 sync restore
# ---------------------------------------------------------------------------


def _make_fake_mt5():
    mt5 = SimpleNamespace()
    mt5.TRADE_ACTION_DEAL = 1
    mt5.ORDER_TYPE_BUY = 0
    mt5.ORDER_TYPE_SELL = 1
    mt5.ORDER_TIME_GTC = 0
    mt5.ORDER_FILLING_IOC = 1
    mt5.ORDER_FILLING_FOK = 0
    mt5.ORDER_FILLING_RETURN = 2
    mt5.ORDER_FILLING_BOC = 3
    mt5.TIMEFRAME_M1 = 1
    mt5.TIMEFRAME_M5 = 5
    mt5.TIMEFRAME_M15 = 15
    mt5.TIMEFRAME_H1 = 16385
    mt5.TRADE_RETCODE_DONE = 10009
    mt5.last_error = lambda: (10011, "no error")
    mt5.initialize = lambda **kw: True
    mt5.shutdown = lambda: None
    mt5.symbol_select = lambda sym, select: True
    mt5.terminal_info = lambda: SimpleNamespace(
        name="fake", trade_allowed=True, connected=True)
    # Matching live identity for _live_creds: sync paths re-verify it
    # per cycle (identity gate), so the fake must report it.
    mt5.account_info = lambda: SimpleNamespace(
        login=123456, server="Broker-Demo")
    return mt5


def _live_creds(monkeypatch):
    monkeypatch.setattr(adapter_mod, "settings", SimpleNamespace(mt5=SimpleNamespace(
        login=123456, password="secret", server="Broker-Demo",
        terminal_path="D:\\One\\mt5-portable\\terminal64.exe")))


def test_durable_realized_read_returns_the_stored_value():
    session = bind_test_session()
    account = _uid("restore-acct")
    ticket = _uid("pos")
    TradePositionRepository(session).save_position(
        _position_row(realized=121.93, account=account, ticket=ticket))
    adapter = MT5Adapter()
    repo = TradePositionRepository(session)
    assert adapter._durable_realized_pnl(ticket, repo=repo) == pytest.approx(121.93)
    assert adapter._durable_realized_pnl(_uid("no-such"), repo=repo) == 0.0


def test_durable_realized_read_is_fail_closed():
    adapter = MT5Adapter()

    class _RaisingRepo:
        def get_position(self, position_id):
            raise RuntimeError("store down")

    assert adapter._durable_realized_pnl(TICKET, repo=_RaisingRepo()) == 0.0


def test_sync_restores_durable_realized_after_a_restart(monkeypatch):
    """A restart rebuilds memory from the terminal (unrealised only);
    the sync must bring the durable +121.93 back instead of leaving
    0.0 for the next persist to clobber."""
    _live_creds(monkeypatch)
    adapter = MT5Adapter()
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    fake.positions_get = lambda: [SimpleNamespace(
        ticket=9002, symbol="XAUUSD", type=0, volume=0.1,
        price_open=2000.0, price_current=2005.0, sl=1990.0, tp=2020.0,
        time=1000, profit=50.0, swap=-1.2)]
    # The durable row remembers the partial; memory does not.
    monkeypatch.setattr(adapter, "_durable_realized_pnl",
                        lambda ticket, repo=None: 121.93)

    adapter.sync_positions()

    synced = state.get_position("9002")
    assert synced.realized_pnl == pytest.approx(121.93)
    assert synced.unrealized_pnl == pytest.approx(50.0)
    assert synced.swap == pytest.approx(-1.2)


def test_sync_keeps_the_higher_in_memory_value(monkeypatch):
    """When memory already holds more than the durable row (a partial
    booked this cycle), the sync keeps memory's value."""
    _live_creds(monkeypatch)
    adapter = MT5Adapter()
    fake = _make_fake_mt5()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    fake.positions_get = lambda: [SimpleNamespace(
        ticket=9002, symbol="XAUUSD", type=0, volume=0.1,
        price_open=2000.0, price_current=2005.0, sl=1990.0, tp=2020.0,
        time=1000, profit=50.0, swap=-1.2)]
    state.add_position(PositionState(
        position_id="9002", symbol="XAUUSD", direction=TradeDirection.LONG,
        volume=0.1, entry_price=2000.0, current_price=2005.0))
    state.settle_realized("9002", 200.0)
    monkeypatch.setattr(adapter, "_durable_realized_pnl",
                        lambda ticket, repo=None: 121.93)

    adapter.sync_positions()

    assert state.get_position("9002").realized_pnl == pytest.approx(200.0)


# ---------------------------------------------------------------------------
# (f) fleet rollup and markdown
# ---------------------------------------------------------------------------


def test_fleet_summary_sums_without_blending():
    rows = [
        _computed_row(_uid("fleet-a"), "2026-12-06", realized=150.0),
        _computed_row(_uid("fleet-b"), "2026-12-06", realized=-50.0),
    ]
    rows[0]["trailing_dd_pct"] = 0.5
    rows[1]["trailing_dd_pct"] = 2.5
    fleet = fleet_day_summary(rows)
    assert fleet["accounts"] == 2
    assert fleet["total_realised_pnl"] == pytest.approx(100.0)
    assert fleet["worst_trailing_dd_pct"] == pytest.approx(2.5)
    assert set(fleet["per_account"]) == {rows[0]["account_id"],
                                         rows[1]["account_id"]}


def test_render_empty_day_is_honest():
    text = render_markdown([], day="2026-12-06")
    assert "nothing measured" in text


def test_render_row_names_account_and_milestone():
    day_start, day_end = _day_bounds()
    row = compute_day_ledger(
        ACCOUNT, DAY, deals=[], round_trips=[],
        day_start=day_start, day_end=day_end,
        start_equity=100000.0, equity_start=100000.0,
        equity_end=155000.0, equity_peak=155000.0)
    text = render_markdown([row], day=DAY)
    assert ACCOUNT in text
    assert "+50%" in text
    assert "155,000.00" in text
