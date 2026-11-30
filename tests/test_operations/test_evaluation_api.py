"""Evaluation-cycle API routes: ownership, briefs, judgements, resume/refuse.

The routes are tested against a service bound to a test store; audit
persistence is a no-op here, as in the risk-policy route tests. Nothing in
this file touches the live database.
"""

import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from accounts.evaluation import AccountEvaluationService  # noqa: E402
from governance.identity import identity  # noqa: E402
from operations.api import app  # noqa: E402
from persistence.db import bind_test_session  # noqa: E402
from risk.evaluation import EvaluationHaltStore  # noqa: E402


@pytest.fixture()
def client():
    return TestClient(app)


@pytest.fixture(autouse=True)
def _authorized_test_account(monkeypatch):
    """Owner access + entitlement gate + audit sink, all stubbed."""
    monkeypatch.setattr(
        "operations.api._account_risk_policy_access",
        lambda account_id: ("test-owner", {
            "caller_authenticated": True, "ownership_verified": True,
        }),
    )
    monkeypatch.setattr("operations.api._guard", lambda *args, **kwargs: {})
    monkeypatch.setattr(identity, "_persist_audit", lambda _: None)


@pytest.fixture()
def evaluation(monkeypatch):
    """A service bound to a test store, with one open halt; the routes see it."""
    store = EvaluationHaltStore(session=bind_test_session())
    account_id = f"acct-api-{uuid.uuid4().hex[:12]}"
    halt = store.open_halt(account_id, trigger="trailing_drawdown",
                           daily_pnl=-200.0, peak_equity=100000.0,
                           current_equity=90000.0)
    service = AccountEvaluationService(store=store)
    monkeypatch.setattr("accounts.evaluation.AccountEvaluationService",
                        lambda *args, **kwargs: service)
    monkeypatch.setattr("accounts.evaluation.gather_facts_evidence",
                        lambda account_id, halt, **kwargs: {
                            "round_trips": [], "vetoes": [], "limits": {},
                            "open_positions": [], "notes": []})
    return account_id, halt["halt_id"]


def test_list_halts(client, evaluation):
    account_id, halt_id = evaluation
    response = client.get(f"/accounts/{account_id}/evaluation-halts")
    assert response.status_code == 200
    body = response.json()
    assert body["account_id"] == account_id
    assert len(body["halts"]) == 1
    assert body["halts"][0]["halt_id"] == halt_id
    assert body["halts"][0]["status"] == "open"


def test_get_halt(client, evaluation):
    account_id, halt_id = evaluation
    response = client.get(f"/accounts/{account_id}/evaluation-halts/{halt_id}")
    assert response.status_code == 200
    assert response.json()["trigger"] == "trailing_drawdown"


def test_get_unknown_halt_404(client, evaluation):
    account_id, _halt_id = evaluation
    response = client.get(f"/accounts/{account_id}/evaluation-halts/halt_nope")
    assert response.status_code == 404


def test_generate_facts_brief(client, evaluation):
    account_id, halt_id = evaluation
    response = client.post(
        f"/accounts/{account_id}/evaluation-halts/{halt_id}/facts-brief")
    assert response.status_code == 200
    brief = response.json()["facts_brief"]
    assert brief["halt_id"] == halt_id
    assert set(brief["axes"]) == {
        "quantitative", "risk_discipline", "decision_quality",
        "execution_quality", "operations"}
    assert brief["diagnosis"]["primary"] == "other"


def test_record_judgements(client, evaluation):
    account_id, halt_id = evaluation
    response = client.post(
        f"/accounts/{account_id}/evaluation-halts/{halt_id}/judgements",
        json={"judgements": {"quantitative": "losses concentrated",
                             "diagnosis": "strategy v3 lost"}})
    assert response.status_code == 200
    assert len(response.json()["operator_judgements"]) == 1


def test_record_judgements_invalid_axis_400(client, evaluation):
    account_id, halt_id = evaluation
    response = client.post(
        f"/accounts/{account_id}/evaluation-halts/{halt_id}/judgements",
        json={"judgements": {"nonsense": "x"}})
    assert response.status_code == 400


def test_learning_proposals_need_brief_first(client, evaluation):
    account_id, halt_id = evaluation
    response = client.post(
        f"/accounts/{account_id}/evaluation-halts/{halt_id}/learning-proposals")
    assert response.status_code == 409


def test_learning_proposals_after_brief(client, evaluation):
    account_id, halt_id = evaluation
    assert client.post(
        f"/accounts/{account_id}/evaluation-halts/{halt_id}/facts-brief"
    ).status_code == 200
    response = client.post(
        f"/accounts/{account_id}/evaluation-halts/{halt_id}/learning-proposals")
    assert response.status_code == 200
    proposals = response.json()["proposals"]
    assert proposals
    assert all(p["status"] == "proposed" for p in proposals)
    assert proposals[-1]["type"] == "lesson"


def test_resume(client, evaluation):
    account_id, halt_id = evaluation
    response = client.post(
        f"/accounts/{account_id}/evaluation-halts/{halt_id}/resume",
        json={"conditions": {"max_risk_per_trade": 0.005,
                             "excluded_strategy_ids": ["v3"]}})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "resumed"
    assert body["resume_conditions"]["excluded_strategy_ids"] == ["v3"]
    # A second resume is an error, not a no-op.
    again = client.post(
        f"/accounts/{account_id}/evaluation-halts/{halt_id}/resume",
        json={"conditions": {}})
    assert again.status_code == 409


def test_resume_rejects_unknown_condition(client, evaluation):
    account_id, halt_id = evaluation
    response = client.post(
        f"/accounts/{account_id}/evaluation-halts/{halt_id}/resume",
        json={"conditions": {"surprise": 1}})
    assert response.status_code == 400


def test_refuse_keeps_halt_open(client, evaluation):
    account_id, halt_id = evaluation
    response = client.post(
        f"/accounts/{account_id}/evaluation-halts/{halt_id}/refuse",
        json={"reason": "needs more evidence"})
    assert response.status_code == 200
    assert response.json()["status"] == "open"
    check = client.get(f"/accounts/{account_id}/evaluation-halts/{halt_id}")
    assert check.json()["status"] == "open"
