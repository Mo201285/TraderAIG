"""2026-12-23 worker-duplication repair: single-flight, heartbeat,
clearance single source, session_login truth, positions-from-deals.

Each test pins one failure the audit found live: three attached
engines claiming 1556265 while the record named one; a connection
row stuck at `starting` with a spawn-day heartbeat; USDCAD v7
labelled promotion-cleared while governor-blocked; session_login
read from a stale common.ini fossil (1394844); position rows open a
day after their exit deals, realized_pnl disagreeing with deals.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from accounts.supervisor import AccountSupervisor, SupervisorError  # noqa: E402


class _FakeConnections:
    def __init__(self):
        self.row = {"account_id": "acct-a", "pid": 7700, "port": 8103,
                    "instance": "", "status": "starting",
                    "last_heartbeat_at": 1000.0, "last_error": "old"}

    def get(self, account_id, kind):
        return dict(self.row) if account_id == "acct-a" else None

    def set_status(self, account_id, kind, status, last_error=None):
        self.row["status"] = status
        if last_error is not None:
            self.row["last_error"] = last_error
        return True

    def heartbeat(self, account_id, kind):
        self.row["last_heartbeat_at"] = time.time()
        return True


def _supervisor(connections, spawn_calls):
    return AccountSupervisor(
        registry=object(), connections=connections, credentials=object(),
        spawn=lambda plan: spawn_calls.append(plan) or 9999)


def test_find_live_workers_names_every_duplicate(monkeypatch):
    connections = _FakeConnections()
    sup = _supervisor(connections, [])

    def health(account_id, port, path, *, method, payload=None):
        return {"ok": True, "role": "mt5_account_worker",
                "account_id": account_id, "attached": True, "orders": 1}

    monkeypatch.setattr(AccountSupervisor, "_worker_request",
                        staticmethod(health))
    monkeypatch.setattr("accounts.supervisor.port_in_use",
                        lambda port: port in {8100, 8101, 8102, 8103})
    live = sup.find_live_workers("acct-a")
    # 8102 answers for this account in the fake, so it counts too;
    # the point is every attached claimant is named, recorded or not.
    assert [w["port"] for w in live] == [8103, 8100, 8101, 8102]
    assert live[0]["recorded"] is True
    assert all(not w["recorded"] for w in live[1:])


def test_start_refuses_beside_duplicates_and_never_spawns(monkeypatch):
    # Recorded pid dead (the Host-restart shape): adoption must not
    # pick one of several attached claimants. With the recorded pid
    # alive, start() refuses earlier without probing (existing
    # contract) and the Host healthy-path scan owns duplicate alerts.
    connections = _FakeConnections()
    connections.row["pid"] = 4242
    monkeypatch.setattr("accounts.supervisor.pid_alive", lambda pid: False)
    spawn_calls = []
    sup = _supervisor(connections, spawn_calls)
    monkeypatch.setattr(
        AccountSupervisor, "find_live_workers",
        lambda self, account_id: [{"port": 8103, "recorded": True},
                                  {"port": 8100, "recorded": False},
                                  {"port": 8101, "recorded": False}])
    with pytest.raises(SupervisorError) as exc:
        sup.start("acct-a")
    message = str(exc.value)
    assert "3 live workers" in message
    assert ":8100" in message and ":8101" in message and ":8103" in message
    assert spawn_calls == []


def test_note_healthy_refreshes_status_and_heartbeat_throttled():
    connections = _FakeConnections()
    sup = _supervisor(connections, [])
    assert sup.note_healthy("acct-a") is True
    assert connections.row["status"] == "connected"
    assert connections.row["last_error"] == ""
    assert time.time() - connections.row["last_heartbeat_at"] < 5
    # Fresh connected row: no rewrite every Host cycle.
    assert sup.note_healthy("acct-a") is False
    assert sup.note_healthy("unknown-account") is False


def test_promotion_cleared_excludes_governor_blocked_v7(monkeypatch):
    from operations import live_engine

    entries = [
        {"strategy_id": "btcusd:ict_liquidity_sweep_reversal:v1",
         "stage": "paper", "instrument_type": "crypto",
         "asset": "BTCUSD", "venue": "mt5"},
        {"strategy_id": "usdcad:ict_liquidity_sweep_reversal:v7",
         "stage": "paper", "instrument_type": "forex",
         "asset": "USDCAD", "venue": "mt5"},
    ]
    monkeypatch.setattr(live_engine, "_load_registry_entries",
                        lambda: entries)
    # Real config/governance_blocks.json: v7 owner-blocked 2026-12-10.
    assert live_engine.promotion_cleared_strategies() == [
        "btcusd:ict_liquidity_sweep_reversal:v1"]
    assert live_engine.promotion_cleared_symbols() == ["BTCUSD"]


def test_governance_block_expiry_semantics(tmp_path):
    from operations.live_engine import _governance_blocked_strategy_ids

    path = tmp_path / "blocks.json"
    path.write_text(json.dumps({"blocks": [
        {"strategy_id": "a:active", "expires_at": None},
        {"strategy_id": "b:lapsed", "expires_at": "2020-01-01"},
        {"strategy_id": "c:typo", "expires_at": "not-a-date"},
        {"strategy_id": "d:future", "expires_at": "2999-01-01"},
    ]}), encoding="utf-8")
    assert _governance_blocked_strategy_ids(path=path) == {
        "a:active", "c:typo", "d:future"}
    assert _governance_blocked_strategy_ids(
        path=tmp_path / "missing.json") == set()


def test_session_login_is_live_identity_not_common_ini(tmp_path):
    from execution.mt5_adapter import MT5Adapter

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "common.ini").write_text(
        "[Common]\nLogin=1394844\nServer=FTTrading-Server\n",
        encoding="utf-8")
    adapter = MT5Adapter(login=1556265, server="FTTrading-Server",
                         terminal_path=str(tmp_path / "terminal64.exe"),
                         account_id="acct-a")
    adapter.live_identity = lambda: {  # type: ignore[method-assign]
        "venue_login": "1556265", "venue_server": "FTTrading-Server",
        "trade_mode": 0, "terminal_company": ""}
    status = adapter.status()
    assert status["session_login"] == "1556265"
    assert status["terminal_config_login"] == "1394844"
    adapter.live_identity = lambda: None  # type: ignore[method-assign]
    assert adapter.status()["session_login"] is None


class _FakeDealRepo:
    def __init__(self, deals):
        self.deals = deals
        self.asked = []

    def list_deals(self, account_id, limit=5000):
        self.asked.append(account_id)
        return [d for d in self.deals if d["account_id"] == account_id]


class _FakePositionRepo:
    def __init__(self, rows):
        self.rows = {r["position_id"]: dict(r) for r in rows}
        self.asked = []

    def list_positions(self, account_id, limit=5000):
        self.asked.append(account_id)
        return [dict(r) for r in self.rows.values()
                if r["account_id"] == account_id]

    def save_position(self, payload):
        self.rows[payload["position_id"]] = dict(payload)
        return dict(payload)


def _deal(ref, kind, qty, pnl, at, account="acct-a", side="buy",
          price=100.0):
    return {"account_id": account, "venue": "mt5",
            "venue_position_ref": ref, "symbol": "BTCUSD", "side": side,
            "deal_kind": kind, "qty": qty, "price": price, "pnl": pnl,
            "fee": 0.0, "swap": 0.0, "executed_at": at}


def test_reconcile_settles_stale_open_and_corrects_realized():
    from execution.trade_persistence import reconcile_positions_from_deals

    deals = [
        # Stale open row, exit deal exists (the 63817201 shape).
        _deal("111", "entry", 0.13, 0.0, 1000.0),
        _deal("111", "exit", 0.13, 13.87, 2000.0, side="sell", price=101.0),
        # Closed row, in-memory realized wrong (the 63939964 shape).
        _deal("222", "entry", 0.13, 0.0, 1000.0, side="sell"),
        _deal("222", "exit", 0.13, -14.22, 3000.0, side="buy"),
        # Partial exit: stays open, realized from deals.
        _deal("333", "entry", 0.20, 0.0, 1000.0),
        _deal("333", "exit", 0.10, 5.00, 2500.0, side="sell"),
        # Complete deals, no row: created closed.
        _deal("444", "entry", 0.10, 0.0, 1000.0),
        _deal("444", "exit", 0.10, -2.50, 2600.0, side="sell"),
        # Another account's deals must never touch this account.
        _deal("555", "entry", 0.10, 0.0, 1000.0, account="acct-b"),
        _deal("555", "exit", 0.10, 99.0, 2600.0, account="acct-b",
              side="sell"),
        # Exit without entry: incomplete, skipped not guessed.
        _deal("666", "exit", 0.10, 7.0, 2600.0, side="sell"),
    ]
    rows = [
        {"position_id": "111", "account_id": "acct-a",
         "venue_position_ref": "111", "symbol": "BTCUSD", "side": "long",
         "volume": 0.13, "status": "open", "realized_pnl": 0.0,
         "unrealized_pnl": 2.68, "closed_at": None},
        {"position_id": "222", "account_id": "acct-a",
         "venue_position_ref": "222", "symbol": "BTCUSD", "side": "short",
         "volume": 0.13, "status": "closed", "realized_pnl": -11.752,
         "unrealized_pnl": 0.0, "closed_at": 2900.0},
        {"position_id": "333", "account_id": "acct-a",
         "venue_position_ref": "333", "symbol": "BTCUSD", "side": "long",
         "volume": 0.20, "status": "open", "realized_pnl": 0.0,
         "unrealized_pnl": 1.0, "closed_at": None},
    ]
    deal_repo, pos_repo = _FakeDealRepo(deals), _FakePositionRepo(rows)
    stats = reconcile_positions_from_deals(
        "acct-a", deal_repo=deal_repo, position_repo=pos_repo)
    assert stats["ok"] is True
    assert (stats["settled"], stats["corrected"], stats["created"],
            stats["partial_updated"]) == (1, 1, 1, 1)
    assert pos_repo.rows["111"]["status"] == "closed"
    assert pos_repo.rows["111"]["realized_pnl"] == 13.87
    assert pos_repo.rows["111"]["closed_at"] == 2000.0
    assert pos_repo.rows["111"]["unrealized_pnl"] == 0.0
    assert pos_repo.rows["222"]["realized_pnl"] == -14.22
    assert pos_repo.rows["222"]["closed_at"] == 3000.0
    assert pos_repo.rows["333"]["status"] == "open"
    assert pos_repo.rows["333"]["realized_pnl"] == 5.0
    assert pos_repo.rows["444"]["status"] == "closed"
    assert pos_repo.rows["444"]["realized_pnl"] == -2.5
    assert "555" not in pos_repo.rows and "666" not in pos_repo.rows
    assert deal_repo.asked == ["acct-a"] and pos_repo.asked == ["acct-a"]
    # Idempotent: a second pass rewrites nothing.
    again = reconcile_positions_from_deals(
        "acct-a", deal_repo=deal_repo, position_repo=pos_repo)
    assert (again["settled"], again["corrected"], again["created"],
            again["partial_updated"]) == (0, 0, 0, 0)


def test_closed_position_row_cannot_be_resurrected_by_stale_memory():
    from persistence.db import bind_test_session
    from persistence.models_trades import TradePositionRecord
    from persistence.repositories_trades import TradePositionRepository
    from sqlalchemy import delete

    session = bind_test_session()
    session.execute(delete(TradePositionRecord).where(
        TradePositionRecord.position_id == "repair-test-1"))
    session.commit()
    repo = TradePositionRepository(session)
    repo.save_position({
        "position_id": "repair-test-1", "account_id": "acct-a",
        "venue": "mt5", "venue_position_ref": "repair-test-1",
        "symbol": "BTCUSD", "side": "long", "volume": 0.13,
        "status": "closed", "realized_pnl": 13.87,
        "unrealized_pnl": 0.0, "closed_at": 2000.0})
    # Stale in-memory copy persisted after the close.
    out = repo.save_position({
        "position_id": "repair-test-1", "account_id": "acct-a",
        "venue": "mt5", "venue_position_ref": "repair-test-1",
        "symbol": "BTCUSD", "side": "long", "volume": 0.13,
        "status": "open", "realized_pnl": 0.0,
        "unrealized_pnl": 2.68, "closed_at": None})
    assert out["status"] == "closed"
    assert out["realized_pnl"] == 13.87
    assert out["closed_at"] == 2000.0
    # Evidence-backed closed->closed correction still applies, and an
    # unknown realized never erases the settled figure.
    out = repo.save_position({
        "position_id": "repair-test-1", "account_id": "acct-a",
        "venue": "mt5", "venue_position_ref": "repair-test-1",
        "symbol": "BTCUSD", "side": "long", "volume": 0.13,
        "status": "closed", "realized_pnl": None,
        "unrealized_pnl": 0.0, "closed_at": 2000.0})
    assert out["realized_pnl"] == 13.87
    session.execute(delete(TradePositionRecord).where(
        TradePositionRecord.position_id == "repair-test-1"))
    session.commit()
