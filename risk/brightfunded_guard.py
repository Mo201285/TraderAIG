"""BrightFunded Free $1K trailing-drawdown guard, shadow-first.

Provider rule (official BrightFunded Free $1K Challenge help article,
checked 2026-12-21): the trailing floor starts at $940, rises with the
highest equity reached -- floating profit included -- staying $60 below
that peak, and locks at $1,000 once equity reaches $1,060:

    floor = min(1000, peak_equity - 60)

The provider daily loss limit ($30) is a separate rule.

Mohamed's internal limits are deliberately much tighter than the
provider's: $20 total drawdown from peak, $10 daily loss, one position,
$5 risk preferred and $10 maximum per trade, and a halt well before the
provider floor. This module is pure and shadow-only: it returns
``would_block`` with ``allowed=True`` and ``live_effect: none``. It never
closes, reduces, or opens anything, and it grants no automation: the
BrightFunded account stays monitoring/recommendations/manual until
BrightFunded confirms TraderAIG automation in writing and governance
separately approves live enforcement.

State ownership: the caller owns persistence. ``peak_equity`` is
monotonic and must survive restarts and day rollovers -- a peak that
resets is not a trailing rule. The trading-day boundary is the
provider's; this module does not invent it, so the caller supplies an
explicit ``trading_day`` key and the day-start equity it observed.
Missing or stale equity fails closed by name in shadow measurement.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

ENTRY_ACTIONS = frozenset({"open", "increase", "entry"})
SAFE_ACTIONS = frozenset({"close", "reduce", "cancel", "modify_sl_tp"})
DEFAULT_EQUITY_MAX_AGE = timedelta(seconds=60)


@dataclass(frozen=True)
class BrightFundedGuardSettings:
    # Provider terms (Free $1K): do not widen locally.
    initial_equity: float = 1000.0
    provider_trailing_drawdown: float = 60.0
    provider_daily_loss: float = 30.0
    floor_lock: float = 1000.0
    profit_target: float = 1100.0
    # Mohamed's internal limits: tighter than the provider on purpose.
    internal_total_drawdown: float = 20.0
    internal_daily_loss: float = 10.0
    preferred_risk: float = 5.0
    max_risk: float = 10.0
    max_positions: int = 1
    # Halt new entries this far above the provider floor, and warn earlier.
    floor_halt_buffer: float = 10.0
    floor_warn_buffer: float = 25.0
    mode: str = "shadow"

    def validate(self) -> None:
        for name in ("initial_equity", "provider_trailing_drawdown",
                     "provider_daily_loss", "floor_lock", "profit_target",
                     "internal_total_drawdown", "internal_daily_loss",
                     "preferred_risk", "max_risk", "floor_halt_buffer",
                     "floor_warn_buffer"):
            v = getattr(self, name)
            if (not isinstance(v, (int, float)) or isinstance(v, bool)
                    or not math.isfinite(float(v)) or float(v) < 0):
                raise ValueError(f"brightfunded_guard.{name} must be a "
                                 "finite non-negative number")
        if self.internal_total_drawdown > self.provider_trailing_drawdown:
            raise ValueError("brightfunded_guard.internal_total_drawdown "
                             "must not exceed the provider trailing limit")
        if self.internal_daily_loss > self.provider_daily_loss:
            raise ValueError("brightfunded_guard.internal_daily_loss must "
                             "not exceed the provider daily limit")
        if self.preferred_risk > self.max_risk:
            raise ValueError("brightfunded_guard.preferred_risk must not "
                             "exceed max_risk")
        if self.floor_warn_buffer < self.floor_halt_buffer:
            raise ValueError("brightfunded_guard.floor_warn_buffer must be "
                             ">= floor_halt_buffer")
        if (not isinstance(self.max_positions, int)
                or isinstance(self.max_positions, bool)
                or self.max_positions < 1):
            raise ValueError("brightfunded_guard.max_positions must be "
                             "an int >= 1")
        if self.mode != "shadow":
            raise ValueError("brightfunded_guard.mode must be 'shadow' "
                             "until live enforcement is separately approved")

    def as_dict(self) -> Dict[str, Any]:
        return {name: getattr(self, name)
                for name in self.__dataclass_fields__}


def trailing_floor(peak_equity: float,
                   settings: Optional[BrightFundedGuardSettings] = None
                   ) -> float:
    """Provider floor for a peak: ``min(1000, peak - 60)`` by default."""
    cfg = settings or BrightFundedGuardSettings()
    peak = max(float(cfg.initial_equity), float(peak_equity))
    return min(float(cfg.floor_lock),
               peak - float(cfg.provider_trailing_drawdown))


@dataclass
class BrightFundedGuardState:
    """Caller-persisted guard state. Peak never falls; day fields roll."""

    peak_equity: Optional[float] = None
    trading_day: Optional[str] = None
    day_start_equity: Optional[float] = None
    day_low_equity: Optional[float] = None
    last_equity: Optional[float] = None
    last_observed_at: Optional[datetime] = None

    def observe(self, equity: float, *, trading_day: str,
                observed_at: datetime,
                settings: Optional[BrightFundedGuardSettings] = None
                ) -> "BrightFundedGuardState":
        """Fold one equity reading (floating P/L included) into the state.

        A new trading day resets only the daily basis; the peak and the
        floor it set carry across days and restarts.
        """
        cfg = settings or BrightFundedGuardSettings()
        eq = float(equity)
        if not math.isfinite(eq):
            raise ValueError("equity must be finite")
        floor_peak = float(cfg.initial_equity)
        self.peak_equity = max(floor_peak, eq,
                               float(self.peak_equity or floor_peak))
        if trading_day != self.trading_day:
            self.trading_day = trading_day
            self.day_start_equity = eq
            self.day_low_equity = eq
        else:
            if self.day_start_equity is None:
                self.day_start_equity = eq
            self.day_low_equity = min(
                eq, float(self.day_low_equity
                          if self.day_low_equity is not None else eq))
        self.last_equity = eq
        self.last_observed_at = _utc(observed_at)
        return self

    def as_dict(self) -> Dict[str, Any]:
        return {
            "peak_equity": self.peak_equity,
            "trading_day": self.trading_day,
            "day_start_equity": self.day_start_equity,
            "day_low_equity": self.day_low_equity,
            "last_equity": self.last_equity,
            "last_observed_at": (self.last_observed_at.isoformat()
                                 if self.last_observed_at else None),
        }

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]]
                  ) -> "BrightFundedGuardState":
        if not data:
            return cls()
        observed = data.get("last_observed_at")
        return cls(
            peak_equity=data.get("peak_equity"),
            trading_day=data.get("trading_day"),
            day_start_equity=data.get("day_start_equity"),
            day_low_equity=data.get("day_low_equity"),
            last_equity=data.get("last_equity"),
            last_observed_at=(datetime.fromisoformat(observed)
                              if observed else None),
        )


@dataclass(frozen=True)
class BrightFundedGuardDecision:
    allowed: bool
    would_block: bool
    reasons: Tuple[str, ...] = ()
    warnings: Tuple[str, ...] = ()
    details: Dict[str, Any] = field(default_factory=dict)
    live_effect: str = "none"
    mode: str = "shadow"

    def as_dict(self) -> Dict[str, Any]:
        return {"allowed": self.allowed, "would_block": self.would_block,
                "reasons": list(self.reasons),
                "warnings": list(self.warnings), "details": self.details,
                "live_effect": self.live_effect, "mode": self.mode}


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def evaluate_brightfunded_guard(
    *, state: BrightFundedGuardState, equity: Optional[float],
    now: datetime, trading_day: Optional[str],
    action: str = "open", open_positions: int = 0,
    proposed_risk: Optional[float] = None,
    equity_observed_at: Optional[datetime] = None,
    settings: Optional[BrightFundedGuardSettings] = None,
    equity_max_age: timedelta = DEFAULT_EQUITY_MAX_AGE,
) -> BrightFundedGuardDecision:
    """Shadow-evaluate one proposed action against the trailing guard.

    Observing ``equity`` updates ``state`` (peak/day basis) before the
    decision, because floating profit moves the provider floor even
    before a trade closes. Safe actions are never blocked. The caller
    persists ``state`` after every evaluation.
    """
    cfg = settings or BrightFundedGuardSettings()
    cfg.validate()
    now_utc = _utc(now)
    act = (action or "").strip().lower()
    details: Dict[str, Any] = {"action": act, "settings": cfg.as_dict()}

    blind = None
    if equity is None or not math.isfinite(float(equity)):
        blind = "brightfunded_equity_unavailable"
    elif not trading_day:
        blind = "brightfunded_trading_day_unknown"
    elif equity_observed_at is None:
        blind = "brightfunded_equity_timestamp_missing"
    elif now_utc - _utc(equity_observed_at) > equity_max_age:
        blind = "brightfunded_equity_stale"

    if blind is None:
        state.observe(float(equity), trading_day=str(trading_day),
                      observed_at=equity_observed_at, settings=cfg)

    peak = state.peak_equity
    floor = trailing_floor(peak, cfg) if peak is not None else None
    eq = float(equity) if equity is not None else None
    peak_drawdown = (max(0.0, float(peak) - eq)
                     if peak is not None and eq is not None else None)
    daily_loss = None
    if state.day_start_equity is not None and state.day_low_equity is not None:
        daily_loss = max(0.0, float(state.day_start_equity)
                         - float(state.day_low_equity))
    distance_to_floor = (eq - floor
                         if eq is not None and floor is not None else None)
    details.update({
        "equity": eq, "peak_equity": peak, "trailing_floor": floor,
        "floor_locked": bool(floor is not None
                             and floor >= float(cfg.floor_lock)),
        "distance_to_floor": distance_to_floor,
        "peak_drawdown": peak_drawdown,
        "internal_total_remaining": (
            max(0.0, float(cfg.internal_total_drawdown) - peak_drawdown)
            if peak_drawdown is not None else None),
        "daily_loss": daily_loss,
        "internal_daily_remaining": (
            max(0.0, float(cfg.internal_daily_loss) - daily_loss)
            if daily_loss is not None else None),
        "open_positions": open_positions,
        "proposed_risk": proposed_risk,
        "state": state.as_dict(),
    })

    if act in SAFE_ACTIONS:
        return BrightFundedGuardDecision(True, False, (), (), details)
    if act not in ENTRY_ACTIONS:
        return BrightFundedGuardDecision(
            True, True, ("unknown_action_fail_closed",), (), details)
    if blind is not None:
        return BrightFundedGuardDecision(True, True, (blind,), (), details)
    if peak is None or floor is None or daily_loss is None:
        return BrightFundedGuardDecision(
            True, True, ("brightfunded_state_incomplete",), (), details)

    reasons = []
    warnings = []
    if eq <= floor:
        reasons.append("brightfunded_trailing_floor_breached")
    elif distance_to_floor <= float(cfg.floor_halt_buffer):
        reasons.append("brightfunded_near_trailing_floor")
    elif distance_to_floor <= float(cfg.floor_warn_buffer):
        warnings.append("brightfunded_approaching_trailing_floor")
    if peak_drawdown >= float(cfg.internal_total_drawdown):
        reasons.append("brightfunded_internal_total_drawdown_halt")
    if daily_loss >= float(cfg.internal_daily_loss):
        reasons.append("brightfunded_internal_daily_loss_halt")
    if open_positions >= int(cfg.max_positions):
        reasons.append("brightfunded_one_position_limit")

    if proposed_risk is None or not math.isfinite(float(proposed_risk)) \
            or float(proposed_risk) <= 0:
        reasons.append("brightfunded_proposed_risk_unknown")
    else:
        risk = float(proposed_risk)
        if risk > float(cfg.max_risk):
            reasons.append("brightfunded_risk_above_max")
        elif risk > float(cfg.preferred_risk):
            warnings.append("brightfunded_risk_above_preferred")
        # A stop-out must not itself spend the whole remaining budget:
        # projected drawdown reaching a halt line blocks the entry.
        if peak_drawdown + risk >= float(cfg.internal_total_drawdown):
            reasons.append("brightfunded_risk_exceeds_total_budget")
        if daily_loss + risk >= float(cfg.internal_daily_loss):
            reasons.append("brightfunded_risk_exceeds_daily_budget")
        if eq - risk <= floor + float(cfg.floor_halt_buffer):
            reasons.append("brightfunded_risk_too_close_to_floor")

    # Shadow: allowed stays True; would_block is the measurement.
    return BrightFundedGuardDecision(
        True, bool(reasons), tuple(reasons), tuple(warnings), details)
