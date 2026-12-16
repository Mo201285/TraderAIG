"""Agentic shadow caller (design adopted 2026-12-16).

The caller reads scorecards/vetoes/health/generation proposals
and registers shadow messages/tasks only: no live action, no
scheduler activation, December monitor-only, resource guard and
noise caps defer by name, totals never combined.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.agentic_shadow_caller import (  # noqa: E402
    CallerCaps, _counts_summary, _dry_run_summary,
    fetch_health_snapshot, run_shadow_pass)
from persistence.db import Base, bind_test_session  # noqa: E402
from persistence.models import (  # noqa: E402
    AgenticMessageDB, ExecutionScorecardDB, GenerationProposalDB,
    VetoRecordDB)

NOW = 1767225600.0
HEALTHY = {"components": {
    "api": {"status": "Healthy", "ok": True, "mode": "active"},
    "ai": {"status": "Degraded", "ok": False,
           "mode": "by-design-off", "detail": "gated off"},
}}


@pytest.fixture()
def session():
    s = bind_test_session()
    for model in (AgenticMessageDB, ExecutionScorecardDB,
                  GenerationProposalDB, VetoRecordDB):
        s.query(model).delete()
    s.commit()
    yield s
    for model in (AgenticMessageDB, ExecutionScorecardDB,
                  GenerationProposalDB, VetoRecordDB):
        s.query(model).delete()
    s.commit()
    s.close()


def _card(session, idx, account="acct-1", mode="monitor_only",
          alerts=None, deviations=None):
    session.add(ExecutionScorecardDB(
        scorecard_id="card-%s-%d" % (account, idx),
        account_id=account, trade_ref="trade-%d" % idx,
        strategy_id="btcusd_v3", symbol="BTCUSD", mode=mode,
        stages_json="{}",
        alerts_json=json.dumps(alerts or []),
        deviations_json=json.dumps(deviations or []),
        unmeasurable_json="[]", created_at=NOW - 3600 + idx))
    session.commit()


def _veto(session, idx, account="acct-1", reason="daily_loss"):
    session.add(VetoRecordDB(
        decision_id="veto-%d" % idx, kind="vetoed",
        reason=reason, reason_code=reason, account_id=account,
        strategy_id="btcusd_v3", symbol="BTCUSD",
        recorded_at=NOW - 1800 + idx))
    session.commit()


def _proposal(session, account="acct-1"):
    session.add(GenerationProposalDB(
        proposal_id="prop-1", evidence_key="ev-1",
        family_key="%s|btcusd_v3|BTCUSD" % account,
        account_id=account, strategy_id="btcusd_v3",
        symbol="BTCUSD",
        triggers_json=json.dumps(["closed_trades_threshold"]),
        evidence_json="{}", status="proposed",
        compute_cap_variants=40, created_at=NOW - 900))
    session.commit()


def _run(session, **over):
    kwargs = {"health": HEALTHY, "free_memory_mb": 900.0,
              "enabled": True, "now": NOW}
    kwargs.update(over)
    return run_shadow_pass(session, **kwargs)


def test_flag_off_named_state_touches_nothing(session):
    _card(session, 1, alerts=[{"code": "size_over_risk_limit"}])
    result = _run(session, enabled=False)
    assert result["state"] == "agentic_team_disabled"
    assert result["recorded"] == []
    assert result["live_effect"] == "none"
    assert session.query(AgenticMessageDB).count() == 0


def test_safety_alert_december_monitor_only(session):
    _card(session, 1, account="dec-a",
          mode="december_monitor_only",
          alerts=[{"code": "signal_on_stale_bars"}])
    result = _run(session)
    assert result["recorded_count"] == 1
    msg = result["recorded"][0]
    assert msg["team_id"] == "learning"
    assert msg["kind"] == "alert"
    assert msg["mode"] == "december_monitor_only"
    assert msg["account_id"] == "dec-a"
    assert msg["requested_action"] == ""
    assert msg["live_effect"] == "none"
    # Idempotent: same evidence, same message, no second voice.
    again = _run(session)
    assert again["recorded"][0]["message_id"] == msg["message_id"]
    assert session.query(AgenticMessageDB).count() == 1


def test_pattern_threshold_and_insufficient_sample(session):
    _card(session, 1, deviations=["cost_model_underestimate"])
    result = _run(session)
    assert result["recorded"] == []
    assert result["notes"][0]["state"] == "insufficient_sample"
    for idx in (2, 3):
        _card(session, idx,
              deviations=["cost_model_underestimate"])
    result = _run(session)
    assert result["recorded_count"] == 1
    assert result["recorded"][0]["kind"] == "observation"
    assert "cost_model_underestimate" in \
        result["recorded"][0]["summary"]


def test_veto_risk_priority_under_memory_pressure(session):
    _veto(session, 1)
    _veto(session, 2)
    _card(session, 1, alerts=[{"code": "settlement_mismatch"}])
    result = _run(session, free_memory_mb=60.0)
    teams = [m["team_id"] for m in result["recorded"]]
    assert teams == ["risk"]            # priority bypasses guard
    assert result["recorded"][0]["kind"] == "veto"
    assert result["recorded"][0]["payload"][
        "vetoes_in_window"] == 2
    deferred = {(d["team_id"], d["state"])
                for d in result["deferred"]}
    assert ("learning", "resource_guard_deferred") in deferred


def test_health_active_degraded_alerts_by_design_silent(session):
    health = {"components": {
        "market_data": {"status": "Degraded", "ok": False,
                        "mode": "active", "detail": "stale"},
        "ai": {"status": "Degraded", "ok": False,
               "mode": "by-design-off", "detail": "gated"},
        "api": {"status": "Healthy", "ok": True,
                "mode": "active"},
    }}
    result = _run(session, health=health)
    assert result["recorded_count"] == 1
    msg = result["recorded"][0]
    assert msg["team_id"] == "product_ops"
    assert msg["payload"]["component"] == "market_data"
    absent = _run(session, health=None)
    assert any(n["state"] == "unmeasurable_named"
               for n in absent["notes"])


def test_proposal_decision_pack_awaits_owner(session):
    _proposal(session)
    result = _run(session)
    assert result["recorded_count"] == 1
    msg = result["recorded"][0]
    assert msg["team_id"] == "governance"
    assert msg["kind"] == "decision_pack"
    assert msg["status"] == "awaiting_owner"
    assert msg["requested_action"] == ""
    assert msg["payload"]["sunday_audit"] == "retained"
    again = _run(session)
    assert again["recorded"][0]["message_id"] == msg["message_id"]


def test_december_proposal_skipped_by_name(session):
    _card(session, 1, account="dec-a",
          mode="december_monitor_only")
    _proposal(session, account="dec-a")
    result = _run(session)
    assert result["recorded"] == []
    assert any(n["state"] == "december_monitor_only"
               for n in result["notes"])


def test_never_combined_and_pass_cap(session):
    _card(session, 1, account="acct-1",
          alerts=[{"code": "fill_without_order"}])
    _card(session, 1, account="acct-2",
          alerts=[{"code": "fill_without_order"}])
    _veto(session, 1, account="acct-1")
    result = _run(session, caps=CallerCaps(max_messages_per_pass=2))
    accounts = sorted(m["account_id"]
                      for m in result["recorded"])
    assert accounts == ["acct-1", "acct-2"]
    assert any(d["state"] == "caller_pass_cap"
               for d in result["deferred"])


def test_daily_cap_per_team_named(session):
    _veto(session, 1, reason="daily_loss")
    _veto(session, 2, reason="exposure_cap")
    result = _run(session,
                  caps=CallerCaps(daily_cap_per_team=1))
    assert result["recorded_count"] == 1
    assert any(d["state"] == "caller_daily_cap"
               for d in result["deferred"])



class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return json.dumps(self._payload).encode()


def test_fetch_health_snapshot_loopback_shape():
    payload = {"components": {"api": {"status": "Healthy"}}}
    got = fetch_health_snapshot(
        opener=lambda url, timeout: _FakeResponse(payload))
    assert got == payload


def test_fetch_health_snapshot_failure_is_unmeasurable():
    def _boom(url, timeout):
        raise OSError("connection refused")
    assert fetch_health_snapshot(opener=_boom) is None
    assert fetch_health_snapshot(
        opener=lambda url, timeout: _FakeResponse(
            {"status": "ok"})) is None


def test_counts_summary_carries_no_account_figure(session):
    _card(session, 1, alerts=[{"code": "fill_without_order"}])
    _veto(session, 1)
    summary = _counts_summary(_run(session))
    assert summary["live_effect"] == "none"
    assert summary["recorded_count"] == 2
    assert summary["recorded_by_team"] == {
        "learning": 1, "risk": 1}
    assert "acct-1" not in json.dumps(summary)


def test_dry_run_summary_writes_nothing(session, monkeypatch):
    monkeypatch.setenv("TRADERAIG_AGENTIC_TEAM", "1")
    _card(session, 1, alerts=[{"code": "fill_without_order"}])
    summary = _dry_run_summary(session, HEALTHY)
    assert summary["dry_run"] is True
    assert summary["enabled"] is True
    assert summary["health_snapshot"] == "present"
    assert summary["live_effect"] == "none"
    assert session.query(AgenticMessageDB).count() == 0
    absent = _dry_run_summary(session, None)
    assert absent["health_snapshot"] == "unmeasurable_named"


def test_cli_env_loads_before_persistence_imports():
    # First scheduled pass 2026-12-16: the module-level
    # persistence import bound the SQLite fallback before
    # main() loaded .env, so the pass failed on a missing
    # execution_scorecards table instead of reading
    # PostgreSQL. The .env load must stay ahead of every
    # persistence-touching import, CLI entry only.
    root = Path(__file__).resolve().parents[2]
    source = (root / "operations" /
              "agentic_shadow_caller.py").read_text(
                  encoding="utf-8", errors="replace")
    assert 'if __name__ == "__main__":' in source
    assert source.index("load_dotenv(") < source.index(
        "from operations.agentic_team import")
    assert source.index("load_dotenv(") < source.index(
        "from persistence.models import")


def test_cli_dry_run_env_file_binds_engine(tmp_path):
    # Behavioural twin of the guard above: a clean subprocess
    # whose only flag/database source is the repo .env (the
    # scheduled-task shape) must bind that database and
    # complete --dry-run writing nothing. With the old order
    # the engine bound the .data SQLite fallback and the
    # dry-run failed shadow_pass_failed, as on the device.
    root = Path(__file__).resolve().parents[2]
    env_file = root / ".env"
    if env_file.exists():
        pytest.skip("repo .env present; source guard covers "
                    "the order, never overwrite a live .env")
    db_path = tmp_path / "cli-dry-run.db"
    engine = create_engine("sqlite:///%s" % db_path.as_posix())
    Base.metadata.create_all(bind=engine, tables=[
        AgenticMessageDB.__table__,
        ExecutionScorecardDB.__table__,
        GenerationProposalDB.__table__,
        VetoRecordDB.__table__])
    engine.dispose()
    env_file.write_text(
        "TRADERAIG_AGENTIC_TEAM=1\n"
        "TRADERAIG_DB_PATH=%s\n" % db_path.as_posix(),
        encoding="utf-8")
    child_env = {
        key: value for key, value in os.environ.items()
        if not key.startswith("POSTGRES_")
        and key not in ("TRADERAIG_AGENTIC_TEAM",
                        "TRADERAIG_DB_PATH")}
    try:
        proc = subprocess.run(
            [sys.executable, "-m",
             "operations.agentic_shadow_caller", "--dry-run",
             "--health-url", "http://127.0.0.1:9/system/health",
             "--timeout", "2"],
            cwd=str(root), env=child_env,
            capture_output=True, text=True, timeout=120)
    finally:
        env_file.unlink(missing_ok=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    summary = json.loads(proc.stdout.strip().splitlines()[-1])
    assert summary["dry_run"] is True
    assert summary["enabled"] is True
    assert summary["health_snapshot"] == "unmeasurable_named"
    assert summary["source_rows_in_window"][
        "agentic_messages_existing"] == 0
    assert summary["live_effect"] == "none"
