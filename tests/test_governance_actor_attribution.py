"""A governance decision belongs to the caller, not to a request body field.

`approve`, `deny` and `cancel` accepted `decided_by`/`requested_by` from the
JSON body. An entitled caller could therefore approve a change and attribute it
to a namesake, which defeats the audit trail these routes are meant to produce.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import operations.api as api  # noqa: E402
from governance.change_requests import ChangeRequestStore  # noqa: E402

ACTOR = "real-signed-in-operator"
FORGED = "someone-else"


@pytest.fixture
def client(monkeypatch):
    store = ChangeRequestStore()
    monkeypatch.setattr(api, "_cr_store", lambda: store)
    monkeypatch.setattr(api, "_guard", lambda *a, **k: None)
    monkeypatch.setattr(api, "_acting_actor", lambda: ACTOR)
    monkeypatch.setattr(api, "_audit_change", lambda *a, **k: None)
    monkeypatch.setattr("operations.event_feed.event_feed.publish",
                        lambda *a, **k: None)
    return TestClient(api.app), store


@pytest.mark.parametrize("action", ["deny", "cancel", "approve"])
def test_body_cannot_override_the_deciding_actor(client, action):
    http, store = client
    submitted = http.post("/governance/change-requests", json={
        "kind": "config", "target": "some-setting", "reason": "test",
    })
    assert submitted.status_code == 200
    cr_id = submitted.json()["request"]["id"]

    response = http.post(f"/governance/change-requests/{cr_id}/{action}",
                         json={"decided_by": FORGED, "requested_by": FORGED,
                               "reason": "test"})
    assert response.status_code == 200

    record = store.get(cr_id).as_dict()
    assert ACTOR not in (FORGED, "operator")
    if action == "approve":
        assert record["decided_by"] == ACTOR
    if action == "deny":
        assert record["decided_by"] == ACTOR
    assert any(f"by {ACTOR}" in line for line in record["history"])
    assert not any(f"by {FORGED}" in line for line in record["history"])
