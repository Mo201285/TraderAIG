"""Channel-breakout school (RESEARCH tier) -- Hutchinson intake card.

Exact sealed-card detector on EURUSD/GBPUSD/XAUUSD M15/H1 only:
20-bar channel, 0.1 ATR(14) breakout margin, EMA50 4-bar slope
agreement.  The suggestion carries the card's execution terms in
``meta`` (next-bar-open entry, stop distance ``2 * ATR`` from the
filled entry, ``3R`` target, 48-bar time exit) so the live-stream
simulation harness replays the card as written.

Research status only: the board tags it research, the pipeline
refuses research selections for live execution, and nothing here
grants clearance, promotion or consent.  Governance decides.
"""
from __future__ import annotations

from typing import Optional, Sequence

from core.contracts import Candle, RegimeSnapshot, TradeDirection
from intelligence.channel_breakout import (
    ALLOWED_SYMBOLS,
    ALLOWED_TIMEFRAMES,
    INTAKE_ID,
    detect_channel_breakout,
)

from .base import (
    School,
    SchoolEvidence,
    SchoolSignal,
    SchoolTier,
    SchoolZone,
    Suggestion,
)


class ChannelBreakoutSchool(School):
    school_id = "channel_breakout"
    name = "Channel Breakout (Hutchinson card, research)"
    tier = SchoolTier.SOURCE

    def evaluate(self, candles: Sequence[Candle], symbol: str,
                 regime: Optional[RegimeSnapshot] = None,
                 zones_from_others: Optional[Sequence[SchoolZone]] = None,
                 now: Optional[float] = None) -> SchoolEvidence:
        evid = self._evid(symbol, now)
        symbol_key = str(symbol or "").strip().upper()
        if symbol_key not in ALLOWED_SYMBOLS:
            evid.meta = {"rejected": "channel_breakout_symbol",
                         "allowed": list(ALLOWED_SYMBOLS),
                         "intake_id": INTAKE_ID, "live_effect": "none"}
            return evid
        if not candles:
            evid.meta = {"rejected": "channel_breakout_no_bars",
                         "intake_id": INTAKE_ID, "live_effect": "none"}
            return evid
        timeframe = str(candles[-1].timeframe or "").strip().upper()
        if timeframe not in ALLOWED_TIMEFRAMES:
            evid.meta = {"rejected": "channel_breakout_timeframe",
                         "allowed": list(ALLOWED_TIMEFRAMES),
                         "intake_id": INTAKE_ID, "live_effect": "none"}
            return evid
        signal = detect_channel_breakout(candles)
        if signal is None:
            evid.meta = {"rejected": "channel_breakout_no_signal",
                         "intake_id": INTAKE_ID, "live_effect": "none"}
            return evid
        bar = candles[-1]
        direction = (TradeDirection.LONG if signal.direction == "long"
                     else TradeDirection.SHORT)
        sign = 1.0 if signal.direction == "long" else -1.0
        # Reference geometry off the signal close; the binding terms
        # are meta stop_distance/target_r/max_bars applied at the
        # next-bar-open fill by the simulation harness.
        stop = bar.close - sign * signal.stop_distance
        target = bar.close + sign * signal.target_r * signal.stop_distance
        meta = {
            "intake_id": INTAKE_ID,
            "research_only": True,
            "live_effect": "none",
            "entry_model": signal.entry_model,
            "stop_distance": signal.stop_distance,
            "target_r": signal.target_r,
            "max_bars": signal.max_bars,
            "atr": signal.atr,
            "channel_high": signal.channel_high,
            "channel_low": signal.channel_low,
            "ema50": signal.ema50,
            "ema50_slope": signal.ema50_slope,
            "breakout_atr": signal.breakout_atr,
            "timeframe": timeframe,
        }
        evid.bias = direction
        evid.confidence = 0.5
        evid.meta = dict(meta)
        evid.signals.append(SchoolSignal(
            name="channel_breakout_20",
            direction=direction,
            strength=0.5,
            anchor="channel_breakout:%s:%s:%s" % (
                symbol_key, int(bar.time), signal.direction),
            pattern="channel_breakout",
            meta=dict(meta),
        ))
        evid.zones.append(SchoolZone(
            zone_type="channel",
            top=signal.channel_high,
            bottom=signal.channel_low,
            role="context",
            meta=dict(meta),
        ))
        evid.suggestions.append(Suggestion(
            school_id=self.school_id,
            pattern="channel_breakout",
            direction=direction,
            entry_zone=[bar.close, bar.close],
            stop_loss=stop,
            take_profit=[target],
            invalidation=stop,
            confidence=0.5,
            anchor="channel_breakout:%s:%s:%s" % (
                symbol_key, int(bar.time), signal.direction),
            zones=list(evid.zones),
            meta=dict(meta),
        ))
        return evid


channel_breakout_school = ChannelBreakoutSchool()
