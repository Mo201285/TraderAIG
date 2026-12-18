"""Tests for the venue-neutral trade schema.

Grouped by the property under test rather than by class, because the properties
are the reason the schema exists:

* nothing is lost  -- a legitimate zero survives a round trip
* nothing is invented -- an unreported value is absent, not defaulted
* nothing is duplicated -- re-ingesting a fill does not double history
* nothing leaks -- a read cannot cross an account boundary
* nothing is unreachable from history -- a restart can rebuild from rows

The "nothing is invented" group is the important one. Every failure there would
look like a *correct* number, which is why each has a test that fails loudly.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from execution.normalize import (  # noqa: E402
    build_round_trip,
    canonical_order_status,
    canonical_order_type,
    canonical_position_status,
    canonical_side,
    normalize_deal,
    normalize_order,
    normalize_position,
    unmapped_venue_fields,
)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models_trades import (  # noqa: E402
    RoundTripRecord,
    TradeCycleRecord,
    TradeDealRecord,
    TradeOrderRecord,
    TradePositionRecord,
)
from persistence.repositories_trades import (  # noqa: E402
    RoundTripRepository,
    TradeCycleRepository,
    TradeDealRepository,
    TradeOrderRepository,
    TradePositionRepository,
    cycle_from_round_trips,
)


ACCOUNT = "acct-1"
OTHER = "acct-2"


@pytest.fixture
def session():
    s = bind_test_session()
    from sqlalchemy import delete

    for model in (TradeCycleRecord, RoundTripRecord, TradePositionRecord,
                  TradeDealRecord, TradeOrderRecord):
        s.execute(delete(model))
    s.commit()
    return s


@pytest.fixture
def orders(session):
    return TradeOrderRepository(session)


@pytest.fixture
def deals(session):
    return TradeDealRepository(session)


@pytest.fixture
def positions(session):
    return TradePositionRepository(session)


@pytest.fixture
def round_trips(session):
    return RoundTripRepository(session)


# -- schema ---------------------------------------------------------------


def test_trade_tables_exist():
    from sqlalchemy import inspect

    s = bind_test_session()
    tables = set(inspect(s.get_bind()).get_table_names())
    for expected in ("orders", "deals", "positions", "round_trips",
                     "trade_cycles"):
        assert expected in tables


def test_trade_tables_carry_no_foreign_keys():
    def fks(model):
        return [c.name for c in model.__table__.columns if list(c.foreign_keys)]

    for model in (TradeOrderRecord, TradeDealRecord, TradePositionRecord,
                  RoundTripRecord, TradeCycleRecord):
        assert fks(model) == []


# -- nothing is lost ------------------------------------------------------


def test_a_real_zero_survives_the_round_trip(orders):
    """Zero is a measurement. A truthiness filter turns it into NULL."""
    row = orders.save_order(dict(
        order_id="o1", account_id=ACCOUNT, venue="mt5", symbol="EURUSD",
        side="buy", order_type="market", status="filled",
        requested_qty=0.0, filled_qty=0.0, fee_amount=0.0,
        avg_fill_price=1.0850))
    assert row["requested_qty"] == 0.0
    assert row["fee_amount"] == 0.0
    assert row["avg_fill_price"] == 1.0850
    assert orders.get_order(ACCOUNT, "o1")["requested_qty"] == 0.0


def test_order_found_by_venue_ref_not_order_id(orders):
    """The venue ticket is the lookup key that survives a restart:
    the canonical position's order_id is rebuilt from the broker row,
    so the order link has to go through the venue ref instead."""
    orders.save_order(dict(
        order_id="o-venue-1", account_id=ACCOUNT, venue="mt5", symbol="BTCUSD",
        side="buy", order_type="market", status="filled",
        venue_order_ref="61496576", candidate_id="cand-venue-1"))
    found = orders.get_order_by_venue_ref(ACCOUNT, "61496576")
    assert found is not None
    assert found["order_id"] == "o-venue-1"
    assert found["candidate_id"] == "cand-venue-1"
    assert orders.get_order_by_venue_ref(OTHER, "61496576") is None
    assert orders.get_order_by_venue_ref(ACCOUNT, "no-such-ticket") is None
    assert orders.get_order_by_venue_ref(ACCOUNT, "") is None


def test_breakeven_round_trip_is_breakeven_not_missing(round_trips):
    saved = round_trips.save_round_trip(dict(
        round_trip_id="rt1", account_id=ACCOUNT, venue="mt5", symbol="EURUSD",
        side="buy", opened_at=100.0, closed_at=200.0, net_pnl=0.0,
        gross_pnl=0.0, quantity=0.1))
    assert saved["outcome"] == "breakeven"
    assert saved["net_pnl"] == 0.0


def test_partial_close_pnl_accumulates_rather_than_overwrites(positions):
    """Realized P&L is a running total, not a snapshot.

    Replacing it with the latest partial close is the same bug class as a
    regenerated challenge baseline: a restart or a resync loses history.
    """
    positions.save_position(dict(
        position_id="p1", account_id=ACCOUNT, venue="mt5", symbol="EURUSD",
        side="buy", status="open", realized_pnl=40.0))
    positions.save_position(dict(
        position_id="p1", account_id=ACCOUNT, venue="mt5", symbol="EURUSD",
        side="buy", status="open", realized_pnl=65.0))
    assert positions.list_positions(ACCOUNT)[0]["realized_pnl"] == 65.0


# -- nothing is invented --------------------------------------------------


def test_an_unreported_fee_is_absent_not_zero(orders):
    row = orders.save_order(dict(
        order_id="o2", account_id=ACCOUNT, venue="okx", symbol="BTC/USDT",
        side="buy", order_type="market", status="pending"))
    assert row["fee_amount"] is None


def test_a_venue_that_reports_no_pnl_does_not_get_zero(deals):
    row = deals.append_deal(dict(
        deal_id="d1", account_id=ACCOUNT, venue="okx", venue_deal_ref="55",
        symbol="BTC/USDT", side="buy", deal_kind="entry", qty=0.5, price=60.0))
    assert row["pnl"] is None


def test_unreported_excursion_stays_unknown(round_trips):
    saved = round_trips.save_round_trip(dict(
        round_trip_id="rt2", account_id=ACCOUNT, venue="mt5", symbol="X",
        side="buy", opened_at=1.0, closed_at=2.0, net_pnl=10.0))
    assert saved["mae"] is None
    assert saved["mfe"] is None


def test_unrecognised_side_is_not_guessed_to_flat():
    """Defaulting to FLAT removes a live exposure from every risk check."""
    assert canonical_side("long-ish") is None
    assert canonical_side("") is None


def test_unrecognised_status_is_not_a_confident_pending():
    assert canonical_order_status("queued-somehow") is None
    assert canonical_order_type("iceberg") is None
    assert canonical_position_status("draining") is None


def test_a_boolean_is_not_a_quantity():
    """`True` is a valid float in Python and a meaningless order size."""
    row = normalize_deal({"volume": True}, venue="okx", account_id=ACCOUNT)
    assert row["qty"] is None


def test_a_venue_alias_reporting_zero_is_not_read_as_absent():
    """`raw.get("qty") or raw.get("volume")` is not "prefer qty, else volume".

    Zero is a value these venues really do report: an order cancelled before it
    filled, a position closed flat, a deal booked at no fee. Truthiness sends
    those rows past the alias they came in on and lands on `None` -- the absence
    of a measurement -- so every breakeven trade reads as unpriced and every
    zero-fee deal reads as one whose fee was never disclosed.
    """
    order = normalize_order({"side": "buy", "qty": 0.0, "price": 0.0,
                             "filled_qty": 0.0, "filled_price": 0.0,
                             "commission": 0.0, "stop_price": 0.0},
                            venue="okx", account_id=ACCOUNT, order_id="o1")
    assert order["requested_qty"] == 0.0
    assert order["limit_price"] == 0.0
    assert order["filled_qty"] == 0.0
    assert order["avg_fill_price"] == 0.0
    assert order["fee_amount"] == 0.0
    assert order["stop_price"] == 0.0

    deal = normalize_deal({"side": "buy", "qty": 0.0, "price": 0.0,
                           "fee": 0.0, "pnl": 0.0},
                          venue="okx", account_id=ACCOUNT, deal_id="d1")
    assert (deal["qty"], deal["price"], deal["fee"], deal["pnl"]) == (
        0.0, 0.0, 0.0, 0.0)

    position = normalize_position({"side": "buy", "volume": 0.0,
                                   "entry_price": 0.0,
                                   "unrealized_pnl": 0.0,
                                   "realized_pnl": 0.0},
                                  venue="okx", account_id=ACCOUNT,
                                  position_id="p1")
    assert (position["volume"], position["entry_price"],
            position["unrealized_pnl"], position["realized_pnl"]) == (
        0.0, 0.0, 0.0, 0.0)


def test_an_absent_measurement_is_still_absent_after_the_alias_fix():
    """The other half: fixing zero must not invent a value either."""
    order = normalize_order({"side": "buy"}, venue="okx",
                            account_id=ACCOUNT, order_id="o1")
    assert order["requested_qty"] is None
    assert order["limit_price"] is None
    assert order["avg_fill_price"] is None
    assert order["fee_amount"] is None


def test_a_zero_quantity_leg_does_not_inherit_the_other_legs_size():
    """A zero-quantity fill is reported, not replaced by its counterparty."""
    trip = build_round_trip(
        normalize_deal({"side": "buy", "qty": 0.0, "price": 1.0},
                       venue="mt5", account_id=ACCOUNT, deal_id="e1"),
        normalize_deal({"side": "sell", "qty": 2.0, "price": 2.0},
                       venue="mt5", account_id=ACCOUNT, deal_id="x1"))
    assert trip["quantity"] == 0.0


def test_flat_fill_is_a_balance_movement_not_a_trade(deals):
    """A flat fill is money moving, not a position opened."""
    row = deals.append_deal(dict(
        deal_id="d2", account_id=ACCOUNT, venue="mt5", venue_deal_ref="56",
        symbol="BTC", side="flat", deal_kind="balance", qty=0.0))
    assert row["deal_kind"] == "balance"
    assert [d["deal_id"] for d in deals.list_deals(ACCOUNT)] == ["d2"]


def test_deal_kind_is_derived_from_the_venue_entry_flag():
    assert normalize_deal({"entry": 0}, venue="mt5", account_id=ACCOUNT)[
        "deal_kind"] == "entry"
    assert normalize_deal({"entry": 1}, venue="mt5", account_id=ACCOUNT)[
        "deal_kind"] == "exit"
    assert normalize_deal({"entry": 3}, venue="mt5", account_id=ACCOUNT)[
        "deal_kind"] == "exit"


# -- nothing is duplicated ------------------------------------------------


def test_reingesting_a_fill_does_not_duplicate_history(deals):
    """Reconciliation re-reads the same deal history every cycle."""
    payload = dict(account_id=ACCOUNT, venue="mt5", venue_deal_ref="77",
                   symbol="EURUSD", side="buy", deal_kind="entry", qty=0.1,
                   price=1.0850)
    first = deals.append_deal(dict(payload))
    second = deals.append_deal(dict(payload))
    assert first["created"] is True
    assert second["created"] is False
    assert second["deal_id"] == first["deal_id"]
    assert len(deals.list_deals(ACCOUNT)) == 1


def test_an_absent_venue_deal_id_does_not_deduplicate(deals):
    """Two fills with no venue id are two fills.

    Collapsing them on a NULL id would lose a trade the broker cannot re-send.
    """
    deals.append_deal(dict(deal_id="d3", account_id=ACCOUNT, venue="sim",
                           symbol="X", side="buy", qty=1.0))
    deals.append_deal(dict(deal_id="d4", account_id=ACCOUNT, venue="sim",
                           symbol="X", side="buy", qty=1.0))
    assert len(deals.list_deals(ACCOUNT)) == 2


def test_two_unsubmitted_orders_coexist(orders):
    """`''` is not a neutral placeholder in a uniqueness-constrained column.

    Treating absence as empty string would let exactly one simulated order exist
    per venue and reject the rest as duplicates.
    """
    orders.save_order(dict(order_id="s1", account_id=ACCOUNT, venue="sim",
                           symbol="X", side="buy", order_type="market",
                           status="pending", venue_order_ref=""))
    orders.save_order(dict(order_id="s2", account_id=ACCOUNT, venue="sim",
                           symbol="X", side="buy", order_type="market",
                           status="pending", venue_order_ref=""))
    assert orders.get_order(ACCOUNT, "s1")["venue_order_ref"] is None
    assert orders.get_order(ACCOUNT, "s2")["venue_order_ref"] is None
    assert len(orders.list_orders(ACCOUNT)) == 2


def test_a_venue_ticket_cannot_be_claimed_by_two_orders(orders):
    """One ticket is one order, and the refusal names both sides.

    The alternative -- letting the UNIQUE constraint raise -- surfaces a SQLite
    implementation message to a caller who passed two ordinary-looking order ids
    and needs to be told which one already holds the ticket.
    """
    orders.save_order(dict(order_id="t1", account_id=ACCOUNT, venue="mt5",
                           venue_order_ref="500", symbol="EURUSD", side="buy",
                           order_type="market", status="submitted"))
    with pytest.raises(ValueError) as excinfo:
        orders.save_order(dict(order_id="t2", account_id=ACCOUNT, venue="mt5",
                               venue_order_ref="500", symbol="EURUSD",
                               side="buy", order_type="market",
                               status="filled"))
    assert "t1" in str(excinfo.value)
    assert "500" in str(excinfo.value)
    assert len(orders.list_orders(ACCOUNT)) == 1


def test_resaving_the_same_order_id_advances_its_status(orders):
    """An order progresses; that is an update, not a new row."""
    orders.save_order(dict(order_id="t1", account_id=ACCOUNT, venue="mt5",
                           venue_order_ref="500", symbol="EURUSD", side="buy",
                           order_type="market", status="submitted"))
    updated = orders.save_order(dict(order_id="t1", account_id=ACCOUNT,
                                    venue="mt5", venue_order_ref="500",
                                    symbol="EURUSD", side="buy",
                                    order_type="market", status="filled"))
    assert updated["status"] == "filled"
    assert len(orders.list_orders(ACCOUNT)) == 1


def test_the_same_ticket_on_two_accounts_is_two_orders(orders):
    """An MT5 ticket is unique per server, not globally.

    Two brokers both issuing #1234 must not collide.
    """
    orders.save_order(dict(order_id="t1", account_id=ACCOUNT, venue="mt5",
                           venue_order_ref="1234", symbol="X", side="buy",
                           order_type="market", status="filled"))
    orders.save_order(dict(order_id="t2", account_id=OTHER, venue="mt5",
                           venue_order_ref="1234", symbol="X", side="buy",
                           order_type="market", status="filled"))
    assert len(orders.list_orders(ACCOUNT)) == 1
    assert len(orders.list_orders(OTHER)) == 1


# -- nothing leaks --------------------------------------------------------


def test_a_read_cannot_cross_an_account_boundary(orders):
    orders.save_order(dict(order_id="o1", account_id=ACCOUNT, venue="mt5",
                           symbol="EURUSD", side="buy", order_type="market",
                           status="filled"))
    assert orders.get_order(OTHER, "o1") is None


def test_listing_is_scoped(orders):
    orders.save_order(dict(order_id="o1", account_id=ACCOUNT, venue="mt5",
                           symbol="EURUSD", side="buy", order_type="market",
                           status="filled"))
    orders.save_order(dict(order_id="o2", account_id=OTHER, venue="mt5",
                           symbol="EURUSD", side="buy", order_type="market",
                           status="filled"))
    assert [o["order_id"] for o in orders.list_orders(ACCOUNT)] == ["o1"]


def test_positions_and_round_trips_are_scoped_too(session, positions,
                                                 round_trips):
    positions.save_position(dict(position_id="p1", account_id=ACCOUNT,
                                 venue="mt5", symbol="X", side="buy",
                                 status="open"))
    positions.save_position(dict(position_id="p2", account_id=OTHER,
                                 venue="mt5", symbol="X", side="buy",
                                 status="open"))
    assert len(positions.list_positions(ACCOUNT)) == 1

    round_trips.save_round_trip(dict(round_trip_id="r1", account_id=ACCOUNT,
                                     venue="mt5", symbol="X", side="buy",
                                     opened_at=1.0, closed_at=2.0,
                                     net_pnl=5.0))
    assert len(round_trips.list_round_trips(ACCOUNT)) == 1


def test_an_order_cannot_be_moved_between_accounts(orders):
    """The same isolation boundary the positions and round trips hold.

    An order update that could change `account_id` would let a row walk from one
    account's ledger into another's, which is the one thing account scoping
    exists to prevent, so the update is refused rather than applied.
    """
    orders.save_order(dict(order_id="o1", account_id=ACCOUNT, venue="mt5",
                           symbol="X", side="buy"))
    with pytest.raises(ValueError):
        orders.save_order(dict(order_id="o1", account_id=OTHER, venue="mt5",
                               symbol="X", side="buy"))
    assert orders.get_order(ACCOUNT, "o1")["account_id"] == ACCOUNT


def test_updating_an_order_keeps_the_fields_it_did_not_mention(orders):
    """A partial status sync must not blank out prices and quantities.

    The payload a progress update carries is a subset of the one that created
    the row, and writing `None` over every numeric column the update did not
    mention would erase the limit price and fill price the same row already had.
    """
    orders.save_order(dict(order_id="o1", account_id=ACCOUNT, venue="mt5",
                           symbol="EURUSD", side="buy", order_type="limit",
                           limit_price=1.0850, requested_qty=0.5,
                           submitted_at=100.0))
    updated = orders.save_order(dict(order_id="o1", account_id=ACCOUNT,
                                     status="filled"))
    assert updated["limit_price"] == 1.0850
    assert updated["requested_qty"] == 0.5
    assert updated["submitted_at"] == 100.0
    assert updated["status"] == "filled"


def test_a_position_sync_does_not_forget_its_entry_price(positions):
    """A live sync reports the current price; it does not restate the whole row.

    A position whose entry price was blanked cannot be turned back into a round
    trip, so the entry price has to survive a save that did not mention it.
    """
    positions.save_position(dict(position_id="p1", account_id=ACCOUNT,
                                 venue="mt5", symbol="EURUSD", side="buy",
                                 volume=0.5, entry_price=1.0850,
                                 unrealized_pnl=12.0))
    synced = positions.save_position(dict(position_id="p1",
                                          account_id=ACCOUNT,
                                          current_price=1.0900))
    assert synced["entry_price"] == 1.0850
    assert synced["volume"] == 0.5
    assert synced["current_price"] == 1.0900
    assert synced["unrealized_pnl"] == 12.0


def test_a_position_cannot_be_moved_between_accounts(positions):
    positions.save_position(dict(position_id="p1", account_id=ACCOUNT,
                                 venue="mt5", symbol="X", side="buy",
                                 status="open"))
    with pytest.raises(ValueError):
        positions.save_position(dict(position_id="p1", account_id=OTHER,
                                     venue="mt5", symbol="X", side="buy"))


def test_a_round_trip_cannot_be_moved_between_accounts(round_trips):
    round_trips.save_round_trip(dict(round_trip_id="r1", account_id=ACCOUNT,
                                     venue="mt5", symbol="X", side="buy"))
    with pytest.raises(ValueError):
        round_trips.save_round_trip(dict(round_trip_id="r1", account_id=OTHER,
                                         venue="mt5", symbol="X", side="buy"))


def test_removing_an_account_registration_leaves_its_history(session, orders):
    """Registration removal must not remove the record of what the account did.

    Lives here rather than in `test_account_registry.py` because it needs the
    trade tables. The invariant is the same from either side: deleting the
    registry row is a naming operation, and the orders, fills and round trips
    that happened under it are the account's history and outlive the name.
    """
    from persistence.repositories_accounts import AccountRegistryRepository

    registry = AccountRegistryRepository(session)
    account = registry.register(venue="mt5", venue_login="3",
                                venue_server="S", owner_user_id="op-1")
    orders.save_order(dict(order_id="o1", account_id=account["account_id"],
                           venue="mt5", symbol="EURUSD", side="buy",
                           order_type="market", status="filled"))
    assert registry.delete(account["account_id"]) is True
    assert registry.get(account["account_id"]) is None
    assert len(orders.list_orders(account["account_id"])) == 1


def test_an_order_without_an_account_is_refused(orders):
    with pytest.raises(ValueError):
        orders.save_order(dict(order_id="o1", venue="mt5", symbol="X",
                               side="buy", order_type="market"))


# -- round trips ----------------------------------------------------------


def test_attaching_an_exit_deal_does_not_unprice_a_closed_round_trip(round_trips):
    """A partial save may not erase the result an earlier save computed.

    Saving again to attach an `exit_deal_id` is the ordinary way reconciliation
    runs. Writing NULL over every numeric column the partial payload did not
    mention would leave a settled trade with `status='closed'`, `closed_at` set
    and `net_pnl` unknown -- which is precisely the row the status column exists
    to keep impossible.
    """
    round_trips.save_round_trip(dict(
        round_trip_id="rt", account_id=ACCOUNT, venue="mt5", symbol="EURUSD",
        side="buy", opened_at=1.0, closed_at=2.0, net_pnl=10.0, fees=1.0))
    again = round_trips.save_round_trip(dict(
        round_trip_id="rt", account_id=ACCOUNT, exit_deal_id="d9"))
    assert again["net_pnl"] == 10.0
    assert again["fees"] == 1.0
    assert again["outcome"] == "win"
    assert again["status"] == "closed"


def test_an_explicit_null_still_clears_a_round_trip_number(round_trips):
    """Absent means "not mentioned"; a present null means "forget it"."""
    round_trips.save_round_trip(dict(
        round_trip_id="rt", account_id=ACCOUNT, venue="mt5", symbol="X",
        side="buy", opened_at=1.0, net_pnl=5.0))
    cleared = round_trips.save_round_trip(dict(
        round_trip_id="rt", account_id=ACCOUNT, net_pnl=None))
    assert cleared["net_pnl"] is None


def test_a_round_trip_records_its_result(round_trips):
    saved = round_trips.save_round_trip(dict(
        round_trip_id="rt", account_id=ACCOUNT, venue="mt5", symbol="EURUSD",
        side="buy", opened_at=100.0, closed_at=160.0, net_pnl=42.0,
        gross_pnl=44.0, fees=2.0))
    assert saved["status"] == "closed"
    assert saved["outcome"] == "win"
    assert saved["duration_seconds"] == 60.0


def test_a_closed_round_trip_may_not_also_read_as_open(round_trips):
    """A finished trade that reads as open is skipped by every rollup."""
    with pytest.raises(ValueError):
        round_trips.save_round_trip(dict(
            round_trip_id="rt", account_id=ACCOUNT, venue="mt5", symbol="X",
            side="buy", closed_at=10.0, status="open", net_pnl=1.0))


def test_closing_twice_does_not_restate_pnl(round_trips):
    round_trips.save_round_trip(dict(
        round_trip_id="rt", account_id=ACCOUNT, venue="mt5", symbol="X",
        side="buy", opened_at=1.0, closed_at=2.0, net_pnl=10.0))
    again = round_trips.close_round_trip(
        "rt", exit_deal_id="d9", closed_at=999.0, exit_price=1.2, net_pnl=500.0)
    assert again["net_pnl"] == 10.0
    assert again["closed_at"] == 2.0


def test_outcome_is_derived_not_supplied(round_trips):
    saved = round_trips.save_round_trip(dict(
        round_trip_id="rt", account_id=ACCOUNT, venue="mt5", symbol="X",
        side="buy", opened_at=1.0, closed_at=2.0, net_pnl=-3.0))
    assert saved["outcome"] == "loss"


def test_an_open_round_trip_may_not_carry_an_outcome(round_trips):
    with pytest.raises(ValueError):
        round_trips.save_round_trip(dict(
            round_trip_id="rt", account_id=ACCOUNT, venue="mt5", symbol="X",
            side="buy", outcome="win"))


def test_an_unmeasurable_round_trip_has_no_outcome(round_trips):
    """A venue that never reported P&L has not reported breakeven."""
    saved = round_trips.save_round_trip(dict(
        round_trip_id="rt", account_id=ACCOUNT, venue="okx", symbol="X",
        side="buy", opened_at=1.0, closed_at=2.0))
    assert saved["outcome"] is None


# -- normaliser -----------------------------------------------------------


def test_venue_wording_maps_to_canonical_values():
    assert canonical_side("BUY").value == "long"
    assert canonical_side("open_short").value == "short"
    assert canonical_order_status("partially_filled").value == "partial"
    assert canonical_order_status("Partially Filled").value == "partial"
    assert canonical_order_type("LIMIT").value == "limit"


def test_a_short_round_trip_computes_the_right_sign():
    """(exit - entry) * qty is a loss on a short."""
    entry = normalize_deal(dict(deal_id="e", account_id=ACCOUNT, venue="mt5",
                                symbol="X", side="sell", qty=1.0, price=100.0,
                                entry=0, executed_at=1.0), venue="mt5",
                           account_id=ACCOUNT)
    exit_ = normalize_deal(dict(deal_id="x", account_id=ACCOUNT, venue="mt5",
                                symbol="X", side="buy", qty=1.0, price=90.0,
                                entry=1, executed_at=2.0), venue="mt5",
                           account_id=ACCOUNT)
    trip = build_round_trip(entry, exit_)
    assert trip["gross_pnl"] == 10.0
    assert trip["outcome"] == "win"


def test_round_trip_is_net_of_fees():
    """A gross-of-costs round trip makes every strategy look profitable."""
    entry = normalize_deal(dict(deal_id="e", account_id=ACCOUNT, venue="okx",
                                symbol="X", side="buy", qty=1.0, price=100.0,
                                fee=-2.0, entry=0, executed_at=1.0), venue="okx",
                           account_id=ACCOUNT)
    exit_ = normalize_deal(dict(deal_id="x", account_id=ACCOUNT, venue="okx",
                                symbol="X", side="sell", qty=1.0, price=102.0,
                                fee=-2.0, pnl=2.0, entry=1, executed_at=2.0),
                           venue="okx", account_id=ACCOUNT)
    trip = build_round_trip(entry, exit_)
    assert trip["gross_pnl"] == 2.0
    assert trip["fees"] == -4.0
    # Fees are signed (a charge is negative) and are ADDED to gross: 2.0 of
    # gross against 4.0 of fees is a 2.0 loss, not a 6.0 win. The old
    # assertion (6.0) subtracted the signed fee and enshrined the bug.
    assert trip["net_pnl"] == -2.0


def test_round_trip_adds_signed_swap_trip_12_regression():
    """Trip #12 (live, 2026-11-27): a -5.10 swap is a charge, not a profit.

    BTCUSD LONG v3, 61127.5 -> 61328.6, exit deal 47648762: gross +20.11,
    exit-deal swap -5.10, true net +15.01. The old builder took the entry
    leg's swap (0.0) and subtracted the signed swap, so the stored trip
    read swap 0.0 / net 20.11.
    """
    entry = normalize_deal(dict(deal_id="47648415", account_id=ACCOUNT,
                                venue="mt5", symbol="BTCUSD", side="buy",
                                qty=0.1, price=61127.5, fee=0.0, swap=0.0,
                                pnl=0.0, entry=0, executed_at=1.0),
                           venue="mt5", account_id=ACCOUNT)
    exit_ = normalize_deal(dict(deal_id="47648762", account_id=ACCOUNT,
                                venue="mt5", symbol="BTCUSD", side="sell",
                                qty=0.1, price=61328.6, fee=0.0, swap=-5.1,
                                pnl=20.11, entry=1, executed_at=2.0),
                           venue="mt5", account_id=ACCOUNT)
    trip = build_round_trip(entry, exit_)
    assert trip["gross_pnl"] == 20.11
    assert trip["fees"] == 0.0
    assert trip["swap"] == -5.1
    assert trip["net_pnl"] == pytest.approx(15.01)
    assert trip["outcome"] == "win"


def test_round_trip_sums_swap_across_both_legs():
    """Swap is the trip's total financing cost, not one leg's figure."""
    entry = normalize_deal(dict(deal_id="e", account_id=ACCOUNT, venue="mt5",
                                symbol="X", side="buy", qty=1.0, price=100.0,
                                fee=0.0, swap=-1.0, pnl=0.0, entry=0,
                                executed_at=1.0), venue="mt5",
                           account_id=ACCOUNT)
    exit_ = normalize_deal(dict(deal_id="x", account_id=ACCOUNT, venue="mt5",
                                symbol="X", side="sell", qty=1.0, price=110.0,
                                fee=0.0, swap=-2.0, pnl=10.0, entry=1,
                                executed_at=2.0), venue="mt5",
                           account_id=ACCOUNT)
    trip = build_round_trip(entry, exit_)
    assert trip["gross_pnl"] == 10.0
    assert trip["swap"] == -3.0
    assert trip["net_pnl"] == 7.0


def test_an_incomplete_exit_yields_no_result():
    """Not a zero: a trip whose P&L is unknown has no outcome."""
    entry = normalize_deal(dict(deal_id="e", account_id=ACCOUNT, venue="mt5",
                                symbol="X", side="sell", qty=1.0, price=100.0,
                                entry=0, executed_at=1.0), venue="mt5",
                           account_id=ACCOUNT)
    exit_ = normalize_deal(dict(deal_id="x", account_id=ACCOUNT, venue="mt5",
                                symbol="X", side="buy", entry=1,
                                executed_at=2.0), venue="mt5",
                           account_id=ACCOUNT)
    trip = build_round_trip(entry, exit_)
    assert trip["gross_pnl"] is None
    assert trip["net_pnl"] is None
    assert trip["outcome"] is None


def test_normalised_values_round_trip_into_a_row(deals):
    row = deals.append_deal(normalize_deal(dict(
        deal_id="n1", venue_deal_ref="900", symbol="BTC/USDT", side="buy",
        qty=0.5, price=60000.0, fee=-1.25, entry=0, executed_at=1234.0),
        venue="okx", account_id=ACCOUNT))
    assert row["venue_deal_ref"] == "900"
    assert row["qty"] == 0.5
    assert row["fee"] == -1.25
    assert row["executed_at"] == 1234.0


def test_venue_native_ids_are_preserved_for_reconciliation():
    """A diff has to be able to get back to what the venue actually said."""
    order = normalize_order(dict(symbol="EURUSD", side="buy",
                                 order_type="market", status="filled",
                                 venue_order_ref="8811"), venue="mt5",
                            account_id=ACCOUNT, order_id="o1")
    assert order["venue_order_ref"] == "8811"
    position = normalize_position(dict(symbol="EURUSD", side="buy",
                                       venue_position_ref="9911"), venue="mt5",
                                  account_id=ACCOUNT, position_id="p1")
    assert position["venue_position_ref"] == "9911"


def test_a_normalised_position_never_recomputes_realized_pnl():
    """A resync that recomputes it would drop every earlier partial close."""
    position = normalize_position(dict(symbol="X", side="buy", volume=0.1,
                                       entry_price=1.0, current_price=1.2,
                                       realized_pnl=65.0), venue="mt5",
                                  account_id=ACCOUNT, position_id="p1")
    assert position["realized_pnl"] == 65.0
    assert position["current_price"] == 1.2


def test_unmapped_venue_fields_are_surfaced_for_the_adapter_author():
    """Silently dropping a field is how a venue's margin mode stops recording."""
    raw = dict(symbol="X", side="buy", margin_mode="isolated", tif="GTC")
    leftovers = unmapped_venue_fields(raw, ["symbol", "side"])
    assert "margin_mode" in leftovers
    assert "tif" in leftovers
    assert "symbol" not in leftovers


# -- cycles ---------------------------------------------------------------


def _trip(repo, rid, net, closed_at, *, strategy="s1"):
    repo.save_round_trip(dict(
        round_trip_id=rid, account_id=ACCOUNT, venue="mt5", symbol="X",
        side="buy", strategy_id=strategy, opened_at=closed_at - 60,
        closed_at=closed_at, net_pnl=net, gross_pnl=net, quantity=0.1,
        duration_seconds=60.0))


def test_latest_window_is_the_newest_trips_chronologically(round_trips):
    # Display callers ask for the newest trips; ascending order
    # with a bare limit served the OLDEST window instead (the
    # cloud table mirror ended days behind the live accounts).
    for i in range(5):
        _trip(round_trips, "t%d" % i, 1.0, 100.0 * (i + 1))
    oldest = round_trips.list_round_trips(ACCOUNT, limit=2)
    assert [r["round_trip_id"] for r in oldest] == ["t0", "t1"]
    latest = round_trips.list_round_trips(ACCOUNT, limit=2, latest=True)
    assert [r["round_trip_id"] for r in latest] == ["t3", "t4"]
    assert round_trips.count_round_trips(ACCOUNT) == 5
    assert round_trips.count_round_trips(OTHER) == 0


def test_cycle_counts_wins_and_losses(round_trips):
    _trip(round_trips, "a", 50.0, 100.0)
    _trip(round_trips, "b", -20.0, 200.0)
    _trip(round_trips, "c", 10.0, 300.0)
    _trip(round_trips, "d", -5.0, 400.0)
    rows = round_trips.list_round_trips(ACCOUNT, closed_only=True)
    cycle = cycle_from_round_trips(rows, account_id=ACCOUNT, strategy_id="s1",
                                   period_start=0.0, period_end=1000.0)
    assert (cycle["wins"], cycle["losses"]) == (2, 2)
    assert cycle["net_pnl"] == 35.0
    assert cycle["win_rate"] == pytest.approx(0.5)
    assert cycle["profit_factor"] == pytest.approx(60.0 / 25.0)


def test_cycle_drawdown_measures_the_curve_not_the_worst_trade(round_trips):
    _trip(round_trips, "a", 100.0, 100.0)
    _trip(round_trips, "b", -40.0, 200.0)
    _trip(round_trips, "c", -40.0, 300.0)
    rows = round_trips.list_round_trips(ACCOUNT, closed_only=True)
    cycle = cycle_from_round_trips(rows, account_id=ACCOUNT, strategy_id="s1",
                                   period_start=0.0, period_end=1000.0)
    # 100 then -40 then -40: peak 100, trough 20, so the drawdown is 80 -- not
    # 40, which is what a per-trade reading would report.
    assert cycle["max_drawdown"] == pytest.approx(80.0)
    assert cycle["max_consecutive_losses"] == 2


def test_the_first_loss_counts_as_a_drawdown(round_trips):
    """The curve starts at zero, not at its own minimum."""
    _trip(round_trips, "a", -25.0, 100.0)
    rows = round_trips.list_round_trips(ACCOUNT, closed_only=True)
    cycle = cycle_from_round_trips(rows, account_id=ACCOUNT, strategy_id="s1",
                                   period_start=0.0, period_end=1000.0)
    assert cycle["max_drawdown"] == pytest.approx(25.0)


def test_profit_factor_is_undefined_with_no_losses(round_trips):
    """Dividing by zero is not infinity, it is 'cannot tell you'.

    And `0.0` here would read as "did not profit" for a period where nothing was
    lost -- the optimistic reading of a degenerate case.
    """
    _trip(round_trips, "a", 10.0, 100.0)
    _trip(round_trips, "b", 5.0, 200.0)
    rows = round_trips.list_round_trips(ACCOUNT, closed_only=True)
    cycle = cycle_from_round_trips(rows, account_id=ACCOUNT, strategy_id="s1",
                                   period_start=0.0, period_end=1000.0)
    assert cycle["profit_factor"] is None


def test_an_empty_period_yields_nothing_rather_than_zeroes():
    """`0.0` would say 'no winning trades' instead of 'no trades to judge'."""
    cycle = cycle_from_round_trips([], account_id=ACCOUNT, strategy_id="s1",
                                   period_start=0.0, period_end=1.0)
    assert cycle["trades"] == 0
    for field in ("win_rate", "profit_factor", "expectancy", "net_pnl",
                  "gross_pnl", "max_drawdown", "max_consecutive_losses"):
        assert cycle[field] is None


def test_an_incomplete_period_is_not_rolled_up_as_a_total(round_trips):
    """A partial sum in a column that reads like a total is a silent overstatement."""
    round_trips.save_round_trip(dict(
        round_trip_id="a", account_id=ACCOUNT, venue="mt5", symbol="X",
        side="buy", opened_at=1.0, closed_at=2.0, net_pnl=10.0))
    round_trips.save_round_trip(dict(
        round_trip_id="b", account_id=ACCOUNT, venue="okx", symbol="X",
        side="buy", opened_at=1.0, closed_at=2.0))
    rows = round_trips.list_round_trips(ACCOUNT, closed_only=True)
    cycle = cycle_from_round_trips(rows, account_id=ACCOUNT, strategy_id="s1",
                                   period_start=0.0, period_end=1000.0)
    assert cycle["net_pnl"] is None
    assert cycle["trades"] == 2


def test_cycles_are_reproducible_from_round_trips_alone(round_trips, session):
    """A rollup that cannot be rebuilt cannot be checked."""
    _trip(round_trips, "a", 50.0, 100.0)
    _trip(round_trips, "b", -20.0, 200.0)
    rows = round_trips.list_round_trips(ACCOUNT, closed_only=True)
    first = cycle_from_round_trips(rows, account_id=ACCOUNT, strategy_id="s1",
                                   period_start=0.0, period_end=1000.0)
    second = cycle_from_round_trips(
        round_trips.list_round_trips(ACCOUNT, closed_only=True),
        account_id=ACCOUNT, strategy_id="s1", period_start=0.0,
        period_end=1000.0)
    for field in ("trades", "wins", "losses", "net_pnl", "gross_pnl",
                  "win_rate", "expectancy", "profit_factor", "max_drawdown",
                  "max_consecutive_losses", "avg_duration_seconds"):
        assert first[field] == second[field]


def test_a_cycle_row_is_replaced_rather_than_duplicated(session, round_trips):
    cycles = TradeCycleRepository(session)
    cycles.upsert_cycle(dict(account_id=ACCOUNT, strategy_id="s1",
                             period_start=0.0, period_end=10.0, trades=3,
                             net_pnl=30.0, win_rate=0.66))
    cycles.upsert_cycle(dict(account_id=ACCOUNT, strategy_id="s1",
                             period_start=0.0, period_end=10.0, trades=4,
                             net_pnl=35.0, win_rate=0.75))
    stored = cycles.list_cycles(ACCOUNT)
    assert len(stored) == 1
    assert stored[0]["trades"] == 4
    assert stored[0]["net_pnl"] == 35.0


def test_cycles_are_listed_per_account(session):
    cycles = TradeCycleRepository(session)
    cycles.upsert_cycle(dict(account_id=ACCOUNT, strategy_id="s1",
                             period_start=0.0, period_end=10.0))
    cycles.upsert_cycle(dict(account_id=OTHER, strategy_id="s1",
                             period_start=0.0, period_end=10.0))
    assert len(cycles.list_cycles(ACCOUNT)) == 1


def _clean_live_trade_tables(db_session):
    from sqlalchemy import delete

    for model in (TradeCycleRecord, RoundTripRecord, TradePositionRecord,
                  TradeDealRecord, TradeOrderRecord):
        db_session.execute(delete(model))
    db_session.commit()


def test_persist_order_preserves_governed_lineage_and_is_idempotent():
    """Best-effort persistence must keep governed lineage traceable (P0.1)."""
    from types import SimpleNamespace
    import time

    from execution.trade_persistence import persist_order
    from persistence.db import make_live_session

    acct = "acct-live-1"
    now = time.time()
    db = make_live_session()
    try:
        _clean_live_trade_tables(db)

        order = SimpleNamespace(
            order_id="ord-1",
            account_id=acct,
            venue="mt5",
            venue_order_ref="v-ord-1",
            symbol="BTCUSD",
            direction="long",
            order_type="market",
            status="filled",
            volume=0.10,
            price=50000.0,
            filled_price=50001.0,
            currency="USD",
            commission=1.25,
            candidate_id="cand-1",
            thesis_id="th-1",
            strategy_id="strat-1",
            risk_decision_id="rd-1",
            created_at=now,
            updated_at=now,
        )
        assert persist_order(order, account_id=acct, venue="mt5") is True
        # Idempotent upsert: a repeated write must not duplicate or drop lineage.
        assert persist_order(order, account_id=acct, venue="mt5") is True

        rows = TradeOrderRepository(db).list_orders(acct, limit=10)
        assert len(rows) == 1
        row = rows[0]
        assert row["order_id"] == "ord-1"
        assert row["account_id"] == acct
        assert row["candidate_id"] == "cand-1"
        assert row["thesis_id"] == "th-1"
        assert row["strategy_id"] == "strat-1"
        assert row["risk_decision_id"] == "rd-1"
        assert row["venue_order_ref"] == "v-ord-1"
        assert row["status"] == "filled"
    finally:
        try:
            _clean_live_trade_tables(db)
        except Exception:  # noqa: BLE001
            pass
        db.close()


def test_persist_order_stores_stop_price():
    """The stop the venue was given must be provable from the order row.

    `persist_order` hard-coded `stop_price` to None, so the DB could never
    prove an SL even though the venue got one (0/29 orders live). An order
    that genuinely carries no stop still stores None.
    """
    from types import SimpleNamespace
    import time

    from execution.trade_persistence import persist_order
    from persistence.db import make_live_session

    acct = "acct-live-sl-1"
    now = time.time()
    db = make_live_session()
    try:
        _clean_live_trade_tables(db)

        order = SimpleNamespace(
            order_id="ord-sl-1",
            account_id=acct,
            venue="mt5",
            venue_order_ref="v-ord-sl-1",
            symbol="BTCUSD",
            direction="long",
            order_type="market",
            status="filled",
            volume=0.10,
            price=50000.0,
            sl=49900.0,
            filled_price=50001.0,
            currency="USD",
            commission=1.25,
            candidate_id="cand-1",
            thesis_id="th-1",
            strategy_id="strat-1",
            risk_decision_id="rd-1",
            created_at=now,
            updated_at=now,
        )
        assert persist_order(order, account_id=acct, venue="mt5") is True
        rows = TradeOrderRepository(db).list_orders(acct, limit=10)
        assert len(rows) == 1
        assert rows[0]["stop_price"] == pytest.approx(49900.0)

        # No stop on the order: None stays correct, never an invented 0.0.
        order_no_sl = SimpleNamespace(
            order_id="ord-sl-2",
            account_id=acct,
            venue="mt5",
            venue_order_ref="v-ord-sl-2",
            symbol="BTCUSD",
            direction="short",
            order_type="market",
            status="filled",
            volume=0.10,
            price=50000.0,
            filled_price=49999.0,
            currency="USD",
            commission=1.25,
            candidate_id="cand-1",
            thesis_id="th-1",
            strategy_id="strat-1",
            risk_decision_id="rd-1",
            created_at=now,
            updated_at=now,
        )
        assert persist_order(order_no_sl, account_id=acct, venue="mt5") is True
        rows = TradeOrderRepository(db).list_orders(acct, limit=10)
        assert len(rows) == 2
        no_sl = [r for r in rows if r["order_id"] == "ord-sl-2"][0]
        assert no_sl["stop_price"] is None
    finally:
        try:
            _clean_live_trade_tables(db)
        except Exception:  # noqa: BLE001
            pass
        db.close()


def test_persist_position_links_to_canonical_order_and_strategy():
    """Worker/main-process durability must preserve order/strategy linkage."""
    from types import SimpleNamespace
    import time

    from execution.trade_persistence import persist_position
    from persistence.db import make_live_session

    acct = "acct-live-2"
    now = time.time()
    db = make_live_session()
    try:
        _clean_live_trade_tables(db)
        pos = SimpleNamespace(
            position_id="12345",
            account_id=acct,
            venue="mt5",
            venue_position_ref="12345",
            symbol="BTCUSD",
            direction="long",
            volume=0.10,
            entry_price=50001.0,
            current_price=50010.0,
            sl=49900.0,
            tp=50200.0,
            status="open",
            order_id="ord-canonical-1",
            strategy_id="strat-1",
            unrealized_pnl=0.9,
            realized_pnl=None,
            swap=0.0,
            open_time=now,
            close_time=None,
        )
        assert persist_position(pos, account_id=acct, venue="mt5") is True
        assert persist_position(pos, account_id=acct, venue="mt5") is True

        rows = TradePositionRepository(db).list_positions(acct, limit=10)
        assert len(rows) == 1
        row = rows[0]
        assert row["position_id"] == "12345"
        assert row["order_id"] == "ord-canonical-1"
        assert row["strategy_id"] == "strat-1"
        assert row["venue_position_ref"] == "12345"
        assert row["status"] == "open"
    finally:
        try:
            _clean_live_trade_tables(db)
        except Exception:  # noqa: BLE001
            pass
        db.close()


def test_persist_position_does_not_invent_a_venue_ticket_for_paper_fills():
    """A simulated position's system uuid is not a broker/exchange ticket.

    The engine deliberately builds paper positions with venue_position_ref=None
    ("simulated: no venue ticket") and a system uuid for position_id. The
    persistence layer used to fall back to position_id, writing that uuid into
    the venue column and making a reconciliation bug look like a valid venue
    identifier -- exactly what the position_id/venue_position_ref split in
    models_trades exists to prevent. Absence must round-trip as absence (NULL),
    the same way persist_order already leaves an absent venue_order_ref as None.
    MT5/worker positions arrive with a real ref and are unaffected.
    """
    from types import SimpleNamespace
    import time

    from execution.trade_persistence import persist_position
    from persistence.db import make_live_session

    acct = "acct-paper-venue-ref"
    db = make_live_session()
    try:
        _clean_live_trade_tables(db)
        paper_id = "paper-uuid-not-a-venue-ticket"
        pos = SimpleNamespace(
            position_id=paper_id,
            account_id=acct,
            venue="paper",
            venue_position_ref=None,  # engine.py: "simulated: no venue ticket"
            symbol="BTCUSD",
            direction="long",
            volume=0.1,
            entry_price=50001.0,
            current_price=50010.0,
            sl=None,
            tp=None,
            status="open",
            order_id="",
            strategy_id="",
            unrealized_pnl=0.9,
            realized_pnl=None,
            swap=0.0,
            open_time=time.time(),
            close_time=None,
        )
        assert persist_position(pos, account_id=acct, venue="paper") is True

        rows = TradePositionRepository(db).list_positions(acct, limit=10)
        assert len(rows) == 1
        assert rows[0]["position_id"] == paper_id
        assert rows[0]["venue_position_ref"] is None, (
            "a simulated position's system uuid must not be stored as a venue ticket")
    finally:
        try:
            _clean_live_trade_tables(db)
        except Exception:  # noqa: BLE001
            pass
        db.close()


def test_persist_mt5_deal_is_idempotent_and_rebuilds_round_trip():
    """Venue deal ingest must be idempotent and support durable reconstruction."""
    from types import SimpleNamespace
    import time

    from execution.trade_persistence import persist_mt5_deal, rebuild_round_trips_and_cycles
    from persistence.db import make_live_session

    acct = "acct-live-3"
    base = time.time()
    db = make_live_session()
    try:
        _clean_live_trade_tables(db)

        entry = SimpleNamespace(
            ticket=1001, deal=1001, type=0, entry=0, order=5001, position=7001,
            symbol="BTCUSD", volume=0.10, price=50000.0, commission=1.0, swap=0.0,
            profit=0.0, time=base, currency="USD",
        )
        exit_ = SimpleNamespace(
            ticket=1002, deal=1002, type=1, entry=1, order=5002, position=7001,
            symbol="BTCUSD", volume=0.10, price=50100.0, commission=1.0, swap=0.0,
            profit=10.0, time=base + 60, currency="USD",
        )

        assert persist_mt5_deal(entry, account_id=acct, strategy_id="strat-1") is True
        assert persist_mt5_deal(exit_, account_id=acct, strategy_id="strat-1") is True
        # Re-ingest must not duplicate durable deal facts.
        assert persist_mt5_deal(entry, account_id=acct, strategy_id="strat-1") is True
        assert persist_mt5_deal(exit_, account_id=acct, strategy_id="strat-1") is True

        deals_rows = TradeDealRepository(db).list_deals(acct, limit=10)
        assert len(deals_rows) == 2

        # Strategy attribution can be inferred from durable position/order linkage.
        TradePositionRepository(db).save_position({
            "position_id": "7001",
            "account_id": acct,
            "venue": "mt5",
            "venue_position_ref": "7001",
            "symbol": "BTCUSD",
            "side": "long",
            "volume": 0.10,
            "entry_price": 50000.0,
            "status": "closed",
            "strategy_id": "strat-1",
        })

        result = rebuild_round_trips_and_cycles(acct)
        assert result.get("ok") is True
        assert result.get("round_trips_upserted", 0) >= 1

        rts = RoundTripRepository(db).list_round_trips(acct, closed_only=True, limit=10)
        assert len(rts) >= 1
        assert rts[0]["strategy_id"] == "strat-1"
        assert rts[0]["status"] == "closed"
        assert rts[0]["quantity"] == pytest.approx(0.10)
        assert rts[0]["entry_price"] == pytest.approx(50000.0)
        assert rts[0]["exit_price"] == pytest.approx(50100.0)

        # Rebuild is recomputable/idempotent in effect.
        result2 = rebuild_round_trips_and_cycles(acct)
        assert result2.get("ok") is True
        rts2 = RoundTripRepository(db).list_round_trips(acct, closed_only=True, limit=10)
        assert len(rts2) == len(rts)
    finally:
        try:
            _clean_live_trade_tables(db)
        except Exception:  # noqa: BLE001
            pass
        db.close()


def test_persist_mt5_deal_stores_executed_at_in_utc():
    """`deal.time` is a server-local epoch; canonical `executed_at` is
    UTC. The measured offset is applied at ingestion, the default 0.0
    preserves the old value, and re-ingesting an already-stored deal
    never rewrites its row (historical rows need a deliberate
    backfill, not a silent correction on replay)."""
    from types import SimpleNamespace

    from execution.trade_persistence import persist_mt5_deal
    from persistence.db import make_live_session

    acct = "acct-live-offset"
    db = make_live_session()
    try:
        _clean_live_trade_tables(db)
        deal = SimpleNamespace(
            ticket=2001, deal=2001, type=0, entry=0, order=6001,
            position=8001, symbol="BTCUSD", volume=0.10, price=50000.0,
            commission=0.0, swap=0.0, profit=0.0, time=4600.0,
            currency="USD",
        )
        assert persist_mt5_deal(
            deal, account_id=acct,
            server_utc_offset_seconds=3600.0) is True
        rows = TradeDealRepository(db).list_deals(acct, limit=10)
        assert len(rows) == 1
        assert rows[0]["executed_at"] == 1000.0

        # Replay with a different offset must not rewrite history.
        assert persist_mt5_deal(
            deal, account_id=acct,
            server_utc_offset_seconds=0.0) is True
        rows = TradeDealRepository(db).list_deals(acct, limit=10)
        assert len(rows) == 1
        assert rows[0]["executed_at"] == 1000.0

        # Unmeasurable offset (default) stores the venue value as-is.
        deal2 = SimpleNamespace(
            ticket=2002, deal=2002, type=1, entry=1, order=6002,
            position=8001, symbol="BTCUSD", volume=0.10, price=50100.0,
            commission=0.0, swap=0.0, profit=10.0, time=4660.0,
            currency="USD",
        )
        assert persist_mt5_deal(deal2, account_id=acct) is True
        rows = TradeDealRepository(db).list_deals(acct, limit=10)
        by_ref = {r["venue_deal_ref"]: r for r in rows}
        assert by_ref["2002"]["executed_at"] == 4660.0
    finally:
        try:
            _clean_live_trade_tables(db)
        except Exception:  # noqa: BLE001
            pass
        db.close()


def test_rebuild_round_trips_handles_partial_closes_and_is_deterministic():
    """Partial exits against one entry produce deterministic, recomputable round trips."""
    from types import SimpleNamespace
    import time

    from execution.trade_persistence import persist_mt5_deal, rebuild_round_trips_and_cycles
    from persistence.db import make_live_session

    acct = "acct-live-4"
    base = time.time()
    db = make_live_session()
    try:
        _clean_live_trade_tables(db)

        entry = SimpleNamespace(
            ticket=2001, deal=2001, type=0, entry=0, order=6001, position=8001,
            symbol="EURUSD", volume=1.00, price=1.1000, commission=2.0, swap=0.0,
            profit=0.0, time=base, currency="USD",
        )
        exit1 = SimpleNamespace(
            ticket=2002, deal=2002, type=1, entry=1, order=6002, position=8001,
            symbol="EURUSD", volume=0.40, price=1.1010, commission=0.8, swap=0.0,
            profit=4.0, time=base + 30, currency="USD",
        )
        exit2 = SimpleNamespace(
            ticket=2003, deal=2003, type=1, entry=1, order=6003, position=8001,
            symbol="EURUSD", volume=0.60, price=1.1020, commission=1.2, swap=0.0,
            profit=12.0, time=base + 60, currency="USD",
        )

        assert persist_mt5_deal(entry, account_id=acct, strategy_id="strat-partial") is True
        assert persist_mt5_deal(exit1, account_id=acct, strategy_id="strat-partial") is True
        assert persist_mt5_deal(exit2, account_id=acct, strategy_id="strat-partial") is True

        TradePositionRepository(db).save_position({
            "position_id": "8001",
            "account_id": acct,
            "venue": "mt5",
            "venue_position_ref": "8001",
            "symbol": "EURUSD",
            "side": "long",
            "volume": 1.00,
            "entry_price": 1.1000,
            "status": "closed",
            "strategy_id": "strat-partial",
        })

        result = rebuild_round_trips_and_cycles(acct)
        assert result.get("ok") is True
        assert result.get("round_trips_upserted", 0) == 2

        rts = RoundTripRepository(db).list_round_trips(acct, closed_only=True, limit=10)
        assert len(rts) == 2
        qtys = sorted(round(float(r["quantity"]), 6) for r in rts)
        exits = sorted(round(float(r["exit_price"]), 6) for r in rts)
        assert qtys == [0.4, 0.6]
        assert exits == [1.101, 1.102]
        assert all(r["strategy_id"] == "strat-partial" for r in rts)
        assert all(r["status"] == "closed" for r in rts)

        # Rebuild remains deterministic/idempotent in effect.
        result2 = rebuild_round_trips_and_cycles(acct)
        assert result2.get("ok") is True
        rts2 = RoundTripRepository(db).list_round_trips(acct, closed_only=True, limit=10)
        assert len(rts2) == 2
        assert {r["round_trip_id"] for r in rts2} == {r["round_trip_id"] for r in rts}
    finally:
        try:
            _clean_live_trade_tables(db)
        except Exception:  # noqa: BLE001
            pass
        db.close()


def test_rebuild_round_trips_treats_inout_as_closing_leg():
    """MT5 inout (reversal/close context) should pair as a closing leg for that position."""
    from types import SimpleNamespace
    import time

    from execution.trade_persistence import persist_mt5_deal, rebuild_round_trips_and_cycles
    from persistence.db import make_live_session

    acct = "acct-live-5"
    base = time.time()
    db = make_live_session()
    try:
        _clean_live_trade_tables(db)

        entry = SimpleNamespace(
            ticket=3001, deal=3001, type=0, entry=0, order=7001, position=9001,
            symbol="XAUUSD", volume=0.50, price=2000.0, commission=1.0, swap=0.0,
            profit=0.0, time=base, currency="USD",
        )
        # DEAL_ENTRY_INOUT (entry=2) acts as closing leg for the existing position ref.
        inout_close = SimpleNamespace(
            ticket=3002, deal=3002, type=1, entry=2, order=7002, position=9001,
            symbol="XAUUSD", volume=0.50, price=2005.0, commission=1.0, swap=0.0,
            profit=2.5, time=base + 45, currency="USD",
        )

        assert persist_mt5_deal(entry, account_id=acct, strategy_id="strat-inout") is True
        assert persist_mt5_deal(inout_close, account_id=acct, strategy_id="strat-inout") is True

        TradePositionRepository(db).save_position({
            "position_id": "9001",
            "account_id": acct,
            "venue": "mt5",
            "venue_position_ref": "9001",
            "symbol": "XAUUSD",
            "side": "long",
            "volume": 0.50,
            "entry_price": 2000.0,
            "status": "closed",
            "strategy_id": "strat-inout",
        })

        result = rebuild_round_trips_and_cycles(acct)
        assert result.get("ok") is True
        assert result.get("round_trips_upserted", 0) >= 1

        rts = RoundTripRepository(db).list_round_trips(acct, closed_only=True, limit=10)
        assert len(rts) == 1
        assert rts[0]["quantity"] == pytest.approx(0.50)
        assert rts[0]["entry_price"] == pytest.approx(2000.0)
        assert rts[0]["exit_price"] == pytest.approx(2005.0)
        assert rts[0]["strategy_id"] == "strat-inout"
        assert rts[0]["exit_deal_id"].endswith(":3002")
    finally:
        try:
            _clean_live_trade_tables(db)
        except Exception:  # noqa: BLE001
            pass
        db.close()

def test_rebuild_round_trips_treats_out_by_as_closing_leg():
    """MT5 out_by should pair as a closing leg for that position."""
    from types import SimpleNamespace
    import time

    from execution.trade_persistence import persist_mt5_deal, rebuild_round_trips_and_cycles
    from persistence.db import make_live_session

    acct = "acct-live-6"
    base = time.time()
    db = make_live_session()
    try:
        _clean_live_trade_tables(db)

        entry = SimpleNamespace(
            ticket=4001, deal=4001, type=0, entry=0, order=8001, position=9101,
            symbol="GBPUSD", volume=0.20, price=1.2500, commission=0.5, swap=0.0,
            profit=0.0, time=base, currency="USD",
        )
        out_by = SimpleNamespace(
            ticket=4002, deal=4002, type=1, entry=3, order=8002, position=9101,
            symbol="GBPUSD", volume=0.20, price=1.2510, commission=0.5, swap=0.0,
            profit=2.0, time=base + 40, currency="USD",
        )

        assert persist_mt5_deal(entry, account_id=acct, strategy_id="strat-outby") is True
        assert persist_mt5_deal(out_by, account_id=acct, strategy_id="strat-outby") is True

        TradePositionRepository(db).save_position({
            "position_id": "9101",
            "account_id": acct,
            "venue": "mt5",
            "venue_position_ref": "9101",
            "symbol": "GBPUSD",
            "side": "long",
            "volume": 0.20,
            "entry_price": 1.2500,
            "status": "closed",
            "strategy_id": "strat-outby",
        })

        result = rebuild_round_trips_and_cycles(acct)
        assert result.get("ok") is True
        assert result.get("round_trips_upserted", 0) >= 1

        rts = RoundTripRepository(db).list_round_trips(acct, closed_only=True, limit=10)
        assert len(rts) == 1
        assert rts[0]["quantity"] == pytest.approx(0.20)
        assert rts[0]["entry_price"] == pytest.approx(1.2500)
        assert rts[0]["exit_price"] == pytest.approx(1.2510)
        assert rts[0]["strategy_id"] == "strat-outby"
        assert rts[0]["exit_deal_id"].endswith(":4002")
    finally:
        try:
            _clean_live_trade_tables(db)
        except Exception:  # noqa: BLE001
            pass
        db.close()

def test_worker_routed_lineage_persists_and_rebuilds_round_trip():
    """Simulate worker-routed durable persistence: canonical ids survive into rebuild."""
    from types import SimpleNamespace
    import time

    from execution.trade_persistence import (
        persist_order, persist_position, persist_mt5_deal, rebuild_round_trips_and_cycles,
    )
    from persistence.db import make_live_session

    acct = "acct-worker-1"
    base = time.time()
    candidate_id = "cand-worker-1"
    risk_decision_id = "risk-dec-1"
    strategy_id = "strat-worker-1"
    order_id = "ord-canonical-worker-1"
    venue_order_ref = "5001"
    venue_position_ref = "7001"

    db = make_live_session()
    try:
        _clean_live_trade_tables(db)

        order = SimpleNamespace(
            order_id=order_id,
            account_id=acct,
            venue="mt5",
            venue_order_ref=venue_order_ref,
            symbol="BTCUSD",
            direction="long",
            order_type="market",
            status="filled",
            volume=0.10,
            price=50000.0,
            filled_price=50000.0,
            currency="USD",
            commission=1.0,
            candidate_id=candidate_id,
            thesis_id=candidate_id,
            strategy_id=strategy_id,
            risk_decision_id=risk_decision_id,
            created_at=base,
            updated_at=base,
        )
        pos = SimpleNamespace(
            position_id=venue_position_ref,
            account_id=acct,
            venue="mt5",
            venue_position_ref=venue_position_ref,
            symbol="BTCUSD",
            direction="long",
            volume=0.10,
            entry_price=50000.0,
            current_price=50010.0,
            sl=49900.0,
            tp=50200.0,
            status="closed",
            order_id=order_id,
            strategy_id=strategy_id,
            unrealized_pnl=0.0,
            realized_pnl=10.0,
            swap=0.0,
            open_time=base,
            close_time=base + 60,
        )

        assert persist_order(order, account_id=acct, venue="mt5") is True
        assert persist_position(pos, account_id=acct, venue="mt5") is True

        entry = SimpleNamespace(
            ticket=10001, deal=10001, type=0, entry=0, order=int(venue_order_ref), position=int(venue_position_ref),
            symbol="BTCUSD", volume=0.10, price=50000.0, commission=1.0, swap=0.0,
            profit=0.0, time=base, currency="USD",
        )
        exit_ = SimpleNamespace(
            ticket=10002, deal=10002, type=1, entry=1, order=5002, position=int(venue_position_ref),
            symbol="BTCUSD", volume=0.10, price=50100.0, commission=1.0, swap=0.0,
            profit=10.0, time=base + 60, currency="USD",
        )
        assert persist_mt5_deal(entry, account_id=acct) is True
        assert persist_mt5_deal(exit_, account_id=acct) is True

        orders = TradeOrderRepository(db).list_orders(acct, limit=10)
        assert len(orders) == 1
        assert orders[0]["order_id"] == order_id
        assert orders[0]["risk_decision_id"] == risk_decision_id
        assert orders[0]["candidate_id"] == candidate_id
        assert orders[0]["strategy_id"] == strategy_id
        assert orders[0]["venue_order_ref"] == venue_order_ref

        result = rebuild_round_trips_and_cycles(acct)
        assert result.get("ok") is True
        rts = RoundTripRepository(db).list_round_trips(acct, closed_only=True, limit=10)
        assert len(rts) == 1
        assert rts[0]["strategy_id"] == strategy_id
        assert rts[0]["entry_deal_id"].endswith(":10001")
        assert rts[0]["exit_deal_id"].endswith(":10002")

        cycles = TradeCycleRepository(db).list_cycles(acct, strategy_id=strategy_id, limit=10)
        assert len(cycles) >= 1
        assert cycles[0]["strategy_id"] == strategy_id
        assert cycles[0]["trades"] >= 1
    finally:
        try:
            _clean_live_trade_tables(db)
        except Exception:  # noqa: BLE001
            pass
        db.close()


def test_persist_venue_deal_requires_stable_identity_and_keeps_nulls():
    """A derived observation key is allowed; an unstable one is not."""
    from execution.trade_persistence import persist_venue_deal
    from persistence.db import make_live_session

    acct = "acct-venue-1"
    db = make_live_session()
    try:
        _clean_live_trade_tables(db)
        assert persist_venue_deal({
            "account_id": acct,
            "venue": "binance",
            "venue_deal_ref": "",
            "symbol": "BTCUSDT",
        }, source="test") is False

        payload = {
            "account_id": acct,
            "venue": "binance",
            "venue_deal_ref": "v-ord-1:entry:0.5",
            "venue_order_ref": "v-ord-1",
            "symbol": "BTCUSDT",
            "side": "buy",
            "deal_kind": "entry",
            "qty": 0.5,
            "price": 100.0,
        }
        assert persist_venue_deal(payload,
                                  source="cex:binance:derived-observation") is True
        assert persist_venue_deal(payload,
                                  source="cex:binance:derived-observation") is True
        rows = TradeDealRepository(db).list_deals(acct, limit=10)
        assert len(rows) == 1
        assert rows[0]["venue_deal_ref"] == "v-ord-1:entry:0.5"
        assert rows[0]["deal_id"] == "binance:acct-venue-1:v-ord-1:entry:0.5"
        for field in ("fee", "swap", "pnl", "executed_at"):
            assert rows[0][field] is None
        assert rows[0]["source"] == "cex:binance:derived-observation"
    finally:
        try:
            _clean_live_trade_tables(db)
        except Exception:  # noqa: BLE001
            pass
        db.close()


def test_cex_observed_fill_persists_only_measured_increments():
    """CEX deal rows must be grounded in venue-reported cumulative fills."""
    from execution.cex.gateway import CexGateway
    from persistence.db import make_live_session

    class FakeVenue:
        PAPER = "paper"
        TESTNET = "testnet"
        mode = "testnet"
        name = "binance"

    acct = "acct-cex-1"
    db = make_live_session()
    try:
        _clean_live_trade_tables(db)
        gw = CexGateway(venue=FakeVenue(), account_id=acct)
        fill = dict(symbol="BTCUSDT", side="buy", deal_kind="entry",
                    order_ref="v-ord-9", price=100.0)
        gw._persist_venue_fill(qty=0.5, cumulative_qty=0.5, **fill)
        gw._persist_venue_fill(qty=0.5, cumulative_qty=0.5, **fill)
        gw._persist_venue_fill(qty=0.25, cumulative_qty=0.75, **fill)

        rows = TradeDealRepository(db).list_deals(acct, limit=10)
        assert len(rows) == 2
        assert sorted(r["qty"] for r in rows) == pytest.approx([0.25, 0.5])
        assert all(r["fee"] is None and r["pnl"] is None for r in rows)
        assert all(r["source"] == "cex:binance:derived-observation" for r in rows)
    finally:
        try:
            _clean_live_trade_tables(db)
        except Exception:  # noqa: BLE001
            pass
        db.close()


def test_paper_execution_persists_governed_lineage_when_account_supplied():
    """Paper fills are durable when scoped, but never gain a venue ref/deal."""
    import time

    from core.contracts import TradeDirection
    from core.state import MarketState, state
    from decision.thesis import TradeCandidate
    from execution.engine import ExecutionEngine
    from persistence.db import make_live_session
    from risk.governor import RiskDecision, RiskDecisionKind

    acct = "acct-paper-1"
    symbol = "EURUSD-test-paper"
    previous_market = state.market.get(symbol)
    db = make_live_session()
    created_orders: list = []
    created_positions: list = []
    try:
        _clean_live_trade_tables(db)
        state.upsert_market(MarketState(
            symbol=symbol, bid=1.10, ask=1.1001, spread=0.0001,
            last_price=1.10005, last_tick_time=time.time(), tick_size=0.00001,
            tick_value=1.0, volume_min=0.01, volume_step=0.01, volume_max=100.0))
        candidate = TradeCandidate(
            candidate_id="cand-paper-1", thesis_id="th-paper-1", symbol=symbol,
            direction=TradeDirection.LONG, entry=1.10, stop_loss=1.09,
            take_profit=1.12, size=0.10, risk_reward=2.0, confidence=0.8,
            strategy_id="strat-paper-1")
        decision = RiskDecision(
            decision_id="risk-paper-1", candidate_id=candidate.candidate_id,
            kind=RiskDecisionKind.APPROVED)
        ticket = ExecutionEngine().execute(candidate, decision, account_id=acct)
        assert ticket is not None
        created_orders = [oid for oid, o in state.orders.items()
                          if getattr(o, "account_id", "") == acct]
        created_positions = [pid for pid, p in state.positions.items()
                             if getattr(p, "account_id", "") == acct]
        assert len(created_orders) == 1
        assert len(created_positions) == 1

        order = TradeOrderRepository(db).get_order(acct, created_orders[0])
        assert order["venue"] == "paper"
        assert order["risk_decision_id"] == "risk-paper-1"
        assert order["candidate_id"] == "cand-paper-1"
        assert order["strategy_id"] == "strat-paper-1"
        assert order["venue_order_ref"] is None
        positions = TradePositionRepository(db).list_positions(acct, limit=10)
        pos = next(p for p in positions
                   if p["position_id"] == created_positions[0])
        assert pos["venue"] == "paper"
        assert pos["order_id"] == created_orders[0]
        assert TradeDealRepository(db).list_deals(acct, limit=10) == []
    finally:
        for oid in created_orders:
            state.orders.pop(oid, None)
        for pid in created_positions:
            state.positions.pop(pid, None)
        if previous_market is None:
            state.market.pop(symbol, None)
        else:
            state.upsert_market(previous_market)
        try:
            _clean_live_trade_tables(db)
        except Exception:  # noqa: BLE001
            pass
        db.close()


def test_rebuild_is_reproducible_after_restart():
    """A fresh process/session must derive the same truth, not append to it."""
    import time
    from types import SimpleNamespace

    from execution.trade_persistence import (
        persist_mt5_deal, rebuild_round_trips_and_cycles,
    )
    from persistence.db import make_live_session

    acct = "acct-restart-1"
    base = time.time()
    db = make_live_session()
    db2 = make_live_session()
    try:
        _clean_live_trade_tables(db)
        # MT5 reports commission signed (a charge is negative): 20.0 gross
        # against 1.0 of costs nets 19.0.
        entry = SimpleNamespace(
            ticket=70001, deal=70001, type=0, entry=0, order=7001, position=7101,
            symbol="ETHUSD", volume=1.0, price=2000.0, commission=-0.5, swap=0.0,
            profit=0.0, time=base, currency="USD")
        exit_ = SimpleNamespace(
            ticket=70002, deal=70002, type=1, entry=1, order=7002, position=7101,
            symbol="ETHUSD", volume=1.0, price=2020.0, commission=-0.5, swap=0.0,
            profit=20.0, time=base + 30, currency="USD")
        assert persist_mt5_deal(entry, account_id=acct, strategy_id="strat-restart") is True
        assert persist_mt5_deal(exit_, account_id=acct, strategy_id="strat-restart") is True

        first = rebuild_round_trips_and_cycles(acct)
        assert first["ok"] is True
        first_rts = RoundTripRepository(db).list_round_trips(acct, limit=10)
        assert len(first_rts) == 1
        first_cycles = TradeCycleRepository(db).list_cycles(acct, limit=10)
        assert len(first_cycles) == 1

        # No in-memory state is carried into the second rebuild.
        second = rebuild_round_trips_and_cycles(acct)
        assert second["ok"] is True
        rts = RoundTripRepository(db2).list_round_trips(acct, limit=10)
        cycles = TradeCycleRepository(db2).list_cycles(acct, limit=10)
        assert len(rts) == 1
        assert len(cycles) == 1
        assert rts[0]["round_trip_id"] == first_rts[0]["round_trip_id"]
        assert cycles[0]["trades"] == first_cycles[0]["trades"] == 1
        assert cycles[0]["net_pnl"] == first_cycles[0]["net_pnl"] == pytest.approx(19.0)
    finally:
        try:
            _clean_live_trade_tables(db2)
        except Exception:  # noqa: BLE001
            pass
        try:
            _clean_live_trade_tables(db)
        except Exception:  # noqa: BLE001
            pass
        db2.close()
        db.close()


def test_persist_mt5_deal_reads_position_id_field():
    """Real MT5 deals expose `position_id`, not `position`: the durable
    row must carry venue_position_ref or the round-trip rebuild (which
    groups by it) can never pair the entry with the exit."""
    from types import SimpleNamespace
    import time

    from execution.trade_persistence import (
        persist_mt5_deal, rebuild_round_trips_and_cycles)
    from persistence.db import make_live_session

    acct = "acct-live-posid"
    base = time.time()
    db = make_live_session()
    try:
        _clean_live_trade_tables(db)
        entry = SimpleNamespace(
            ticket=2001, deal=2001, type=1, entry=0, order=6001,
            position_id=8001,
            symbol="BTCUSD", volume=0.10, price=60000.0, commission=0.0,
            swap=0.0, profit=0.0, time=base, currency="USD",
        )
        exit_ = SimpleNamespace(
            ticket=2002, deal=2002, type=0, entry=1, order=6002,
            position_id=8001,
            symbol="BTCUSD", volume=0.10, price=59900.0, commission=0.0,
            swap=0.0, profit=10.0, time=base + 120, currency="USD",
        )
        assert persist_mt5_deal(entry, account_id=acct) is True
        assert persist_mt5_deal(exit_, account_id=acct) is True

        rows = TradeDealRepository(db).list_deals(acct, limit=10)
        assert len(rows) == 2
        assert all(r["venue_position_ref"] == "8001" for r in rows)

        result = rebuild_round_trips_and_cycles(acct)
        assert result.get("ok") is True
        assert result.get("round_trips_upserted", 0) >= 1
    finally:
        try:
            _clean_live_trade_tables(db)
        except Exception:  # noqa: BLE001
            pass
        db.close()


def test_rebuild_round_trip_id_fits_a_production_shaped_account():
    """The derived round_trip_id embeds the account id twice over (once
    directly, once inside each `mt5:{account}:{ticket}` deal id), so for
    a real 32-character account id it runs well past 64 characters.
    SQLite never enforced the old VARCHAR(64); PostgreSQL refused the
    insert and the rebuild silently upserted nothing. This is the
    contract that column width has to honour."""
    from types import SimpleNamespace
    import time

    from execution.trade_persistence import (
        persist_mt5_deal, rebuild_round_trips_and_cycles)
    from persistence.db import make_live_session

    acct = "2d66b964819943988a249bb9efa5e85e"
    base = time.time()
    db = make_live_session()
    try:
        _clean_live_trade_tables(db)
        entry = SimpleNamespace(
            ticket=3001, deal=3001, type=1, entry=0, order=7001,
            position_id=9001,
            symbol="BTCUSD", volume=0.10, price=60000.0, commission=0.0,
            swap=0.0, profit=0.0, time=base, currency="USD",
        )
        exit_ = SimpleNamespace(
            ticket=3002, deal=3002, type=0, entry=1, order=7002,
            position_id=9001,
            symbol="BTCUSD", volume=0.10, price=59900.0, commission=0.0,
            swap=0.0, profit=10.0, time=base + 120, currency="USD",
        )
        assert persist_mt5_deal(entry, account_id=acct) is True
        assert persist_mt5_deal(exit_, account_id=acct) is True

        result = rebuild_round_trips_and_cycles(acct)
        assert result.get("ok") is True
        assert result.get("round_trips_upserted", 0) >= 1

        rts = RoundTripRepository(db).list_round_trips(acct, limit=10)
        assert len(rts) == 1
        assert len(rts[0]["round_trip_id"]) > 64
    finally:
        _clean_live_trade_tables(db)
        db.close()
