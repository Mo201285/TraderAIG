"""Two account desks in one process must not share decision state.

The default `TradingLoop` still resolves the process singletons. These tests pin
the injected contract that a second account desk depends on: its own canonical
state, boards, screener, governor and ledger, and records that say which
account produced them.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.contracts import TradeDirection  # noqa: E402
from core.pipeline import TradingLoop  # noqa: E402
from core.state import CanonicalState, MarketState  # noqa: E402
from decision.candidate import CandidateBoard  # noqa: E402
from decision.opportunity import OpportunityBoard, OpportunityEngine  # noqa: E402
from decision.thesis import TradeCandidate  # noqa: E402
from governance.identity import RiskPolicy  # noqa: E402
from learning.experience import ExperienceLedger  # noqa: E402
from risk.governor import RiskDecision, RiskDecisionKind, RiskGovernor  # noqa: E402
from schools.board import SchoolBoard  # noqa: E402

ACCOUNT_A = "TEST-ACCT-A"
ACCOUNT_B = "TEST-ACCT-B"


def _desk(account_id: str, spread: float, price: float, tmp_path: Path):
    store = CanonicalState()
    store.upsert_market(MarketState(symbol="BTCUSD", bid=price, ask=price + spread,
                                    spread=spread, last_price=price,
                                    last_tick_time=1000.0))
    board = OpportunityBoard(path=tmp_path / f"{account_id}.json")
    loop = TradingLoop(
        "BTCUSD", enable_execution=False,
        state_ref=store,
        candidate_board_ref=CandidateBoard(),
        opportunity_board_ref=board,
        opportunity_engine_ref=OpportunityEngine(board=board),
        school_board_ref=SchoolBoard(),
        governor_ref=RiskGovernor(store),
        ledger_ref=ExperienceLedger(),
        account_id=account_id,
    )
    return store, loop


def _candidate(account_id: str) -> TradeCandidate:
    return TradeCandidate(
        candidate_id=f"cand-{account_id}", thesis_id=f"thesis-{account_id}",
        symbol="BTCUSD", direction=TradeDirection.LONG, entry=100.0,
        stop_loss=99.0, take_profit=102.0, size=0.1, risk_reward=2.0,
        confidence=0.8)


def test_two_desks_keep_their_own_market_and_boards(tmp_path):
    store_a, loop_a = _desk(ACCOUNT_A, 1.0, 100.0, tmp_path)
    store_b, loop_b = _desk(ACCOUNT_B, 2.0, 200.0, tmp_path)

    assert loop_a._spread() == 1.0
    assert loop_b._spread() == 2.0
    assert loop_a._volume() == 100.0
    assert loop_b._volume() == 200.0

    assert loop_a._state is store_a and loop_b._state is store_b
    assert loop_a._candidates is not loop_b._candidates
    assert loop_a._opportunities is not loop_b._opportunities
    assert loop_a._schools is not loop_b._schools
    assert loop_a._governor is not loop_b._governor
    assert loop_a._ledger is not loop_b._ledger


def test_records_are_read_from_the_desks_own_market(tmp_path):
    _, loop_a = _desk(ACCOUNT_A, 1.0, 100.0, tmp_path)
    _, loop_b = _desk(ACCOUNT_B, 2.0, 200.0, tmp_path)
    decision = RiskDecision(decision_id="d", candidate_id="c",
                            kind=RiskDecisionKind.VETOED, reason="test")

    record_a = loop_a._decision_record(_candidate(ACCOUNT_A), decision)
    record_b = loop_b._decision_record(_candidate(ACCOUNT_B), decision)

    assert record_a.market_snapshot.bid == 100.0
    assert record_b.market_snapshot.bid == 200.0
    assert record_a.metadata["account_id"] == ACCOUNT_A
    assert record_b.metadata["account_id"] == ACCOUNT_B


def test_each_desk_resolves_its_account_policy_instead_of_owner_context():
    policies = {
        ACCOUNT_A: RiskPolicy(max_risk_per_trade=0.004),
        ACCOUNT_B: RiskPolicy(max_risk_per_trade=0.002),
    }
    calls = []

    def resolve(account_id):
        calls.append(account_id)
        return policies[account_id]

    loop_a = TradingLoop("BTCUSD", account_id=ACCOUNT_A,
                         risk_policy_resolver=resolve)
    loop_b = TradingLoop("BTCUSD", account_id=ACCOUNT_B,
                         risk_policy_resolver=resolve)
    context = SimpleNamespace(user_policy=RiskPolicy(max_risk_per_trade=0.01))

    assert loop_a._policy_for(context) is policies[ACCOUNT_A]
    assert loop_b._policy_for(context) is policies[ACCOUNT_B]
    assert calls == [ACCOUNT_A, ACCOUNT_B]

    policies[ACCOUNT_A] = RiskPolicy(max_risk_per_trade=0.003)
    assert loop_a._policy_for(context) is policies[ACCOUNT_A]


def test_account_policy_resolution_fails_closed_without_account_identity():
    loop = TradingLoop(
        "BTCUSD",
        risk_policy_resolver=lambda _: RiskPolicy(),
    )

    with pytest.raises(RuntimeError, match="without account_id"):
        loop._policy_for(SimpleNamespace(user_policy=RiskPolicy()))


def test_account_learning_read_filters_the_owner_ledger_by_account(
        monkeypatch):
    from accounts.desk import AccountDecisionDeskManager
    from learning.experience import ExperienceRecord

    account = {
        "account_id": ACCOUNT_A,
        "owner_user_id": "owner-a",
        "status": "active",
        "venue": "mt5",
        "venue_login": "71001",
        "venue_server": "S",
    }

    class AccountRepo:
        def get(self, account_id):
            return account if account_id == ACCOUNT_A else None

    class Adapter:
        def sync_history(self, *, days):
            assert days == 10000
            return []

    ledger = ExperienceLedger()
    ledger.record(ExperienceRecord(
        record_id="account-a-deal",
        decision_id="deal-a",
        timestamp=1000,
        metadata={"account_id": ACCOUNT_A},
        owner_user_id="owner-a",
    ))
    ledger.record(ExperienceRecord(
        record_id="account-b-deal",
        decision_id="deal-b",
        timestamp=1000,
        metadata={"account_id": ACCOUNT_B},
        owner_user_id="owner-a",
    ))
    manager = AccountDecisionDeskManager(account_repo=AccountRepo())
    manager._desks[ACCOUNT_A] = {"ledger": ledger, "adapter": Adapter()}

    def fail_owner_wide_load(**_kwargs):
        raise AssertionError(
            "an account desk must not hydrate the owner-wide ledger")

    monkeypatch.setattr(
        ledger, "load_from_db", fail_owner_wide_load)
    monkeypatch.setattr("persistence.db.persistence_enabled", lambda: False)

    result = manager.learning(
        ACCOUNT_A, owner_user_id="owner-a", limit=50)

    assert result["count"] == 1
    assert result["records"][0]["record_id"] == "account-a-deal"
    assert result["records"][0]["metadata"]["account_id"] == ACCOUNT_A


def test_account_desk_manager_injects_distinct_runtime_state(
        tmp_path, monkeypatch):
    import accounts.desk as desk_module
    from accounts.desk import AccountDecisionDeskManager
    from accounts.strategy_bindings import AccountStrategyBindings

    accounts = {
        "A": {"account_id": "A", "owner_user_id": "owner",
              "status": "active", "venue": "mt5", "venue_login": "71001",
              "venue_server": "S"},
        "B": {"account_id": "B", "owner_user_id": "owner",
              "status": "active", "venue": "mt5", "venue_login": "71002",
              "venue_server": "S"},
    }

    class AccountRepo:
        def get(self, account_id):
            return accounts.get(account_id)

    class Adapter:
        def __init__(self, account_id, **kwargs):
            self.account_id = account_id
            self.kwargs = kwargs

        def status(self):
            return {"account_id": self.account_id, "connected": True}

    engines = []

    class Engine:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.running = False

        def start(self, interval):
            self.running = True
            self.interval = interval
            return True

        def status(self):
            return {"running": self.running, "symbols": ["EURUSD"],
                    "timeframe": "M15", "cycles": 0, "errors": []}

        def stop(self):
            self.running = False

    def engine_factory(**kwargs):
        engine = Engine(**kwargs)
        engines.append(engine)
        return engine

    monkeypatch.setattr(desk_module, "RemoteAccountAdapter", Adapter)
    monkeypatch.setattr(
        "accounts.live_authorization.AccountLiveAuthorizationService.require_for_account",
        lambda self, account_id, owner_user_id: None,
    )
    monkeypatch.setattr(
        AccountStrategyBindings, "summary",
        staticmethod(lambda account_id: {"account_id": account_id,
                                         "count": 0, "bindings": []}))
    manager = AccountDecisionDeskManager(
        account_repo=AccountRepo(), engine_factory=engine_factory,
        data_dir=tmp_path)
    manager.eligible_strategies = lambda account_id: ["strategy-v1"]
    monkeypatch.setenv("TRADERAIG_MT5_HISTORY_SYNC_ENABLED", "0")
    monkeypatch.setenv("TRADERAIG_MT5_HISTORY_SYNC_INTERVAL", "60")
    monkeypatch.setenv("TRADERAIG_MT5_HISTORY_INITIAL_DAYS", "10000")

    manager.start("A", symbols=["EURUSD"])
    manager.start("B", symbols=["EURUSD"])

    first, second = (engine.kwargs for engine in engines)
    assert first["state_ref"] is not second["state_ref"]
    assert first["plane"].account_scope == "A"
    assert second["plane"].account_scope == "B"
    assert first["candidate_board_ref"] is not second["candidate_board_ref"]
    assert first["opportunity_board_ref"] is not second["opportunity_board_ref"]
    assert first["governor_ref"] is not second["governor_ref"]
    assert first["ledger_ref"] is not second["ledger_ref"]
    assert first["require_worker"] is True
    assert first["history_sync_enabled"] is False
    assert first["history_sync_interval"] == 60
    assert first["history_initial_days"] == 10000


def test_live_desk_refuses_to_start_without_account_consent(monkeypatch, tmp_path):
    from accounts.desk import AccountDecisionDeskManager, AccountDeskError
    from accounts.live_authorization import LiveAuthorizationError

    account = {
        "account_id": "A", "owner_user_id": "owner", "status": "active",
        "venue": "mt5", "venue_login": "71001", "venue_server": "S",
    }

    class AccountRepo:
        def get(self, account_id):
            return account if account_id == "A" else None

    def refuse(self, account_id, owner_user_id):
        raise LiveAuthorizationError(
            "account_live_authorization_required",
            "explicit live authorization is required", 403)

    monkeypatch.setattr(
        "accounts.live_authorization.AccountLiveAuthorizationService.require_for_account",
        refuse,
    )
    manager = AccountDecisionDeskManager(
        account_repo=AccountRepo(), data_dir=tmp_path)

    with pytest.raises(AccountDeskError, match="explicit live authorization"):
        manager.start("A", symbols=["EURUSD"])


@pytest.mark.parametrize("attached", [True, False])
def test_stopped_desk_status_probes_recorded_worker_health(
        monkeypatch, attached):
    from accounts.desk import AccountDecisionDeskManager
    from accounts.strategy_bindings import AccountStrategyBindings

    account = {
        "account_id": ACCOUNT_A,
        "owner_user_id": "owner",
        "status": "active",
        "venue": "mt5",
        "venue_login": "71001",
        "venue_server": "S",
    }

    class AccountRepo:
        def get(self, account_id):
            return account if account_id == ACCOUNT_A else None

    class Client:
        def __init__(self, endpoint, *, timeout):
            assert endpoint == "worker-endpoint"
            assert timeout == 1.0

        def health(self):
            return {
                "ok": True,
                "account_id": ACCOUNT_A,
                "attached": attached,
                "cycles": 178,
            }

    monkeypatch.setattr(
        "accounts.supervisor.AccountSupervisor.runtime",
        lambda self, account_id: {
            "known_connection": True,
            "account_id": account_id,
            "pid": 42,
            "port": 8100,
            "status": "starting",
            "process_alive": True,
        })
    monkeypatch.setattr(
        "execution.worker_client.endpoint_for",
        lambda account_id: "worker-endpoint")
    monkeypatch.setattr("execution.worker_client.WorkerClient", Client)
    monkeypatch.setattr(
        AccountStrategyBindings, "summary",
        staticmethod(lambda account_id: {"account_id": account_id,
                                         "count": 0, "bindings": []}))

    status = AccountDecisionDeskManager(account_repo=AccountRepo()).status(
        ACCOUNT_A)

    assert status["running"] is False
    assert status["worker"]["process_alive"] is True
    assert status["worker"]["connected"] is attached
    assert status["worker"]["cycles"] == 178


def test_stopped_desk_status_surfaces_worker_health_failure(monkeypatch):
    from accounts.desk import AccountDecisionDeskManager
    from accounts.strategy_bindings import AccountStrategyBindings
    from execution.worker_client import WorkerError

    account = {
        "account_id": ACCOUNT_A,
        "owner_user_id": "owner",
        "status": "active",
        "venue": "mt5",
        "venue_login": "71001",
        "venue_server": "S",
    }

    class AccountRepo:
        def get(self, account_id):
            return account if account_id == ACCOUNT_A else None

    class Client:
        def __init__(self, endpoint, *, timeout):
            pass

        def health(self):
            raise WorkerError("health endpoint timed out")

    monkeypatch.setattr(
        "accounts.supervisor.AccountSupervisor.runtime",
        lambda self, account_id: {
            "known_connection": True,
            "account_id": account_id,
            "pid": 42,
            "port": 8100,
            "status": "starting",
            "process_alive": True,
        })
    monkeypatch.setattr(
        "execution.worker_client.endpoint_for",
        lambda account_id: "worker-endpoint")
    monkeypatch.setattr("execution.worker_client.WorkerClient", Client)
    monkeypatch.setattr(
        AccountStrategyBindings, "summary",
        staticmethod(lambda account_id: {"account_id": account_id,
                                         "count": 0, "bindings": []}))

    status = AccountDecisionDeskManager(account_repo=AccountRepo()).status(
        ACCOUNT_A)

    assert status["worker"]["process_alive"] is True
    assert "connected" not in status["worker"]
    assert status["worker"]["health_error"] == "health endpoint timed out"
    assert status["last_error"] == "health endpoint timed out"
