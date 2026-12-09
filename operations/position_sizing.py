"""Fractional position slots + compounding sizing (step 9).

Integration-design §2/§3.2/§4/§5/§6, step 9 (2026-12-08): a position's
risk is split across fractional slots, and the size compounds on
equity -- with an automatic reduction above 5% trailing drawdown.

Two halves, one module, no live path:

* Fractional slots -- a position counts for the fraction of its
  entry volume it still holds. A position halved after TP2 counts
  0.5 slots, so it frees capacity while the operational cap (5
  slots, the same number as the old position count) still bounds
  the total. The governor's position-count check counts slots
  (``risk/governor.py``); this module only defines the weight.
  The weight is ``current / initial`` volume, clamped to (0, 1]:
  a position can never count more than one slot, and an unknown
  entry volume counts a full slot (fail-closed).

* Compounding sizing -- the size is computed from CURRENT equity
  (the growth ledger's equity_end, step 4), so profits reinvest
  and losses shrink the size. The risk per trade never exceeds
  the owner's 1% cap. The profile's 6% nominal cap (design §2,
  step 7) is COMPUTED and RECORDED on every decision -- its
  inputs (price, contract size) are required, missing inputs
  refuse -- but it is NOT enforced as a clamp or a refusal in
  this step, because the design never defines what "nominal"
  binds, and the only literal reading (position notional <= 6%
  of equity) refuses every adopted recommendation: the cleared
  FundedNext AUDUSD trade sizes 66.66 lots, about $4.38M
  notional, which a notional cap would clamp to 0.09 lots
  (risk $1.37 instead of $1,000). That is a governance fork,
  not a coding detail: see ``nominal_cap_exceeded`` and the
  build note. Above 5% trailing drawdown the risk halves
  automatically; above 7% it quarters; at 10% the account stops
  (the 2026-11-30 rule -- no sizing at all).
  The ladder is one definition, shared with the step-8 pre-trade
  check (``operations/manual_pretrade_check.py`` §6 validates
  against the ladder-adjusted target), so a recommendation the
  sizer would size at 0.5% is not refused by the check for being
  "below half the 1%".

Compounding is MEASURED-ONLY (sprint day 10, Dec 17): the default
mode is ``"measure"`` -- compute + record, do not apply. The live
engine path (``RiskGovernor.compute_volume``) is NOT switched to
compounded sizes in this step; mode ``"live"`` exists only so a
future governance decision can flip the same computation on, and
is recorded as such. No risk-% increase happens here, with or
without governance: the 1% cap is a hard refusal, not a dial.

Fail-closed everywhere: unknown equity/peak, an unmeasurable
drawdown, a missing SL distance / price / contract size, or any
input above the standing caps refuses with a named code -- never
a size on an assumption. Every sizing decision, sized or refused,
is a complete-by-construction record (step-8 pattern) written
through ``SizingDecisionRepository`` so the ledger and the step-8
check can verify it.

The module is pure: no database access at import, no trading
logic, no venue calls. Persistence is a lazy import inside
``record_sizing`` (step-8 pattern), and the growth-ledger read
for ``--from-ledger`` is a lazy import inside the CLI.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import sys
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Sequence, Tuple

from operations.account_profile import (
    DEFAULT_SIZING_BASE,
    OWNER_PER_TRADE_CAP_PCT,
    OWNER_TRAILING_CAP_PCT,
)
from risk.evaluation import trailing_drawdown_pct

__all__ = [
    "SizingReasonCode",
    "SizingDecision",
    "DD_HALF_PCT",
    "DD_QUARTER_PCT",
    "DD_STOP_PCT",
    "SIZING_MODES",
    "risk_multiplier",
    "ladder_multiplier",
    "slot_weight",
    "total_slots",
    "slot_breakdown",
    "compute_size",
    "build_sizing_record",
    "record_sizing",
    "main",
]

logger = logging.getLogger(__name__)

# -- The drawdown ladder (integration-design §3.2/§4, plan §3.2,
#    sprint §106, automation-balance fork f1) ----------------------
# The design states "halve" at both 5% and 7% trailing drawdown,
# and a full stop at 10%. The reconciliation implemented here --
# and recorded as the step-9 decision for the user -- is a ladder:
# below 5% the full 1% risk; 5-7% half; 7-10% a quarter; at 10%
# no sizing at all. The alternative reading (one halving at 5%
# only, 7% redundant) is recorded in the build note; it is not
# implemented, because the sprint states the 7% halving
# explicitly ("بلا انتظار قرار").
DD_HALF_PCT = 5.0
DD_QUARTER_PCT = 7.0
# The stop rung is the owner's trailing cap itself, never a second
# copy that can drift (step-7 single source of truth).
DD_STOP_PCT = OWNER_TRAILING_CAP_PCT  # 10.0

# The owner's per-trade cap (step 7, the standing rule): 1%.
RISK_PCT_CAP = OWNER_PER_TRADE_CAP_PCT
# The profile's nominal cap (step 7): 6% of equity in nominal size.
NOMINAL_CAP_PCT = float(DEFAULT_SIZING_BASE["nominal_cap_pct"])

# Sizing modes. "measure" is the default and the only mode this
# step uses: compute + record, do not apply. "live" records the
# same computation as applied; it is switched on only by a later
# governance decision, never by this module.
SIZING_MODES = ("measure", "live")

# Money epsilon: values within a cent agree.
MONEY_EPSILON = 0.01
# Slot weights are rounded to 4 decimals so float dust never
# makes 5 halved positions read as 2.5000000001 slots.
SLOT_DECIMALS = 4


class SizingReasonCode(str, Enum):
    """Named refusal codes for a sizing decision -- closed, no free
    text (the VetoReasonCode / PretradeReasonCode pattern). Any
    unknown value coerces to UNSPECIFIED; the free text stays in
    the reason message."""

    EQUITY_UNKNOWN = "equity_unknown"
    PEAK_UNKNOWN = "peak_unknown"
    DD_UNKNOWN = "dd_unknown"
    DD_STOP = "dd_stop"
    RISK_PER_LOT_UNKNOWN = "risk_per_lot_unknown"
    RISK_PCT_UNKNOWN = "risk_pct_unknown"
    PRICE_UNKNOWN = "price_unknown"
    CONTRACT_SIZE_UNKNOWN = "contract_size_unknown"
    RISK_PCT_ABOVE_CAP = "risk_pct_above_cap"
    NOMINAL_CAP_UNKNOWN = "nominal_cap_unknown"
    NOMINAL_CAP_ABOVE_PROFILE = "nominal_cap_above_profile"
    BELOW_MIN_LOT = "below_min_lot"
    UNSPECIFIED = "unspecified"

    @classmethod
    def coerce(cls, value: Any) -> "SizingReasonCode":
        try:
            return cls(str(value))
        except ValueError:
            return cls.UNSPECIFIED


@dataclass(frozen=True)
class SizingDecision:
    """One sizing decision: the size, the numbers it was made on,
    and the refusal codes when it was not made.

    ``ok`` False means lots is 0.0 and no size was produced -- a
    refusal, never a partial size. ``mode`` records whether the
    computation was a measurement ("measure") or an applied live
    size ("live"); the module itself never applies anything.
    ``nominal_cap_exceeded`` records that the risk-sized lots
    exceed the profile's 6% nominal cap read notionally -- the
    signal the governance decision on the cap needs. It is a
    flag, not a clamp: see the module docstring.
    ``trailing_dd_pct`` is a PERCENT (6.0 means 6%), the step-4
    ledger's unit -- not the fraction ``trailing_drawdown_pct``
    returns.
    """

    ok: bool
    lots: float
    risk_usd: float
    risk_multiplier: Optional[float]
    trailing_dd_pct: Optional[float]
    target_risk_usd: Optional[float]
    nominal_cap_lots: Optional[float]
    nominal_cap_exceeded: bool
    mode: str
    reasons: Tuple[SizingReasonCode, ...] = ()
    unknowns: Tuple[str, ...] = ()
    guard_values: Dict[str, Any] = field(default_factory=dict)
    sizing_id: str = ""
    decided_at: float = 0.0
    account_id: str = ""
    symbol: str = ""
    strategy_id: str = ""

    def codes(self) -> Tuple[str, ...]:
        return tuple(code.value for code in self.reasons)


def risk_multiplier(trailing_dd: Optional[float]) -> Optional[float]:
    """The drawdown ladder: a trailing-drawdown fraction (0.05 =
    5%) maps to the risk multiplier.

    None (unmeasurable) stays None -- the caller refuses, never
    assumes a rung. A drawdown at or above the stop rung maps to
    0.0: no sizing at all. The percentage is rounded to 6
    decimals before the boundary comparisons: 1 - 90000/100000
    computes as 0.09999999999999998, and a 10% drawdown must read
    as 10%, not as 9.999...% -- otherwise the account would size
    a quarter-risk trade exactly on its stop line.
    """
    if trailing_dd is None:
        return None
    dd_pct = round(trailing_dd * 100.0, 6)
    if dd_pct < DD_HALF_PCT:
        return 1.0
    if dd_pct < DD_QUARTER_PCT:
        return 0.5
    if dd_pct < DD_STOP_PCT:
        return 0.25
    return 0.0


def ladder_multiplier(
        equity: Optional[float],
        peak: Optional[float]) -> Optional[float]:
    """The ladder from the two numbers the loop actually has:
    current equity and the equity peak (growth ledger, step 4).

    None when either is unknown or not positive -- the caller
    refuses with the matching code, never sizes on an assumed
    peak. Shares ``trailing_drawdown_pct`` with the step-4 ledger
    and the step-8 check, so the three never disagree on what the
    drawdown is.
    """
    if equity is None or equity <= 0 or peak is None or peak <= 0:
        return None
    dd = trailing_drawdown_pct(peak, equity)
    return risk_multiplier(dd)


def slot_weight(position: Any) -> float:
    """One position's slot weight: current volume / entry volume.

    A full position counts 1.0 slots; a position halved after TP2
    counts 0.5; a quartered one 0.25. The weight never exceeds
    1.0 -- a scale-in above the entry volume still counts one
    slot, because the cap bounds the number of positions the
    engine must manage, not the dollars in them. An unknown entry
    volume (``initial_volume`` 0.0 -- a pre-step-9 position, or a
    first sight after a partial) counts a full slot: fail-closed.
    A zero-volume position counts 0.0 slots.
    """
    volume = float(getattr(position, "volume", 0.0) or 0.0)
    initial = float(getattr(position, "initial_volume", 0.0) or 0.0)
    if initial <= 0:
        return 1.0
    if volume <= 0:
        return 0.0
    weight = volume / initial
    if weight > 1.0:
        return 1.0
    return round(weight, SLOT_DECIMALS)


def total_slots(positions: Sequence[Any]) -> float:
    """The slots the open positions use, rounded so float dust
    never invents a slot."""
    return round(sum(slot_weight(p) for p in positions), SLOT_DECIMALS)


def slot_breakdown(positions: Sequence[Any]) -> List[Dict[str, Any]]:
    """Per-position slot weights, for the governor's check detail
    and the sizing record."""
    return [
        {
            "position_id": str(getattr(p, "position_id", "") or ""),
            "symbol": str(getattr(p, "symbol", "") or ""),
            "volume": float(getattr(p, "volume", 0.0) or 0.0),
            "initial_volume": float(
                getattr(p, "initial_volume", 0.0) or 0.0),
            "weight": slot_weight(p),
        }
        for p in positions
    ]


# ---------------------------------------------------------------------------
# Compounding sizing
# ---------------------------------------------------------------------------

def _opt_float(value: Any) -> Optional[float]:
    """A usable number, or None -- the same defensive read the
    step-8 check uses for its inputs."""
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:  # NaN is not a number the sizer can use
        return None
    return number


def compute_size(
        *, account_id: str, symbol: str, strategy_id: Optional[str] = None,
        equity: Optional[float] = None, peak: Optional[float] = None,
        sl_distance_usd_per_lot: Optional[float] = None,
        price: Optional[float] = None,
        contract_size: Optional[float] = None,
        volume_min: Optional[float] = 0.01,
        volume_max: Optional[float] = None,
        volume_step: Optional[float] = 0.01,
        risk_pct: Optional[float] = None,
        nominal_cap_pct: Optional[float] = None,
        mode: str = "measure",
        decided_at: Optional[float] = None,
        sizing_id: Optional[str] = None) -> SizingDecision:
    """Compute the compounded size for one trade.

    Formula (integration-design §2/§3.2, plan §3.2):

        dd              = 1 - equity / peak          (trailing DD)
        multiplier      = ladder(dd)                 (1.0 / 0.5 /
                                                      0.25 / 0.0)
        target_risk     = equity x risk% x multiplier
        raw_lots        = target_risk / sl_distance_usd_per_lot
        nominal_cap     = (nominal_cap% x equity)
                          / (price x contract_size)
        lots            = floor(min(raw_lots, volume_max)
                                / step) x step

    The size grows with equity (compounding) and shrinks with it;
    the risk never exceeds the owner's 1% cap, by construction,
    not by a later check. The nominal cap is computed and
    recorded on every decision (``nominal_cap_lots``,
    ``nominal_cap_exceeded``) but NOT enforced as a clamp or a
    refusal in this step -- the design never defines what
    "nominal" binds, and the notional reading would clamp every
    adopted recommendation (module docstring). The size is
    floored to the volume step, never rounded up: rounding up
    would risk more than the target. That differs deliberately from
    ``RiskGovernor._normalize_volume``, which floors UP to
    ``volume_min`` and can exceed the risk budget; a risk-sized
    size below ``volume_min`` refuses here (``below_min_lot``)
    instead of being pushed up into a size the risk does not
    allow.

    ``mode`` is "measure" (default: compute + record, do not
    apply) or "live". Any other mode is a programmer error and
    raises ValueError. A ``risk_pct`` above the owner's 1% cap,
    or a ``nominal_cap_pct`` above the profile's 6%, refuses
    with a named code -- the sizer never sizes above the standing
    caps, whatever the caller asks.
    """
    if mode not in SIZING_MODES:
        raise ValueError(
            f"unknown sizing mode {mode!r}; expected one of "
            f"{SIZING_MODES}")
    decided = decided_at if decided_at is not None else time.time()
    sid = sizing_id or str(uuid.uuid4())
    risk_pct_value = (RISK_PCT_CAP if risk_pct is None
                      else _opt_float(risk_pct))
    nominal_pct_value = (NOMINAL_CAP_PCT if nominal_cap_pct is None
                         else _opt_float(nominal_cap_pct))
    equity_value = _opt_float(equity)
    peak_value = _opt_float(peak)
    per_lot = _opt_float(sl_distance_usd_per_lot)
    price_value = _opt_float(price)
    contract_value = _opt_float(contract_size)
    step = _opt_float(volume_step)
    step_defaulted = False
    if step is None or step <= 0:
        # The governor's own default: MT5's standard minimum step.
        step = 0.01
        step_defaulted = True
    min_lots = _opt_float(volume_min)
    min_defaulted = False
    if min_lots is None or min_lots <= 0:
        min_lots = 0.01
        min_defaulted = True
    max_lots = _opt_float(volume_max)

    guards: Dict[str, Any] = {
        "account_id": str(account_id or ""),
        "symbol": str(symbol or ""),
        "strategy_id": str(strategy_id or ""),
        "equity": equity_value,
        "equity_peak": peak_value,
        "trailing_dd_pct": None,
        "risk_multiplier": None,
        "target_risk_usd": None,
        "nominal_cap_lots": None,
        "nominal_cap_exceeded": False,
        "sl_distance_usd_per_lot": per_lot,
        "price": price_value,
        "contract_size": contract_value,
        "volume_min": min_lots,
        "volume_max": max_lots,
        "volume_step": step,
        "volume_step_defaulted": step_defaulted,
        "volume_min_defaulted": min_defaulted,
        "risk_pct": risk_pct_value,
        "nominal_cap_pct": nominal_pct_value,
        "mode": mode,
    }

    def refused(reasons: List[SizingReasonCode],
                unknowns: Tuple[str, ...] = ()) -> SizingDecision:
        return SizingDecision(
            ok=False, lots=0.0, risk_usd=0.0,
            risk_multiplier=guards["risk_multiplier"],
            trailing_dd_pct=guards["trailing_dd_pct"],
            target_risk_usd=guards["target_risk_usd"],
            nominal_cap_lots=guards["nominal_cap_lots"],
            nominal_cap_exceeded=False,
            mode=mode, reasons=tuple(reasons), unknowns=unknowns,
            guard_values=dict(guards), sizing_id=sid,
            decided_at=decided, account_id=str(account_id or ""),
            symbol=str(symbol or ""),
            strategy_id=str(strategy_id or ""))

    # -- Fail-closed on the inputs -----------------------------------
    reasons: List[SizingReasonCode] = []
    if equity_value is None or equity_value <= 0:
        reasons.append(SizingReasonCode.EQUITY_UNKNOWN)
    if peak_value is None or peak_value <= 0:
        reasons.append(SizingReasonCode.PEAK_UNKNOWN)
    if per_lot is None or per_lot <= 0:
        reasons.append(SizingReasonCode.RISK_PER_LOT_UNKNOWN)
    if price_value is None or price_value <= 0:
        reasons.append(SizingReasonCode.PRICE_UNKNOWN)
    if contract_value is None or contract_value <= 0:
        reasons.append(SizingReasonCode.CONTRACT_SIZE_UNKNOWN)
    if risk_pct_value is None or risk_pct_value <= 0:
        reasons.append(SizingReasonCode.RISK_PCT_UNKNOWN)
    elif risk_pct_value > RISK_PCT_CAP + 1e-12:
        reasons.append(SizingReasonCode.RISK_PCT_ABOVE_CAP)
    if nominal_pct_value is None or nominal_pct_value <= 0:
        reasons.append(SizingReasonCode.NOMINAL_CAP_UNKNOWN)
    elif nominal_pct_value > NOMINAL_CAP_PCT + 1e-12:
        reasons.append(SizingReasonCode.NOMINAL_CAP_ABOVE_PROFILE)
    if reasons:
        return refused(reasons)

    # -- The ladder ---------------------------------------------------
    dd_raw = trailing_drawdown_pct(peak_value, equity_value)
    multiplier = risk_multiplier(dd_raw)
    # Stored as a PERCENT, like the step-4 ledger and the step-8
    # check's guard (6.0 means 6%, not 0.06). Rounded to 4
    # decimals so the recorded drawdown and the rung it maps to
    # agree: 1 - 90000/100000 computes as 0.09999999999999998,
    # which must read as 10%, not 9.999...%.
    dd = round(dd_raw * 100.0, 4) if dd_raw is not None else None
    guards["trailing_dd_pct"] = dd
    guards["risk_multiplier"] = multiplier
    if multiplier is None:
        return refused([SizingReasonCode.DD_UNKNOWN],
                       unknowns=("trailing_dd_pct",))
    if multiplier == 0.0:
        # At or above the 10% trailing line the account stops
        # (2026-11-30 rule): no size at all, not a smaller one.
        return refused([SizingReasonCode.DD_STOP])

    # -- The size ------------------------------------------------------
    target = equity_value * (risk_pct_value / 100.0) * multiplier
    guards["target_risk_usd"] = round(target, 2)
    nominal_cap_lots = (
        (nominal_pct_value / 100.0 * equity_value)
        / (price_value * contract_value))
    guards["nominal_cap_lots"] = round(nominal_cap_lots, 4)
    raw_lots = target / per_lot
    # The nominal cap is recorded, not enforced (module
    # docstring): a notional reading would clamp every adopted
    # recommendation, so the flag -- not a clamp -- is the
    # measurement the governance decision needs.
    guards["nominal_cap_exceeded"] = raw_lots > nominal_cap_lots
    lots = raw_lots
    if max_lots is not None and lots > max_lots:
        lots = max_lots
    # Floor to the volume step, never up: rounding up would risk
    # more than the target.
    steps = math.floor(lots / step + 1e-9)
    lots = round(steps * step, SLOT_DECIMALS)
    if lots < min_lots:
        # Deliberately not pushed up to volume_min (the
        # governor's _normalize_volume does push up, and can
        # exceed the risk budget): a risk-sized size below the
        # minimum is no trade at this risk.
        return refused([SizingReasonCode.BELOW_MIN_LOT])
    risk_usd = round(lots * per_lot, 2)
    return SizingDecision(
        ok=True, lots=lots, risk_usd=risk_usd,
        risk_multiplier=multiplier, trailing_dd_pct=dd,
        target_risk_usd=round(target, 2),
        nominal_cap_lots=round(nominal_cap_lots, 4),
        nominal_cap_exceeded=guards["nominal_cap_exceeded"],
        mode=mode, reasons=(), unknowns=(),
        guard_values=dict(guards), sizing_id=sid,
        decided_at=decided, account_id=str(account_id or ""),
        symbol=str(symbol or ""),
        strategy_id=str(strategy_id or ""))


# ---------------------------------------------------------------------------
# The record, persisted (step-8 pattern)
# ---------------------------------------------------------------------------

def build_sizing_record(
        decision: SizingDecision, *, day: Optional[str] = None) -> Dict[str, Any]:
    """The sizing decision as a complete-by-construction record
    (the ``build_check_record`` pattern): no field is left for a
    later caller, and no value the sizer knew is left NULL. A
    re-size is a second event with a new ``sizing_id``, never an
    overwrite of the first row.

    ``day`` is the UTC date the decision belongs to (the growth
    ledger's day); it defaults to the UTC date of ``decided_at``.
    """
    record_day = day
    if record_day is None:
        record_day = datetime.fromtimestamp(
            decision.decided_at, tz=timezone.utc).strftime("%Y-%m-%d")
    return {
        "sizing_id": decision.sizing_id,
        "account_id": decision.account_id,
        "day": record_day,
        "symbol": decision.symbol,
        "strategy_id": decision.strategy_id,
        "mode": decision.mode,
        "verdict": "sized" if decision.ok else "refused",
        "lots": decision.lots,
        "risk_usd": decision.risk_usd,
        "risk_multiplier": decision.risk_multiplier,
        "trailing_dd_pct": decision.trailing_dd_pct,
        "target_risk_usd": decision.target_risk_usd,
        "nominal_cap_lots": decision.nominal_cap_lots,
        "nominal_cap_exceeded": decision.nominal_cap_exceeded,
        "equity": decision.guard_values.get("equity"),
        "equity_peak": decision.guard_values.get("equity_peak"),
        "sl_distance_usd_per_lot": decision.guard_values.get(
            "sl_distance_usd_per_lot"),
        "price": decision.guard_values.get("price"),
        "contract_size": decision.guard_values.get("contract_size"),
        "reason_codes": list(decision.codes()),
        "reasons": [code.value for code in decision.reasons],
        "guard_values": dict(decision.guard_values),
        "unknowns": list(decision.unknowns),
        "decided_at": decision.decided_at,
        "source": "position_sizing",
    }


def record_sizing(
        row: Dict[str, Any], *, session: Optional[Any] = None) -> bool:
    """Persist one sizing record through SizingDecisionRepository.
    Fail-closed like the step-4 ledger and the step-8 check: a
    persistence failure is logged and reported as False, never
    raised into the caller's path -- the decision was already
    computed and printed."""
    try:
        from persistence.repositories import SizingDecisionRepository

        SizingDecisionRepository(session).save_sizing(row)
        return True
    except Exception:  # noqa: BLE001 -- persistence must not kill
        # a sizing decision; the failure is the finding, not a crash.
        logger.exception(
            "position_sizing: failed to persist sizing record")
        return False


# ---------------------------------------------------------------------------
# CLI: the user (or the Dec-17 measurement) sizes one trade
# ---------------------------------------------------------------------------

def _ledger_equity_peak(
        account_id: str, day: str) -> Tuple[Optional[float], Optional[float]]:
    """Equity + peak for one account on one UTC day, from the
    growth ledger (step 4). A missing row returns (None, None) --
    the sizer refuses, never sizes on an assumed equity. The
    import is lazy so importing this module never pulls the
    persistence layer."""
    from persistence.repositories import GrowthLedgerRepository

    row = GrowthLedgerRepository().get_day(account_id, day)
    if row is None:
        return None, None
    return (
        _opt_float(row.get("equity_end")),
        _opt_float(row.get("equity_peak")))


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Step-9 sizing: fractional slots + compounding "
                    "size, measured-only by default.")
    parser.add_argument("--account-id", required=True)
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--strategy-id", default="")
    parser.add_argument("--equity", type=float, default=None,
                        help="current equity (the compounding base)")
    parser.add_argument("--peak", type=float, default=None,
                        help="equity peak (trailing-drawdown base)")
    parser.add_argument("--from-ledger", action="store_true",
                        help="read equity/peak from the growth ledger "
                             "instead of --equity/--peak")
    parser.add_argument("--day", default=None,
                        help="UTC day YYYY-MM-DD for --from-ledger "
                             "(default: today)")
    parser.add_argument("--sl-distance-usd-per-lot", type=float,
                        required=True,
                        help="dollars risked per lot (SL distance x "
                             "contract size)")
    parser.add_argument("--price", type=float, required=True,
                        help="current price (nominal-cap input)")
    parser.add_argument("--contract-size", type=float, required=True,
                        help="contract size (nominal-cap input)")
    parser.add_argument("--volume-min", type=float, default=0.01)
    parser.add_argument("--volume-max", type=float, default=None)
    parser.add_argument("--volume-step", type=float, default=0.01)
    parser.add_argument("--risk-pct", type=float, default=None,
                        help="risk per trade in percent (default 1.0; "
                             "above the 1%% owner cap refuses)")
    parser.add_argument("--nominal-cap-pct", type=float, default=None,
                        help="nominal cap in percent (default 6.0; "
                             "above the profile cap refuses)")
    parser.add_argument("--mode", default="measure",
                        choices=list(SIZING_MODES),
                        help="measure (default: compute + record, do "
                             "not apply) or live")
    parser.add_argument("--no-record", action="store_true",
                        help="do not persist the sizing record")
    parser.add_argument("--format", default="text",
                        choices=("text", "json"))
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Exit 0 when a size was produced, 2 when the sizer refused
    or the inputs were unusable -- the step-8 CLI's contract, so
    a bad size fails loudly instead of sizing on an assumption."""
    args = _parse_args(argv)
    equity = args.equity
    peak = args.peak
    if args.from_ledger:
        day = args.day or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        equity, peak = _ledger_equity_peak(args.account_id, day)
        if equity is None and peak is None:
            print(
                f"no growth-ledger row for account {args.account_id} "
                f"on {day}; cannot size without equity/peak",
                file=sys.stderr)
            return 2
    decision = compute_size(
        account_id=args.account_id, symbol=args.symbol,
        strategy_id=args.strategy_id or None,
        equity=equity, peak=peak,
        sl_distance_usd_per_lot=args.sl_distance_usd_per_lot,
        price=args.price, contract_size=args.contract_size,
        volume_min=args.volume_min, volume_max=args.volume_max,
        volume_step=args.volume_step, risk_pct=args.risk_pct,
        nominal_cap_pct=args.nominal_cap_pct, mode=args.mode)
    recorded = None
    if not args.no_record:
        recorded = record_sizing(build_sizing_record(decision))
    if args.format == "json":
        payload = build_sizing_record(decision)
        payload["recorded"] = recorded
        print(json.dumps(payload, indent=2, default=str))
    else:
        if decision.ok:
            print(
                f"SIZED {decision.lots:g} lots "
                f"(risk ${decision.risk_usd:.2f} of "
                f"${decision.target_risk_usd:.2f} target; "
                f"multiplier {decision.risk_multiplier}; "
                f"trailing DD "
                f"{decision.trailing_dd_pct:.2f}%; mode "
                f"{decision.mode})")
            if decision.nominal_cap_exceeded:
                print(
                    "  note: risk-sized lots exceed the 6% nominal "
                    f"cap ({decision.nominal_cap_lots:g} lots max, "
                    "read notionally) -- recorded, not enforced; "
                    "see the step-9 build note")
        else:
            print(
                "REFUSED: " + ", ".join(decision.codes()))
        if recorded is False:
            print("  WARNING: sizing record was NOT persisted",
                  file=sys.stderr)
    return 0 if decision.ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
