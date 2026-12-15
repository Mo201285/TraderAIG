"""CEX fee cost model: fees as a design constraint from birth.

The 2026-12-13 fee-inclusive retest verdict: the five cleared CEX
strategies carry median stops of 0.08-0.14% of price against a
0.20% round-trip taker fee -- 1.4-2.5R of cost per trade against
0.017-0.095R of gross edge. They were born and cleared fee-free
and died at the first honest accounting. The wider-stop design
(``files/cex-wider-stop-research/design.md``, adopted 2026-12-13)
therefore puts the cost inside generation itself:

* ``fee_r`` is charged per trade, from that trade's own stop
  distance and entry price -- never a flat per-asset ``cost_r``,
  whose median understates the mean fee actually paid;
* a variant whose median stop is below
  ``MIN_MEDIAN_STOP_PCT`` is rejected by name
  (``stop_too_narrow_for_fees``) before validation gates run;
* every new CEX registry entry carries the fee assumption it was
  evaluated under (mode, rate, measurement date), so a net number
  is never read later without its context.

Fee rates are the live-measured OKX spot rates (signed fee read
2026-12-12, proven positive in the running backend 2026-12-13):
taker 0.10%/side is the gate default, maker 0.08%/side is a
sensitivity only -- who passes taker passes maker, not the
reverse. Changing a rate or the geometry threshold is a
governance decision, not a tuning knob.
"""

from __future__ import annotations

import statistics
from typing import Dict, Optional, Sequence

#: OKX spot fee per side, measured live (see module docstring).
CEX_TAKER_FEE_RATE = 0.0010
CEX_MAKER_FEE_RATE = 0.0008
FEE_RATES = {
    "taker": CEX_TAKER_FEE_RATE,
    "maker": CEX_MAKER_FEE_RATE,
}
DEFAULT_FEE_MODE = "taker"
FEE_MEASURED_ON = "2026-12-12"

#: Geometry gate: median stop below 0.75% of price costs more
#: than ~0.27R per trade at taker rates -- dead arithmetically
#: before any edge question is asked (design section 1.4).
MIN_MEDIAN_STOP_PCT = 0.0075
STOP_TOO_NARROW_REASON = "stop_too_narrow_for_fees"

#: CEX generation frames (design fork 1: M15+H1 together). No
#: CEX frame below M15 is generated after 2026-12-13.
CEX_TIMEFRAMES = ("M15", "H1")

#: Per-signal geometry floor (design section 1.4): a signal whose
#: structural stop is below 0.75% of price is rejected by name
#: before any evaluation -- at taker rates its fee alone exceeds
#: ~0.27R, so no measured gross edge in this system can carry it.
#: Same value as the median gate, applied per signal at birth
#: rather than to the variant median after the fact.
MIN_SIGNAL_STOP_PCT = MIN_MEDIAN_STOP_PCT

#: Target floor (design section 1.4): a near target with a wide
#: stop destroys EV whatever the hit rate, so CEX generation
#: never accepts a target below 1.5R.
MIN_TARGET_RR = 1.5
TARGET_RR_TOO_LOW_REASON = "target_rr_too_low_for_fees"


def fee_rate_for(mode: str = DEFAULT_FEE_MODE) -> float:
    """Per-side fee rate for ``mode``; unknown modes refuse."""
    key = str(mode or "").strip().lower()
    if key not in FEE_RATES:
        raise ValueError(
            "unknown fee mode %r; expected one of %s"
            % (mode, ", ".join(sorted(FEE_RATES))))
    return FEE_RATES[key]


def fee_r(entry_price: float, sl_dist: float,
          fee_rate: float = CEX_TAKER_FEE_RATE) -> float:
    """Round-trip fee cost of one trade, in R.

    ``fee_R = (2 * fee_rate) / (sl_dist / entry_price)`` -- the
    governing equation (design section 1.1). Position size and
    leverage do not enter. Fail-closed on a non-positive entry
    or stop: a trade whose geometry cannot be priced must never
    be costed as free.
    """
    entry = float(entry_price)
    dist = float(sl_dist)
    rate = float(fee_rate)
    if entry <= 0 or dist <= 0:
        raise ValueError(
            "fee_r needs positive entry_price and sl_dist, got "
            "entry=%r sl_dist=%r" % (entry_price, sl_dist))
    if rate < 0:
        raise ValueError("fee_rate must be non-negative, got %r"
                         % (fee_rate,))
    return (2.0 * rate) / (dist / entry)


def median_stop_pct(observations: Sequence) -> Optional[float]:
    """Median stop distance as a fraction of entry price.

    Reads ``sl_dist``/``entry_price`` off each observation;
    rows without usable geometry are skipped, and a set with no
    usable row returns ``None`` (unknown, never guessed).
    """
    pcts = []
    for obs in observations:
        entry = float(getattr(obs, "entry_price", 0.0) or 0.0)
        dist = float(getattr(obs, "sl_dist", 0.0) or 0.0)
        if entry > 0 and dist > 0:
            pcts.append(dist / entry)
    if not pcts:
        return None
    return statistics.median(pcts)


def geometry_gate(observations: Sequence,
                  min_median_stop_pct: float = MIN_MEDIAN_STOP_PCT
                  ) -> Dict:
    """Named geometry verdict for one variant's trades.

    Passes only when the median stop is known and at or above
    the threshold. No usable geometry fails closed under the
    same named reason: an unmeasurable stop is not a wide one.
    """
    median = median_stop_pct(observations)
    passed = median is not None and median >= min_median_stop_pct
    return {
        "passed": passed,
        "reason": None if passed else STOP_TOO_NARROW_REASON,
        "median_stop_pct": (None if median is None
                            else round(median, 6)),
        "min_median_stop_pct": min_median_stop_pct,
        "samples": len(observations),
    }


def required_stop_pct(max_fee_r: float,
                      fee_rate: float = CEX_TAKER_FEE_RATE) -> float:
    """Stop distance (fraction of price) capping fee cost.

    Inverse of ``fee_r`` (design section 1.2): a 0.20R fee ceiling
    at taker rates needs a stop of at least 1.00% of price; a
    0.10R ceiling needs 2.00%. Fail-closed on a non-positive
    ceiling or a negative rate.
    """
    ceiling = float(max_fee_r)
    rate = float(fee_rate)
    if ceiling <= 0:
        raise ValueError(
            "max_fee_r must be positive, got %r" % (max_fee_r,))
    if rate < 0:
        raise ValueError("fee_rate must be non-negative, got %r"
                         % (fee_rate,))
    return (2.0 * rate) / ceiling


def signal_geometry_gate(entry_price: float, sl_dist: float,
                         tp_dist: Optional[float] = None,
                         min_stop_pct: float = MIN_SIGNAL_STOP_PCT,
                         min_target_rr: float = MIN_TARGET_RR) -> Dict:
    """Named per-signal geometry verdict (design section 1.4).

    Passes only when the stop is at least ``min_stop_pct`` of the
    entry price and, when a target distance is given, the target
    is at least ``min_target_rr`` times the stop. Unpriceable
    geometry fails closed under the stop reason: a signal whose
    stop cannot be measured is not a wide-stop signal.
    """
    entry = float(entry_price or 0.0)
    dist = float(sl_dist or 0.0)
    stop_pct = (dist / entry) if entry > 0 and dist > 0 else None
    target_rr = None
    if tp_dist is not None and dist > 0:
        target_rr = float(tp_dist) / dist
    if stop_pct is None or stop_pct < min_stop_pct:
        reason = STOP_TOO_NARROW_REASON
    elif target_rr is not None and target_rr < min_target_rr:
        reason = TARGET_RR_TOO_LOW_REASON
    else:
        reason = None
    return {
        "passed": reason is None,
        "reason": reason,
        "stop_pct": (None if stop_pct is None
                     else round(stop_pct, 6)),
        "min_stop_pct": min_stop_pct,
        "target_rr": (None if target_rr is None
                      else round(target_rr, 4)),
        "min_target_rr": min_target_rr,
        "fee_r_taker": (None if stop_pct is None else round(
            fee_r(entry, dist, CEX_TAKER_FEE_RATE), 6)),
    }


def cost_tag(mode: str = DEFAULT_FEE_MODE) -> Dict:
    """The fee assumption a CEX entry was evaluated under.

    Stored on the registry entry (and named in its history) so
    the net numbers it carries keep their context forever.
    """
    rate = fee_rate_for(mode)
    return {
        "venue": "cex",
        "model": "per_trade_fee_r",
        "fee_mode": str(mode).strip().lower(),
        "fee_rate": rate,
        "round_trip_fee_rate": round(2.0 * rate, 6),
        "measured_on": FEE_MEASURED_ON,
        "min_median_stop_pct": MIN_MEDIAN_STOP_PCT,
        "min_signal_stop_pct": MIN_SIGNAL_STOP_PCT,
        "min_target_rr": MIN_TARGET_RR,
    }


def cost_history_line(tag: Dict) -> str:
    """One-line history form of a cost tag, e.g.
    ``cost_model#taker:0.001@2026-12-12`` (CEX) or
    ``cost_model#spread:0.00003@2026-12-14`` (MT5)."""
    if tag.get("model") == "per_trade_spread_r":
        return "cost_model#spread:%s@%s" % (
            tag.get("reference_spread", ""),
            tag.get("measured_on", ""))
    return "cost_model#%s:%s@%s" % (
        tag.get("fee_mode", ""), tag.get("fee_rate", ""),
        tag.get("measured_on", ""))


# ---------------------------------------------------------------------------
# MT5 spread cost model (lab-live ICT alignment, design adopted
# 2026-12-14: options (a)+(c) -- the CEX shape generalised to MT5).
#
# The diagnosis: MT5 lab variants were generated setup M15 / trigger
# M1 with no timeframe in their identity, validated gross of spread,
# and read as if they were the M15 stream the live engine executes.
# NZDUSD v0/v6/v7 "validated" on M1 with a 0.9-point median stop --
# narrower than the realistic spread -- and failed 6/7 gates at
# -0.29..-0.32R on M15. The fix mirrors the CEX leg exactly:
#
# * generation frames are M15+H1 only, setup = trigger = frame, and
#   the frame is tagged into strategy_id / fingerprint / registry /
#   validation report (``...:v3:m15``);
# * ``spread_r`` is charged per trade, from that trade's own stop
#   distance (``spread_R = spread / stop_distance``), inside the
#   replay, so EV/PF/DD/OOS/WF/MC are net from birth;
# * a variant whose median stop is below
#   ``MIN_MEDIAN_STOP_SPREAD_MULTIPLE`` x the symbol's reference
#   spread is rejected by name (``stop_too_narrow_for_spread``)
#   before validation gates run -- at 5x the spread costs 0.20R,
#   the same ceiling the CEX geometry gate enforces;
# * a symbol with no reference spread refuses by name
#   (``reference_spread_missing``): an unmeasured spread is never
#   costed as zero.
#
# Reference spreads are live-measured on the December workers
# (``/worker/quotes``, read-only) on 2026-12-14; where several
# samples were taken that day the widest is recorded, because a
# reference spread is a cost assumption, not a best case. USDCNH is
# deliberately absent: neither December terminal offers it (quotes
# returned no row on :8100 or :8101), so it fails closed until a
# venue measurement exists. Updating a value or the multiple is a
# governance decision, not a tuning knob.
# ---------------------------------------------------------------------------

#: MT5 generation frames (design fork 1: M15+H1 together, as CEX).
#: No MT5 frame below M15 is generated after 2026-12-14; the untagged
#: M1-trigger form survives only to reconstruct legacy definitions.
MT5_TIMEFRAMES = ("M15", "H1")

#: Frames whose identity is tagged and may be promoted / cleared.
TAGGED_TIMEFRAMES = ("M15", "H1")

#: How a pre-alignment registry entry (no timeframe field, M1
#: trigger) is read. Its stage is frozen as recorded; promotion and
#: clearance are blocked by name until a tagged M15/H1 revalidation
#: exists as a new entry -- history is labelled, never rewritten.
LEGACY_TIMEFRAME = "legacy_m1_trigger"
LEGACY_PROMOTION_BLOCK_REASON = "legacy_m1_trigger_promotion_blocked"
LEGACY_CLEARANCE_BLOCK_REASON = "legacy_m1_trigger_clearance_blocked"
UNTAGGED_PROMOTION_BLOCK_REASON = "untagged_timeframe_promotion_blocked"
UNTAGGED_CLEARANCE_BLOCK_REASON = "untagged_timeframe_clearance_blocked"

SPREAD_MEASURED_ON = "2026-12-14"
SPREAD_SOURCE = "worker /worker/quotes (December terminals, read-only)"

#: Reference spread per MT5 symbol, in price units (ask - bid),
#: measured live 2026-12-14 (widest sample of the day; see above).
REFERENCE_SPREADS: Dict[str, float] = {
    "XAUUSD": 0.42,
    "BTCUSD": 12.9,
    "ETHUSD": 1.17,
    "XRPUSD": 0.00041,
    "SOLUSD": 0.04,
    "BNBUSD": 0.24,
    "EURUSD": 0.00001,
    "GBPUSD": 0.00007,
    "USDJPY": 0.001,
    "USDCAD": 0.00001,
    "AUDUSD": 0.00001,
    "NZDUSD": 0.00003,
    "USDCHF": 0.00001,
    "USDSEK": 0.0088,
    "EURGBP": 0.00003,
    "EURJPY": 0.006,
    "GBPJPY": 0.017,
    "AUDJPY": 0.003,
    "CADJPY": 0.003,
    "CHFJPY": 0.002,
    "EURAUD": 0.00003,
    "GBPAUD": 0.00012,
    "US30": 5.0,
    "US100": 0.77,
    "US500": 0.6,
    "GER30": 2.5,
    "UK100": 0.7,
    "AUS200": 1.0,
    "EU50": 1.5,
    "FRA40": 2.5,
}

#: Geometry gate: median stop below 5x the reference spread costs
#: more than 0.20R per trade -- dead arithmetically before any edge
#: question is asked (design fork 2).
MIN_MEDIAN_STOP_SPREAD_MULTIPLE = 5.0
STOP_TOO_NARROW_FOR_SPREAD_REASON = "stop_too_narrow_for_spread"
REFERENCE_SPREAD_MISSING_REASON = "reference_spread_missing"


def reference_spread(symbol: str) -> float:
    """The dated reference spread for ``symbol``; missing refuses.

    Fail-closed by name: a symbol with no measured reference spread
    must never be evaluated as if trading it were free.
    """
    key = str(symbol or "").strip().upper()
    spread = REFERENCE_SPREADS.get(key)
    if spread is None or spread <= 0:
        raise ValueError(
            "%s: no reference spread measured for %r (table dated %s); "
            "refusing to cost it as zero"
            % (REFERENCE_SPREAD_MISSING_REASON, symbol,
               SPREAD_MEASURED_ON))
    return float(spread)


def spread_r(spread: float, sl_dist: float) -> float:
    """Spread cost of one trade, in R: ``spread / stop_distance``.

    Fail-closed on a non-positive stop or a negative spread: a
    trade whose geometry cannot be priced must never be costed
    as free.
    """
    dist = float(sl_dist)
    cost = float(spread)
    if dist <= 0:
        raise ValueError(
            "spread_r needs positive sl_dist, got %r" % (sl_dist,))
    if cost < 0:
        raise ValueError(
            "spread must be non-negative, got %r" % (spread,))
    return cost / dist


def median_stop_dist(observations: Sequence) -> Optional[float]:
    """Median stop distance in price units, or ``None`` if unknown."""
    dists = []
    for obs in observations:
        dist = float(getattr(obs, "sl_dist", 0.0) or 0.0)
        if dist > 0:
            dists.append(dist)
    if not dists:
        return None
    return statistics.median(dists)


def spread_geometry_gate(observations: Sequence, symbol: str,
                         min_multiple: float =
                         MIN_MEDIAN_STOP_SPREAD_MULTIPLE) -> Dict:
    """Named MT5 geometry verdict for one variant's trades.

    Passes only when the median stop is known and at or above
    ``min_multiple`` x the symbol's reference spread. No usable
    geometry fails closed under the same named reason; a symbol
    with no reference spread fails closed under
    ``reference_spread_missing`` -- never a silent zero.
    """
    try:
        spread = reference_spread(symbol)
    except ValueError:
        return {
            "passed": False,
            "reason": REFERENCE_SPREAD_MISSING_REASON,
            "symbol": str(symbol or "").strip().upper(),
            "reference_spread": None,
            "median_stop_dist": None,
            "median_stop_spread_multiple": None,
            "min_median_stop_spread_multiple": min_multiple,
            "samples": len(observations),
        }
    median = median_stop_dist(observations)
    multiple = (None if median is None else median / spread)
    passed = multiple is not None and multiple >= min_multiple
    return {
        "passed": passed,
        "reason": (None if passed
                   else STOP_TOO_NARROW_FOR_SPREAD_REASON),
        "symbol": str(symbol or "").strip().upper(),
        "reference_spread": spread,
        "median_stop_dist": (None if median is None
                             else round(median, 8)),
        "median_stop_spread_multiple": (None if multiple is None
                                        else round(multiple, 4)),
        "min_median_stop_spread_multiple": min_multiple,
        "samples": len(observations),
    }


def spread_cost_tag(symbol: str, timeframe: Optional[str] = None) -> Dict:
    """The spread assumption an MT5 entry was evaluated under.

    Stored on the registry entry (and named in its history) so the
    net numbers it carries keep their context forever. A symbol
    with no reference spread refuses here too -- no tag, no entry.
    """
    tag = {
        "venue": "mt5",
        "model": "per_trade_spread_r",
        "reference_spread": reference_spread(symbol),
        "measured_on": SPREAD_MEASURED_ON,
        "source": SPREAD_SOURCE,
        "min_median_stop_spread_multiple":
            MIN_MEDIAN_STOP_SPREAD_MULTIPLE,
    }
    if timeframe:
        tag["timeframe"] = str(timeframe).strip().upper()
    return tag


def timeframe_of_strategy_id(strategy_id: str) -> Optional[str]:
    """The tagged generation frame in a strategy_id, if any.

    ``btcusd:ict_liquidity_sweep_reversal:v3:m15`` -> ``"M15"``;
    an untagged (legacy) id -> ``None``.
    """
    tail = str(strategy_id or "").strip().rsplit(":", 1)[-1].upper()
    return tail if tail in TAGGED_TIMEFRAMES else None


def is_tagged_timeframe(timeframe: Optional[str]) -> bool:
    """True only for a generation frame that may promote / clear."""
    return str(timeframe or "").strip().upper() in TAGGED_TIMEFRAMES


def promotion_block_reason_for_timeframe(
        timeframe: Optional[str]) -> Optional[str]:
    """Named promotion veto for an entry's timeframe, if any.

    Tagged M15/H1 passes. Legacy (missing / M1-trigger) and any
    other untagged frame are blocked by name: promotion needs a
    tagged revalidation, which is a new entry, never a relabel.
    """
    frame = str(timeframe or "").strip().upper()
    if frame in TAGGED_TIMEFRAMES:
        return None
    if frame in ("", "M1", LEGACY_TIMEFRAME.upper()):
        return LEGACY_PROMOTION_BLOCK_REASON
    return UNTAGGED_PROMOTION_BLOCK_REASON


def clearance_block_reason_for_timeframe(
        timeframe: Optional[str]) -> Optional[str]:
    """Named clearance veto for an entry's timeframe, if any."""
    frame = str(timeframe or "").strip().upper()
    if frame in TAGGED_TIMEFRAMES:
        return None
    if frame in ("", "M1", LEGACY_TIMEFRAME.upper()):
        return LEGACY_CLEARANCE_BLOCK_REASON
    return UNTAGGED_CLEARANCE_BLOCK_REASON
