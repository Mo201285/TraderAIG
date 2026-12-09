"""Operator service for the real-account evaluation cycle.

A halted real account is evaluated by the operator, not by the system:
the system generates the facts brief from evidence, the operator writes the
judgements, learning receives proposals only, and resume is an explicit
operator action with recorded conditions. If governance refuses, the
account stays halted -- a refusal is recorded as a judgement, and no code
path resumes an account on its own.

Design: ~/workspace/goals/traderaig-institutional-trading-platform/files/real-account-evaluation-cycle/bundle.md
"""
from __future__ import annotations

import numbers
from datetime import datetime
from typing import Any, Dict, List, Optional

from core.logging import get_logger
from risk.evaluation import (
    RESUME_CONDITION_FIELDS,
    EvaluationHaltStore,
    generate_facts_brief,
    gather_facts_evidence,
    propose_learning_actions,
)

log = get_logger("accounts.evaluation")

# The five axes of the November management-evaluation template, plus the
# cause diagnosis and the resume decision itself. A judgement names its
# axis so the evaluation reads as an assessment, not a free-form note.
JUDGEMENT_AXES = (
    "quantitative",
    "risk_discipline",
    "decision_quality",
    "execution_quality",
    "operations",
    "diagnosis",
    "decision",
)

# Resume-condition value rules (§5.7): the template is case-by-case, but a
# condition must be enforceable. Reduced risk may only tighten: the
# institutional per-trade cap is 1%, so a resume condition above it is a
# limit change in disguise, not a condition.
MAX_RESUME_RISK_PER_TRADE = 0.01


class EvaluationError(RuntimeError):
    """An operator-facing evaluation failure, with an API code and status."""

    def __init__(self, code: str, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def _validate_resume_conditions(conditions: Any) -> Dict[str, Any]:
    """Type-check the resume-condition template; unknown fields are refused."""
    if not isinstance(conditions, dict):
        raise EvaluationError("invalid_conditions",
                              "resume conditions must be an object", 400)
    unknown = sorted(set(conditions) - set(RESUME_CONDITION_FIELDS))
    if unknown:
        raise EvaluationError(
            "invalid_conditions",
            f"unknown resume condition fields: {unknown}; known fields are "
            f"{sorted(RESUME_CONDITION_FIELDS)}", 400)
    risk = conditions.get("max_risk_per_trade")
    if risk is not None:
        if (not isinstance(risk, numbers.Real)
                or isinstance(risk, bool)
                or not 0 < float(risk) <= MAX_RESUME_RISK_PER_TRADE):
            raise EvaluationError(
                "invalid_conditions",
                "max_risk_per_trade must be a number in (0, 0.01]: "
                "resume may only tighten risk, never widen it", 400)
    for field in ("excluded_strategy_ids", "excluded_symbols"):
        value = conditions.get(field)
        if value is not None and (
                not isinstance(value, list)
                or any(not isinstance(v, str) or not v.strip() for v in value)):
            raise EvaluationError(
                "invalid_conditions",
                f"{field} must be a list of non-empty strings", 400)
    probationary = conditions.get("probationary_until")
    if probationary is not None:
        if not isinstance(probationary, str) or not probationary.strip():
            raise EvaluationError(
                "invalid_conditions",
                "probationary_until must be an ISO date or datetime string", 400)
        try:
            datetime.fromisoformat(probationary.strip().replace("Z", "+00:00"))
        except ValueError:
            raise EvaluationError(
                "invalid_conditions",
                "probationary_until must be an ISO date or datetime string", 400) from None
    monitoring = conditions.get("monitoring")
    if monitoring is not None and not isinstance(monitoring, bool):
        raise EvaluationError("invalid_conditions",
                              "monitoring must be true or false", 400)
    notes = conditions.get("notes")
    if notes is not None and not isinstance(notes, str):
        raise EvaluationError("invalid_conditions",
                              "notes must be a string", 400)
    return dict(conditions)


def _validate_judgements(judgements: Any) -> Dict[str, str]:
    """One judgement-set: an object keyed by axis, each saying something.

    The store records one entry per call, so a set is one object -- the
    operator's assessment across the axes, not a free-form note.
    """
    if not isinstance(judgements, dict) or not judgements:
        raise EvaluationError("invalid_judgements",
                              "judgements must be a non-empty object keyed by axis",
                              400)
    validated: Dict[str, str] = {}
    for axis, text in judgements.items():
        if str(axis) not in JUDGEMENT_AXES:
            raise EvaluationError(
                "invalid_judgements",
                f"judgement axis must be one of {list(JUDGEMENT_AXES)}", 400)
        if not isinstance(text, str) or not text.strip():
            raise EvaluationError("invalid_judgements",
                                  f"judgement for axis {axis!r} needs its text",
                                  400)
        validated[str(axis)] = text.strip()
    return validated


class AccountEvaluationService:
    """Operator actions on one account's evaluation halts."""

    def __init__(self, store: Optional[EvaluationHaltStore] = None) -> None:
        self._store = store or EvaluationHaltStore()

    # -- reads ------------------------------------------------------------

    def list_halts(self, account_id: str) -> List[Dict[str, Any]]:
        return [self._summary(h) for h in
                self._store.list_halts(str(account_id or ""))]

    def get_halt(self, account_id: str, halt_id: str) -> Dict[str, Any]:
        halt = self._halt_for_account(account_id, halt_id)
        return dict(halt)

    # -- facts brief (system-generated, operator-triggered) ----------------

    def generate_facts_brief(self, account_id: str, halt_id: str,
                             *, decided_by: str = "") -> Dict[str, Any]:
        halt = self._open_halt_for_account(account_id, halt_id)
        evidence = gather_facts_evidence(str(account_id or ""), halt)
        brief = generate_facts_brief(halt, evidence)
        recorded = self._store.record_facts_brief(
            str(halt["halt_id"]), brief)
        if recorded is None:
            raise EvaluationError("halt_not_found", "unknown halt", 404)
        log.info("facts brief generated for halt %s (account %s)",
                 halt["halt_id"], account_id)
        return dict(brief)

    # -- judgements (operator-written, never auto-generated) ---------------

    def record_judgements(self, account_id: str, halt_id: str,
                          judgements: Any, *,
                          decided_by: str = "") -> Dict[str, Any]:
        halt = self._open_halt_for_account(account_id, halt_id)
        validated = _validate_judgements(judgements)
        recorded = self._store.record_judgements(
            str(halt["halt_id"]), validated, decided_by=str(decided_by or ""))
        if recorded is None:
            raise EvaluationError("halt_not_found", "unknown halt", 404)
        return dict(recorded)

    # -- learning proposals (proposals only) -------------------------------

    def generate_learning_proposals(self, account_id: str, halt_id: str,
                                    *, decided_by: str = "") -> List[Dict[str, Any]]:
        halt = self._open_halt_for_account(account_id, halt_id)
        brief = halt.get("facts_brief") or {}
        if not brief:
            raise EvaluationError(
                "facts_brief_required",
                "generate the facts brief before proposing learning actions: "
                "proposals are derived from the brief's diagnosis", 409)
        proposals = propose_learning_actions(halt, brief)
        recorded = self._store.record_learning_proposals(
            str(halt["halt_id"]), proposals)
        if recorded is None:
            raise EvaluationError("halt_not_found", "unknown halt", 404)
        return list(proposals)

    # -- resume / refuse (explicit operator decision only) -----------------

    def resume(self, account_id: str, halt_id: str, conditions: Any, *,
               decided_by: str = "") -> Dict[str, Any]:
        halt = self._open_halt_for_account(account_id, halt_id)
        validated = _validate_resume_conditions(conditions)
        try:
            resumed = self._store.resume(
                str(halt["halt_id"]), conditions=validated,
                decided_by=str(decided_by or ""))
        except ValueError as exc:
            raise EvaluationError("invalid_conditions", str(exc), 400) from exc
        if resumed is None:
            raise EvaluationError("halt_not_found", "unknown halt", 404)
        log.info("halt %s resumed by %s with conditions %s",
                 halt["halt_id"], decided_by, validated)
        return dict(resumed)

    def refuse(self, account_id: str, halt_id: str, reason: Any, *,
               decided_by: str = "") -> Dict[str, Any]:
        """Record a governance refusal; the account stays halted.

        A refusal is a judgement, not a state change: there is no resume
        decision, no timer, and no later automatic resume. The halt stays
        open until an explicit resume closes it.
        """
        halt = self._open_halt_for_account(account_id, halt_id)
        text = str(reason or "").strip()
        if not text:
            raise EvaluationError("invalid_refusal",
                                  "a refusal needs its reason", 400)
        recorded = self._store.record_judgements(
            str(halt["halt_id"]), {"decision": f"refused: {text}"},
            decided_by=str(decided_by or ""))
        if recorded is None:
            raise EvaluationError("halt_not_found", "unknown halt", 404)
        return dict(recorded)

    # -- helpers ------------------------------------------------------------

    def _halt_for_account(self, account_id: str, halt_id: str) -> Dict[str, Any]:
        halt = self._store.get_halt(str(halt_id or ""))
        if halt is None:
            raise EvaluationError("halt_not_found", "unknown halt", 404)
        if str(halt.get("account_id") or "") != str(account_id or ""):
            raise EvaluationError("halt_not_found",
                                  "unknown halt for this account", 404)
        return halt

    def _open_halt_for_account(self, account_id: str,
                               halt_id: str) -> Dict[str, Any]:
        halt = self._halt_for_account(account_id, halt_id)
        if str(halt.get("status") or "") != "open":
            raise EvaluationError(
                "halt_not_open",
                f"halt {halt_id} is {halt.get('status')}: only an open halt "
                f"can be evaluated or resumed", 409)
        return halt

    @staticmethod
    def _summary(halt: Dict[str, Any]) -> Dict[str, Any]:
        """The list view: the halt's facts, not its whole evaluation."""
        return {
            "halt_id": halt.get("halt_id"),
            "account_id": halt.get("account_id"),
            "trigger": halt.get("trigger"),
            "status": halt.get("status"),
            "halted_at": halt.get("halted_at"),
            "daily_pnl_at_halt": halt.get("daily_pnl_at_halt"),
            "peak_equity_at_halt": halt.get("peak_equity_at_halt"),
            "current_equity_at_halt": halt.get("current_equity_at_halt"),
            "drawdown_pct_at_halt": halt.get("drawdown_pct_at_halt"),
            "open_positions_at_halt": halt.get("open_positions_at_halt"),
            "open_symbols_at_halt": halt.get("open_symbols_at_halt"),
            "resume_decision": halt.get("resume_decision"),
            "resume_conditions": halt.get("resume_conditions"),
            "decided_by": halt.get("decided_by"),
            "decided_at": halt.get("decided_at"),
            "has_facts_brief": bool(halt.get("facts_brief")),
            "judgements": len(halt.get("operator_judgements") or []),
            "learning_proposals": len(halt.get("learning_proposals") or []),
        }
