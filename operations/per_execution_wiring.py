"""Per-execution learning wiring: paper + recommendations first.

Design adopted 2026-12-16 (per-execution-learning/design.md §6, §8):
the scorecard's first live caller is the paper desk and settled
recommendations -- never a live account. This module is that caller:

* ``record_paper_close`` is invoked by ``PaperExecutor._close`` only
  when the desk carries a ``scorecard_account_id`` (the live/CEX
  paper engines set it from their account; the backtest desk leaves
  it empty, so replay never writes scorecards);
* ``record_recommendation_settlement`` is invoked by the outcome
  job only after a recommendation settles (won/lost/expired/
  indeterminate -- a revoked or still-open record is never scored);
* both sit behind ``TRADERAIG_PER_EXECUTION_LEARNING`` (default
  off): with the flag off they return a named refusal and touch no
  database, so wiring changes nothing until activation, which is a
  separate decision;
* December-clearance accounts are monitor-only: the card is
  recorded with ``december_monitor_only`` and no proposal -- and no
  card ever carries a proposal or a live effect anyway (phase 1);
* visibility only, and fail-safe: a scorecard failure is logged and
  returned by name, never raised into the paper close or the
  settlement pass -- measurement must not break execution.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

from core.logging import get_logger
from operations.per_execution_learning import (
    PerExecutionError, PerExecutionLearning,
    per_execution_enabled_by_env)

log = get_logger("operations.per_execution_wiring")

__all__ = [
    "SETTLED_RECOMMENDATION_STATUSES",
    "is_december_protected",
    "record_paper_close",
    "record_recommendation_settlement",
]

#: Settled statuses that carry a measured outcome. ``revoked`` is
#: settled too but carries no outcome, so it is never scored.
SETTLED_RECOMMENDATION_STATUSES = (
    "won", "lost", "expired_open", "expired_untouched",
    "indeterminate")

_DECEMBER_CLEARANCE = (
    "files/december-competition/cleared_strategies.json")

_PAPER_EXIT_REASONS = {
    "tp": "tp", "sl": "sl", "time_stop": "time",
}


def is_december_protected(account_id: str,
                          clearance_path: Any = None) -> bool:
    """True when the account is on the December clearance file.

    Fail-closed: an unreadable December file cannot prove an
    account is *not* December-protected, so it reads as protected
    (monitor-only is the safe mode; the card is still recorded).
    """
    account = str(account_id or "").strip()
    if not account:
        return False
    path = Path(str(clearance_path)) if clearance_path else \
        Path(__file__).resolve().parents[1] / _DECEMBER_CLEARANCE
    try:
        from operations.recommendation_schema import (
            load_clearance_file)
        document, _notes = load_clearance_file(path)
    except Exception:  # noqa: BLE001 -- fail-closed, see docstring
        log.warning("december clearance unreadable; treating %s as "
                    "monitor-only", account)
        return True
    accounts = [str(a) for a in (document.get("accounts") or [])]
    if document.get("account"):
        accounts.append(str(document["account"]))
    return account in accounts


def _record(evidence: Dict[str, Any], *, session: Any = None,
            enabled: Optional[bool] = None,
            now: Optional[float] = None) -> Dict[str, Any]:
    """Record one card, or return the named reason it was not.

    Never raises: the caller is a paper close or a settlement pass,
    and measurement must not break either.
    """
    if enabled is None:
        enabled = per_execution_enabled_by_env()
    if not enabled:
        return {"recorded": False,
                "reason": "per_execution_learning_disabled",
                "live_effect": "none"}
    own_session = session is None
    try:
        if own_session:
            from persistence.db import SessionLocal
            session = SessionLocal()
        card = PerExecutionLearning(
            session, enabled=True).record(evidence, now=now)
        sync = _generation_sync(card, session, now)
    except PerExecutionError as exc:
        return {"recorded": False, "reason": exc.code,
                "live_effect": "none"}
    except Exception as exc:  # noqa: BLE001 -- fail-safe by design
        log.warning("per-execution scorecard failed: %s", exc)
        return {"recorded": False,
                "reason": "scorecard_record_failed",
                "live_effect": "none"}
    finally:
        if own_session and session is not None:
            session.close()
    return {"recorded": True, "reason": None, "card": card,
            "generation_sync": sync, "live_effect": "none"}


def _generation_sync(card: Dict[str, Any], session: Any,
                     now: Optional[float]) -> Dict[str, Any]:
    """Evidence-triggered generation proposal (design §5).

    Behind ``TRADERAIG_GENERATION_SYNC`` (default off): with the
    flag off this returns the named disabled state and touches no
    database. A fired trigger records a proposal only -- no lab
    run, no promotion, no clearance -- and a failure here is named,
    never raised into the paper close or settlement pass.
    December cards are monitor-only inside the evaluation itself.
    """
    from operations.generation_sync import (
        GenerationSync, GenerationSyncError, free_memory_mb,
        generation_sync_enabled_by_env)
    if not generation_sync_enabled_by_env():
        return {"state": "generation_sync_disabled",
                "proposal": None, "live_effect": "none"}
    if session is None:
        return {"state": "generation_sync_no_session",
                "proposal": None, "live_effect": "none"}
    try:
        result = GenerationSync(session, enabled=True) \
            .evaluate_account_family(
                card["account_id"], card["strategy_id"],
                card["symbol"], free_memory_mb=free_memory_mb(),
                now=now)
    except GenerationSyncError as exc:
        return {"state": exc.code, "proposal": None,
                "live_effect": "none"}
    except Exception as exc:  # noqa: BLE001 -- fail-safe by design
        log.warning("generation sync failed: %s", exc)
        return {"state": "generation_sync_failed",
                "proposal": None, "live_effect": "none"}
    return {"state": result["sample_state"],
            "triggers_fired": result["triggers_fired"],
            "deferred": result["deferred"],
            "proposal": result["proposal"],
            "sunday_audit": "retained",
            "live_effect": "none"}


def record_paper_close(outcome: Dict[str, Any], account_id: str, *,
                       session: Any = None,
                       enabled: Optional[bool] = None,
                       december_protected: Optional[bool] = None,
                       now: Optional[float] = None,
                       ) -> Dict[str, Any]:
    """Score one closed paper trade (design §6: paper first).

    ``outcome`` is the paper desk's close dict. Only what the desk
    actually measured is evidence; the rest stays
    ``unmeasurable_named`` on the card. An empty account id (the
    backtest desk) records nothing, by name.
    """
    account = str(account_id or "").strip()
    if not account:
        return {"recorded": False,
                "reason": "scorecard_account_required",
                "live_effect": "none"}
    if december_protected is None:
        december_protected = is_december_protected(account)
    reason = str(outcome.get("reason") or "")
    evidence: Dict[str, Any] = {
        "account_id": account,
        "trade_ref": "paper:%s" % outcome.get("ticket"),
        "strategy_id": str(outcome.get("pattern")
                           or outcome.get("school") or ""),
        "symbol": str(outcome.get("symbol") or ""),
        "december_protected": bool(december_protected),
        "has_order": True,
        "has_fill": True,
        "cost_actual": outcome.get("fees"),
        "exit_reason": _PAPER_EXIT_REASONS.get(reason, reason),
        "realized_pnl": outcome.get("pnl"),
        # recorded_pnl deliberately absent: the desk's pnl is the
        # only number, and comparing it to itself would fake a
        # settlement verdict -- unmeasurable_named is the truth.
        "hold_seconds": None,
    }
    return _record(evidence, session=session, enabled=enabled,
                   now=now)


def record_recommendation_settlement(
        settled: Dict[str, Any], *, session: Any = None,
        enabled: Optional[bool] = None,
        december_protected: Optional[bool] = None,
        now: Optional[float] = None) -> Dict[str, Any]:
    """Score one settled recommendation (design §2, §6).

    ``settled`` is the register record after ``apply_alert_outcome``.
    Only a measured settled status is scored; open/entered/revoked
    records return a named refusal. Advisory venues stay advisory:
    the card measures the recommendation, it executes nothing.
    """
    status = str(settled.get("status") or "")
    if status not in SETTLED_RECOMMENDATION_STATUSES:
        return {"recorded": False,
                "reason": "recommendation_not_settled",
                "live_effect": "none"}
    account = str(settled.get("account") or "").strip()
    if not account:
        return {"recorded": False,
                "reason": "scorecard_account_required",
                "live_effect": "none"}
    if december_protected is None:
        december_protected = is_december_protected(account)
    outcome = settled.get("outcome") or {}
    path = [str(p) for p in (outcome.get("path") or [])]
    if status == "won":
        exit_reason = "target"
    elif status == "lost":
        exit_reason = "stop"
    elif status in ("expired_open", "expired_untouched"):
        exit_reason = "time"
    else:  # indeterminate: the exit is honestly unknowable
        exit_reason = ""
    r_value = outcome.get("r")
    risk_usd = settled.get("risk_usd")
    realized_pnl = None
    if isinstance(r_value, (int, float)) \
            and isinstance(risk_usd, (int, float)):
        realized_pnl = round(float(r_value) * float(risk_usd), 2)
    evidence: Dict[str, Any] = {
        "account_id": account,
        "trade_ref": "recommendation:%s" % settled.get("alert_id"),
        "strategy_id": str(settled.get("strategy_id") or ""),
        "symbol": str(settled.get("symbol") or ""),
        "december_protected": bool(december_protected),
        "timeframe": str(settled.get("timeframe") or ""),
        # No order exists for an advisory recommendation; has_order
        # stays absent so the fill stage cannot invent a
        # fill_without_order safety alert.
        "has_fill": outcome.get("entry_bar") is not None,
        "management_deviation": False if path else None,
        "guard_intervention": False if path else None,
        "exit_reason": exit_reason,
        "realized_r": r_value,
        "realized_pnl": realized_pnl,
    }
    return _record(evidence, session=session, enabled=enabled,
                   now=now)
