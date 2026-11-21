"""P0 guard tests: the enterprise coordination layer must stay coordination-only.

These tests pin the architecture's hard rules at code level:

* the orchestrator has no approval, grant, wallet, issuance or trade surface;
* every coordinated act passes through the canonical AI Action Gateway and the
  canonical worker loop, and produces only an advisory proposal;
* adapters are read-only views over the existing authorities;
* no second ledger, entitlement authority, event bus, API catalogue, token or
  agent roster is introduced under ``agent_runtime/``.
"""

import ast
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from agent_runtime import (  # noqa: E402
    AUTHORITY_MAP,
    DEPARTMENTS,
    DEPARTMENT_IDS,
    AgentOrchestrator,
    CoordinationRequest,
    EntitlementAdapter,
    WalletReadAdapter,
    authority_map,
)
from research.workforce.service import WorkforceService  # noqa: E402

EXPECTED_DEPARTMENTS = set(DEPARTMENT_IDS)


class _Decision:
    def __init__(self, allowed: bool, reason: str) -> None:
        self.allowed = allowed
        self.reason = reason


class _RecordingGateway:
    def __init__(self, allowed: bool = True) -> None:
        self.calls = []
        self.allowed = allowed

    def request(self, seat_id, action, *, target=""):
        self.calls.append((seat_id, action, target))
        return _Decision(self.allowed,
                         "allowed_gateway_action" if self.allowed
                         else "refused_by_test")


# ---------------------------------------------------------------------------
# the orchestrator coordinates; it never decides
# ---------------------------------------------------------------------------

def test_departments_are_classification_only():
    assert set(DEPARTMENTS) == EXPECTED_DEPARTMENTS
    assert len(DEPARTMENTS) == 7
    orch = AgentOrchestrator()
    for row in orch.departments():
        assert row["role"] == "classification_only"
        assert row["is_authorisation"] is False
        assert row["trade_authority"] == "risk/governor.py"


def test_orchestrator_has_no_authority_methods():
    forbidden = ("approve", "deny", "grant", "revoke", "credit", "debit",
                 "transfer", "issue", "mint", "promote", "trade", "execute",
                 "pay", "refund", "set_budget", "set_risk")
    names = {n for n in dir(AgentOrchestrator) if not n.startswith("_")}
    assert names.isdisjoint(forbidden), names & set(forbidden)


def test_coordination_goes_through_the_canonical_gateway():
    spy = _RecordingGateway()
    orch = AgentOrchestrator(service=WorkforceService(), gateway=spy)
    result = orch.coordinate(CoordinationRequest(
        department="investment_trading", seat_id="ceo",
        brief="review the research agenda"))
    assert spy.calls == [("ceo", "propose", "")]
    assert result["gateway_reason"] == "allowed_gateway_action"
    assert result["orchestrator_role"] == "coordination_only"
    assert result["department"] == "investment_trading"


def test_coordination_returns_an_advisory_proposal():
    orch = AgentOrchestrator()
    result = orch.coordinate(CoordinationRequest(
        department="economy_finance", seat_id="research_engineer",
        brief="prepare a cost model"))
    proposal = result["proposal"]
    assert proposal["act"] == "propose"
    assert proposal["executed"] is False
    assert proposal["status"] == "proposed"
    assert proposal["is_authorisation"] is False
    assert proposal["trade_authority"] == "risk/governor.py"
    assert result["is_authorisation"] is False


def test_gateway_refusal_stops_coordination():
    spy = _RecordingGateway(allowed=False)
    orch = AgentOrchestrator(service=WorkforceService(), gateway=spy)
    with pytest.raises(PermissionError):
        orch.coordinate(CoordinationRequest(
            department="commercial_offers", seat_id="ceo", brief="x"))


@pytest.mark.parametrize("department,seat,brief", [
    ("not_a_department", "ceo", "x"),
    ("investment_trading", "no_such_seat", "x"),
    ("investment_trading", "ceo", "   "),
])
def test_unknown_department_seat_or_empty_brief_is_refused(department, seat, brief):
    with pytest.raises(ValueError):
        AgentOrchestrator().coordinate(CoordinationRequest(
            department=department, seat_id=seat, brief=brief))


def test_forbidden_actions_stay_refused_through_the_orchestrator():
    orch = AgentOrchestrator()
    for action in ("promote_live", "change_risk", "execute_trade",
                   "modify_production"):
        decision = orch.request_action(seat_id="cto", action=action)
        assert decision["allowed"] is False
        assert decision["reason"] == "forbidden_gateway_action"
        assert decision["is_authorisation"] is False


def test_orchestrator_uses_the_canonical_roster():
    assert len(AgentOrchestrator().seats()) == 10
    summary = AgentOrchestrator().summary()
    assert summary["count"] == 10
    assert summary["departments"] == 7
    assert summary["orchestrator_role"] == "coordination_only"


# ---------------------------------------------------------------------------
# adapters are views, not proxies with write power
# ---------------------------------------------------------------------------

def test_entitlement_adapter_mirrors_the_two_source_rule():
    calls = []

    def can(principal, cap):
        calls.append(("can", principal, cap))
        return cap == "research"

    def has(principal, cap):
        calls.append(("has", principal, cap))
        return cap == "discount"

    adapter = EntitlementAdapter(can, has)
    by_plan = adapter.effective("p1", "research")
    by_product = adapter.effective("p1", "discount")
    neither = adapter.effective("p1", "live_trade")
    assert by_plan["effective"] is True
    assert by_product["effective"] is True
    assert neither["effective"] is False
    assert by_plan["rule"] == "identity.can OR products.has"
    assert by_plan["grants_what"] is None
    assert by_plan["is_authorisation"] is False
    assert len(calls) == 6


def test_entitlement_adapter_refuses_empty_capability():
    adapter = EntitlementAdapter(lambda *_: True, lambda *_: True)
    with pytest.raises(ValueError):
        adapter.effective("p1", "")


def test_wallet_adapter_is_read_only():
    seen = []

    def status(principal):
        seen.append(principal)
        return {"balance": 0, "currency": "USD"}

    adapter = WalletReadAdapter(status)
    result = adapter.status("p1")
    assert seen == ["p1"]
    assert result["source"] == "governance/payments.py"
    assert result["writes_allowed"] is False
    assert result["status"] == {"balance": 0, "currency": "USD"}
    assert result["is_authorisation"] is False


def test_wallet_adapter_refuses_non_mapping_status():
    with pytest.raises(ValueError):
        WalletReadAdapter(lambda *_: 42).status("p1")


def test_authority_map_names_canonical_owners_only():
    owners = authority_map()
    assert owners["orchestrator_is_authority"] is False
    assert owners["owners"]["wallet_ledger"] == "governance/payments.py"
    assert owners["owners"]["trade_decision"] == "risk/governor.py"
    assert owners["owners"]["agent_action_gate"] == \
        "research/workforce/gateway.py"
    assert all("agent_runtime" not in v for v in AUTHORITY_MAP.values())


# ---------------------------------------------------------------------------
# structural guards: no second authority can be added under agent_runtime
# ---------------------------------------------------------------------------

_RUNTIME_FILES = sorted((ROOT / "agent_runtime").glob("*.py"))


def _sources():
    return [(p.name, p.read_text(encoding="utf-8")) for p in _RUNTIME_FILES]


def test_runtime_has_no_second_ledger_or_authority_imports():
    forbidden_names = {
        "credit", "transfer", "grant", "activate_subscription",
        "place_order", "submit_order", "execute_trade", "EventBus",
        "FastAPI", "APIRouter", "sqlite3", "subprocess", "mt5",
        "WorkforceRegistry",  # roster stays canonical; do not re-declare it
    }
    for name, source in _sources():
        tree = ast.parse(source, filename=name)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    head = alias.name.split(".")[0]
                    assert head not in forbidden_names, (name, alias.name)
            elif isinstance(node, ast.ImportFrom):
                assert (node.module or "").split(".")[0] not in forbidden_names
                for alias in node.names:
                    assert alias.name not in forbidden_names, (name, alias.name)


def test_runtime_has_no_write_calls_or_route_decorators():
    forbidden_calls = {"credit", "transfer", "grant", "revoke", "mint",
                       "issue", "promote", "place_order", "submit_order"}
    for name, source in _sources():
        tree = ast.parse(source, filename=name)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                assert node.func.attr not in forbidden_calls, (name, node.func.attr)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for deco in node.decorator_list:
                    text = ast.unparse(deco)
                    assert not text.startswith("app."), (name, text)
                    assert ".get(" not in text and ".post(" not in text


def test_runtime_has_no_standalone_xt_token_or_biometrics():
    biometric = re.compile(r"biometric|fingerprint|face_image|raw_face", re.I)
    for name, source in _sources():
        assert not re.search(r"\bXT\b", source), name
        assert not biometric.search(source), name


def test_runtime_does_not_import_development_agent_tooling():
    for name, source in _sources():
        tree = ast.parse(source, filename=name)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in {"egm"}, (name, alias.name)
            elif isinstance(node, ast.ImportFrom):
                assert (node.module or "").split(".")[0] != "egm", name
        assert ".github" not in source and ".opencode" not in source
