"""Per-execution learning, phase 1: the execution scorecard.

Design adopted 2026-12-16 (per-execution-learning/design.md): catch
execution errors at the trade, not at the Sunday cycle. Phase 1 is
the scorecard only, behind ``TRADERAIG_PER_EXECUTION_LEARNING``
(default off, no route, no UI, no external alert):

* every settled trade yields one scorecard over the seven truth-chain
  stages (signal, gates, order, fill, management, exit, settlement),
  each with a named verdict -- ``as_designed`` / ``deviation_named``
  / ``unmeasurable_named``. Missing measurement is named, never read
  as success (the silent stale-bars lesson of 2026-12-12);
* safety deviations (stale bars, size over the risk limit,
  settlement mismatch, fill without an order) raise immediate named
  alerts from a single trade; pattern deviations need a
  pre-registered sample (>=10 closed trades, or 3 consecutive
  identical deviations) and are otherwise ``insufficient_sample``;
* alerts are visibility only. This module adds no stop authority:
  stopping stays with the safety rules that already exist, learning
  proposes and governance alone decides -- no parameter change, no
  stage promotion, no clearance change, no risk-limit change is
  reachable from here, and ``live_effect`` is always ``"none"``;
* scorecards are per account and totals are never combined across
  accounts or users; December-clearance accounts are monitor-only
  (scorecard + alert, no proposal touching their execution);
* the scorecard reads the truth chain and writes only its own
  evaluation table -- never the strategy registry.

Later phases (operator-surface alerting, learning-link wiring,
evidence-triggered generation) are separate gated builds.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from persistence.models import ExecutionScorecardDB

__all__ = [
    "ENV_FLAG",
    "STAGES",
    "VERDICTS",
    "PerExecutionError",
    "ScorecardThresholds",
    "PerExecutionLearning",
    "evaluate_trade",
    "pattern_alerts",
    "per_execution_enabled_by_env",
]

ENV_FLAG = "TRADERAIG_PER_EXECUTION_LEARNING"

STAGES = ("signal", "gates", "order", "fill", "management",
          "exit", "settlement")
VERDICT_AS_DESIGNED = "as_designed"
VERDICT_DEVIATION = "deviation_named"
VERDICT_UNMEASURABLE = "unmeasurable_named"
VERDICTS = (VERDICT_AS_DESIGNED, VERDICT_DEVIATION,
            VERDICT_UNMEASURABLE)

# Safety deviations: one trade is enough to alert (design §3).
SAFETY_CODES = (
    "signal_on_stale_bars",
    "size_over_risk_limit",
    "settlement_mismatch",
    "fill_without_order",
)
# Pattern deviations: a pattern, not an incident (design §3).
PATTERN_CODES = (
    "signal_source_mismatch",
    "gate_rejection_spike",
    "order_latency_breach",
    "size_deviation",
    "fill_slippage_breach",
    "cost_model_underestimate",
    "management_deviation",
    "guard_intervention",
    "exit_reason_unexpected",
)

EXPECTED_EXIT_REASONS = (
    "tp", "sl", "target", "stop", "time", "guard", "manual",
    "expert", "so",
    # Correct MT5 ENUM_DEAL_REASON vocabulary (2026-12-23 map fix):
    # a client/mobile/web close is a named manual exit, rollover/
    # vmargin/split are named venue mechanics -- none of them is an
    # "unexpected" reason. unknown_<n> stays unexpected by design.
    "client", "mobile", "web", "rollover", "vmargin", "split",
)


def per_execution_enabled_by_env() -> bool:
    return os.getenv(ENV_FLAG, "0").strip().lower() in (
        "1", "true", "yes", "on")


class PerExecutionError(RuntimeError):
    """Named refusal: ``code`` is the machine-readable reason."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True)
class ScorecardThresholds:
    """Pre-registered thresholds (design §3): set before seeing the
    outcome, changed only with a documented reason and a new
    baseline -- never tuned to the result."""

    max_bar_age_seconds: float = 900.0        # one M15 bar
    max_order_latency_seconds: float = 60.0
    risk_limit_pct: float = 1.0               # owner risk 1%/trade
    size_deviation_tolerance: float = 0.05    # 5% of computed size
    slippage_breach_multiple: float = 1.5     # actual vs assumed
    cost_breach_multiple: float = 1.5         # actual vs model
    gate_rejection_spike_ratio: float = 0.8
    gate_min_signals: int = 10
    settlement_tolerance: float = 0.01
    pattern_min_trades: int = 10
    pattern_consecutive: int = 3
    daily_alert_cap: int = 20


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _stage(verdict: str, code: str = "",
           evidence: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return {"verdict": verdict, "deviation_code": code,
            "evidence": evidence or {}}


def _unmeasurable(missing: str) -> Dict[str, Any]:
    return _stage(VERDICT_UNMEASURABLE, "unmeasurable_named",
                  {"missing": missing})


def _signal_stage(ev: Dict[str, Any],
                  th: ScorecardThresholds) -> Dict[str, Any]:
    age = _num(ev.get("bar_age_seconds"))
    source = str(ev.get("bar_source") or "")
    expected = str(ev.get("expected_bar_source") or "")
    timeframe = str(ev.get("timeframe") or "")
    evidence = {"bar_age_seconds": age, "bar_source": source,
                "expected_bar_source": expected,
                "timeframe": timeframe}
    if age is not None and age > th.max_bar_age_seconds:
        return _stage(VERDICT_DEVIATION, "signal_on_stale_bars",
                      evidence)
    if source and expected and source != expected:
        return _stage(VERDICT_DEVIATION, "signal_source_mismatch",
                      evidence)
    if age is None or not timeframe:
        return _unmeasurable(
            "bar_age_seconds" if age is None else "timeframe")
    return _stage(VERDICT_AS_DESIGNED, "", evidence)


def _gates_stage(ev: Dict[str, Any],
                 th: ScorecardThresholds) -> Dict[str, Any]:
    rejections = ev.get("gate_rejections")
    signals = _num(ev.get("signals_evaluated"))
    if rejections is None or signals is None:
        return _unmeasurable("gate_rejections/signals_evaluated")
    names = [str(r) for r in rejections]
    ratio = (len(names) / signals) if signals > 0 else None
    evidence = {"rejections": names, "signals_evaluated": signals,
                "rejection_ratio": ratio}
    if signals >= th.gate_min_signals and ratio is not None \
            and ratio > th.gate_rejection_spike_ratio:
        return _stage(VERDICT_DEVIATION, "gate_rejection_spike",
                      evidence)
    return _stage(VERDICT_AS_DESIGNED, "", evidence)


def _order_stage(ev: Dict[str, Any],
                 th: ScorecardThresholds) -> Dict[str, Any]:
    latency = _num(ev.get("order_latency_seconds"))
    risk_pct = _num(ev.get("size_risk_pct"))
    computed = _num(ev.get("computed_size"))
    actual = _num(ev.get("actual_size"))
    evidence = {"order_latency_seconds": latency,
                "size_risk_pct": risk_pct,
                "computed_size": computed, "actual_size": actual}
    if risk_pct is not None and risk_pct > th.risk_limit_pct:
        return _stage(VERDICT_DEVIATION, "size_over_risk_limit",
                      evidence)
    if computed and actual is not None and abs(
            actual - computed) / abs(computed) \
            > th.size_deviation_tolerance:
        return _stage(VERDICT_DEVIATION, "size_deviation", evidence)
    if latency is not None \
            and latency > th.max_order_latency_seconds:
        return _stage(VERDICT_DEVIATION, "order_latency_breach",
                      evidence)
    if latency is None and risk_pct is None and computed is None:
        return _unmeasurable("order_latency/size")
    return _stage(VERDICT_AS_DESIGNED, "", evidence)


def _fill_stage(ev: Dict[str, Any],
                th: ScorecardThresholds) -> Dict[str, Any]:
    has_order = ev.get("has_order")
    has_fill = ev.get("has_fill")
    slippage = _num(ev.get("slippage_actual"))
    assumed = _num(ev.get("slippage_assumed"))
    cost = _num(ev.get("cost_actual"))
    model = _num(ev.get("cost_model"))
    evidence = {"has_order": has_order, "has_fill": has_fill,
                "slippage_actual": slippage,
                "slippage_assumed": assumed,
                "cost_actual": cost, "cost_model": model}
    if has_fill and has_order is False:
        return _stage(VERDICT_DEVIATION, "fill_without_order",
                      evidence)
    if slippage is not None and assumed is not None and assumed > 0 \
            and slippage > assumed * th.slippage_breach_multiple:
        return _stage(VERDICT_DEVIATION, "fill_slippage_breach",
                      evidence)
    if cost is not None and model is not None and model > 0 \
            and cost > model * th.cost_breach_multiple:
        return _stage(VERDICT_DEVIATION, "cost_model_underestimate",
                      evidence)
    if has_fill is None and slippage is None and cost is None:
        return _unmeasurable("fill/cost")
    return _stage(VERDICT_AS_DESIGNED, "", evidence)


def _management_stage(ev: Dict[str, Any]) -> Dict[str, Any]:
    deviation = ev.get("management_deviation")
    guard = ev.get("guard_intervention")
    evidence = {"management_deviation": deviation,
                "guard_intervention": guard,
                "hold_seconds": _num(ev.get("hold_seconds")),
                "expected_hold_seconds":
                    _num(ev.get("expected_hold_seconds"))}
    if deviation:
        return _stage(VERDICT_DEVIATION, "management_deviation",
                      evidence)
    if guard:
        return _stage(VERDICT_DEVIATION, "guard_intervention",
                      evidence)
    if deviation is None and guard is None:
        return _unmeasurable("management")
    return _stage(VERDICT_AS_DESIGNED, "", evidence)


def _exit_stage(ev: Dict[str, Any]) -> Dict[str, Any]:
    reason = str(ev.get("exit_reason") or "").strip().lower()
    realized_r = _num(ev.get("realized_r"))
    evidence = {"exit_reason": reason, "realized_r": realized_r}
    if reason and reason not in EXPECTED_EXIT_REASONS:
        return _stage(VERDICT_DEVIATION, "exit_reason_unexpected",
                      evidence)
    if not reason:
        return _unmeasurable("exit_reason")
    return _stage(VERDICT_AS_DESIGNED, "", evidence)


def _settlement_stage(ev: Dict[str, Any],
                      th: ScorecardThresholds) -> Dict[str, Any]:
    realized = _num(ev.get("realized_pnl"))
    recorded = _num(ev.get("recorded_pnl"))
    evidence = {"realized_pnl": realized, "recorded_pnl": recorded,
                "entry_deal_ref": str(ev.get("entry_deal_ref") or ""),
                "exit_deal_ref": str(ev.get("exit_deal_ref") or "")}
    if realized is not None and recorded is not None and abs(
            realized - recorded) > th.settlement_tolerance:
        return _stage(VERDICT_DEVIATION, "settlement_mismatch",
                      evidence)
    if realized is None or recorded is None:
        return _unmeasurable("realized/recorded_pnl")
    return _stage(VERDICT_AS_DESIGNED, "", evidence)


def evaluate_trade(evidence: Dict[str, Any],
                   thresholds: Optional[ScorecardThresholds] = None,
                   ) -> Dict[str, Any]:
    """Derive one scorecard from truth-chain evidence (pure).

    ``evidence`` must carry ``account_id`` and ``trade_ref`` -- no
    card without a trade reference, no verdict without numeric
    evidence. Absent stage evidence is ``unmeasurable_named``.
    December-protected accounts are monitor-only; every card is
    visibility/propose-only with ``live_effect == "none"``.
    """
    th = thresholds or ScorecardThresholds()
    account_id = str(evidence.get("account_id") or "").strip()
    trade_ref = str(evidence.get("trade_ref") or "").strip()
    if not account_id or not trade_ref:
        raise PerExecutionError(
            "scorecard_trade_reference_required",
            "a scorecard needs an account_id and a trade_ref")
    stages = {
        "signal": _signal_stage(evidence, th),
        "gates": _gates_stage(evidence, th),
        "order": _order_stage(evidence, th),
        "fill": _fill_stage(evidence, th),
        "management": _management_stage(evidence),
        "exit": _exit_stage(evidence),
        "settlement": _settlement_stage(evidence, th),
    }
    alerts = []
    for stage_name in STAGES:
        code = stages[stage_name]["deviation_code"]
        if code in SAFETY_CODES:
            alerts.append({
                "code": code, "stage": stage_name,
                "kind": "safety_immediate",
                "authority": "visibility_only",
                "account_id": account_id, "trade_ref": trade_ref,
            })
    december = bool(evidence.get("december_protected"))
    return {
        "account_id": account_id,
        "trade_ref": trade_ref,
        "strategy_id": str(evidence.get("strategy_id") or ""),
        "symbol": str(evidence.get("symbol") or ""),
        "mode": "december_monitor_only" if december else "monitor_only",
        "live_effect": "none",
        "auto_changes": [],
        "proposals": [],
        "stages": stages,
        "alerts": alerts,
        "deviations": [stages[s]["deviation_code"] for s in STAGES
                       if stages[s]["verdict"] == VERDICT_DEVIATION],
        "unmeasurable": [s for s in STAGES
                         if stages[s]["verdict"]
                         == VERDICT_UNMEASURABLE],
    }


def pattern_alerts(scorecards: Sequence[Dict[str, Any]],
                   thresholds: Optional[ScorecardThresholds] = None,
                   ) -> Dict[str, Any]:
    """Pattern alerts over one account's cards (design §3).

    A pattern code alerts when the window holds >=10 closed trades
    or 3 consecutive identical deviations, whichever first; below
    that the result is ``insufficient_sample`` -- named, not raised
    to governance as evidence. Identical alerts are deduplicated and
    the daily cap is declared, not silent. Cards from more than one
    account are refused: totals are never combined.
    """
    th = thresholds or ScorecardThresholds()
    accounts = {str(c.get("account_id") or "") for c in scorecards}
    if len(accounts) > 1:
        raise PerExecutionError(
            "scorecards_never_combined",
            "pattern alerts are per account; totals never combine")
    alerts: List[Dict[str, Any]] = []
    seen = set()
    for code in PATTERN_CODES:
        hits = [i for i, c in enumerate(scorecards)
                if code in (c.get("deviations") or [])]
        if not hits:
            continue
        consecutive = any(
            all(code in (scorecards[j].get("deviations") or [])
                for j in range(i, i + th.pattern_consecutive))
            for i in range(
                max(0, len(scorecards) - th.pattern_consecutive + 1)))
        if len(scorecards) >= th.pattern_min_trades or consecutive:
            if code not in seen:
                seen.add(code)
                alerts.append({
                    "code": code, "kind": "pattern",
                    "authority": "visibility_only",
                    "trades_in_window": len(scorecards),
                    "deviation_count": len(hits),
                    "trigger": ("consecutive" if consecutive
                                and len(scorecards)
                                < th.pattern_min_trades
                                else "sample_threshold"),
                })
    capped = alerts[:th.daily_alert_cap]
    return {
        "account_id": next(iter(accounts), ""),
        "trades_in_window": len(scorecards),
        "sample_state": ("sufficient"
                         if len(scorecards) >= th.pattern_min_trades
                         or capped else "insufficient_sample"),
        "alerts": capped,
        "alerts_suppressed_by_cap": len(alerts) - len(capped),
        "live_effect": "none",
    }


class PerExecutionLearning:
    """Scorecard store over one DB session, behind the flag.

    ``enabled=None`` reads the env flag (default off). Tests pass
    ``enabled=True`` explicitly; production callers must not -- the
    flag is the activation decision, and it is not taken yet.
    """

    def __init__(self, session: Session,
                 enabled: Optional[bool] = None,
                 thresholds: Optional[ScorecardThresholds] = None,
                 ) -> None:
        self._session = session
        self._enabled = per_execution_enabled_by_env() \
            if enabled is None else bool(enabled)
        self._thresholds = thresholds or ScorecardThresholds()

    @property
    def enabled(self) -> bool:
        return self._enabled

    def _require_enabled(self) -> None:
        if not self._enabled:
            raise PerExecutionError(
                "per_execution_learning_disabled",
                "per-execution learning is behind a flag and "
                "not activated")

    def record(self, evidence: Dict[str, Any],
               now: Optional[float] = None) -> Dict[str, Any]:
        """Evaluate and persist one card; idempotent per
        (account_id, trade_ref) -- a re-derivation is the same card."""
        self._require_enabled()
        card = evaluate_trade(evidence, self._thresholds)
        existing = self._session.execute(
            select(ExecutionScorecardDB).where(
                ExecutionScorecardDB.account_id == card["account_id"],
                ExecutionScorecardDB.trade_ref == card["trade_ref"],
            )).scalars().first()
        if existing is not None:
            return self._card(existing, already_recorded=True)
        row = ExecutionScorecardDB(
            scorecard_id=uuid.uuid4().hex,
            account_id=card["account_id"],
            trade_ref=card["trade_ref"],
            strategy_id=card["strategy_id"],
            symbol=card["symbol"],
            mode=card["mode"],
            stages_json=json.dumps(card["stages"]),
            alerts_json=json.dumps(card["alerts"]),
            deviations_json=json.dumps(card["deviations"]),
            unmeasurable_json=json.dumps(card["unmeasurable"]),
            created_at=float(now if now is not None else time.time()),
        )
        self._session.add(row)
        self._session.commit()
        return self._card(row, already_recorded=False)

    def record_round_trip(self, round_trip_id: str,
                          december_protected: bool = False,
                          now: Optional[float] = None,
                          ) -> Dict[str, Any]:
        """Derive a card from the truth chain (round trip + deals).

        Only what the records actually hold is measured; stages the
        records do not cover stay ``unmeasurable_named``.
        """
        self._require_enabled()
        from persistence.models_trades import (
            RoundTripRecord, TradeDealRecord)
        trip = self._session.get(RoundTripRecord, round_trip_id)
        if trip is None:
            raise PerExecutionError(
                "round_trip_not_found",
                "no round trip with that reference")
        exit_deal = self._session.get(
            TradeDealRecord, trip.exit_deal_id) \
            if trip.exit_deal_id else None
        # Era-aware reading: pre-fix rows carry inverted labels and
        # no raw code; interpret translates them at read time so a
        # historical SL stored as "so" and a TP stored as "rollover"
        # are scored as what they were. Stored rows are not rewritten.
        from operations.management_proof import (
            interpret_stored_close_reason)
        evidence: Dict[str, Any] = {
            "account_id": trip.account_id,
            "trade_ref": trip.round_trip_id,
            "strategy_id": trip.strategy_id,
            "symbol": trip.symbol,
            "december_protected": december_protected,
            "has_fill": trip.exit_deal_id is not None,
            "exit_reason": (
                interpret_stored_close_reason({
                    "close_reason": exit_deal.close_reason,
                    "close_reason_raw": getattr(
                        exit_deal, "close_reason_raw", None)})
                if exit_deal is not None else "") or "",
            "realized_pnl": (exit_deal.pnl
                             if exit_deal is not None else None),
            "recorded_pnl": trip.net_pnl,
            "entry_deal_ref": trip.entry_deal_id or "",
            "exit_deal_ref": trip.exit_deal_id or "",
            "hold_seconds": trip.duration_seconds,
        }
        return self.record(evidence, now=now)

    def cards_for_account(self, account_id: str,
                          limit: int = 100) -> List[Dict[str, Any]]:
        """One account's cards, newest first. There is deliberately
        no cross-account read: totals are never combined."""
        self._require_enabled()
        rows = self._session.execute(
            select(ExecutionScorecardDB).where(
                ExecutionScorecardDB.account_id == account_id)
            .order_by(ExecutionScorecardDB.created_at.desc())
            .limit(max(1, int(limit)))).scalars().all()
        return [self._card(r) for r in rows]

    @staticmethod
    def _card(row: ExecutionScorecardDB,
              already_recorded: bool = False) -> Dict[str, Any]:
        return {
            "scorecard_id": row.scorecard_id,
            "account_id": row.account_id,
            "trade_ref": row.trade_ref,
            "strategy_id": row.strategy_id,
            "symbol": row.symbol,
            "mode": row.mode,
            "live_effect": "none",
            "auto_changes": [],
            "proposals": [],
            "stages": json.loads(row.stages_json or "{}"),
            "alerts": json.loads(row.alerts_json or "[]"),
            "deviations": json.loads(row.deviations_json or "[]"),
            "unmeasurable": json.loads(
                row.unmeasurable_json or "[]"),
            "created_at": row.created_at,
            "already_recorded": already_recorded,
        }
