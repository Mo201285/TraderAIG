"""Operator surface: edge breadth + device identity (2026-12-16).

Read-only display of simulation proposals and provisioned
owners/audit by alias only. A proposal promotes nothing; an
owner row is no credential, consent or clearance; the cloud
never governs; a disabled flag is a named state.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import persistence.db as db_module  # noqa: E402
from operations.operator_surface import (  # noqa: E402
    device_identity_snapshot, edge_breadth_snapshot)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models import (  # noqa: E402
    DeviceIdentityAuditDB, DeviceIdentitySyncRequestDB,
    DeviceOwnerDB, EdgeBreadthSimulationProposalDB)

NOW = 1767225600.0
TABLES = (EdgeBreadthSimulationProposalDB, DeviceOwnerDB,
          DeviceIdentitySyncRequestDB, DeviceIdentityAuditDB)


@pytest.fixture()
def session(monkeypatch):
    s = bind_test_session()
    for table in TABLES:
        s.query(table).delete()
    s.commit()
    monkeypatch.setattr(db_module, "make_live_session", lambda: s)
    yield s
    for table in TABLES:
        s.query(table).delete()
    s.commit()
    s.close()


def _seed(session):
    session.add(EdgeBreadthSimulationProposalDB(
        proposal_id="p1", evidence_key="e1",
        cell_id="trend:EURUSD:M15", family="trend",
        symbol="EURUSD", timeframe="M15", strategy_id="s1",
        trades=42, ev_r=0.31, pf=1.42,
        status="proposed_for_simulation",
        next_gate="live_stream_simulation", created_at=NOW))
    session.add(DeviceOwnerDB(
        owner_id="o1", cloud_identity_id="cloud-id-secret",
        alias="owner-a", plan="institutional",
        plan_status="active", account_cap=5,
        state="provisioned", generation=1,
        last_sync_at=NOW, created_at=NOW, updated_at=NOW))
    session.add(DeviceIdentitySyncRequestDB(
        request_id="r1", kind="provision",
        cloud_identity_id="cloud-id-secret", alias="owner-a",
        plan="institutional", plan_status="active",
        status="applied", outcome_code="provisioned",
        attempts=1, requested_at=NOW, resolved_at=NOW))
    session.add(DeviceIdentityAuditDB(
        audit_id="a1", cloud_identity_id="cloud-id-secret",
        owner_id="o1", event="provision_applied",
        outcome_code="provisioned", request_ref="r1",
        created_at=NOW))
    session.commit()


def test_disabled_flags_are_named_states(session, monkeypatch):
    monkeypatch.delenv("TRADERAIG_EDGE_BREADTH", raising=False)
    monkeypatch.delenv(
        "TRADERAIG_DEVICE_IDENTITY_PROVISIONING", raising=False)
    _seed(session)
    breadth = edge_breadth_snapshot(session)
    assert breadth["enabled"] is False
    assert breadth["state"] == "edge_breadth_disabled"
    assert breadth["proposals"] == []
    identity = device_identity_snapshot(session)
    assert identity["enabled"] is False
    assert identity["state"] == (
        "device_identity_provisioning_disabled")
    assert identity["owners"] == []


def test_breadth_proposals_propose_only(session, monkeypatch):
    monkeypatch.setenv("TRADERAIG_EDGE_BREADTH", "1")
    _seed(session)
    snap = edge_breadth_snapshot(session)
    assert snap["enabled"] is True
    assert snap["authority"] == "propose_only"
    assert snap["live_effect"] == "none"
    assert snap["counts_by_status"] == {
        "proposed_for_simulation": 1}
    proposal = snap["proposals"][0]
    assert proposal["symbol"] == "EURUSD"
    assert proposal["next_gate"] == "live_stream_simulation"
    assert proposal["live_effect"] == "none"


def test_identity_alias_only_no_identity_id(session, monkeypatch):
    monkeypatch.setenv(
        "TRADERAIG_DEVICE_IDENTITY_PROVISIONING", "1")
    _seed(session)
    snap = device_identity_snapshot(session)
    assert snap["enabled"] is True
    assert snap["authority"] == "monitoring_only"
    assert snap["live_effect"] == "none"
    assert snap["owners"][0]["alias"] == "owner-a"
    assert snap["owners"][0]["state"] == "provisioned"
    assert snap["sync_requests"][0]["status"] == "applied"
    assert snap["audit"][0]["alias"] == "owner-a"
    assert snap["pending_count"] == 0
    assert "cloud-id-secret" not in json.dumps(snap)


def test_routes_registered_read_only():
    import operations.api as api_module  # noqa: PLC0415

    routes = {
        (route.path, method)
        for route in api_module.app.routes
        for method in (getattr(route, "methods", None) or set())
    }
    assert ("/ops/edge-breadth", "GET") in routes
    assert ("/ops/device-identity", "GET") in routes
    assert ("/ops/edge-breadth", "POST") not in routes
    assert ("/ops/device-identity", "POST") not in routes
