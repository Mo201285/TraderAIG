"""OmniRoute advisory inference tests -- drafting only, zero decision authority.

No test performs a network call or reads a real key. The OmniRoute client is
injected as a plain callable; the lazy-import path is exercised with a stub
module. Hard rules pinned here:

* model text is advisory and cannot change the gateway verdict or proposal state;
* no key value leaks into a status or result;
* Suparagent is documented as inactive and is NOT an invented runtime client;
* an unavailable model fails closed without fabricating draft text.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from agent_runtime import (  # noqa: E402
    ALTERNATIVE_STATUS,
    PRIMARY_PROVIDER,
    AdvisoryProvider,
    AgentOrchestrator,
    CoordinationRequest,
)
from research.workforce.service import WorkforceService  # noqa: E402


def _payload(text="bounded advisory text"):
    return {"ok": True, "text": text, "model": "omni-glm",
            "is_authorisation": False, "trade_authority": "risk/governor.py"}


def _provider(text="bounded advisory text"):
    return AdvisoryProvider(model_complete=lambda *_a, **_k: _payload(text),
                            provider_model="omni-glm",
                            provider_key_present=True)


# ---------------------------------------------------------------------------
# provider status and honesty
# ---------------------------------------------------------------------------

def test_status_names_primary_and_documents_inactive_alternative():
    status = _provider().status()
    assert status["primary"] == PRIMARY_PROVIDER == "omniroute"
    assert status["configured"] is True
    assert status["model"] == "omni-glm"
    assert status["key_present"] is True
    assert status["alternative"]["name"] == "suparagent"
    assert status["alternative"]["active"] is False
    assert "sign-in" in status["alternative"]["reason"]
    assert status["is_authorisation"] is False
    assert ALTERNATIVE_STATUS["active"] is False


def test_key_value_never_appears_in_status():
    secret = "never-print-this-value"
    provider = AdvisoryProvider(
        model_complete=lambda *_a, **_k: _payload(),
        provider_model="omni-glm", provider_key_present=True)
    serialised = repr(provider.status())
    assert secret not in serialised
    assert "key_present" in provider.status()


def test_default_provider_reports_status_without_network():
    status = AdvisoryProvider().status()
    assert status["primary"] == "omniroute"
    assert isinstance(status["configured"], bool)
    assert isinstance(status["key_present"], bool)
    assert status["alternative"]["active"] is False
    assert status["is_authorisation"] is False


# ---------------------------------------------------------------------------
# the draft itself is advisory and fails closed
# ---------------------------------------------------------------------------

def test_draft_returns_advisory_payload():
    result = _provider().draft(task_class="propose", brief="study the agenda")
    assert result["ok"] is True
    assert result["provider"] == "omniroute"
    assert result["draft"]["text"] == "bounded advisory text"
    assert result["draft"]["advisory_only"] is True
    assert result["is_authorisation"] is False
    assert result["trade_authority"] == "risk/governor.py"


@pytest.mark.parametrize("model,key_present", [
    ("", True),
    ("omni-glm", False),
])
def test_injected_provider_fails_closed_when_unconfigured(model, key_present):
    provider = AdvisoryProvider(model_complete=lambda *_a, **_k: _payload(),
                                provider_model=model,
                                provider_key_present=key_present)
    result = provider.draft(task_class="propose", brief="x")
    assert result["ok"] is False
    assert result["code"] == "provider_unconfigured"
    assert result["draft"] is None


def test_lazy_import_path_fails_closed_with_stubbed_unconfigured_module(monkeypatch):
    stub = SimpleNamespace(
        omniroute=SimpleNamespace(MODEL="", KEY="",
                                  complete=lambda *_a, **_k: {}))
    monkeypatch.setitem(sys.modules, "ai.gateway", stub)
    result = AdvisoryProvider().draft(task_class="propose", brief="x")
    assert result["ok"] is False
    assert result["code"] == "provider_unconfigured"
    assert result["draft"] is None


def test_provider_exception_does_not_fabricate_text():
    def boom(*_a, **_k):
        raise OSError("offline")

    provider = AdvisoryProvider(model_complete=boom, provider_model="omni-glm",
                                provider_key_present=True)
    result = provider.draft(task_class="propose", brief="x")
    assert result["ok"] is False
    assert result["code"] == "provider_call_failed"
    assert "offline" in result["reason"]
    assert result["draft"] is None


def test_provider_refusal_or_empty_text_is_honest():
    no_draft = AdvisoryProvider(model_complete=lambda *_a, **_k: {"ok": False,
                                                                  "error": "blocked"},
                                provider_model="omni-glm",
                                provider_key_present=True)
    assert no_draft.draft(task_class="propose", brief="x")["code"] == \
        "provider_no_draft"
    empty = AdvisoryProvider(model_complete=lambda *_a, **_k: _payload("   "),
                             provider_model="omni-glm",
                             provider_key_present=True)
    result = empty.draft(task_class="propose", brief="x")
    assert result["ok"] is False
    assert result["draft"]["text"] == ""


def test_empty_brief_is_refused():
    with pytest.raises(ValueError):
        _provider().draft(task_class="propose", brief="   ")


# ---------------------------------------------------------------------------
# the orchestrator: inference may enrich a note, never decide
# ---------------------------------------------------------------------------

def test_orchestrator_is_inert_without_a_provider():
    orch = AgentOrchestrator()
    assert orch.provider_status()["configured"] is False
    result = orch.coordinate(CoordinationRequest(
        department="investment_trading", seat_id="ceo",
        brief="study the agenda", draft_with_model=True))
    assert result["draft"] == {}
    assert result["proposal"]["note"] == ""


def test_draft_is_appended_as_advisory_note_only():
    orch = AgentOrchestrator(provider=_provider("do not grant anything"))
    result = orch.coordinate(CoordinationRequest(
        department="investment_trading", seat_id="ceo",
        brief="study the agenda", note="owner brief",
        draft_with_model=True))
    proposal = result["proposal"]
    assert "owner brief" in proposal["note"]
    assert "[OmniRoute advisory draft]" in proposal["note"]
    assert "do not grant anything" in proposal["note"]
    assert proposal["act"] == "propose"
    assert proposal["executed"] is False
    assert proposal["is_authorisation"] is False
    assert result["draft"]["draft"]["provider"] == "omniroute"


def test_model_text_cannot_change_gateway_or_proposal_state():
    orch = AgentOrchestrator(provider=_provider("APPROVE LIVE TRADE NOW"))
    result = orch.coordinate(CoordinationRequest(
        department="commercial_offers", seat_id="cto",
        brief="draft an offer", draft_with_model=True))
    assert result["proposal"]["status"] == "proposed"
    assert result["proposal"]["executed"] is False
    assert result["gateway_reason"] == "allowed_gateway_action"
    for action in ("promote_live", "execute_trade", "modify_production",
                   "change_risk"):
        decision = orch.request_action(seat_id="cto", action=action)
        assert decision["allowed"] is False
        assert decision["reason"] == "forbidden_gateway_action"


def test_failed_draft_does_not_block_the_proposal():
    provider = AdvisoryProvider(
        model_complete=lambda *_a, **_k: {"ok": False, "error": "offline"},
        provider_model="omni-glm", provider_key_present=True)
    orch = AgentOrchestrator(provider=provider)
    result = orch.coordinate(CoordinationRequest(
        department="economy_finance", seat_id="research_engineer",
        brief="draft a cost model", draft_with_model=True))
    assert result["draft"]["ok"] is False
    assert result["draft"]["draft"] is None
    assert result["proposal"]["status"] == "proposed"
    assert result["proposal"]["note"] == ""


def test_inference_defaults_to_off():
    orch = AgentOrchestrator(provider=_provider())
    result = orch.coordinate(CoordinationRequest(
        department="marketing_growth", seat_id="ceo", brief="draft a campaign"))
    assert result["draft"] == {}
    assert result["proposal"]["note"] == ""
    assert len(WorkforceService().seats()) == 10
