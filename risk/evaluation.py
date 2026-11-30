"""Comprehensive evaluation cycle for real accounts (loss-limit recovery).

A real account is not a funded competition account. When a real account
breaches a loss limit it does not auto-resume at the midnight-UTC daily
reset: it halts, is evaluated, and only resumes on an explicit operator
decision -- with learning that avoids whatever caused the decline.

This module holds the cycle's domain logic. It never trades, never stages
a strategy, never changes a limit, and never resumes an account on its own:

- `trailing_drawdown_pct` -- the true trailing drawdown from the equity peak.
- `EvaluationHaltStore` -- the durable halt/evaluation log (one row per halt).
- `generate_facts_brief` -- the system-generated facts brief (5 axes + diagnosis).
- `propose_learning_actions` -- learning proposals only; governance applies them.
- `resolve_account_is_real` -- whether an account is a proven-real account.

Design: ~/workspace/goals/traderaig-institutional-trading-platform/files/real-account-evaluation-cycle/bundle.md
All 7 decisions in §5 are decided; this module implements §3.
"""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from core.logging import get_logger

log = get_logger("risk.evaluation")

# How far back the facts brief looks for round trips and vetoes. The halt
# itself carries the figures at the moment of the halt; the window exists so
# the brief can say what led up to it without re-reading the whole ledger.
EVALUATION_LOOKBACK_SECONDS = 30 * 86400

# Resume-condition template (§5.7): case-by-case, with a standard template.
# Every field is optional -- an unconditional resume is allowed but recorded
# as such. Unknown fields are rejected, so a typo cannot smuggle in a
# condition nobody will ever enforce.
RESUME_CONDITION_FIELDS = (
    "max_risk_per_trade",
    "excluded_strategy_ids",
    "excluded_symbols",
    "probationary_until",
    "monitoring",
    "notes",
)


# Durable reconciliation/health evidence (bundle §4 item 5, decided
# 2026-11-30): one row per snapshot in `evaluation_evidence`. The facts
# brief reads these rows instead of parsing logs.
EVIDENCE_KINDS = ("reconciliation", "health")


def _new_evidence_id() -> str:
    return f"ev_{uuid.uuid4().hex}"


def snapshot_halt_evidence(state: Any) -> List[Dict[str, Any]]:
    """Snapshot reconciliation + state health evidence at halt time.

    The snapshot is what the halt path can already reach in-process: the
    reconciliation engine's last verdict (`core.pipeline.recon_engine`,
    lazy import -- it imports `risk.governor`, so a module-level import
    would be circular) and the canonical state's risk / positions /
    market freshness. It never probes the worker and never reads a log
    file: worker/backend health is still the operator's, attached as
    judgements. A snapshot that cannot be built is an empty list, never
    an exception -- evidence is evidence, not the gate.
    """
    if state is None:
        return []
    rows: List[Dict[str, Any]] = []
    now = _now_ts()
    try:
        from core.pipeline import recon_engine

        summary = recon_engine.summary()
        if isinstance(summary, dict):
            rows.append({
                "kind": "reconciliation",
                "payload": {
                    "attempted": summary.get("attempted"),
                    "last_ok": summary.get("last_ok"),
                    "last_at": summary.get("last_at"),
                    "mismatch_count": summary.get("mismatch_count"),
                    "mismatches": summary.get("mismatches") or [],
                },
            })
    except Exception as exc:  # noqa: BLE001 - no recon engine, no recon row
        log.debug("halt evidence: reconciliation summary unavailable: %s", exc)
    try:
        rows.append({"kind": "health",
                     "payload": _state_health_payload(state, now)})
    except Exception as exc:  # noqa: BLE001 - no state, no health row
        log.debug("halt evidence: health snapshot unavailable: %s", exc)
    return rows


def _state_health_payload(state: Any, now: float) -> Dict[str, Any]:
    """State-derived health: risk, positions, and market freshness."""
    risk = getattr(state, "risk", None)
    account = getattr(state, "account", None)
    try:
        positions = state.open_positions()
    except Exception:  # noqa: BLE001 - positions are evidence, not the gate
        positions = []
    symbols = sorted({
        str(p.get("symbol") if isinstance(p, dict)
            else getattr(p, "symbol", "") or "")
        for p in (positions or [])} - {""})
    markets: Dict[str, Any] = {}
    market_map = getattr(state, "market", None) or {}
    for symbol, market in (market_map.items()
                           if isinstance(market_map, dict) else []):
        last_tick = float(getattr(market, "last_tick_time", 0.0) or 0.0)
        markets[str(symbol)] = {
            "last_price": getattr(market, "last_price", None),
            "spread": getattr(market, "spread", None),
            "tick_age_seconds": (now - last_tick) if last_tick > 0 else None,
        }
    return {
        "peak_equity": getattr(risk, "peak_equity", None),
        "daily_pnl": getattr(risk, "daily_pnl", None),
        "account_equity": getattr(account, "equity", None),
        "open_positions": len(positions or []),
        "open_symbols": symbols,
        "markets": markets,
    }


def trailing_drawdown_pct(peak_equity: Any, current_equity: Any) -> Optional[float]:
    """True trailing drawdown from the equity peak, as a fraction.

    ``1 - equity / peak``: 0.0 at a new peak, 0.10 at a 10% retreat from it.
    Returns None when the peak was never measured (peak <= 0) or either
    value is not a number -- an unmeasurable drawdown is not a zero one.

    This is deliberately NOT the governor's `_check_drawdown`, which measures
    ``|daily_pnl| / peak`` -- a same-day 10% cap, not a trailing drawdown.
    """
    try:
        peak = float(peak_equity)
        equity = float(current_equity)
    except (TypeError, ValueError):
        return None
    if peak <= 0:
        return None
    return 1.0 - equity / peak


def is_real_environment(environment: Any) -> bool:
    """Whether a verified MT5 environment string names a real account."""
    return str(environment or "").strip().lower() == "real"


def resolve_account_is_real(account_id: str, authorization_service: Any = None) -> bool:
    """Whether an account is a proven-real account (verified environment).

    Reads the stored live-authorization record, whose ``account_environment``
    was verified by an MT5 probe at grant time (`require_environment=True`).
    Unknown or unverifiable means NOT proven real -- and such an account
    cannot trade live anyway (the engine refuses a live start without a
    verified authorization), so the halt rules, which only restrict live
    trading, are inert there rather than misapplied.
    """
    try:
        service = authorization_service
        if service is None:
            from accounts.live_authorization import AccountLiveAuthorizationService

            service = AccountLiveAuthorizationService()
        status = service.status(str(account_id or ""))
        return is_real_environment((status or {}).get("account_environment"))
    except Exception as exc:  # noqa: BLE001 - unverifiable is not proven real
        log.debug("real-account resolution failed for %s: %s", account_id, exc)
        return False


def _now_ts() -> float:
    return datetime.now(timezone.utc).timestamp()


def _new_halt_id() -> str:
    return f"halt_{uuid.uuid4().hex}"


# ---------------------------------------------------------------------------
# Durable halt/evaluation log (one row per halt)
# ---------------------------------------------------------------------------


class EvaluationHaltStore:
    """Durable store for evaluation halts, backed by `evaluation_halts`.

    One row per halt: time, trigger, figures at the halt, the generated
    facts brief, the operator's judgements, the learning proposals, and the
    resume decision with its conditions. The live halted state derives from
    it: an open halt is a row with status ``open`` (no resume decision).

    Sessions follow the ChallengeRepository shape: an injected session is
    the caller's (tests), otherwise one fresh live session per call, closed
    afterwards -- never a session held for the life of the store.
    """

    def __init__(self, session: Any = None) -> None:
        self._session = session

    @contextmanager
    def _db(self):  # type: ignore[no-untyped-def]
        if self._session is not None:
            yield self._session
            return
        from persistence.db import make_live_session

        session = make_live_session()
        try:
            yield session
        finally:
            session.close()

    def get_open_halt(self, account_id: str) -> Optional[Dict[str, Any]]:
        from persistence.repositories import EvaluationHaltRepository

        with self._db() as session:
            return EvaluationHaltRepository(session).get_open_halt(
                str(account_id or ""))

    def get_halt(self, halt_id: str) -> Optional[Dict[str, Any]]:
        from persistence.repositories import EvaluationHaltRepository

        with self._db() as session:
            return EvaluationHaltRepository(session).get_halt(str(halt_id or ""))

    def list_halts(self, account_id: str, *, limit: int = 100) -> List[Dict[str, Any]]:
        from persistence.repositories import EvaluationHaltRepository

        with self._db() as session:
            return EvaluationHaltRepository(session).list_halts(
                str(account_id or ""), limit=limit)

    def open_halt(self, account_id: str, *, trigger: str,
                  daily_pnl: Optional[float] = None,
                  peak_equity: Optional[float] = None,
                  current_equity: Optional[float] = None,
                  drawdown_pct: Optional[float] = None,
                  open_positions: int = 0,
                  open_symbols: Optional[List[str]] = None,
                  evidence: Optional[List[Dict[str, Any]]] = None
                  ) -> Dict[str, Any]:
        """Record a halt, idempotently: one open halt per account.

        A second trigger while a halt is already open returns the existing
        row instead of opening another -- one halt, one evaluation, per event.
        """
        from persistence.repositories import EvaluationHaltRepository

        account_id = str(account_id or "").strip()
        if not account_id:
            raise ValueError("a halt needs the account it belongs to")
        trigger = str(trigger or "").strip()
        if not trigger:
            raise ValueError("a halt needs its trigger")
        if (drawdown_pct is None and peak_equity is not None
                and current_equity is not None):
            drawdown_pct = trailing_drawdown_pct(peak_equity, current_equity)
        with self._db() as session:
            repo = EvaluationHaltRepository(session)
            existing = repo.get_open_halt(account_id)
            if existing is not None:
                return existing
            halt = {
                "halt_id": _new_halt_id(),
                "account_id": account_id,
                "trigger": trigger,
                "status": "open",
                "halted_at": _now_ts(),
                "daily_pnl_at_halt": daily_pnl,
                "peak_equity_at_halt": peak_equity,
                "current_equity_at_halt": current_equity,
                "drawdown_pct_at_halt": drawdown_pct,
                "open_positions_at_halt": int(open_positions or 0),
                "open_symbols_at_halt": list(open_symbols or []),
                "facts_brief": {},
                "operator_judgements": [],
                "learning_proposals": [],
                "resume_decision": None,
                "resume_conditions": {},
                "decided_by": None,
                "decided_at": None,
            }
            saved = repo.save(halt)
            # Halt-time evidence, written with the halt row: the brief
            # reads these rows, so a halt that opens without them is a
            # halt whose evidence never existed, not one lost later.
            self._write_evidence_rows(session, saved, evidence)
            return saved

    def _write_evidence_rows(self, session: Any, halt: Dict[str, Any],
                             rows: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
        """Write validated evidence rows for a halt, in the given session."""
        from persistence.repositories import EvaluationEvidenceRepository

        saved: List[Dict[str, Any]] = []
        evidence_repo = EvaluationEvidenceRepository(session)
        for row in (rows or []):
            kind = str((row or {}).get("kind") or "").strip()
            if kind not in EVIDENCE_KINDS:
                continue
            payload = (row or {}).get("payload")
            if not isinstance(payload, dict):
                continue
            saved.append(evidence_repo.save({
                "evidence_id": _new_evidence_id(),
                "halt_id": str(halt.get("halt_id") or ""),
                "account_id": str(halt.get("account_id") or ""),
                "kind": kind,
                "recorded_at": _now_ts(),
                "payload": payload,
            }))
        return saved

    def record_evidence(self, halt_id: str,
                        rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Record evidence rows for a halt (halt-time snapshot, or later)."""
        from persistence.repositories import EvaluationHaltRepository

        halt_id = str(halt_id or "").strip()
        if not halt_id or not isinstance(rows, list):
            return []
        with self._db() as session:
            repo = EvaluationHaltRepository(session)
            halt = repo.get_halt(halt_id)
            if halt is None:
                return []
            return self._write_evidence_rows(session, halt, rows)

    def list_evidence(self, halt_id: str) -> List[Dict[str, Any]]:
        from persistence.repositories import EvaluationEvidenceRepository

        with self._db() as session:
            return EvaluationEvidenceRepository(session).list_for_halt(
                str(halt_id or ""))

    def record_facts_brief(self, halt_id: str, brief: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        from persistence.repositories import EvaluationHaltRepository

        with self._db() as session:
            repo = EvaluationHaltRepository(session)
            halt = repo.get_halt(str(halt_id or ""))
            if halt is None:
                return None
            halt["facts_brief"] = dict(brief or {})
            return repo.save(halt)

    def record_judgements(self, halt_id: str, judgements: Dict[str, Any],
                          decided_by: str = "") -> Optional[Dict[str, Any]]:
        """Append the operator's judgements to a halt.

        Judgements are the operator's words, never auto-generated: what
        worked, what did not, what changes, and -- when governance refuses
        the return -- the refusal itself. A refusal changes no status: the
        halt stays open until a resume decision closes it.
        """
        from persistence.repositories import EvaluationHaltRepository

        if not isinstance(judgements, dict) or not judgements:
            raise ValueError("judgements must be a non-empty object")
        with self._db() as session:
            repo = EvaluationHaltRepository(session)
            halt = repo.get_halt(str(halt_id or ""))
            if halt is None:
                return None
            entries = list(halt.get("operator_judgements") or [])
            entries.append({
                "recorded_at": _now_ts(),
                "decided_by": str(decided_by or ""),
                "judgements": judgements,
            })
            halt["operator_judgements"] = entries
            return repo.save(halt)

    def record_learning_proposals(self, halt_id: str,
                                  proposals: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        from persistence.repositories import EvaluationHaltRepository

        if not isinstance(proposals, list):
            raise ValueError("learning proposals must be a list")
        with self._db() as session:
            repo = EvaluationHaltRepository(session)
            halt = repo.get_halt(str(halt_id or ""))
            if halt is None:
                return None
            halt["learning_proposals"] = list(proposals)
            return repo.save(halt)

    def resume(self, halt_id: str, *, conditions: Dict[str, Any],
               decided_by: str = "") -> Optional[Dict[str, Any]]:
        """Close a halt with an explicit resume decision and its conditions.

        Explicit only: there is no timer, no daily-reset resume, and no
        caller but the operator's route reaches this. A halt that is not
        open cannot be resumed -- resuming twice is an error, not a no-op.
        """
        from persistence.repositories import EvaluationHaltRepository

        if not isinstance(conditions, dict):
            raise ValueError("resume conditions must be an object")
        unknown = sorted(set(conditions) - set(RESUME_CONDITION_FIELDS))
        if unknown:
            raise ValueError(
                f"unknown resume condition fields: {unknown}; "
                f"known fields are {sorted(RESUME_CONDITION_FIELDS)}")
        with self._db() as session:
            repo = EvaluationHaltRepository(session)
            halt = repo.get_halt(str(halt_id or ""))
            if halt is None:
                return None
            if str(halt.get("status") or "") != "open":
                raise ValueError(
                    f"halt {halt_id} is not open (status "
                    f"{halt.get('status')!r}); only an open halt can resume")
            halt["status"] = "resumed"
            halt["resume_decision"] = "resumed"
            halt["resume_conditions"] = dict(conditions)
            halt["decided_by"] = str(decided_by or "")
            halt["decided_at"] = _now_ts()
            return repo.save(halt)




# ---------------------------------------------------------------------------
# Facts brief: system-generated, operator judgements recorded separately
# ---------------------------------------------------------------------------


def _complete_sum(values: List[Any]) -> Optional[float]:
    """Sum only if every value is present; otherwise None.

    A partial total in a column that reads like a total is a fabricated
    number. ``None`` says "this cannot be computed from what we have".
    """
    if not values or any(v is None for v in values):
        return None
    try:
        return float(sum(float(v) for v in values))
    except (TypeError, ValueError):
        return None


def _evidence_section(rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The latest evidence row's payload, with its provenance, or None.

    Rows arrive ordered by recorded_at ascending (`list_for_halt`), so the
    last row is the latest snapshot. A missing section is None, never an
    empty object dressed up as evidence.
    """
    if not rows:
        return None
    latest = rows[-1]
    payload = latest.get("payload")
    if not isinstance(payload, dict):
        return None
    section = dict(payload)
    section["evidence_rows"] = len(rows)
    section["recorded_at"] = latest.get("recorded_at")
    return section


def generate_facts_brief(halt: Dict[str, Any], evidence: Dict[str, Any]) -> Dict[str, Any]:
    """Build the 5-axis facts brief + cause diagnosis from evidence.

    ``halt`` is the halt row; ``evidence`` carries the gathered facts::

        {"round_trips": [...], "vetoes": [...], "limits": {...},
         "open_positions": [...], "notes": [...]}

    Numbers that cannot be computed from the evidence are None, never
    invented. The brief names its evidence limits in ``evidence_notes`` --
    notably that ``risk_vetoes`` carries no account column, so veto counts
    are process-wide for the window, not account-scoped.
    """
    trips = [t for t in (evidence.get("round_trips") or []) if isinstance(t, dict)]
    vetoes = [v for v in (evidence.get("vetoes") or []) if isinstance(v, dict)]
    limits = evidence.get("limits") or {}
    open_positions = evidence.get("open_positions") or []
    halted_at = float(halt.get("halted_at") or 0.0)

    closed = [t for t in trips if str(t.get("status") or "") == "closed"]
    realized = _complete_sum([t.get("net_pnl") for t in closed])
    fees = _complete_sum([t.get("fees") for t in closed])
    swap = _complete_sum([t.get("swap") for t in closed])

    per_strategy: Dict[str, Dict[str, Any]] = {}
    for trip in closed:
        sid = str(trip.get("strategy_id") or "").strip() or "unlinked"
        entry = per_strategy.setdefault(sid, {"trips": 0, "wins": 0, "losses": 0,
                                              "net": 0.0, "net_known": True})
        entry["trips"] += 1
        pnl = trip.get("net_pnl")
        if pnl is None:
            entry["net_known"] = False
        else:
            entry["net"] += float(pnl)
            if float(pnl) > 0:
                entry["wins"] += 1
            elif float(pnl) < 0:
                entry["losses"] += 1
    for entry in per_strategy.values():
        entry["net"] = entry["net"] if entry["net_known"] else None
        entry["win_rate"] = (
            entry["wins"] / entry["trips"] if entry["trips"] else None)

    symbols: Dict[str, int] = {}
    for trip in closed:
        symbol = str(trip.get("symbol") or "").strip() or "unknown"
        symbols[symbol] = symbols.get(symbol, 0) + 1
    worst_trip = None
    if closed:
        priced = [t for t in closed if t.get("net_pnl") is not None]
        if priced:
            worst_trip = min(priced, key=lambda t: float(t["net_pnl"]))

    veto_by_reason: Dict[str, int] = {}
    for veto in vetoes:
        reason = str(veto.get("reason") or "").strip() or "unspecified"
        veto_by_reason[reason] = veto_by_reason.get(reason, 0) + 1

    evidence_rows = [e for e in (evidence.get("evidence") or [])
                     if isinstance(e, dict)]
    recon_rows = [e for e in evidence_rows
                  if e.get("kind") == "reconciliation"]
    health_rows = [e for e in evidence_rows if e.get("kind") == "health"]
    evidence_notes = [
        "risk_vetoes carries no account column: veto counts are "
        "process-wide for the window, not account-scoped.",
        "Round trips are the account's closed trips in the lookback "
        "window; trips still open at the halt are not performance.",
    ]
    if evidence_rows:
        evidence_notes.append(
            "Reconciliation and state health at the halt come from the "
            "durable evaluation_evidence table (the reconciliation verdict "
            "is the process-wide engine summary, not per-account); "
            "worker/backend health is still read from the logs by the "
            "operator and attached as judgements.")
    else:
        evidence_notes.append(
            "Engine health (Host, worker, reconciliation) is read from the "
            "logs by the operator and attached as judgements, not parsed here.")

    peak = halt.get("peak_equity_at_halt")
    equity = halt.get("current_equity_at_halt")
    deviation = None
    if peak and float(peak) > 0 and equity is not None:
        deviation = (float(equity) - float(peak)) / float(peak)

    brief = {
        "halt_id": halt.get("halt_id"),
        "account_id": halt.get("account_id"),
        "generated_at": _now_ts(),
        "trigger": halt.get("trigger"),
        "halted_at": halted_at,
        "lookback_seconds": EVALUATION_LOOKBACK_SECONDS,
        "axes": {
            "quantitative": {
                "closed_round_trips": len(closed),
                "realized_total": realized,
                "fees_total": fees,
                "swap_total": swap,
                "deviation_from_peak": deviation,
                "drawdown_pct_at_halt": halt.get("drawdown_pct_at_halt"),
                "daily_pnl_at_halt": halt.get("daily_pnl_at_halt"),
                "peak_equity_at_halt": peak,
                "current_equity_at_halt": equity,
                "worst_round_trip": (
                    {"round_trip_id": worst_trip.get("round_trip_id"),
                     "symbol": worst_trip.get("symbol"),
                     "strategy_id": worst_trip.get("strategy_id"),
                     "net_pnl": worst_trip.get("net_pnl")}
                    if worst_trip is not None else None),
                "round_trips_by_symbol": symbols,
                "per_strategy": per_strategy,
            },
            "risk_discipline": {
                "limits_in_force": {
                    "max_risk_per_trade": limits.get("max_risk_per_trade"),
                    "max_daily_loss": limits.get("max_daily_loss"),
                    "max_drawdown": limits.get("max_drawdown"),
                },
                "trigger": halt.get("trigger"),
                "vetoes_in_window": len(vetoes),
                "vetoes_by_reason": veto_by_reason,
            },
            "decision_quality": {
                "strategies_traded": sorted(per_strategy),
                "per_strategy": per_strategy,
            },
            "execution_quality": {
                "fees_total": fees,
                "swap_total": swap,
                "vetoes_by_reason": veto_by_reason,
                "reconciliation": _evidence_section(recon_rows),
            },
            "operations": {
                "open_positions_at_halt": halt.get("open_positions_at_halt"),
                "open_symbols_at_halt": halt.get("open_symbols_at_halt"),
                "open_positions_now": open_positions,
                "health": _evidence_section(health_rows),
            },
        },
        "diagnosis": _diagnose(halt, closed, per_strategy, symbols,
                               veto_by_reason, fees, swap, realized),
        "evidence_notes": evidence_notes,
    }
    return brief


def _diagnose(halt: Dict[str, Any], closed: List[Dict[str, Any]],
              per_strategy: Dict[str, Dict[str, Any]],
              symbols: Dict[str, int], veto_by_reason: Dict[str, int],
              fees: Optional[float], swap: Optional[float],
              realized: Optional[float]) -> Dict[str, Any]:
    """Cause diagnosis: execution / management / strategy / other.

    Each signal names its evidence and threshold. When the evidence cannot
    support a cause, the diagnosis says so instead of guessing -- an
    evidence-limited diagnosis is a finding, not a failure to decide.
    """
    signals: List[Dict[str, Any]] = []

    worst_strategy = None
    worst_net = 0.0
    for sid, entry in per_strategy.items():
        if entry["trips"] >= 3 and entry["net"] is not None and entry["net"] < 0:
            if worst_strategy is None or entry["net"] < worst_net:
                worst_strategy, worst_net = sid, entry["net"]
    if worst_strategy is not None:
        signals.append({
            "cause": "strategy",
            "detail": (f"strategy {worst_strategy} lost "
                       f"{worst_net:.2f} over "
                       f"{per_strategy[worst_strategy]['trips']} closed trips"),
            "target_strategy_id": worst_strategy,
        })

    total_trips = len(closed)
    if total_trips >= 3 and symbols:
        top_symbol, top_count = max(symbols.items(), key=lambda kv: kv[1])
        if top_count / total_trips >= 0.8:
            signals.append({
                "cause": "management",
                "detail": (f"{top_count}/{total_trips} closed trips on one "
                           f"symbol ({top_symbol}): concentration, not "
                           f"diversification"),
                "target_symbol": top_symbol,
            })
    position_vetoes = sum(
        count for reason, count in veto_by_reason.items()
        if "too many open positions" in reason or "one open position" in reason)
    if position_vetoes >= 2:
        signals.append({
            "cause": "management",
            "detail": (f"{position_vetoes} vetoes for open-position limits in "
                       f"the window: sizing or exposure kept pressing the cap"),
        })

    costs = 0.0
    costs_known = True
    for value in (fees, swap):
        if value is None:
            costs_known = False
        else:
            costs += abs(float(value))
    if costs_known and realized is not None and realized < 0 and costs > 0:
        if costs >= 0.10 * abs(float(realized)):
            signals.append({
                "cause": "execution",
                "detail": (f"fees + swap {costs:.2f} are "
                           f"{costs / abs(float(realized)):.0%} of the "
                           f"realized loss {realized:.2f}"),
            })
    price_vetoes = sum(
        count for reason, count in veto_by_reason.items()
        if "spread" in reason or "price quality" in reason
        or "sl distance" in reason)
    if price_vetoes >= 2:
        signals.append({
            "cause": "execution",
            "detail": (f"{price_vetoes} vetoes for spread / price quality / "
                       f"SL distance in the window"),
        })

    if not signals:
        signals.append({
            "cause": "other",
            "detail": ("no signal clears its threshold from the gathered "
                       "evidence; the operator's judgements carry the cause"),
        })
    # The first signal is the primary: strategy first (a losing strategy is
    # the most actionable cause), then management, then execution.
    order = {"strategy": 0, "management": 1, "execution": 2, "other": 3}
    signals.sort(key=lambda s: order.get(str(s.get("cause") or ""), 3))
    return {"signals": signals, "primary": signals[0]["cause"]}


# ---------------------------------------------------------------------------
# Learning: proposals only -- governance alone applies them
# ---------------------------------------------------------------------------


def propose_learning_actions(halt: Dict[str, Any],
                             brief: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Learning proposals from an evaluation, as proposals only.

    Nothing here stages a strategy, changes a limit, or resumes an account.
    Each proposal names its type, target, and rationale, and carries status
    ``proposed`` until governance applies it through its own path (a
    quarantine proposal goes through the DriftMonitor recommendation shape;
    a risk-limit proposal goes through the account risk-policy route).
    """
    proposals: List[Dict[str, Any]] = []
    diagnosis = (brief or {}).get("diagnosis") or {}
    signals = diagnosis.get("signals") or []
    halt_id = str(halt.get("halt_id") or "")

    def _add(proposal_type: str, target: str, rationale: str) -> None:
        proposals.append({
            "type": proposal_type,
            "target": target,
            "rationale": rationale,
            "status": "proposed",
            "source": f"evaluation_halt:{halt_id}",
        })

    for signal in signals:
        cause = str(signal.get("cause") or "")
        if cause == "strategy" and signal.get("target_strategy_id"):
            _add("quarantine_strategy", str(signal["target_strategy_id"]),
                 f"DriftMonitor-style recommendation: {signal.get('detail')}")
        elif cause == "management":
            _add("tighten_risk_limit", "max_risk_per_trade",
                 f"evaluation diagnosis: {signal.get('detail')}")
        elif cause == "execution":
            _add("execution_fix", "execution",
                 f"evaluation diagnosis: {signal.get('detail')}")
    # The lesson is always recorded, even when the decision is "no change":
    # an unrecorded lesson is a repeated mistake.
    _add("lesson", "evaluation",
         f"halt {halt_id} ({halt.get('trigger')}) evaluated: primary cause "
         f"{diagnosis.get('primary')}; see the halt's facts brief and "
         f"operator judgements")
    return proposals


# ---------------------------------------------------------------------------
# Evidence gathering (injectable session for tests)
# ---------------------------------------------------------------------------


def gather_facts_evidence(account_id: str, halt: Dict[str, Any],
                          *, session: Any = None) -> Dict[str, Any]:
    """Gather the evidence the facts brief is built from.

    Round trips are the account's own closed trips in the lookback window;
    vetoes are process-wide for the window (the table has no account column
    -- the brief says so). Limits come from the account's effective risk
    policy, falling back to the institutional defaults when unresolvable.
    """
    account_id = str(account_id or "").strip()
    halted_at = float(halt.get("halted_at") or _now_ts())
    period_start = halted_at - EVALUATION_LOOKBACK_SECONDS

    round_trips: List[Dict[str, Any]] = []
    vetoes: List[Dict[str, Any]] = []
    try:
        from persistence.repositories_trades import RoundTripRepository

        repo = RoundTripRepository(session)
        round_trips = repo.list_round_trips(
            account_id, closed_only=True,
            period_start=period_start, period_end=halted_at)
    except Exception as exc:  # noqa: BLE001 - a missing ledger is evidence, not a crash
        log.debug("evaluation evidence: round trips unavailable: %s", exc)
        round_trips = []
    try:
        # RiskVetoRepository defaults to an in-memory test session, so the
        # live path must hand it a live session explicitly -- a no-arg
        # construction here would read an empty test database and report
        # "no vetoes" as a fact.
        from persistence.db import make_live_session
        from persistence.repositories import RiskVetoRepository

        if session is not None:
            veto_rows = RiskVetoRepository(session).list(limit=1000)
        else:
            live = make_live_session()
            try:
                veto_rows = RiskVetoRepository(live).list(limit=1000)
            finally:
                live.close()
        vetoes = [v for v in veto_rows
                  if float(v.get("recorded_at") or 0.0) >= period_start]
    except Exception as exc:  # noqa: BLE001 - same: missing vetoes are evidence
        log.debug("evaluation evidence: vetoes unavailable: %s", exc)
        vetoes = []

    limits: Dict[str, Any] = {
        "max_risk_per_trade": 0.01,
        "max_daily_loss": 0.03,
        "max_drawdown": 0.10,
    }
    try:
        from accounts.risk_profiles import policy_for_account

        policy = policy_for_account(account_id)
        limits = {
            "max_risk_per_trade": policy.max_risk_per_trade,
            "max_daily_loss": policy.max_daily_loss,
            "max_drawdown": policy.max_drawdown,
        }
    except Exception as exc:  # noqa: BLE001 - defaults are the honest fallback
        log.debug("evaluation evidence: policy unresolvable: %s", exc)

    evidence_rows: List[Dict[str, Any]] = []
    try:
        evidence_rows = EvaluationHaltStore(session=session).list_evidence(
            str(halt.get("halt_id") or ""))
    except Exception as exc:  # noqa: BLE001 - missing evidence is evidence
        log.debug("evaluation evidence: halt evidence unavailable: %s", exc)
        evidence_rows = []

    return {
        "round_trips": round_trips,
        "vetoes": vetoes,
        "limits": limits,
        "open_positions": [],
        "evidence": evidence_rows,
        "notes": [
            "round trips: closed only, lookback window ending at the halt",
            "vetoes: process-wide for the window (no account column)",
            "evidence: durable evaluation_evidence rows for this halt",
        ],
    }
