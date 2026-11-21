"""AI Executive Orchestrator -- coordination only, never an authority.

The orchestrator's entire surface is: classify a request under one of the seven
designed departments, verify the seat against the CANONICAL roster, pass the
action through the CANONICAL gateway, and ask the CANONICAL worker loop for a
proposal. It never approves, grants, credits, issues, promotes or trades.

Department identifiers here are descriptive classification metadata, NOT a
second agent roster and NOT agent instances. The only seats that exist are the
ten in ``research.workforce.registry``; this module does not add or replace one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Dict, List, Mapping, Optional

from research.evidence_plane import IS_AUTHORISATION, TRADE_AUTHORITY
from research.workforce.gateway import AI_ACTION_GATEWAY, AIActionGateway
from research.workforce.service import WorkforceService

from .inference import AdvisoryProvider

# Descriptive labels only (architecture doc §1). No agent is instantiated from
# these; they classify a request and are reported as non-authoritative.
DEPARTMENTS: Mapping[str, str] = MappingProxyType({
    "investment_trading": "Investment & Trading",
    "economy_finance": "Economy & Finance",
    "marketing_growth": "Marketing & Growth",
    "commercial_offers": "Commercial & Offers",
    "xtaig_economy": "XTAIG Economy",
    "engineering_ai": "Engineering & AI",
    "governance_audit": "Governance, Security & Audit",
})


@dataclass(frozen=True)
class CoordinationRequest:
    """A bounded request. Its only reachable effect is a proposal.

    ``draft_with_model`` is opt-in. When set, the configured advisory provider
    may append DRAFT TEXT to the proposal note; it never changes the gateway
    decision, the seat, the task or the proposal's advisory status.
    """

    department: str
    seat_id: str
    brief: str
    note: str = ""
    model: str = ""
    draft_with_model: bool = False


@dataclass(frozen=True)
class CoordinationResult:
    """Report of a coordinated proposal. Advisory, never an authorisation."""

    proposal: Dict[str, Any]
    department: str
    department_title: str
    seat_id: str
    gateway_reason: str
    draft: Dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "proposal": dict(self.proposal),
            "department": self.department,
            "department_title": self.department_title,
            "seat_id": self.seat_id,
            "gateway_reason": self.gateway_reason,
            "draft": dict(self.draft),
            "orchestrator_role": "coordination_only",
            "is_authorisation": IS_AUTHORISATION,
            "trade_authority": TRADE_AUTHORITY,
        }


class AgentOrchestrator:
    """Orders bounded work through the existing governed workforce loop.

    There is intentionally no ``approve``/``grant``/``credit``/``issue``/
    ``promote``/``trade`` method. An approval surface would turn this coordinator
    into a second authority, which the architecture forbids.
    """

    def __init__(self,
                 service: Optional[WorkforceService] = None,
                 gateway: Optional[AIActionGateway] = None,
                 provider: Optional[AdvisoryProvider] = None) -> None:
        self._service = service or WorkforceService()
        self._gateway = gateway or AI_ACTION_GATEWAY
        self._provider = provider

    # -- read-only views ------------------------------------------------------
    def departments(self) -> List[Dict[str, Any]]:
        return [{"id": key, "title": title,
                 "role": "classification_only",
                 "is_authorisation": IS_AUTHORISATION,
                 "trade_authority": TRADE_AUTHORITY}
                for key, title in DEPARTMENTS.items()]

    def seats(self) -> List[Dict[str, Any]]:
        """The canonical roster, passed through unchanged."""
        return self._service.seats()

    def summary(self) -> Dict[str, Any]:
        base = self._service.summary()
        return {**base,
                "departments": len(DEPARTMENTS),
                "orchestrator_role": "coordination_only",
                "is_authorisation": IS_AUTHORISATION,
                "trade_authority": TRADE_AUTHORITY}

    def provider_status(self) -> Dict[str, Any]:
        """Read-only provider status; no key value is ever returned."""
        if self._provider is None:
            return {"configured": False, "primary": "omniroute",
                    "model": "", "key_present": None,
                    "reason": "no advisory provider attached",
                    "is_authorisation": IS_AUTHORISATION,
                    "trade_authority": TRADE_AUTHORITY}
        return self._provider.status()

    # -- the only act: coordinate a proposal ---------------------------------
    def coordinate(self, request: CoordinationRequest) -> Dict[str, Any]:
        department = str(request.department or "").strip()
        if department not in DEPARTMENTS:
            raise ValueError(f"unknown department {request.department!r}")
        seat_id = str(request.seat_id or "").strip()
        brief = str(request.brief or "").strip()
        if not brief:
            raise ValueError("an empty brief is refused")
        if self._service.seat(seat_id) is None:
            raise ValueError(f"no seat {seat_id!r} in the canonical workforce")

        decision = self._gateway.request(seat_id, "propose")
        if not decision.allowed:
            raise PermissionError("the canonical gateway refused this action")

        note = str(request.note or "").strip()
        draft: Dict[str, Any] = {}
        if request.draft_with_model and self._provider is not None:
            result = self._provider.draft(task_class="propose", brief=brief)
            draft = dict(result)
            if result.get("ok") and result.get("draft"):
                text = str(result["draft"].get("text") or "").strip()
                if text:
                    prefix = str(result["draft"].get("prefix", "[advisory draft]"))
                    note = f"{note}\n{prefix}: {text}" if note else \
                        f"{prefix}: {text}"

        proposal = self._service.propose(
            seat_id=seat_id, brief=brief,
            note=note, model=request.model)
        return CoordinationResult(
            proposal=proposal,
            department=department,
            department_title=DEPARTMENTS[department],
            seat_id=seat_id,
            gateway_reason=decision.reason,
            draft=draft,
        ).as_dict()

    def request_action(self, *, seat_id: str, action: str,
                       target: str = "") -> Dict[str, Any]:
        """Delegate to the canonical gateway; forbidden actions stay refused."""
        return self._service.request_action(
            seat_id=seat_id, action=action, target=target)


__all__ = [
    "DEPARTMENTS",
    "AgentOrchestrator",
    "CoordinationRequest",
    "CoordinationResult",
]
