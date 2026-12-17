"""Hutchinson currency channel-breakout detector (exact intake card).

Clean-room implementation of the sealed scientific intake card
``sci-hutchinson-currency-channel-momentum``:

* signal bar closes at least ``0.1 * ATR(14)`` beyond the highest high /
  lowest low of the prior 20 bars;
* EMA(50) slope over 4 bars agrees with the breakout direction;
* ATR(14) is an EMA of true range, seeded with the first bar's range,
  and EMA(50) is seeded with the first close -- exactly as the card
  runner that produced the Instabox evidence;
* execution is next-bar open, stop ``2.0 * ATR`` from the filled entry,
  target ``3.0R``, time exit after 48 held bars.  Those execution
  terms live on the signal so the lab runner and the live-stream
  simulation harness apply them identically; this module only detects.

No registry, promotion, clearance or live authority lives here.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence

from core.contracts import Candle

INTAKE_ID = "sci-hutchinson-currency-channel-momentum"
CHANNEL_BARS = 20
EMA_PERIOD = 50
EMA_SLOPE_BARS = 4
ATR_PERIOD = 14
MIN_BREAKOUT_ATR = 0.1
STOP_ATR = 2.0
TARGET_R = 3.0
MAX_BARS = 48
ALLOWED_SYMBOLS = ("EURUSD", "GBPUSD", "XAUUSD")
ALLOWED_TIMEFRAMES = ("M15", "H1")


@dataclass(frozen=True)
class ChannelBreakoutSignal:
    """One exact-card breakout observed on a closed signal bar."""

    signal_index: int
    direction: str            # "long" | "short"
    atr: float
    channel_high: float
    channel_low: float
    ema50: float
    ema50_slope: float        # ema50[i] - ema50[i-4]
    breakout_atr: float       # distance beyond channel, in ATR units
    stop_distance: float = 0.0
    target_r: float = TARGET_R
    max_bars: int = MAX_BARS
    entry_model: str = "next_bar_open"

    def as_dict(self) -> dict:
        return {
            "intake_id": INTAKE_ID,
            "signal_index": self.signal_index,
            "direction": self.direction,
            "atr": self.atr,
            "channel_high": self.channel_high,
            "channel_low": self.channel_low,
            "ema50": self.ema50,
            "ema50_slope": self.ema50_slope,
            "breakout_atr": self.breakout_atr,
            "stop_distance": self.stop_distance,
            "target_r": self.target_r,
            "max_bars": self.max_bars,
            "entry_model": self.entry_model,
        }


def ema_series(values: Sequence[float], period: int) -> List[float]:
    """EMA seeded with the first value (card-runner convention)."""
    if not values:
        return []
    k = 2.0 / (period + 1)
    out: List[float] = []
    current = float(values[0])
    for value in values:
        current = float(value) * k + current * (1.0 - k)
        out.append(current)
    return out


def atr_ema_series(candles: Sequence[Candle],
                   period: int = ATR_PERIOD) -> List[float]:
    """EMA(period) of true range; first TR is the first bar's range."""
    if not candles:
        return []
    true_ranges = [candles[0].high - candles[0].low]
    for prev, bar in zip(candles, candles[1:]):
        true_ranges.append(max(
            bar.high - bar.low,
            abs(bar.high - prev.close),
            abs(bar.low - prev.close),
        ))
    return ema_series(true_ranges, period)


def detect_channel_breakouts(
        candles: Sequence[Candle],
        channel_bars: int = CHANNEL_BARS,
        ema_period: int = EMA_PERIOD,
        ema_slope_bars: int = EMA_SLOPE_BARS,
        atr_period: int = ATR_PERIOD,
        min_breakout_atr: float = MIN_BREAKOUT_ATR,
        stop_atr: float = STOP_ATR,
        target_r: float = TARGET_R,
        max_bars: int = MAX_BARS) -> List[ChannelBreakoutSignal]:
    """Every exact-card signal in ``candles`` (closed bars only).

    The first eligible index is ``ema_period`` (50 on the card), even
    though the channel itself needs only 20 prior bars -- that warm-up
    is part of the sealed card and of the measured evidence.
    """
    if len(candles) <= ema_period:
        return []
    atr = atr_ema_series(candles, atr_period)
    ema = ema_series([c.close for c in candles], ema_period)
    signals: List[ChannelBreakoutSignal] = []
    for i in range(ema_period, len(candles)):
        prior = candles[i - channel_bars:i]
        if len(prior) < channel_bars or atr[i] <= 0:
            continue
        highest = max(c.high for c in prior)
        lowest = min(c.low for c in prior)
        slope = ema[i] - ema[i - ema_slope_bars]
        close = candles[i].close
        if close >= highest + min_breakout_atr * atr[i] and slope > 0:
            direction = "long"
            breakout_atr = (close - highest) / atr[i]
        elif close <= lowest - min_breakout_atr * atr[i] and slope < 0:
            direction = "short"
            breakout_atr = (lowest - close) / atr[i]
        else:
            continue
        signals.append(ChannelBreakoutSignal(
            signal_index=i,
            direction=direction,
            atr=atr[i],
            channel_high=highest,
            channel_low=lowest,
            ema50=ema[i],
            ema50_slope=slope,
            breakout_atr=breakout_atr,
            stop_distance=stop_atr * atr[i],
            target_r=float(target_r),
            max_bars=int(max_bars),
        ))
    return signals


def detect_channel_breakout(
        candles: Sequence[Candle]) -> Optional[ChannelBreakoutSignal]:
    """Signal on the last closed bar, or None (board/live shape)."""
    signals = detect_channel_breakouts(candles)
    if signals and signals[-1].signal_index == len(candles) - 1:
        return signals[-1]
    return None
