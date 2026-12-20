"""MARKET CONTEXT ENGINE (Chart page market-read).

Builds a transparent, bilingual MarketContext so the dashboard can show
EXACTLY how the system reads the chart: regime, macro/intermediate/micro
trend, clustered support/resistance zones, internal + external structure,
buy/sell-side liquidity, HTF points of interest, volatility, compression,
premium/discount, a plain-language market_story, and a decomposed
context_score (every point attributable — nothing is a black box).

Deterministic and cheap; built on the existing SMC swing/liquidity engine.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

from core.contracts import Candle, TrendDirection
from intelligence.smc import BreakType, _find_swings, analyze
from intelligence.technical_indicators import (
    TechnicalIndicators,
    compute_technical_indicators,
    empty_technical_indicators,
)


# ===========================================================================
# Containers
# ===========================================================================


@dataclass
class PriceZone:
    """A clustered support/resistance level with multi-touch strength."""

    kind: str  # "support" | "resistance"
    price: float
    width: float
    touches: int
    strength: float  # 0..1
    first_index: int
    last_index: int

    def as_dict(self) -> Dict:
        return {
            "kind": self.kind,
            "price": round(self.price, 5),
            "width": round(self.width, 5),
            "touches": self.touches,
            "strength": round(self.strength, 3),
            "first_index": self.first_index,
            "last_index": self.last_index,
        }


@dataclass
class LiquidityLevel:
    """A clustered equal-high/equal-low liquidity pool."""

    side: str  # "buy" | "sell"
    price: float
    touches: int
    first_index: int
    last_index: int

    def as_dict(self) -> Dict:
        return {
            "side": self.side,
            "price": round(self.price, 5),
            "touches": self.touches,
            "first_index": self.first_index,
            "last_index": self.last_index,
        }


@dataclass
class MarketContext:
    """Full market read for the Chart page (and any future consumer)."""

    symbol: str
    timeframe: str
    timestamp: float
    candles: int
    atr: float
    last_close: float
    regime: str  # f"{trend}/{volatility}"
    macro_trend: TrendDirection
    intermediate_trend: TrendDirection
    micro_trend: TrendDirection
    support_zones: List[PriceZone]
    resistance_zones: List[PriceZone]
    internal_structure: str
    internal_break: str  # BOS / CHoCH / MSS / no_break
    external_structure: str
    buy_side_liquidity: List[LiquidityLevel]
    sell_side_liquidity: List[LiquidityLevel]
    htf_poi: Optional[Dict]
    volatility: str  # low / medium / high / extreme
    compression: float  # 0..1 ; 1 = extreme squeeze
    premium_discount: float  # -1..1 ; + = premium (above fair value)
    market_story: List[Dict] = field(default_factory=list)
    context_score: int = 0
    score_breakdown: Dict = field(default_factory=dict)
    technical_indicators: TechnicalIndicators = field(
        default_factory=empty_technical_indicators
    )
    # Liquidity + SMC/ICT landmarks across the selected timeframe and
    # its parent, with their interaction classified.  Display only.
    smc_hierarchy: Optional[Dict] = None

    def as_dict(self) -> Dict:
        return {
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "timestamp": self.timestamp,
            "candles": self.candles,
            "atr": round(self.atr, 5),
            "last_close": round(self.last_close, 5),
            "regime": self.regime,
            "macro_trend": self.macro_trend.value,
            "intermediate_trend": self.intermediate_trend.value,
            "micro_trend": self.micro_trend.value,
            "support_zones": [z.as_dict() for z in self.support_zones],
            "resistance_zones": [z.as_dict() for z in self.resistance_zones],
            "internal_structure": self.internal_structure,
            "internal_break": self.internal_break,
            "external_structure": self.external_structure,
            "buy_side_liquidity": [l.as_dict() for l in self.buy_side_liquidity],
            "sell_side_liquidity": [l.as_dict() for l in self.sell_side_liquidity],
            "htf_poi": self.htf_poi,
            "volatility": self.volatility,
            "compression": round(self.compression, 3),
            "premium_discount": round(self.premium_discount, 3),
            "market_story": self.market_story,
            "context_score": self.context_score,
            "score_breakdown": self.score_breakdown,
            "technical_indicators": self.technical_indicators.as_dict(),
            "smc_hierarchy": self.smc_hierarchy,
        }


# ===========================================================================
# Trend / volatility primitives
# ===========================================================================


def _ema(closes: Sequence[float], period: int) -> float:
    if not closes:
        return 0.0
    k = 2 / (period + 1)
    ema = closes[0]
    for v in closes[1:]:
        ema = v * k + ema * (1 - k)
    return ema


def _scale_trend(closes: Sequence[float], fast: int, slow: int) -> TrendDirection:
    """Direction of a fast EMA vs a slow EMA on a given scale."""
    if len(closes) < fast:
        return TrendDirection.SIDEWAYS
    if len(closes) < slow:
        f = _ema(closes, fast)
        last = closes[-1]
        eps = max(1.0, abs(f)) * 1e-9
        if last > f + eps:
            return TrendDirection.BULLISH
        if f > last + eps:
            return TrendDirection.BEARISH
        return TrendDirection.SIDEWAYS
    f, s = _ema(closes, fast), _ema(closes, slow)
    eps = max(1.0, (abs(f) + abs(s)) / 2) * 1e-9
    if f > s + eps:
        return TrendDirection.BULLISH
    if s > f + eps:
        return TrendDirection.BEARISH
    return TrendDirection.SIDEWAYS


def _median(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[len(ordered) // 2]


def _atr(candles: Sequence[Candle], last: int) -> float:
    return _median([c.range for c in candles[-last:]])


def _volatility_bucket(atr_short: float, atr_long: float) -> str:
    """Mirrors research/strategy_lab/features._volatility_bucket thresholds."""
    if atr_long <= 0:
        return "low"
    r = atr_short / atr_long
    if r >= 1.8:
        return "extreme"
    if r >= 1.25:
        return "high"
    if r <= 0.75:
        return "low"
    return "medium"


# ===========================================================================
# Zone / liquidity clustering
# ===========================================================================


def _cluster_zones(items: Sequence, tol: float, kind: str) -> List[PriceZone]:
    """Group swing highs(lows) within `tol` into multi-touch S/R zones."""
    groups: List[Dict] = []
    for it in items:
        for g in groups:
            if abs(g["price"] - it.price) <= tol:
                g["touches"] += 1
                g["sum"] += it.price
                g["price"] = g["sum"] / g["touches"]
                g["last_index"] = max(g["last_index"], it.index)
                break
        else:
            groups.append({"price": it.price, "sum": it.price, "touches": 1,
                           "first_index": it.index, "last_index": it.index})
    out: List[PriceZone] = []
    for g in groups:
        if g["touches"] < 2:
            continue  # a single touch is a swing, not yet a level
        out.append(PriceZone(
            kind=kind,
            price=g["price"],
            width=tol,
            touches=g["touches"],
            strength=round(min(1.0, g["touches"] / 4.0), 3),
            first_index=g["first_index"],
            last_index=g["last_index"],
        ))
    out.sort(key=lambda z: (-z.strength, -z.touches))
    return out


# ===========================================================================
# Structure narration
# ===========================================================================


def _internal_story(ev, internal_break: str) -> str:
    swing = ev.last_swing
    if internal_break in ("break_of_structure", "market_structure_shift") and swing:
        side = "high" if swing.type == "high" else "low"
        return (f"price closed beyond last swing {side} ({internal_break}) - "
                "structure breaking in momentum")
    if internal_break == "change_of_character":
        return "change-of-character: last swing violated against the prior leg"
    if swing:
        return f"price inside last swing {'high' if swing.type=='high' else 'low'} - structure intact"
    return "structure not yet established"


def _external_story(swings) -> str:
    highs = [s.price for s in swings[-8:] if s.type == "high"]
    lows = [s.price for s in swings[-8:] if s.type == "low"]
    if len(highs) >= 2 and len(lows) >= 2:
        hh = highs[-1] > highs[-2]
        hl = lows[-1] > lows[-2]
        if hh and hl:
            return "higher-highs + higher-lows (accumulation / uptrend)"
        if not hh and not hl:
            return "lower-highs + lower-lows (distribution / downtrend)"
    return "mixed swing sequence - ranging external structure"


def _point_of_interest(ev) -> Optional[Dict]:
    if ev.last_fvg and not ev.last_fvg.filled:
        return {"type": "fvg", "side": ev.last_fvg.direction.value,
                "top": round(ev.last_fvg.top, 5), "bottom": round(ev.last_fvg.bottom, 5)}
    if ev.last_ob:
        return {"type": "order_block", "side": ev.last_ob.direction.value,
                "top": round(ev.last_ob.top, 5), "bottom": round(ev.last_ob.bottom, 5)}
    return None


# ===========================================================================
# Liquidity + SMC/ICT hierarchy across timeframes
# ===========================================================================


def _nearest_pool(ctx: "MarketContext", side: str,
                  price: float) -> Optional[Dict]:
    """Nearest inferred liquidity pool on one side of the current price."""
    pools = ctx.buy_side_liquidity if side == "above" \
        else ctx.sell_side_liquidity
    candidates = [p for p in pools
                  if (p.price > price if side == "above"
                      else p.price < price)]
    if not candidates:
        return None
    pool = min(candidates, key=lambda p: abs(p.price - price))
    distance = abs(pool.price - price)
    return {
        "side": side, "timeframe": ctx.timeframe,
        "price": round(pool.price, 5), "touches": pool.touches,
        "distance": round(distance, 5),
        "distance_atr": round(distance / ctx.atr, 3) if ctx.atr else None,
        "inferred": True, "live_effect": "none",
    }


def _poi_landmark(ctx: "MarketContext", price: float) -> Optional[Dict]:
    """The timeframe's SMC/ICT point of interest (FVG or order block)."""
    if not ctx.htf_poi:
        return None
    top = float(ctx.htf_poi["top"])
    bottom = float(ctx.htf_poi["bottom"])
    if top < bottom:
        top, bottom = bottom, top
    relation = ("inside" if bottom <= price <= top
                else "above" if price > top else "below")
    distance = (0.0 if relation == "inside"
                else price - top if relation == "above" else bottom - price)
    return {
        "timeframe": ctx.timeframe, "type": ctx.htf_poi["type"],
        "side": ctx.htf_poi["side"],
        "top": round(top, 5), "bottom": round(bottom, 5),
        "price_relation": relation, "distance": round(distance, 5),
        "inferred": True, "live_effect": "none",
    }


def _landmarks(ctx: "MarketContext", price: float) -> Dict:
    return {
        "timeframe": ctx.timeframe,
        "liquidity_above": _nearest_pool(ctx, "above", price),
        "liquidity_below": _nearest_pool(ctx, "below", price),
        "poi": _poi_landmark(ctx, price),
        "structure_break": ctx.internal_break,
        "premium_discount": round(ctx.premium_discount, 3),
        "inferred": True, "live_effect": "none",
    }


def _smc_hierarchy(current: "MarketContext",
                   higher: Optional["MarketContext"],
                   higher_timeframe: Optional[str]) -> Dict:
    """How the parent timeframe's landmarks interact with this one's.

    The higher timeframe sets context (where price is drawn, which
    zone matters); the selected timeframe is the focus (nearest pool,
    local structure).  Drawing is budgeted server-side so the chart
    cannot stack both timeframes' full landmark sets: at most one
    liquidity line above and one below (the nearer pool, the parent
    winning a confluence), and at most one POI zone.  Everything is
    inferred from candles; ``live_effect`` is ``none`` throughout.
    """
    price = current.last_close
    cur = _landmarks(current, price)
    out: Dict = {
        "current": cur, "higher": None,
        "higher_timeframe": higher_timeframe,
        "unavailable_reason": None,
        "interaction": None,
        "drawn_liquidity": [], "drawn_poi": None,
        "hidden_liquidity_count": 0, "hidden_poi_count": 0,
        "inferred": True, "live_effect": "none",
    }
    if higher is None:
        out["unavailable_reason"] = (
            "no_higher_timeframe" if higher_timeframe is None
            else "higher_timeframe_no_candles")
        drawn = [p for p in (cur["liquidity_above"],
                             cur["liquidity_below"]) if p]
        for pool in drawn:
            pool = dict(pool)
            pool["source_timeframes"] = [pool["timeframe"]]
            pool["confluent"] = False
            out["drawn_liquidity"].append(pool)
        out["drawn_poi"] = cur["poi"]
        return out

    high = _landmarks(higher, price)
    out["higher"] = high

    # Trend alignment: parent intermediate trend vs local micro trend.
    parent_trend = higher.intermediate_trend
    local_trend = current.micro_trend
    if TrendDirection.SIDEWAYS in (parent_trend, local_trend):
        alignment = "neutral"
    elif parent_trend is local_trend:
        alignment = "aligned"
    else:
        alignment = "counter"

    # POI interaction: local zone nested in / overlapping / separate
    # from the parent zone.
    cur_poi, high_poi = cur["poi"], high["poi"]
    if cur_poi and high_poi:
        if (high_poi["bottom"] <= cur_poi["bottom"]
                and cur_poi["top"] <= high_poi["top"]):
            poi_relation = "nested"
        elif cur_poi["bottom"] <= high_poi["top"] \
                and high_poi["bottom"] <= cur_poi["top"]:
            poi_relation = "overlapping"
        else:
            poi_relation = "separate"
    elif high_poi:
        poi_relation = "higher_only"
    elif cur_poi:
        poi_relation = "current_only"
    else:
        poi_relation = "none"

    # Liquidity confluence per side + the one drawn line per side.
    tolerance = max(0.25 * higher.atr, 0.4 * current.atr)
    confluence: Dict[str, str] = {}
    total_pools = 0
    for side in ("above", "below"):
        cur_pool = cur[f"liquidity_{side}"]
        high_pool = high[f"liquidity_{side}"]
        total_pools += bool(cur_pool) + bool(high_pool)
        if cur_pool and high_pool:
            confluent = abs(cur_pool["price"]
                            - high_pool["price"]) <= tolerance
            confluence[side] = "confluent" if confluent else "separate"
            # Parent wins a confluence (one line, both timeframes
            # named); otherwise the nearer pool is the immediate draw
            # and the parent pool stays named in the hierarchy card.
            chosen = high_pool if confluent else min(
                (cur_pool, high_pool), key=lambda p: p["distance"])
        elif high_pool or cur_pool:
            confluent = False
            confluence[side] = "higher_only" if high_pool \
                else "current_only"
            chosen = high_pool or cur_pool
        else:
            confluence[side] = "none"
            continue
        drawn = dict(chosen)
        drawn["confluent"] = confluent
        drawn["source_timeframes"] = (
            [current.timeframe, higher.timeframe] if confluent
            else [chosen["timeframe"]])
        out["drawn_liquidity"].append(drawn)
    out["hidden_liquidity_count"] = total_pools - len(
        out["drawn_liquidity"])

    # One drawn POI zone: the parent zone when price is inside or
    # near it (context is live), else the local zone, else the parent.
    if high_poi and (high_poi["price_relation"] == "inside"
                     or high_poi["distance"] <= higher.atr):
        out["drawn_poi"] = high_poi
    elif cur_poi:
        out["drawn_poi"] = cur_poi
    else:
        out["drawn_poi"] = high_poi
    out["hidden_poi_count"] = (bool(cur_poi) + bool(high_poi)
                               - bool(out["drawn_poi"]))

    out["interaction"] = {
        "trend_alignment": alignment,
        "parent_trend": parent_trend.value,
        "local_trend": local_trend.value,
        "poi_relation": poi_relation,
        "price_vs_higher_poi": (high_poi["price_relation"]
                                if high_poi else None),
        "liquidity_confluence": confluence,
        "current_structure_break": current.internal_break,
        "higher_structure_break": higher.internal_break,
        "inferred": True, "live_effect": "none",
    }
    return out


# ===========================================================================
# Main builder
# ===========================================================================


def build_market_context(candles: Sequence[Candle], symbol: str = "XAUUSD",
                         timeframe: str = "M15",
                         higher_candles: Optional[Sequence[Candle]] = None,
                         higher_timeframe: Optional[str] = None
                         ) -> MarketContext:
    """Run the full market-read pipeline over the supplied candle buffer."""
    atr = (_atr(candles, 40) or 1.0) if candles else 1.0
    closes = [c.close for c in candles]

    macro = _scale_trend(closes, 50, 200)
    inter = _scale_trend(closes, 20, 50)
    micro = _scale_trend(closes, 10, 20)
    if micro is TrendDirection.SIDEWAYS:
        micro = _scale_trend(closes, 5, 10) or TrendDirection.SIDEWAYS

    vol_short, vol_long = _atr(candles, 6), _atr(candles, 40)
    volatility = _volatility_bucket(vol_short, vol_long)
    regime = f"{inter.value}/{volatility}"

    ev = analyze(list(candles), symbol, timeframe)
    swings = _find_swings(candles)

    tol = 0.4 * atr
    res_zones = _cluster_zones([s for s in swings if s.type == "high"],
                               tol, "resistance")
    sup_zones = _cluster_zones([s for s in swings if s.type == "low"],
                               tol, "support")

    close = closes[-1] if closes else 0.0
    buy_side = [z for z in res_zones if z.price > close]
    sell_side = [z for z in sup_zones if z.price < close]
    buy_liq = [LiquidityLevel("buy", z.price, z.touches, z.first_index, z.last_index)
               for z in buy_side[:3] if (z.price - close) <= 10 * atr]
    sell_liq = [LiquidityLevel("sell", z.price, z.touches, z.first_index, z.last_index)
                for z in sell_side[:3] if (close - z.price) <= 10 * atr]

    internal_break = (ev.structure_breaks[-1].value if ev.structure_breaks else
                      BreakType.NO_BREAK.value)

    pd = 0.0
    if candles:
        window = list(candles[-100:])
        lo = min(c.low for c in window)
        hi = max(c.high for c in window)
        if hi > lo:
            pd = (close - lo) / (hi - lo) * 2 - 1

    comp = 0.0
    if vol_long > 0:
        comp = min(1.0, max(0.0, 1 - vol_short / vol_long))

    ctx = MarketContext(
        symbol=symbol, timeframe=timeframe,
        timestamp=candles[-1].time if candles else time.time(),
        candles=len(candles), atr=atr, last_close=close,
        regime=regime,
        macro_trend=macro, intermediate_trend=inter, micro_trend=micro,
        support_zones=sup_zones[:5], resistance_zones=res_zones[:5],
        internal_structure=_internal_story(ev, internal_break),
        internal_break=internal_break,
        external_structure=_external_story(swings),
        buy_side_liquidity=buy_liq, sell_side_liquidity=sell_liq,
        htf_poi=_point_of_interest(ev),
        volatility=volatility, compression=comp, premium_discount=pd,
        technical_indicators=compute_technical_indicators(candles),
    )
    ctx.score_breakdown = _score(ctx)
    ctx.context_score = int(round(ctx.score_breakdown["total"]))
    ctx.market_story = _story(ctx)
    higher_ctx = (build_market_context(list(higher_candles), symbol,
                                       higher_timeframe or timeframe)
                  if higher_candles else None)
    ctx.smc_hierarchy = _smc_hierarchy(ctx, higher_ctx, higher_timeframe)
    return ctx


# ===========================================================================
# Context score (fully attributable)
# ===========================================================================


def _score(ctx: MarketContext) -> Dict:
    out: Dict[str, float] = {}
    tr = (ctx.macro_trend, ctx.intermediate_trend, ctx.micro_trend)
    directed = {t for t in tr if t is not TrendDirection.SIDEWAYS}
    if len(directed) == 1 and TrendDirection.SIDEWAYS not in tr:
        out["trend"] = 30.0                      # full agreement
    elif len(directed) == 1:
        out["trend"] = 20.0                      # two scales aligned + one neutral
    elif len(directed) == 2:
        out["trend"] = 10.0                      # disagreement qualifies bias
    else:
        out["trend"] = 5.0                       # mixed / no trend

    brk = ctx.internal_break
    out["structure"] = (15.0 if brk in ("break_of_structure", "market_structure_shift")
                        else 8.0 if brk == "change_of_character" else 5.0)

    pools = ctx.buy_side_liquidity + ctx.sell_side_liquidity
    nearest = min((abs(p.price - ctx.last_close) for p in pools), default=None)
    out["liquidity"] = 10.0 if nearest is not None and nearest <= 2 * ctx.atr else 4.0

    out["regime"] = (15.0 if (ctx.volatility != "extreme"
                              and ctx.intermediate_trend != TrendDirection.SIDEWAYS)
                     else 8.0 if ctx.volatility != "extreme" else 3.0)

    pd = ctx.premium_discount
    out["fair_value"] = 10.0 if 0.15 <= pd <= 0.85 else 2.0

    out["compression"] = 10.0 if ctx.compression <= 0.5 else \
        6.0 if ctx.compression <= 0.75 else 2.0

    out["momentum"] = 10.0 if ctx.micro_trend != TrendDirection.SIDEWAYS else 3.0

    out["total"] = min(100.0, sum(v for k, v in out.items() if k != "total"))
    out["total"] = round(out["total"], 1)
    return {k: round(v, 1) for k, v in out.items()}


# ===========================================================================
# Bilingual market story
# ===========================================================================


def _story(ctx: MarketContext) -> List[Dict]:
    tv = {"bullish": "bullish", "bearish": "bearish", "sideways": "sideways"}
    tr = {"bullish": "صاعد", "bearish": "هابط", "sideways": "عرضي"}
    vol_ar = {"low": "منخفضة", "medium": "متوسطة", "high": "عالية", "extreme": "متطرفة"}
    close = ctx.last_close

    story = [
        {"id": "regime",
         "en": f"Market regime is {ctx.regime} ({tv[ctx.intermediate_trend.value]} trend, "
               f"{ctx.volatility} volatility).",
         "ar": f"نظام السوق {ctx.regime} ({tr[ctx.intermediate_trend.value]}، "
               f"تقلب {vol_ar[ctx.volatility]})."},
        {"id": "trend",
         "en": f"Macro / Intermediate / Micro = "
               f"{tv[ctx.macro_trend.value]} / {tv[ctx.intermediate_trend.value]} / "
               f"{tv[ctx.micro_trend.value]}.",
         "ar": f"الاتجاه الطويل / المتوسط / القصير = "
               f"{tr[ctx.macro_trend.value]} / {tr[ctx.intermediate_trend.value]} / "
               f"{tr[ctx.micro_trend.value]}."},
        {"id": "structure",
         "en": f"Internal: {ctx.internal_structure}. External: {ctx.external_structure}.",
         "ar": f"داخليًا: {ctx.internal_structure}. خارجيًا: {ctx.external_structure}."},
    ]

    if ctx.support_zones:
        z = ctx.support_zones[0]
        story.append({"id": "support",
                      "en": f"{len(ctx.support_zones)} multi-touch support zones; "
                            f"strongest ≈ {z.price:.2f} ({z.touches} touches).",
                      "ar": f"{len(ctx.support_zones)} مناطق دعم متعددة اللمس؛ "
                            f"أقواها ≈ {z.price:.2f} ({z.touches} لمسات)."})
    else:
        story.append({"id": "support",
                      "en": "No multi-touch support has formed yet.",
                      "ar": "لم تتشكل مناطق دعم متعددة اللمس بعد."})

    if ctx.resistance_zones:
        z = ctx.resistance_zones[0]
        story.append({"id": "resistance",
                      "en": f"{len(ctx.resistance_zones)} multi-touch resistance zones; "
                            f"strongest ≈ {z.price:.2f} ({z.touches} touches).",
                      "ar": f"{len(ctx.resistance_zones)} مناطق مقاومة متعددة اللمس؛ "
                            f"أقواها ≈ {z.price:.2f} ({z.touches} لمسات)."})
    else:
        story.append({"id": "resistance",
                      "en": "No multi-touch resistance has formed yet.",
                      "ar": "لم تتشكل مناطق مقاومة متعددة اللمس بعد."})

    if ctx.buy_side_liquidity:
        pool = ctx.buy_side_liquidity[0]
        story.append({
            "id": "liquidity_buy",
            "en": f"Inferred level {abs(pool.price - close):.1f} above price "
                  f"(≈{pool.touches} equal highs, inferred from candles; not observed orders).",
            "ar": f"مستوى مستنتج على بُعد {abs(pool.price - close):.1f} فوق السعر "
                  f"(≈{pool.touches} قمم متساوية، مستنتج من الشموع؛ ليست أوامر مرصودة).",
        })
    if ctx.sell_side_liquidity:
        pool = ctx.sell_side_liquidity[0]
        story.append({
            "id": "liquidity_sell",
            "en": f"Inferred level {abs(close - pool.price):.1f} below price "
                  f"(≈{pool.touches} equal lows, inferred from candles; not observed orders).",
            "ar": f"مستوى مستنتج على بُعد {abs(close - pool.price):.1f} تحت السعر "
                  f"(≈{pool.touches} قيعان متساوية، مستنتج من الشموع؛ ليست أوامر مرصودة).",
        })

    pd = ctx.premium_discount
    if pd >= 0.6:
        story.append({"id": "fair",
                      "en": f"Price is high in its recent range (premium, pd {pd:+.2f}) - sellers favored "
                            "at these levels.",
                      "ar": f"السعر مرتفع داخل نطاقه الحديث (بريميوم، pd {pd:+.2f}) - البائعون أرجح "
                            "عند هذه المستويات."})
    elif pd <= -0.6:
        story.append({"id": "fair",
                      "en": f"Price is low in its recent range (discount, pd {pd:+.2f}) - buyers favored "
                            "at these levels.",
                      "ar": f"السعر منخفض داخل نطاقه الحديث (خصم، pd {pd:+.2f}) - المشترون أرجح "
                            "عند هذه المستويات."})
    else:
        story.append({"id": "fair",
                      "en": f"Price near the middle of its recent range (pd {pd:+.2f}) - neutral.",
                      "ar": f"السعر قرب منتصف نطاقه الحديث (pd {pd:+.2f}) - وضع محايد."})

    story.append({"id": "compression",
                  "en": f"Volatility is {'squeezing' if ctx.compression >= 0.5 else 'expanding'} "
                        f"(compression {ctx.compression:.2f}).",
                  "ar": f"التقلب {'ينكمش (في انتظار انطلاق)' if ctx.compression >= 0.5 else 'متحرك'} "
                        f"(انضغاط {ctx.compression:.2f})."})

    if ctx.htf_poi:
        p = ctx.htf_poi
        bottom, top = p.get("bottom", 0.0), p.get("top", 0.0)
        story.append({"id": "poi",
                      "en": f"Inferred point of interest (same timeframe): {p['type']} ({p['side']}) "
                            f"{bottom:.2f}-{top:.2f}.",
                      "ar": f"نقطة اهتمام مستنتجة (نفس الإطار): {p['type']} ({p['side']}) "
                            f"{bottom:.2f}-{top:.2f}."})

    story.append({"id": "score",
                  "en": f"Context score {ctx.context_score}/100, "
                        f"breakdown {ctx.score_breakdown}.",
                  "ar": f"درجة السياق {ctx.context_score}/100، "
                        f"التفصيل {ctx.score_breakdown}."})
    return story
