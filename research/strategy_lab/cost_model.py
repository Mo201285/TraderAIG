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
    }


def cost_history_line(tag: Dict) -> str:
    """One-line history form of a cost tag, e.g.
    ``cost_model#taker:0.001@2026-12-12``."""
    return "cost_model#%s:%s@%s" % (
        tag.get("fee_mode", ""), tag.get("fee_rate", ""),
        tag.get("measured_on", ""))
