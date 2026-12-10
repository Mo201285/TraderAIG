"""Opportunity Engine.

Phase B (PROJECT_MAP "Opportunity Engine", 27.10/28.11): an *Opportunity* is
an explicit, durable, fully-evidenced observation that an instrument offers a
tradeable setup. It is NOT a trade: nothing in this module places orders.

The institutional screen (risk governor + capital allocation + live
eligibility) decides whether an opportunity is QUALIFIED, and — when the
operator-confirmation gate is enabled (`TRADERAIG_OPPORTUNITY_GATE=1`) — an
explicit operator decision (approve/reject) is required before the pipeline
executes it on the next bar. With the gate off (default "0") the pipeline
keeps its governed auto-execution exactly as before; the Opportunity board is
recorded either way so the operator can see every setup with its full evidence.

Authority notes (single-authority rule):
  * The Risk Governor remains the hard gate. The screen packages the real
    RiskDecision (its checks + reason) into the dossier; it never invents
    vetoes and never fabricates numbers.
  * `screen()` uses the already-produced RiskDecision so the governor is not
    re-run redundantly in production. A fresh veto (re-run) only happens at
    execution time for operator-approved opportunities, so execution still
    honours *current* market conditions.
"""

from __future__ import annotations

import calendar
import hashlib
import json
import os
import stat
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Dict, List, Optional

from core.logging import get_logger
from core.contracts import TradeDirection
from core.rejection import RejectionClass
from decision.candidate import TradeCandidate
from risk.governor import RiskDecision, RiskDecisionKind


log = get_logger("decision.opportunity")

# Durable board location (gitignored; decision/data does not belong in VCS).
# `TRADERAIG_OPPORTUNITY_BOARD` overrides it (tests point it at a temp dir).
BOARD_PATH = Path(os.getenv("TRADERAIG_OPPORTUNITY_BOARD", "").strip()
                  or (Path(__file__).resolve().parent / "data" / "opportunities.json"))


class OpportunityStatus(str, Enum):
    SCAN = "scan"
    QUALIFIED = "qualified"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"


def opportunity_gate_mode() -> str:
    """Operator-confirmation gate (TRADERAIG_OPPORTUNITY_GATE).

    "" | "0" | "off" | "false"  -> auto (legacy governed auto-execution)
    "1" | "on" | "true"         -> confirm (qualified opportunities wait for
                                   an explicit operator approve/reject)
    """
    value = os.getenv("TRADERAIG_OPPORTUNITY_GATE", "0").strip().lower()
    if value in ("1", "on", "true", "yes"):
        return "confirm"
    if value in ("0", "off", "false", "no", ""):
        return "auto"
    log.warning(f"TRADERAIG_OPPORTUNITY_GATE={value!r} unrecognised; defaulting to auto")
    return "auto"


def _now() -> float:
    return time.time()


def _utc(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


@dataclass
class Opportunity:
    """A screened setup. Immutable-ish; transitions ride the append-only history."""

    opportunity_id: str
    symbol: str
    direction: str
    source: str
    session_key: str
    thesis_id: Optional[str]
    candidate_id: Optional[str]
    strategy_id: Optional[str]
    strategy_stage: Optional[str]
    entry: float
    stop_loss: float
    take_profit: Optional[float]
    size: float
    risk_reward: float
    confidence: float
    priority: int
    score: float
    # Size the trade was sized at, before the single-source discount
    # (see core/pipeline.py `_resolve_position_size`). Carried so the
    # execution-time governor re-check judges the same size the
    # screen-time check did. None when the candidate never sized
    # through the pipeline.
    pre_discount_size: Optional[float] = None
    status: OpportunityStatus = OpportunityStatus.SCAN
    risk_ok: bool = True
    risk_reason: str = "all checks passed"
    allocation_ok: bool = True
    allocation_reason: str = "within portfolio allocation"
    live_eligible: bool = True
    live_eligibility_reason: str = "live allowed, institutional stage"
    screen_reasons: List[str] = field(default_factory=list)
    evidence: Dict = field(default_factory=dict)
    detected_at: float = field(default_factory=_now)
    qualified_at: Optional[float] = None
    approved_at: Optional[float] = None
    executed_at: Optional[float] = None
    ticket_key: Optional[str] = None
    execute_pending: bool = False
    history: List[Dict] = field(default_factory=list)

    def _append(self, status: str, note: str) -> None:
        self.history.append({"ts": _utc(_now()), "status": status, "note": note})

    def qualify(self, note: str = "passed institutional screen") -> None:
        self.qualified_at = _now()
        self.execute_pending = opportunity_gate_mode() == "confirm"
        self._transition(OpportunityStatus.QUALIFIED, note)

    def approve(self, note: str = "operator approved") -> None:
        self.approved_at = _now()
        # Only the operator-confirmation gate queues the pipeline to pick it up
        # on the next bar. Under gate=auto the governor's approval is immediate
        # (the pipeline executes in the same bar), so nothing stays pending.
        self.execute_pending = opportunity_gate_mode() == "confirm"
        self._transition(OpportunityStatus.APPROVED, note)

    def reject(self, note: str) -> None:
        self.execute_pending = False
        self._transition(OpportunityStatus.REJECTED, note)

    def expire(self, note: str = "stale; no longer actionable") -> None:
        self.execute_pending = False
        self._transition(OpportunityStatus.EXPIRED, note)

    def executed(self, ticket_key: str, note: str = "executed by pipeline") -> None:
        self.executed_at = _now()
        self.ticket_key = ticket_key
        self.execute_pending = False
        self._append("executed", note)

    def _transition(self, status: OpportunityStatus, note: str) -> None:
        self.status = status
        self._append(status.value, note)

    def as_dict(self) -> Dict:
        return {
            "opportunity_id": self.opportunity_id,
            "symbol": self.symbol,
            "direction": self.direction,
            "source": self.source,
            "session_key": self.session_key,
            "thesis_id": self.thesis_id,
            "candidate_id": self.candidate_id,
            "strategy_id": self.strategy_id,
            "strategy_stage": self.strategy_stage,
            "entry": self.entry,
            "stop_loss": self.stop_loss,
            "take_profit": self.take_profit,
            "size": self.size,
            "pre_discount_size": self.pre_discount_size,
            "risk_reward": self.risk_reward,
            "confidence": self.confidence,
            "priority": self.priority,
            "score": self.score,
            "status": self.status.value,
            "risk_ok": self.risk_ok,
            "risk_reason": self.risk_reason,
            "allocation_ok": self.allocation_ok,
            "allocation_reason": self.allocation_reason,
            "live_eligible": self.live_eligible,
            "live_eligibility_reason": self.live_eligibility_reason,
            "screen_reasons": self.screen_reasons,
            "evidence": self.evidence,
            "detected_at": _utc(self.detected_at),
            "qualified_at": _utc(self.qualified_at) if self.qualified_at else None,
            "approved_at": _utc(self.approved_at) if self.approved_at else None,
            "executed_at": _utc(self.executed_at) if self.executed_at else None,
            "ticket_key": self.ticket_key,
            "execute_pending": self.execute_pending,
            "history": self.history,
        }


@dataclass
class OpportunityBoard:
    """Durable, append-only board of opportunities (JSON file, atomic replace)."""

    path: Path = BOARD_PATH
    _lock: threading.RLock = field(default_factory=threading.RLock)
    _opportunities: Dict[str, Opportunity] = field(default_factory=dict)

    # The board is an operator observation window, not the audit trail (the
    # identity audit log and the decision ledger own that). Two properties
    # keep it cheap on a per-candle path:
    #   * bounded entries (a full rewrite stays small), and
    #   * debounced persistence (screened setups batch their write; operator
    #     decisions flush immediately because they are governed decisions).
    _BASE_ENTRIES = 1000
    _MAX_ENTRIES = 1000
    _DYNAMIC_MAX_ENTRIES = 10000
    _MAX_EPISODES = 1000
    _SAVE_DEBOUNCE_S = 2.0
    _episodes: Dict[str, Dict] = field(default_factory=dict)

    def _entry_limit(self) -> int:
        """Dynamic observation window for all-rejected scans.

        Start at 1000. When the board reaches a 1000-rejected batch, expand the
        window by another 1000, up to 10000. If any entry is non-rejected, the
        window returns to 1000 so qualified/approved/executed rows never inherit
        an oversized observation window.
        """
        total = len(self._opportunities)
        if total <= self._MAX_ENTRIES:
            return self._MAX_ENTRIES
        rejected = sum(
            1 for opp in self._opportunities.values()
            if opp.status == OpportunityStatus.REJECTED
        )
        if rejected != total:
            return self._MAX_ENTRIES
        completed_batches = max(1, (total + self._BASE_ENTRIES - 1)
                                // self._BASE_ENTRIES)
        return min(
            self._DYNAMIC_MAX_ENTRIES,
            completed_batches * self._BASE_ENTRIES,
        )

    def __post_init__(self) -> None:
        self._dirty = False
        self._last_saved = 0.0
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            for item in raw.get("opportunities", []):
                opp = self._from_dict(item)
                self._opportunities[opp.opportunity_id] = opp
            episodes = raw.get("episodes", {})
            if isinstance(episodes, dict):
                self._episodes = {
                    str(episode_id): dict(value)
                    for episode_id, value in episodes.items()
                    if isinstance(value, dict)
                    and value.get("episode_id") == episode_id
                }
            for opp in self._opportunities.values():
                episode = opp.evidence.get("episode")
                if not isinstance(episode, dict):
                    continue
                episode_id = episode.get("episode_id")
                if not isinstance(episode_id, str) or not episode_id:
                    continue
                current = self._episodes.get(episode_id)
                if current is None or int(episode.get("attempt_count", 0) or 0) > \
                        int(current.get("attempt_count", 0) or 0):
                    self._episodes[episode_id] = dict(episode)
            self._prune()
        except Exception as exc:  # never brick the engine on a bad board
            log.error(f"opportunity board unreadable ({self.path}): {exc}")

    def _prune(self) -> None:
        limit = self._entry_limit()
        if len(self._opportunities) <= limit:
            return
        # Keep the newest MAX entries. Ties on `detected_at` (coarse clocks make
        # several records share one stamp) must break by insertion order, not by
        # dict/hash order — a stable sort on the insertion-ordered list does
        # exactly that, so the last-added record is never the one dropped.
        newest_first = sorted(
            enumerate(self._opportunities.values()),
            key=lambda pair: (pair[1].detected_at, pair[0]),
            reverse=True)
        keep = {o.opportunity_id for _, o in newest_first[:limit]}
        self._opportunities = {
            k: v for k, v in self._opportunities.items() if k in keep}
        if len(self._episodes) > self._MAX_EPISODES:
            newest_first = sorted(
                self._episodes.items(),
                key=lambda pair: pair[1].get("updated_at", ""),
                reverse=True)
            self._episodes = dict(newest_first[:self._MAX_EPISODES])

    def _save(self) -> None:
        """Persist the board. A durable-write failure is a warning, never an
        exception: the trading path must not break on disk IO."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": 2,
                "updated_at": _utc(_now()),
                "opportunities": [o.as_dict() for o in self._opportunities.values()],
                "episodes": self._episodes,
            }
            fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(payload, fh, ensure_ascii=False, indent=2)
                os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
                os.replace(tmp, self.path)
            except Exception:
                if os.path.exists(tmp):
                    os.unlink(tmp)
                raise
            self._dirty = False
            self._last_saved = time.monotonic()
        except Exception as exc:  # noqa: BLE001
            log.warning(f"opportunity board save failed ({self.path}): {exc}")

    def flush(self) -> None:
        """Force a durable write (used when a governed decision touched it)."""
        with self._lock:
            if self._opportunities or self._dirty:
                self._save()

    def add(self, opp: Opportunity) -> None:
        """Record a screened setup. The write is debounced so a per-candle
        pipeline cannot turn the board into a hot path; the newest state is
        flushed on the next record once the window elapses."""
        with self._lock:
            episode = opp.evidence.get("episode")
            if isinstance(episode, dict):
                episode_id = episode.get("episode_id")
                if isinstance(episode_id, str) and episode_id:
                    current = self._episodes.get(episode_id)
                    if current is not None:
                        episode = {
                            **current,
                            "detected_at": episode.get("detected_at",
                                                       current.get("detected_at")),
                        }
                        if episode.get("last_outcome") == "governance_veto":
                            episode.update({
                                "last_outcome": "governance_veto",
                                "last_rejection_class": "governance",
                                "last_rejection_code": None,
                                "updated_at": _utc(_now()),
                            })
                    self._episodes[episode_id] = dict(episode)
                    opp.evidence["episode"] = dict(episode)
            self._opportunities[opp.opportunity_id] = opp
            self._prune()
            if time.monotonic() - self._last_saved >= self._SAVE_DEBOUNCE_S:
                self._save()
            else:
                self._dirty = True

    def record_episode_attempt(self, opp: Opportunity) -> None:
        """Persist the attempt count before the pipeline calls the executor."""
        with self._lock:
            episode = self._episode_for(opp)
            if episode is None:
                return
            episode["attempt_count"] = int(episode.get("attempt_count", 0) or 0) + 1
            episode["last_outcome"] = "attempted"
            episode["updated_at"] = _utc(_now())
            opp.evidence["episode"] = dict(episode)
            self._opportunities[opp.opportunity_id] = opp
            self._save()

    def record_episode_outcome(
        self,
        opp: Opportunity,
        outcome: str,
        rejection_class: Optional[str] = None,
        rejection_code: Optional[str] = None,
    ) -> None:
        """Attach the latest execution or governance outcome to its episode."""
        with self._lock:
            episode = self._episode_for(opp)
            if episode is None:
                return
            episode["last_outcome"] = outcome
            if rejection_class and rejection_class != RejectionClass.NONE.value:
                episode["last_rejection_class"] = rejection_class
                episode["last_rejection_code"] = rejection_code or None
            episode["updated_at"] = _utc(_now())
            opp.evidence["episode"] = dict(episode)
            self._opportunities[opp.opportunity_id] = opp

    def _episode_for(self, opp: Opportunity) -> Optional[Dict]:
        episode = opp.evidence.get("episode")
        if not isinstance(episode, dict):
            return None
        episode_id = episode.get("episode_id")
        if not isinstance(episode_id, str) or not episode_id:
            return None
        current = self._episodes.get(episode_id)
        if current is None:
            current = dict(episode)
            self._episodes[episode_id] = current
        return current

    def get(self, opportunity_id: str) -> Optional[Opportunity]:
        return self._opportunities.get(opportunity_id)

    def list(self, statuses: Optional[List[str]] = None,
             symbol: Optional[str] = None) -> List[Opportunity]:
        items = list(self._opportunities.values())
        if statuses:
            wanted = set(statuses)
            items = [o for o in items if o.status.value in wanted]
        if symbol:
            items = [o for o in items if o.symbol == symbol]
        items.sort(key=lambda o: o.detected_at, reverse=True)
        return items

    def update(self, opp: Opportunity) -> None:
        """Persist a status transition immediately: an operator decision or an
        execution outcome is governed state, never a debounced observation."""
        with self._lock:
            self._opportunities[opp.opportunity_id] = opp
            self._save()

    def expire_stale(self, max_age_seconds: float = 6 * 3600) -> int:
        now = _now()
        count = 0
        for opp in self.list(statuses=[OpportunityStatus.QUALIFIED.value,
                                       OpportunityStatus.SCAN.value,
                                       OpportunityStatus.APPROVED.value]):
            if now - opp.detected_at > max_age_seconds:
                opp.expire()
                self.update(opp)
                count += 1
        if count:
            log.info(f"opportunity board: expired {count} stale opportunity/ies")
        return count

    def ready_to_execute(self, symbol: Optional[str] = None) -> List[Opportunity]:
        """APPROVED opportunities awaiting pipeline execution (gate=confirm)."""
        return [
            o for o in self.list(statuses=[OpportunityStatus.APPROVED.value])
            if o.execute_pending and (symbol is None or o.symbol == symbol)
        ]

    @staticmethod
    def _from_dict(item: Dict) -> Opportunity:
        keys = {f.name for f in Opportunity.__dataclass_fields__.values()}
        kwargs = {k: v for k, v in item.items() if k in keys}
        kwargs["detected_at"] = _parse_ts(item.get("detected_at"))
        for name in ("qualified_at", "approved_at", "executed_at"):
            if kwargs.get(name):
                kwargs[name] = _parse_ts(item.get(name))
        kwargs["status"] = OpportunityStatus(kwargs.get("status", OpportunityStatus.SCAN.value))
        kwargs["history"] = item.get("history", [])
        return Opportunity(**kwargs)


def _parse_ts(value: Optional[str]) -> Optional[float]:
    if not value:
        return None
    try:
        # Stored stamps are UTC ("...Z"), so parse them as UTC (calendar.timegm),
        # never as local time — otherwise a reload on a non-UTC host shifts
        # detected/executed times (and expiry windows) by the UTC offset.
        return float(calendar.timegm(time.strptime(value, "%Y-%m-%dT%H:%M:%SZ")))
    except (ValueError, TypeError):
        return None


class OpportunityEngine:
    """Packages a governed RiskDecision into an evidenced Opportunity.

    The screen does not add authority: risk stays with the Risk Governor, the
    allocation evidence comes from the governor's own portfolio-allocation
    check, and live eligibility records the promotion stage already resolved
    by the pipeline. `screen()` therefore takes the decision produced by the
    governor *before* execution and turns it into a durable, operator-visible
    record. New vetoes are never invented here.

    The board is resolved from the module singleton at call time so operators,
    endpoints and tests can point the engine at any durable board instance.
    An account desk can also inject its own board once at construction.
    """

    def __init__(self, board: Optional[OpportunityBoard] = None) -> None:
        self._board = board

    def screen(self, candidate: TradeCandidate, decision: RiskDecision,
               *, source: str = "pipeline",
               live_eligible: bool = True,
               live_eligibility_reason: str = "live allowed by pipeline stage",
               setup_timeframe: str = "",
               setup_bar_time: Optional[float] = None,
               account_scope: str = "") -> Opportunity:
        board = self._board or opportunity_board
        risk_ok = decision.kind == RiskDecisionKind.APPROVED
        allocation_ok, allocation_reason = self._allocation_evidence(decision)
        if not risk_ok:
            live_eligible = False
            live_eligibility_reason = "not live-eligible while vetoed"

        reason = decision.reason if not risk_ok else "all checks passed"
        score = float(candidate.priority)
        reasons: List[str] = []
        if not allocation_ok:
            reasons.append(f"allocation: {allocation_reason}")
        if not risk_ok:
            reasons.append(f"risk: {reason}")
        if not live_eligible:
            reasons.append("live: not live-eligible")
        # A veto is a *governance* refusal, and it is recorded as such: the
        # class is what later learning can be conditioned on, so a risk
        # decision is never confused with a broker refusal.
        rejection_class = "" if risk_ok else RejectionClass.GOVERNANCE.value

        session_key = (
            f"{candidate.symbol}:{candidate.direction.value}:"
            f"{int(candidate.created_at)}"
        )
        bar_time = float(candidate.created_at if setup_bar_time is None
                         else setup_bar_time)
        timeframe = str(setup_timeframe or "unspecified").upper()
        identity = {
            "source": source,
            "strategy_id": candidate.strategy_id or None,
            "symbol": candidate.symbol.upper(),
            "direction": candidate.direction.value,
        }
        account_fingerprint = (hashlib.sha256(account_scope.encode("utf-8"))
                               .hexdigest()[:16] if account_scope else "")
        episode_key = json.dumps(
            [identity["source"], identity["strategy_id"] or "",
             identity["symbol"], identity["direction"], timeframe,
             int(bar_time), account_fingerprint],
            ensure_ascii=False, separators=(",", ":"))
        episode_id = "EP-" + hashlib.sha256(
            episode_key.encode("utf-8")).hexdigest()[:24].upper()
        episode = {
            "episode_id": episode_id,
            "identity": identity,
            "setup_window": {
                "mode": "per_bar",
                "timeframe": timeframe,
                "bar_time": bar_time,
            },
            "attempt_count": 0,
            "last_outcome": "governance_veto" if not risk_ok else "qualified",
            "last_rejection_class": (
                RejectionClass.GOVERNANCE.value if not risk_ok else None),
            "last_rejection_code": None,
            "detected_at": _utc(_now()),
            "updated_at": _utc(_now()),
        }
        evidence = {
            "source": source,
            "episode": episode,
            "risk_decision": decision.as_dict(),
            "portfolio_allocation_check": next(
                (c for c in decision.checks
                 if "allocation" in str(c.get("name", "")).lower()),
                {"name": "portfolio_allocation", "passed": True,
                 "detail": "no allocation check recorded"}),
            "candidate": candidate.as_dict(),
            "rejection_class": rejection_class,
            "stage": {
                "strategy_id": candidate.strategy_id,
                "strategy_stage": candidate.strategy_stage,
                "live_allowed": live_eligible,
                "note": live_eligibility_reason,
            },
            "screen": {
                "rubric": (
                    "score = candidate priority (0..100, portfolio-fit rubric). "
                    "Qualification authority: yes = risk governor APPROVED and "
                    "no fabricated fields; every number is a real recorded value."
                ),
            },
        }

        opp = Opportunity(
            opportunity_id="OPP-" + str(uuid.uuid4())[:12].upper(),
            symbol=candidate.symbol,
            direction=candidate.direction.value,
            source=source,
            session_key=session_key,
            thesis_id=candidate.thesis_id,
            candidate_id=candidate.candidate_id,
            strategy_id=candidate.strategy_id,
            strategy_stage=candidate.strategy_stage,
            entry=candidate.entry,
            stop_loss=candidate.stop_loss,
            take_profit=candidate.take_profit,
            size=candidate.size,
            pre_discount_size=getattr(candidate, "pre_discount_size", None),
            risk_reward=candidate.risk_reward,
            confidence=candidate.confidence,
            priority=candidate.priority,
            score=score,
            risk_ok=risk_ok,
            risk_reason=reason,
            allocation_ok=allocation_ok,
            allocation_reason=allocation_reason,
            live_eligible=live_eligible,
            live_eligibility_reason=live_eligibility_reason,
            screen_reasons=reasons,
            evidence=evidence,
        )
        if risk_ok:
            opp.qualify()
        else:
            opp.reject(reason)
        board.add(opp)
        log.info(f"Opportunity {opp.opportunity_id} {opp.symbol} {opp.direction} "
                 f"-> {opp.status.value} (risk_ok={risk_ok}, score={score})")
        return opp

    @staticmethod
    def _allocation_evidence(decision: RiskDecision):
        for check in decision.checks:
            if "allocation" in str(check.get("name", "")).lower():
                ok = bool(check.get("passed", True))
                detail = str(check.get("detail",
                                       check.get("reason", "within limits")))
                return ok, detail
        return True, "within portfolio allocation"


opportunity_board = OpportunityBoard()
opportunity_engine = OpportunityEngine()


def rebuild_candidate(opp: Opportunity) -> TradeCandidate:
    """Reconstitute a TradeCandidate from a stored Opportunity for a fresh
    execution-time Risk Governor check. Only fields the governor reads are set;
    this is an execution hand-off, not a re-entry through the Candidate Board."""
    candidate = TradeCandidate(
        candidate_id=opp.candidate_id or "OPP-" + opp.opportunity_id,
        thesis_id=opp.thesis_id,
        symbol=opp.symbol,
        direction=TradeDirection(opp.direction),
        entry=opp.entry,
        stop_loss=opp.stop_loss,
        take_profit=opp.take_profit or opp.entry,
        size=opp.size,
        risk_reward=opp.risk_reward,
        confidence=opp.confidence,
        priority=opp.priority,
        strategy_id=opp.strategy_id,
        strategy_stage=opp.strategy_stage,
    )
    # The exposure cap judges the pre-discount size: restore it so the
    # execution-time re-check sees the same size the screen-time check
    # did (None when the opportunity predates this field).
    candidate.pre_discount_size = getattr(opp, "pre_discount_size", None)
    return candidate
