"""CEX reconciliation tests use mocked venue replies and an isolated DB session."""

from __future__ import annotations

import uuid

import pytest

from core.contracts import PositionStatus
from core.state import CanonicalState, state
from execution.cex.gateway import CexGateway
from execution.cex.venues import BinanceVenue, BybitVenue, OKXVenue
from persistence.db import bind_test_session
from persistence.models_trades import TradeCloseIntentRecord, TradePositionRecord
from persistence.repositories_trades import (
    TradeCloseIntentRepository,
    TradePositionRepository,
)


def _clear_state():
    state.__dict__.clear()
    state.__dict__.update(CanonicalState().__dict__)


class _FakeVenue:
    name = "binance"
    mode = "testnet"
    PAPER = "paper"
    account_id = "account-test"
    _api_key = "key"
    _api_secret = "secret"
    locked = False
    _last_error = ""

    def __init__(self):
        self.close_calls = 0
        self.replies = []

    def close_market_position(self, symbol, side, qty, client_order_id=""):
        self.close_calls += 1
        self.client_order_id = client_order_id
        return {
            "ok": True, "order_id": "exchange-close-1",
            "status": "submitted", "filled": 0.0, "price": 0.0,
        }

    def query_order(self, symbol, *, order_id="", client_order_id=""):
        assert order_id == "exchange-close-1"
        assert client_order_id == self.client_order_id
        return self.replies.pop(0)


@pytest.fixture
def trade_session():
    session = bind_test_session()
    account_id = f"cex-test-{uuid.uuid4().hex}"
    yield session, account_id
    session.execute(TradeCloseIntentRecord.__table__.delete().where(
        TradeCloseIntentRecord.account_id == account_id))
    session.execute(TradePositionRecord.__table__.delete().where(
        TradePositionRecord.account_id == account_id))
    session.commit()
    session.close()


def test_close_acceptance_and_partial_fill_do_not_close_position(
        monkeypatch, trade_session):
    import persistence.repositories_trades as repos

    session, account_id = trade_session
    _clear_state()
    position_repo = TradePositionRepository(session=session)
    intent_repo = TradeCloseIntentRepository(session=session)
    monkeypatch.setattr(repos, "TradePositionRepository",
                        lambda: position_repo)
    monkeypatch.setattr(repos, "TradeCloseIntentRepository",
                        lambda: intent_repo)
    position_repo.save_position({
        "position_id": "position-1", "account_id": account_id,
        "venue": "binance", "symbol": "BTCUSDT", "side": "long",
        "volume": 1.0, "entry_price": 100.0, "current_price": 100.0,
        "status": "open", "order_id": "entry-1",
    })

    venue = _FakeVenue()
    venue.account_id = account_id
    venue.replies = [
        {"ok": False, "error": "order details not available yet"},
        {"ok": True, "order_id": "exchange-close-1",
         "status": "partial", "filled": 0.4, "price": 101.0},
        {"ok": True, "order_id": "exchange-close-1",
         "status": "filled", "filled": 1.0, "price": 102.0},
    ]
    gateway = CexGateway(venue=venue, account_id=account_id)
    monkeypatch.setattr(gateway, "validate_account_binding",
                        lambda: (True, ""))

    assert gateway.close_position("position-1") is False
    unconfirmed = position_repo.list_positions(
        account_id, status="open")[0]
    assert unconfirmed["volume"] == pytest.approx(1.0)
    assert unconfirmed["realized_pnl"] is None

    # A retry reconciles the existing client order id instead of submitting
    # another close order.
    assert gateway.close_position("position-1") is False
    partial = position_repo.list_positions(
        account_id, status="open")[0]
    assert partial["volume"] == pytest.approx(0.6)
    assert partial["realized_pnl"] == pytest.approx(0.4)
    assert state.get_position("position-1").status == PositionStatus.OPEN

    # Simulate a process restart: state is empty, while the close intent and
    # partially reduced position remain durable.
    _clear_state()
    restarted = CexGateway(venue=venue, account_id=account_id)
    monkeypatch.setattr(restarted, "validate_account_binding",
                        lambda: (True, ""))
    assert restarted.reconcile_close_intents() == 1

    closed = position_repo.list_positions(account_id)[0]
    assert closed["status"] == "closed"
    assert closed["volume"] == pytest.approx(0.0)
    assert closed["realized_pnl"] == pytest.approx(2.0)
    assert state.get_position("position-1").status == PositionStatus.CLOSED
    assert venue.close_calls == 1


def test_binance_order_lookup_uses_client_id_and_cumulative_fill(monkeypatch):
    venue = BinanceVenue(mode="testnet", api_key="key", api_secret="secret")
    captured = {}

    def request(method, url, body=None, headers=None):
        captured.update(method=method, url=url)
        return {
            "orderId": 10, "clientOrderId": "intent1",
            "status": "PARTIALLY_FILLED", "executedQty": "0.5",
            "cummulativeQuoteQty": "51",
        }

    monkeypatch.setattr(venue, "_request", request)
    result = venue.query_order("BTCUSDT", client_order_id="intent1")
    assert result == {
        "ok": True, "order_id": "10", "client_order_id": "intent1",
        "status": "partial", "filled": 0.5, "price": 102.0,
    }
    assert captured["method"] == "GET"
    assert "origClientOrderId=intent1" in captured["url"]


def test_account_bound_venue_uses_only_that_accounts_vault_slots(monkeypatch):
    from core.secrets_vault import vault

    monkeypatch.setattr(vault, "resolve", lambda slot: slot)
    venue = BinanceVenue(mode="testnet", account_id="account-123")
    assert venue._api_key == "cex.binance.account-123.api_key"
    assert venue._api_secret == "cex.binance.account-123.api_secret"


def test_nonpaper_binding_rejects_account_venue_mismatch(monkeypatch):
    import accounts.registry as account_registry
    import persistence.db as db

    venue = _FakeVenue()
    gateway = CexGateway(venue=venue, account_id="account-test")

    class _Registry:
        def by_id(self, account_id):
            assert account_id == "account-test"
            return {"account_id": account_id, "venue": "okx"}

    monkeypatch.setattr(account_registry, "AccountRegistry", _Registry)
    monkeypatch.setattr(db, "persistence_enabled", lambda: True)
    valid, error = gateway.validate_account_binding()
    assert valid is False
    assert "venue mismatch" in error


def test_okx_order_lookup_maps_terminal_order_state(monkeypatch):
    venue = OKXVenue(mode="testnet", api_key="key", api_secret="secret",
                     passphrase="pass")
    captured = {}

    def request(method, url, body=None, headers=None):
        captured.update(method=method, url=url, headers=headers)
        return {"code": "0", "data": [{
            "ordId": "20", "clOrdId": "intent2",
            "state": "filled", "accFillSz": "0.25", "avgPx": "104",
        }]}

    monkeypatch.setattr(venue, "_request", request)
    result = venue.query_order("BTC-USDT", client_order_id="intent2")
    assert result["status"] == "filled"
    assert result["filled"] == 0.25
    assert result["price"] == 104.0
    assert "clOrdId=intent2" in captured["url"]
    assert captured["headers"]["OK-ACCESS-TIMESTAMP"]


def test_bybit_order_lookup_falls_back_to_history(monkeypatch):
    venue = BybitVenue(mode="testnet", api_key="key", api_secret="secret")
    requests = []

    def request(method, url, body=None, headers=None):
        requests.append(url)
        if "/realtime?" in url:
            return {"retCode": 0, "result": {"list": []}}
        return {"retCode": 0, "result": {"list": [{
            "orderId": "30", "orderLinkId": "intent3",
            "orderStatus": "Filled", "cumExecQty": "0.75",
            "avgPrice": "99",
        }]}}

    monkeypatch.setattr(venue, "_request", request)
    result = venue.query_order("BTCUSDT", client_order_id="intent3")
    assert result["status"] == "filled"
    assert result["filled"] == 0.75
    assert result["price"] == 99.0
    assert len(requests) == 2
    assert "/v5/order/history?" in requests[1]
