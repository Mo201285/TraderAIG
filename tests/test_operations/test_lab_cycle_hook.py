"""The lab-cycle hook (recommendations step 6): stage changes in the
lab registry are mirrored into the clearance file, and a withdrawal
auto-cascades into the register through the step-3 revoked state.

The trigger is explicit: the lab cycle calls ``sync_registry_stage``
after ``promote`` / ``demote`` / ``step_down`` / ``reinstate``. These
tests call the hook the same way, on tmp clearance files and the test
session -- never the live DB, never the live registry.
"""
import json
import sys
from datetime import datetime, timezone

import pytest

sys.path.insert(0, ".")

from operations import clearance_index as ci  # noqa: E402
from operations import lab_cycle_hook as hook  # noqa: E402
from operations.mirror import build_alert_record  # noqa: E402
from operations.recommendation_schema import (  # noqa: E402
    load_clearance_file,
    validate_clearance_file,
)
from persistence.db import bind_test_session  # noqa: E402
from persistence.repositories import MirrorRepository  # noqa: E402

BASE = 1796000000.0
V1 = "btcusd:ict_liquidity_sweep_reversal:v1"
V1_TAGGED = "btcusd:ict_liquidity_sweep_reversal:v1:m15"
V3 = "btcusd:ict_liquidity_sweep_reversal:v3"
V7 = "usdcad:ict_liquidity_sweep_reversal:v7"


def _iso(epoch):
    return datetime.fromtimestamp(float(epoch), tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def _sim_evidence(strategy_id):
    return {
        "passed": True, "strategy_id": strategy_id,
        "bar_source": "venue", "valid_until": "2099-01-01T00:00:00Z",
        "criteria": {"min_trades": 30, "min_ev_r": 0.0,
                     "min_pf": 1.1, "max_drawdown_pct": 8.0,
                     "min_window_days": 90.0, "min_oos_days": 30.0,
                     "max_stale_executions": 0},
        "metrics": {"trades": 40, "ev_r": 0.2, "pf": 1.5,
                    "max_drawdown_pct": 3.0, "window_days": 95.0},
        "injected": {"stale": 2, "gap": 2,
                     "executions_on_injected": 0},
    }


def _evidence(**overrides):
    ev = {
        "bars_m1": 3000,
        "trades": 46,
        "win_rate": 0.587,
        "ev_r": 0.2985,
        "pf": 1.657,
        "max_drawdown_r": 0.0,
        "oos_ev": 0.148,
        "walkforward": "3/4",
        "survival": 0.9495,
        "gates_passed": "7/7",
        "sensitivity": {"core_ok": True, "cost_r": 0.1561,
                        "ev_r": 0.1424, "pf": 1.2745},
        "variant_hash_match": None,
        "verdicts_file": "hidden_files/december-retest/"
                         "retest_december_dec10.json",
        "verdicts_sha256": "a" * 64,
        "window_utc": "3000 M1 bars ending before 2026-12-01T12:00:00Z",
        "live_stream_simulation": _sim_evidence(V1_TAGGED),
    }
    ev.update(overrides)
    return ev


def _entry(strategy_id, asset, status="active", **overrides):
    entry = {
        "strategy_id": strategy_id,
        "asset": asset,
        "family": "ict_liquidity_sweep_reversal",
        "decision": "cleared",
        "status": status,
        "cleared_at": "2026-12-01T12:00:00Z",
        "cleared_by": "governance (user decision)",
        "condition": None,
        "revocation_reason": (None if status == "active"
                              else "owner block"),
        "revoked_at": (None if status == "active"
                       else "2026-12-10T12:32:00Z"),
        "venue": "mt5",
        "evidence": _evidence(),
    }
    entry.update(overrides)
    return entry


def _write_doc(path, entries, **top):
    doc = {"account": "1556265", "accounts": ["1556265", "1848210"],
           "program": "december", "broker": "FTTrading",
           "server": "FTTrading-Server", "venue": "mt5",
           "draft": False, "updated_at": "2026-12-10T00:00:00Z",
           "cleared": entries}
    doc.update(top)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return doc


def _read_doc(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _event(**overrides):
    event = {
        "strategy_id": V1,
        "symbol": "BTCUSD",
        "direction": "long",
        "entry": 50000.0,
        "entry_range": [49990.0, 50010.0],
        "entry_bar_time": _iso(BASE - 60),
        "expires_at": _iso(BASE + 3600),
        "stop_loss": 49800.0,
        "sl_distance": 200.0,
        "sl_distance_usd_per_lot": 200.0,
        "risk_usd": 1000.0,
        "risk_pct_equity": 1.0,
        "take_profit_1": 50300.0,
        "take_profit_2": 50600.0,
        "lots": 0.06,
        "volume_min": 0.01,
        "volume_max": 5.0,
        "volume_step": 0.01,
        "competition_max_lots": 5.0,
        "commission_usd": 0.0,
        "net_ev_usd": 100.0,
        "reason": {"strategy": V1},
        "invalidation": "a candle close beyond the stop loss",
        "condition": None,
        "key": "btcusd:ict_liquidity_sweep_reversal:v1:long:%d" % int(BASE),
        "issued_at": _iso(BASE),
        "bar_window_ref": {
            "venue": "mt5", "symbol": "BTCUSD",
            "timeframe": "M1", "from": _iso(BASE - 18000),
            "to": _iso(BASE - 60), "bars": 300,
        },
        "account": "1556265",
        "venue": "mt5",
        "server": "FTTrading-Server",
        "status": "open",
        "source": "evaluator-chain:december",
    }
    event["alert_id"] = event["key"]
    event.update(overrides)
    return event


def _record(**overrides):
    return build_alert_record(_event(**overrides), published_by="device")


@pytest.fixture()
def session():
    from sqlalchemy import delete

    from persistence.models import MirrorAlertDB, MirrorAlertWindowDB

    sess = bind_test_session()
    for model in (MirrorAlertDB, MirrorAlertWindowDB):
        sess.execute(delete(model))
    sess.commit()
    yield sess
    for model in (MirrorAlertDB, MirrorAlertWindowDB):
        sess.execute(delete(model))
    sess.commit()
    sess.close()


def _save(session, record):
    return MirrorRepository(session).save_alert_record(
        record["alert_id"], record, received_at=BASE)


def _statuses(session):
    repo = MirrorRepository(session)
    return {item["alert_id"]: item["payload"].get("status")
            for item in repo.list_alert_records(limit=500)}


# -- adoption ---------------------------------------------------------------

def test_adopt_adds_entry_to_the_file(tmp_path):
    path = tmp_path / "cleared.json"
    _write_doc(path, [])
    entry = hook.build_clearance_entry(
        strategy_id=V1_TAGGED, asset="BTCUSD",
        family="ict_liquidity_sweep_reversal", decision="cleared",
        cleared_at="2026-12-10T00:00:00Z",
        cleared_by="governance (user decision)", evidence=_evidence(),
        venue="mt5")
    result = hook.adopt_clearance_entry(
        clearance_file="cleared.json", entry=entry, root=tmp_path)
    assert result == {"ok": True, "action": "added",
                      "strategy_id": V1_TAGGED,
                      "path": "cleared.json"}
    doc = _read_doc(path)
    assert len(doc["cleared"]) == 1
    assert doc["cleared"][0]["status"] == "active"
    assert doc["cleared"][0]["revoked_at"] is None
    index = ci.load_clearance_index(paths=["cleared.json"], root=tmp_path)
    assert index.active_strategy_ids() == [V1_TAGGED]


def test_adopt_is_idempotent(tmp_path):
    path = tmp_path / "cleared.json"
    _write_doc(path, [])
    entry = hook.build_clearance_entry(
        strategy_id=V1_TAGGED, asset="BTCUSD",
        family="ict_liquidity_sweep_reversal", decision="cleared",
        cleared_at="2026-12-10T00:00:00Z",
        cleared_by="governance (user decision)", evidence=_evidence(),
        venue="mt5")
    first = hook.adopt_clearance_entry(
        clearance_file="cleared.json", entry=entry, root=tmp_path)
    second = hook.adopt_clearance_entry(
        clearance_file="cleared.json", entry=entry, root=tmp_path)
    assert first["action"] == "added"
    assert second == {"ok": True, "action": "unchanged",
                      "strategy_id": V1_TAGGED, "path": "cleared.json"}


def test_adopt_updates_evidence_but_keeps_clearance_date(tmp_path):
    path = tmp_path / "cleared.json"
    _write_doc(path, [_entry(V1, "BTCUSD")])
    entry = hook.build_clearance_entry(
        strategy_id=V1, asset="BTCUSD",
        family="ict_liquidity_sweep_reversal", decision="cleared",
        cleared_at="2026-12-11T00:00:00Z",
        cleared_by="someone else", evidence=_evidence(ev_r=0.5),
        venue="mt5")
    result = hook.adopt_clearance_entry(
        clearance_file="cleared.json", entry=entry, root=tmp_path)
    assert result["action"] == "updated"
    doc = _read_doc(path)
    assert doc["cleared"][0]["evidence"]["ev_r"] == 0.5
    assert doc["cleared"][0]["cleared_at"] == "2026-12-01T12:00:00Z"
    assert doc["cleared"][0]["cleared_by"] == (
        "governance (user decision)")


def test_adopt_refuses_a_revoked_entry(tmp_path):
    path = tmp_path / "cleared.json"
    _write_doc(path, [_entry(V7, "USDCAD", status="revoked")])
    entry = hook.build_clearance_entry(
        strategy_id=V7, asset="USDCAD",
        family="ict_liquidity_sweep_reversal", decision="cleared",
        cleared_at="2026-12-10T00:00:00Z",
        cleared_by="governance (user decision)", evidence=_evidence(),
        venue="mt5")
    result = hook.adopt_clearance_entry(
        clearance_file="cleared.json", entry=entry, root=tmp_path)
    assert result["ok"] is False
    assert result["action"] == "refused"
    assert "revoked" in result["reason"]
    assert _read_doc(path)["cleared"][0]["status"] == "revoked"


def test_adopt_refuses_invalid_evidence(tmp_path):
    path = tmp_path / "cleared.json"
    _write_doc(path, [])
    entry = hook.build_clearance_entry(
        strategy_id=V1, asset="BTCUSD",
        family="ict_liquidity_sweep_reversal", decision="cleared",
        cleared_at="2026-12-10T00:00:00Z",
        cleared_by="governance (user decision)", evidence={},
        venue="mt5")
    result = hook.adopt_clearance_entry(
        clearance_file="cleared.json", entry=entry, root=tmp_path)
    assert result["ok"] is False
    assert result["action"] == "refused"
    assert _read_doc(path)["cleared"] == []


# -- the hook: stage -> file -------------------------------------------------

def test_sync_paper_stage_adopts(tmp_path):
    path = tmp_path / "cleared.json"
    _write_doc(path, [])
    result = hook.sync_registry_stage(
        strategy_id=V1_TAGGED, stage="paper", evidence=_evidence(),
        clearance_file="cleared.json", root=tmp_path)
    assert result["ok"] is True
    assert result["action"] == "added"
    assert result["trigger"] == "lab cycle"
    assert result["stage"] == "paper"
    index = ci.load_clearance_index(paths=["cleared.json"], root=tmp_path)
    assert index.active_strategy_ids() == [V1_TAGGED]


def test_sync_paper_stage_without_evidence_is_refused(tmp_path):
    path = tmp_path / "cleared.json"
    _write_doc(path, [])
    result = hook.sync_registry_stage(
        strategy_id=V1, stage="paper",
        clearance_file="cleared.json", root=tmp_path)
    assert result["ok"] is False
    assert result["action"] == "refused"
    assert "evidence" in result["reason"]
    assert _read_doc(path)["cleared"] == []


def test_sync_paper_stage_with_revoked_entry_is_refused(tmp_path):
    path = tmp_path / "cleared.json"
    _write_doc(path, [_entry(V7, "USDCAD", status="revoked")])
    result = hook.sync_registry_stage(
        strategy_id=V7, stage="paper", evidence=_evidence(),
        clearance_file="cleared.json", root=tmp_path)
    assert result["ok"] is False
    assert result["action"] == "refused"
    assert _read_doc(path)["cleared"][0]["status"] == "revoked"


def test_sync_unknown_stage_is_refused(tmp_path):
    path = tmp_path / "cleared.json"
    _write_doc(path, [])
    result = hook.sync_registry_stage(
        strategy_id=V1, stage="bogus",
        clearance_file="cleared.json", root=tmp_path)
    assert result["ok"] is False
    assert result["action"] == "refused"


def test_sync_validated_without_entry_is_no_action(tmp_path):
    path = tmp_path / "cleared.json"
    _write_doc(path, [])
    result = hook.sync_registry_stage(
        strategy_id=V1, stage="validated", session=None,
        clearance_file="cleared.json", root=tmp_path, cascade=False)
    assert result["ok"] is True
    assert result["action"] == "no_action"


# -- withdrawal + cascade ----------------------------------------------------

def test_sync_quarantined_withdraws_and_cascades(session, tmp_path):
    path = tmp_path / "cleared.json"
    _write_doc(path, [_entry(V1, "BTCUSD")])
    # Open alerts for the strategy on both file accounts: both revoke.
    rec_a = _record(key="%s:long:%d:a" % (V1, int(BASE)),
                    alert_id="%s:long:%d:a" % (V1, int(BASE)))
    rec_b = _record(key="%s:long:%d:b" % (V1, int(BASE)),
                    alert_id="%s:long:%d:b" % (V1, int(BASE)),
                    account="1848210")
    # Settled alert for the strategy: final, untouched. Built open
    # (build_alert_record only takes open records) and settled by
    # re-saving with status "won" before the hook runs.
    rec_won = _record(key="%s:long:%d:won" % (V1, int(BASE)),
                      alert_id="%s:long:%d:won" % (V1, int(BASE)))
    # Open alert for the strategy on an account the file does not cover.
    rec_other = _record(key="%s:long:%d:other" % (V1, int(BASE)),
                        alert_id="%s:long:%d:other" % (V1, int(BASE)),
                        account="99999999")
    # Open alert for another strategy on a file account.
    rec_v3 = _record(key="%s:long:%d:v3" % (V3, int(BASE)),
                     alert_id="%s:long:%d:v3" % (V3, int(BASE)),
                     strategy_id=V3, symbol="BTCUSD")
    for rec in (rec_a, rec_b, rec_won, rec_other, rec_v3):
        _save(session, rec)
    won = dict(rec_won)
    won["status"] = "won"
    _save(session, won)
    result = hook.sync_registry_stage(
        strategy_id=V1, stage="quarantined",
        reason="Lab registry quarantined the strategy after retest failure",
        revoked_by="lab cycle",
        clearance_file="cleared.json", root=tmp_path, session=session)
    assert result["ok"] is True
    assert result["action"] == "withdrawn"
    assert sorted(result["cascade"]["revoked"]) == sorted(
        [rec_a["alert_id"], rec_b["alert_id"]])
    assert result["cascade"]["skipped"] == []
    doc = _read_doc(path)
    assert doc["cleared"][0]["status"] == "revoked"
    assert doc["cleared"][0]["revocation_reason"] == (
        "Lab registry quarantined the strategy after retest failure")
    assert doc["cleared"][0]["revoked_at"] is not None
    statuses = _statuses(session)
    assert statuses[rec_a["alert_id"]] == "revoked"
    assert statuses[rec_b["alert_id"]] == "revoked"
    assert statuses[rec_won["alert_id"]] == "won"
    assert statuses[rec_other["alert_id"]] == "open"
    assert statuses[rec_v3["alert_id"]] == "open"


def test_withdraw_is_idempotent(session, tmp_path):
    path = tmp_path / "cleared.json"
    _write_doc(path, [_entry(V1, "BTCUSD")])
    first = hook.withdraw_clearance_entry(
        clearance_file="cleared.json", strategy_id=V1,
        reason="quarantined", revoked_by="lab cycle",
        session=session, root=tmp_path)
    second = hook.withdraw_clearance_entry(
        clearance_file="cleared.json", strategy_id=V1,
        reason="quarantined", revoked_by="lab cycle",
        session=session, root=tmp_path)
    assert first["action"] == "withdrawn"
    assert second["ok"] is True
    assert second["action"] == "no_action"
    assert second["cascade"] == {"revoked": [], "skipped": []}


def test_withdraw_without_entry_is_no_action(session, tmp_path):
    path = tmp_path / "cleared.json"
    _write_doc(path, [])
    result = hook.withdraw_clearance_entry(
        clearance_file="cleared.json", strategy_id=V1,
        reason="quarantined", revoked_by="lab cycle",
        session=session, root=tmp_path)
    assert result == {"ok": True, "action": "no_action",
                      "strategy_id": V1, "path": "cleared.json",
                      "reason": "no clearance entry for this strategy",
                      "cascade": {"revoked": [], "skipped": []}}


def test_sync_step_down_below_paper_withdraws(session, tmp_path):
    path = tmp_path / "cleared.json"
    _write_doc(path, [_entry(V1, "BTCUSD")])
    rec = _record()
    _save(session, rec)
    result = hook.sync_registry_stage(
        strategy_id=V1, stage="validated",
        reason="Retest no longer supports the paper stage",
        clearance_file="cleared.json", root=tmp_path, session=session)
    assert result["ok"] is True
    assert result["action"] == "withdrawn"
    assert result["cascade"]["revoked"] == [rec["alert_id"]]
    assert _read_doc(path)["cleared"][0]["status"] == "revoked"


def test_withdraw_file_only_when_cascade_off(session, tmp_path):
    path = tmp_path / "cleared.json"
    _write_doc(path, [_entry(V1, "BTCUSD")])
    rec = _record()
    _save(session, rec)
    result = hook.withdraw_clearance_entry(
        clearance_file="cleared.json", strategy_id=V1,
        reason="quarantined", revoked_by="lab cycle",
        session=session, cascade=False, root=tmp_path)
    assert result["ok"] is True
    assert result["action"] == "withdrawn"
    assert result["cascade"] == {"revoked": [], "skipped": []}
    assert _read_doc(path)["cleared"][0]["status"] == "revoked"
    # The open alert is still open: the cascade has not run yet.
    assert _statuses(session)[rec["alert_id"]] == "open"


def test_withdraw_fails_closed_without_a_session(tmp_path, monkeypatch):
    path = tmp_path / "cleared.json"
    _write_doc(path, [_entry(V1, "BTCUSD")])

    def _no_persistence():
        return False

    monkeypatch.setattr("persistence.db.persistence_enabled",
                        _no_persistence)
    result = hook.withdraw_clearance_entry(
        clearance_file="cleared.json", strategy_id=V1,
        reason="quarantined", revoked_by="lab cycle",
        session=None, cascade=True, root=tmp_path)
    assert result["ok"] is False
    assert result["action"] == "refused"
    assert "persistence unavailable" in result["reason"]
    # The file is left unchanged: no half-withdrawal.
    assert _read_doc(path)["cleared"][0]["status"] == "active"


# -- the December file itself -------------------------------------------------

def test_december_file_matches_the_design_set():
    # Design §2.2, step 6: promotion_cleared minus the governor block.
    # The file is the source of truth the future engine switch reads.
    index = ci.load_clearance_index()
    assert [e["strategy_id"]
            for e in index.entries_for_account("1556265")] == [V1, V3]
    assert [e["strategy_id"]
            for e in index.entries_for_account("1848210")] == [V1, V3]
    assert [e["strategy_id"] for e in index.revoked_entries] == [V7]
    data, notes = load_clearance_file(
        ci.repo_root() / "files/december-competition/cleared_strategies.json")
    problems, _notes = validate_clearance_file(data)
    assert problems == []
    v7 = [e for e in data["cleared"] if e["strategy_id"] == V7][0]
    assert v7["status"] == "revoked"
    assert "governance_blocks.json" in v7["revocation_reason"]
    assert "62248004" in v7["revocation_reason"]
    for entry in data["cleared"]:
        assert entry["evidence"]["sensitivity"]["core_ok"] is True
        assert entry["evidence"]["bars_m1"] == 3000
