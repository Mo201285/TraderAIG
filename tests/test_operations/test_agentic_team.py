"""Agentic AI shadow phase (design adopted 2026-12-16).

Six teams with written bounded authority record documented
messages/tasks in an audit log behind TRADERAIG_AGENTIC_TEAM
(default off). Shadow only: no live action, no trading, no
governance on the cloud, December monitor-only, resource guard
defers by name, and a decision is the owner's tap alone.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import operations.api as api_module  # noqa: E402
import persistence.db as db_module  # noqa: E402
from operations.agentic_team import (  # noqa: E402
    FORBIDDEN_ACTIONS, TEAM_IDS, AgenticError, AgenticTeam,
    resource_guard, team_registry)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models import AgenticMessageDB  # noqa: E402

NOW = 1767225600.0


@pytest.fixture()
def session(monkeypatch):
    s = bind_test_session()
    s.query(AgenticMessageDB).delete()
    s.commit()
    monkeypatch.setattr(db_module, "make_live_session", lambda: s)
    yield s
    s.query(AgenticMessageDB).delete()
    s.commit()
    s.close()


def _msg(**over):
    base = {
        "team_id": "learning", "kind": "observation",
        "status": "proposed", "goal": "catch errors early",
        "account_id": "acct-1",
        "evidence_ref": "scorecard:paper:1",
        "summary": "settlement stage unmeasurable_named",
    }
    base.update(over)
    return base


def test_registry_six_teams_bounded_authority_shadow():
    teams = team_registry()
    assert [t["team_id"] for t in teams] == list(TEAM_IDS)
    assert len(teams) == 6
    for team in teams:
        assert team["state"] == "shadow"
        assert team["authority"] == "bounded_written"
        assert team["live_effect"] == "none"
        assert team["owns"] and team["never"] and team["output"]
        assert team["named_gap"]
        assert team["name_en"] and team["name_ar"]


def test_flag_off_refuses_by_name(session):
    store = AgenticTeam(session, enabled=False)
    with pytest.raises(AgenticError) as exc:
        store.record(_msg(), now=NOW)
    assert exc.value.code == "agentic_team_disabled"
    with pytest.raises(AgenticError) as exc:
        store.snapshot()
    assert exc.value.code == "agentic_team_disabled"


def test_record_documented_message_and_idempotent_ref(session):
    store = AgenticTeam(session, enabled=True)
    first = store.record(_msg(message_ref="obs-1"), now=NOW)
    again = store.record(_msg(message_ref="obs-1"), now=NOW + 60)
    assert first["message_id"] == again["message_id"]
    assert first["live_effect"] == "none"
    assert first["mode"] == "shadow"
    assert len(store.messages()) == 1
    assert store.messages(team_id="risk") == []


def test_forbidden_actions_refused_by_name(session):
    store = AgenticTeam(session, enabled=True)
    for action in FORBIDDEN_ACTIONS:
        with pytest.raises(AgenticError) as exc:
            store.record(_msg(requested_action=action), now=NOW)
        assert exc.value.code == "agentic_forbidden_action", action
    assert store.messages() == []


def test_decision_is_owner_only_and_evidence_required(session):
    store = AgenticTeam(session, enabled=True)
    with pytest.raises(AgenticError) as exc:
        store.record(_msg(status="decided"), now=NOW)
    assert exc.value.code == "agentic_decision_owner_only"
    with pytest.raises(AgenticError) as exc:
        store.record(_msg(evidence_ref=""), now=NOW)
    assert exc.value.code == "evidence_ref_required"
    with pytest.raises(AgenticError) as exc:
        store.record(_msg(team_id="free_agent"), now=NOW)
    assert exc.value.code == "unknown_team"


def test_never_combined_and_december_monitor_only(session):
    store = AgenticTeam(session, enabled=True)
    with pytest.raises(AgenticError) as exc:
        store.record(_msg(account_ids=["a", "b"]), now=NOW)
    assert exc.value.code == "agentic_never_combined"
    with pytest.raises(AgenticError) as exc:
        store.record(
            _msg(kind="proposal", december_protected=True), now=NOW)
    assert exc.value.code == "december_monitor_only"
    card = store.record(
        _msg(kind="alert", december_protected=True), now=NOW)
    assert card["mode"] == "december_monitor_only"


def test_waiting_queue_and_snapshot_counts_per_team(session):
    store = AgenticTeam(session, enabled=True)
    store.record(_msg(
        team_id="governance", kind="decision_pack",
        status="awaiting_owner", message_ref="pack-1",
        evidence_ref="gate-file:nzdusd"), now=NOW)
    store.record(_msg(message_ref="obs-2"), now=NOW + 60)
    queue = store.waiting_queue()
    assert [q["message_ref"] for q in queue] == ["pack-1"]
    snap = store.snapshot()
    assert snap["state"] == "shadow"
    assert snap["live_effect"] == "none"
    counts = {t["team_id"]: t["messages_in_window"]
              for t in snap["teams"]}
    assert counts["governance"] == 1
    assert counts["learning"] == 1
    assert counts["risk"] == 0
    assert snap["resource_guard"]["priority_teams"] == [
        "execution", "risk"]


def test_resource_guard_defers_by_name_priority_bypasses():
    deferred = resource_guard("research", free_memory_mb=60.0)
    assert deferred["allowed"] is False
    assert deferred["state"] == "resource_guard_deferred"
    assert deferred["reason"] == "memory_pressure"
    capped = resource_guard(
        "learning", free_memory_mb=900.0, active_shadow_agents=2)
    assert capped["allowed"] is False
    assert capped["reason"] == "shadow_concurrency_cap"
    priority = resource_guard(
        "risk", free_memory_mb=60.0, active_shadow_agents=9)
    assert priority["allowed"] is True
    unmeasured = resource_guard("research", free_memory_mb=None)
    assert unmeasured["allowed"] is False
    assert unmeasured["state"] == "unmeasurable_named"
    with pytest.raises(AgenticError) as exc:
        resource_guard("free_agent", free_memory_mb=900.0)
    assert exc.value.code == "unknown_team"


def test_route_flag_off_named_state_registry_still_shown(
        session, monkeypatch):
    monkeypatch.delenv("TRADERAIG_AGENTIC_TEAM", raising=False)
    body = api_module.agentic_shadow()
    assert body["enabled"] is False
    assert body["state"] == "agentic_team_disabled"
    assert len(body["teams"]) == 6
    assert body["messages"] == []
    assert body["live_effect"] == "none"


def test_route_enabled_snapshot_and_record_refusals(
        session, monkeypatch):
    monkeypatch.setenv("TRADERAIG_AGENTIC_TEAM", "1")
    monkeypatch.setattr(api_module, "_guard", lambda *a, **k: {})
    recorded = api_module.agentic_shadow_record(_msg(
        team_id="governance", kind="decision_pack",
        status="awaiting_owner", message_ref="pack-9",
        evidence_ref="gate-file:btcusd"))
    assert recorded["ok"] is True
    assert recorded["live_effect"] == "none"
    body = api_module.agentic_shadow()
    assert body["enabled"] is True
    assert body["state"] == "shadow"
    assert [q["message_ref"] for q in body["waiting_queue"]] == [
        "pack-9"]
    with pytest.raises(Exception) as exc:
        api_module.agentic_shadow_record(
            _msg(requested_action="promote_strategy"))
    assert getattr(exc.value, "status_code", None) == 409
    assert exc.value.detail == "agentic_forbidden_action"
