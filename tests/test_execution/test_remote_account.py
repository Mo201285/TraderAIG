"""Account identity and market partition checks for remote desk adapters."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.market_plane import MarketPlane  # noqa: E402
from core.state import CanonicalState, MarketState  # noqa: E402
from execution.remote_account import RemoteAccountAdapter  # noqa: E402
from execution.worker_client import WorkerError  # noqa: E402


def _adapter():
    return RemoteAccountAdapter(
        "account-a", login="71001", server="DeskServer",
        state_ref=CanonicalState(),
        plane=MarketPlane().scope("account-a"),
        endpoint_resolver=lambda _: None,
    )


def test_position_management_refuses_a_worker_response_for_another_account(
        monkeypatch):
    adapter = _adapter()

    class Client:
        def modify_position(self, *_args, **_kwargs):
            return {"ok": True, "account_id": "account-b"}

    monkeypatch.setattr(adapter, "_client", lambda: Client())

    with pytest.raises(WorkerError, match="account does not match"):
        adapter.modify_position("position-1", new_sl=99.0)


def test_market_quotes_are_isolated_by_account_scope():
    plane = MarketPlane()
    account_a = plane.scope("account-a")
    account_b = plane.scope("account-b")
    quote = MarketState(
        symbol="EURUSD", bid=1.1, ask=1.2, spread=0.1,
        last_price=1.15, last_tick_time=1000.0)

    account_a.publish_quote(quote)

    assert account_a.quote("EURUSD") is quote
    assert account_b.quote("EURUSD") is None


def test_history_records_are_namespaced_and_owned_by_the_account(monkeypatch):
    from learning.experience import ExperienceLedger

    account_ledger = ExperienceLedger()
    adapter = RemoteAccountAdapter(
        "account-a", login="71001", server="DeskServer",
        state_ref=CanonicalState(),
        plane=MarketPlane().scope("account-a"),
        owner_user_id="owner-a",
        ledger_ref=account_ledger,
        endpoint_resolver=lambda _: None,
    )

    class Client:
        def history(self, days):
            assert days == 10000
            return {
                "ok": True,
                "account_id": "account-a",
                "records": [{
                    "record_id": "mt5:account-a:deal-1",
                    "decision_id": "deal-1",
                    "timestamp": 1000,
                    "actual_result": {
                        "symbol": "EURUSD", "pnl": 12.5, "filled": True,
                    },
                    "metadata": {"account_id": "account-a"},
                }],
            }

    target_global = ExperienceLedger()
    monkeypatch.setattr("learning.experience.ledger", target_global)
    monkeypatch.setattr(adapter, "_client", lambda: Client())

    imported = adapter.sync_history(days=10000)
    retried = adapter.sync_history(days=10000)

    assert imported[0]["record_id"] == "account:account-a:mt5:account-a:deal-1"
    assert imported[0]["metadata"]["account_id"] == "account-a"
    assert retried[0]["record_id"] == imported[0]["record_id"]
    assert len(account_ledger.all()) == 1
    assert len(target_global.all()) == 1
    assert account_ledger.all()[0].owner_user_id == "owner-a"
    assert target_global.all()[0].owner_user_id == "owner-a"


def test_history_rejects_a_record_for_another_account(monkeypatch):
    adapter = _adapter()

    class Client:
        def history(self, _days):
            return {
                "ok": True,
                "account_id": "account-a",
                "records": [{
                    "record_id": "deal-1",
                    "timestamp": 1000,
                    "metadata": {"account_id": "account-b"},
                }],
            }

    adapter._account_id = "account-a"
    monkeypatch.setattr(adapter, "_client", lambda: Client())
    with pytest.raises(WorkerError, match="experience account"):
        adapter.sync_history()
