"""Complete veto/refusal rows: one writer, no silent refusals.

Every refusal in the engine/governance stack -- a governor veto, a
school-board block, an executor abstention, a worker/transport failure,
a live-consent refusal, a broker refusal -- writes one row through
`record_refusal` here. The row is COMPLETE by construction: timestamp,
account, symbol, strategy id + version, signal (thesis) id, proposed
size, a reason CODE from the closed `VetoReasonCode` enum (never free
text), the guard values at decision time, and the decision ("refused"
for post-approval refusals, "vetoed" for governor vetoes).

A field whose value does not exist at decision time is an explicit
``None`` (a school-board block has no candidate, so no strategy or
size), never a fabricated value and never a silent omission. The
reason text and `guard_values` carry the human-readable detail the
code alone cannot.

Recording only: this module never changes a decision, a threshold, or
a cap. Storage failure is fail-closed at the writer in
`core.state.CanonicalState.record_veto` (log.error + `risk.veto_persist_failed`
event + a counter); the row stays in memory either way.
"""
from __future__ import annotations

import time
import uuid
from enum import Enum
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------------
# Reason codes (closed enum; unknown values coerce to UNSPECIFIED)
# ---------------------------------------------------------------------------


class VetoReasonCode(str, Enum):
    """Every reason a candidate can be refused, as a code.

    Governor check names first (the 13 checks in `risk.governor` plus
    the evaluation halt), then executor/adapter/school codes, then the
    venue codes from `core.rejection.VenueReason`. A code the enum does
    not know maps to UNSPECIFIED -- the free text stays in `reason`.
    """

    # Governor checks (risk/governor.py)
    STOP_LOSS = "stop_loss"
    SL_DISTANCE = "sl_distance"
    POSITION_COUNT = "position_count"
    ONE_POSITION = "one_position"
    DAILY_LOSS = "daily_loss"
    DRAWDOWN = "drawdown"
    SYMBOL_EXPOSURE = "symbol_exposure"
    SIZE = "size"
    PRICE_QUALITY = "price_quality"
    # Feed preconditions (integration-design build step 2): run first
    # in veto_reason; wired into the writer at the step-1/step-2
    # merge so their rows carry the real code, not "unspecified".
    FEED_HEALTH = "feed_health"
    VENUE_CLOUD_DIVERGENCE = "venue_cloud_divergence"
    STRATEGY_GATE = "strategy_gate"
    # Governance blocklist gate (risk/governor.py `_check_strategy_block`):
    # a strategy stopped by a recorded governance decision.
    STRATEGY_BLOCKED = "strategy_blocked"
    PORTFOLIO_ALLOCATION = "portfolio_allocation"
    CHALLENGE_POLICY = "challenge_policy"
    TOTAL_RISK_CAP = "total_risk_cap"
    EVALUATION_HALT = "evaluation_halt"
    # Executor / adapter refusals (execution/mt5_adapter.py)
    NOT_APPROVED = "not_approved"
    LOCAL_HARD_GATE = "local_hard_gate"
    NO_LIVE_STRATEGY_LINKAGE = "no_live_strategy_linkage"
    NOT_CONNECTED = "not_connected"
    UNKNOWN_SYMBOL = "unknown_symbol"
    NO_TICK = "no_tick"
    MT5_LIVE_CONSENT_OFF = "mt5_live_consent_off"
    ACCOUNT_LIVE_AUTHORIZATION_UNAVAILABLE = "account_live_authorization_unavailable"
    ACCOUNT_LIVE_AUTHORIZATION_REQUIRED = "account_live_authorization_required"
    WORKER_LOOKUP_FAILED = "worker_lookup_failed"
    WORKER_MISSING = "worker_missing"
    TERMINAL_UNREACHABLE = "terminal_unreachable"
    WORKER_UNREACHABLE = "worker_unreachable"
    WORKER_INCONSISTENT_REPLY = "worker_inconsistent_reply"
    # Pipeline refusals (core/pipeline.py)
    GOVERNOR_ERROR = "governor_error"
    SCHOOL_BLOCKED = "school_blocked"
    SCHOOL_COST_GATE = "school_cost_gate"
    SCHOOL_LIVE_NOT_ALLOWED = "school_live_not_allowed"
    # Venue refusals (core/rejection.VenueReason)
    VENUE_UNKNOWN = "unknown"
    INVALID_STOPS = "invalid_stops"
    INVALID_PRICE = "invalid_price"
    MARKET_CLOSED = "market_closed"
    INSUFFICIENT_FUNDS = "insufficient_funds"
    TRADE_DISABLED = "trade_disabled"
    REQUOTE = "requote"
    INVALID_VOLUME = "invalid_volume"
    SYMBOL_NOT_SELECTED = "symbol_not_selected"
    NO_MONEY = "no_money"
    # Fallback: a code this enum does not know. The detail stays in
    # `reason` / `guard_values`; the code never carries free text.
    UNSPECIFIED = "unspecified"

    @classmethod
    def coerce(cls, value: Any) -> "VetoReasonCode":
        """Map any value onto a member; unknown/blank -> UNSPECIFIED."""
        raw = str(value or "").strip().lower()
        if not raw:
            return cls.UNSPECIFIED
        try:
            return cls(raw)
        except ValueError:
            return cls.UNSPECIFIED


# ---------------------------------------------------------------------------
# Row construction
# ---------------------------------------------------------------------------

#: The fields a complete row always carries. `None` is a real value here
#: (a field with no value at decision time), never a missing key.
COMPLETE_ROW_FIELDS = (
    "decision_id", "candidate_id", "kind", "reason", "reason_code",
    "checks", "recorded_at", "strategy_id", "strategy_stage",
    "account_id", "symbol", "thesis_id", "proposed_size", "guard_values",
)


def primary_reason_code(checks: List[Dict[str, Any]]) -> str:
    """The code of the first failed check, or "unspecified"."""
    for check in checks or []:
        if not check.get("passed", True):
            return VetoReasonCode.coerce(check.get("name")).value
    return VetoReasonCode.UNSPECIFIED.value


def guard_values_from_checks(checks: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The failed checks' detail dicts: the guard values at decision time.

    The check `detail` is where the governor already records spread vs
    limit, SL distance vs floor, exposure current/proposed/max, open vs
    max positions, daily PnL vs limit, and drawdown -- so the row carries
    the numbers the decision was made on, not a later re-derivation.
    """
    return {
        str(check.get("name") or "unknown"): check.get("detail")
        for check in (checks or [])
        if not check.get("passed", True)
    }


def build_veto_row(*, decision_id: Optional[str] = None,
                   candidate: Any = None,
                   kind: str = "vetoed",
                   reason: str = "",
                   reason_code: Any = "unspecified",
                   account_id: str = "",
                   symbol: Optional[str] = None,
                   strategy_id: Optional[str] = None,
                   strategy_stage: Optional[str] = None,
                   thesis_id: Optional[str] = None,
                   proposed_size: Optional[float] = None,
                   checks: Optional[List[Dict[str, Any]]] = None,
                   guard_values: Optional[Dict[str, Any]] = None,
                   recorded_at: Optional[float] = None) -> Dict[str, Any]:
    """Build one complete veto/refusal row. No field is ever left blank.

    Candidate fields default from `candidate` when not given explicitly;
    a value that does not exist at decision time stays an explicit
    ``None`` (or ``""`` for the account/symbol strings, which are
    indexed and read as "unattributed" downstream).
    """
    return {
        "decision_id": decision_id or str(uuid.uuid4()),
        "candidate_id": str(getattr(candidate, "candidate_id", "") or ""),
        "kind": kind,
        "reason": reason or "",
        "reason_code": VetoReasonCode.coerce(reason_code).value,
        "checks": list(checks or []),
        "recorded_at": float(recorded_at) if recorded_at is not None else time.time(),
        "strategy_id": (
            strategy_id if strategy_id is not None
            else (str(getattr(candidate, "strategy_id", "") or "") or None)),
        "strategy_stage": (
            strategy_stage if strategy_stage is not None
            else (str(getattr(candidate, "strategy_stage", "") or "") or None)),
        "account_id": str(account_id or ""),
        "symbol": (
            symbol if symbol is not None
            else str(getattr(candidate, "symbol", "") or "")),
        "thesis_id": (
            thesis_id if thesis_id is not None
            else (str(getattr(candidate, "thesis_id", "") or "") or None)),
        "proposed_size": (
            proposed_size if proposed_size is not None
            else getattr(candidate, "size", None)),
        "guard_values": dict(guard_values or {}),
    }


def record_refusal(state: Any, candidate: Any = None, *,
                   kind: str = "refused",
                   reason: str = "",
                   reason_code: Any = "unspecified",
                   decision_id: Optional[str] = None,
                   account_id: str = "",
                   symbol: Optional[str] = None,
                   strategy_id: Optional[str] = None,
                   strategy_stage: Optional[str] = None,
                   thesis_id: Optional[str] = None,
                   proposed_size: Optional[float] = None,
                   checks: Optional[List[Dict[str, Any]]] = None,
                   guard_values: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Write one complete refusal row through `state.record_veto`.

    The single funnel every refusal path calls. A fresh `decision_id`
    is minted when none is given, so an executor refusal never
    overwrites the governor's row for the same candidate
    (`RiskVetoRepository.save` merges by decision_id).
    """
    row = build_veto_row(
        decision_id=decision_id, candidate=candidate, kind=kind,
        reason=reason, reason_code=reason_code, account_id=account_id,
        symbol=symbol, strategy_id=strategy_id,
        strategy_stage=strategy_stage, thesis_id=thesis_id,
        proposed_size=proposed_size, checks=checks,
        guard_values=guard_values,
    )
    state.record_veto(row)
    return row
