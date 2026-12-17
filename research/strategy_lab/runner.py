"""Strategy variant runner (STRATEGY_LAB_SPEC.md 7.3).

Event-driven, deterministic replay of one variant over aligned
(candle, FeatureRow) pairs. Trades are sized in R (price risk unit), so every
observation is asset-agnostic and directly comparable.

Rules that keep it honest:
- Entry executes at the signal bar close (no next-bar bias either way),
  or on a confirm/retest bar per the trigger model.
- Stop competes with target intrabar; a tie resolves to the stop.
- Nothing reads the future: every feature used is resolved on bars <= entry.
- cost_r is subtracted from each realized R (spread/slippage headroom).
- fee_rate (CEX leg) charges each trade its own round-trip fee in R
  via cost_model.fee_r(entry, sl_dist) -- per trade, never a flat
  per-asset average, which understates the mean fee paid.
- spread (MT5 leg) charges each trade its own spread cost in R via
  cost_model.spread_r(spread, sl_dist) from the symbol's dated
  reference spread -- per trade, so a narrow-stop variant pays for
  its geometry on every trade, exactly as the CEX leg pays fees.
- fee-aware geometry (CEX generation, wider-stop design 1.4):
  with ``min_stop_pct`` set, a signal whose stop is below that
  fraction of entry is rejected by name before it can open, and
  with ``min_target_rr`` set no target below that multiple of
  the stop is accepted. Rejections are counted by reason on the
  result, never silently dropped. Both default off, so the MT5
  leg and legacy reconstruction stay byte-identical.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

from core.contracts import Candle
from intelligence.channel_breakout import detect_channel_breakouts
from .contracts import (
    ExitModel,
    ExitReason,
    OosSplit,
    StrategyFamily,
    StrategyVariant,
    TradeObservation,
    TriggerModel,
)
from .cost_model import (
    STOP_TOO_NARROW_REASON,
    TARGET_RR_TOO_LOW_REASON,
)
from .cost_model import fee_r as _fee_r
from .cost_model import spread_r as _spread_r
from .features import FeatureRow
from .genome import VariantSpec
from .models import family_for
from .replay import ReplayEngine

RETEST_BARS = 3
TRAIL_FRACTION = 0.5


class _Position:
    __slots__ = (
        "row", "direction", "entry", "entry_time", "entry_bar", "sl", "tp",
        "sl_dist", "original_sl", "mf", "mae", "used_bars", "time_stop",
    )

    def __init__(self, row: FeatureRow, direction: str, entry: float,
                 entry_time: float, entry_bar: int, sl: float,
                 tp: Optional[float], sl_dist: float, time_stop: int) -> None:
        self.row = row
        self.direction = direction
        self.entry = entry
        self.entry_time = entry_time
        self.entry_bar = entry_bar
        self.sl = sl
        self.tp = tp
        self.sl_dist = sl_dist
        self.original_sl = sl
        self.mf = 0.0          # max favourable distance (price units)
        self.mae = 0.0         # max adverse distance (price units)
        self.used_bars = 0     # closed bars while in position
        self.time_stop = time_stop

    def realize(self, exit_price: float, reason: ExitReason,
                candles: Sequence[Candle], split_index, cost_r, variant,
                walkforward_window: int = 0,
                fee_rate: float = 0.0,
                spread: float = 0.0) -> TradeObservation:
        signed = 1.0 if self.direction == "long" else -1.0
        trade_fee_r = (_fee_r(self.entry, self.sl_dist, fee_rate)
                       if fee_rate else 0.0)
        trade_spread_r = (_spread_r(spread, self.sl_dist)
                          if spread else 0.0)
        realized = ((exit_price - self.entry) / self.sl_dist * signed
                    - cost_r - trade_fee_r - trade_spread_r)
        return TradeObservation(
            experiment_id=variant.strategy_id,
            strategy_id=variant.strategy_id,
            family=variant.family,
            variant_hash=variant.variant_hash,
            asset=variant.asset,
            htf_tf=variant.definition.htf_tf,
            setup_tf=variant.definition.setup_tf,
            trigger_tf=variant.definition.trigger_tf,
            session=self.row.session,
            weekday=self.row.weekday,
            regime=self.row.regime,
            volatility_bucket=self.row.volatility_bucket,
            spread_bucket=self.row.spread_bucket,
            entry_type="matrix_pool",
            sl_model=variant.definition.exit_model.value,
            tp_model=variant.definition.trigger_model.value,
            pattern_geometry="",
            macro_state="",
            mfe_r=round(self.mf / self.sl_dist * signed, 4),
            mae_r=round(-self.mae / self.sl_dist * signed, 4),
            exit_reason=reason,
            oos_split=(OosSplit.OUT_OF_SAMPLE
                       if split_index is not None and self.entry_bar >= split_index
                       else OosSplit.IN_SAMPLE),
            walkforward_window=walkforward_window,
            pnl=round(realized, 4),
            r_multiple=round(realized, 4),
            entry_time=self.entry_time,
            exit_time=candles[-1].time,
            entry_price=round(self.entry, 6),
            exit_price=round(exit_price, 6),
            direction=self.direction,
            sl_dist=round(self.sl_dist, 6),
            fee_r=round(trade_fee_r, 6),
            spread_r=round(trade_spread_r, 6),
        )


@dataclass
class RunResult:
    run_id: str
    variant_hash: str
    trade_count: int
    observations: List[TradeObservation] = field(default_factory=list)
    equity: List[float] = field(default_factory=list)
    realized_rs: List[float] = field(default_factory=list)
    #: Fee-aware geometry rejections by named reason (CEX
    #: generation); empty when the geometry floors are off.
    geometry_rejections: Dict[str, int] = field(default_factory=dict)


class StrategyRunner:
    """Deterministic per-variant replay sweep."""

    def __init__(self, cost_r: float = 0.0,
                 fee_rate: float = 0.0,
                 spread: float = 0.0,
                 min_stop_pct: float = 0.0,
                 min_target_rr: float = 0.0) -> None:
        if min_stop_pct < 0 or min_target_rr < 0:
            raise ValueError(
                "geometry floors must be non-negative, got "
                "min_stop_pct=%r min_target_rr=%r"
                % (min_stop_pct, min_target_rr))
        # Fee-aware geometry floors (CEX generation only; the
        # generation path passes cost_model.MIN_SIGNAL_STOP_PCT /
        # MIN_TARGET_RR). 0.0 = off, legacy behaviour.
        self.min_stop_pct = float(min_stop_pct)
        self.min_target_rr = float(min_target_rr)
        self.cost_r = cost_r
        # Per-side fee rate (CEX leg); 0.0 = no fee model.
        self.fee_rate = fee_rate
        # Reference spread in price units (MT5 leg); 0.0 = no
        # spread model (behaviour byte-identical to before this
        # parameter). The generation path always passes the
        # symbol's dated reference spread and refuses a symbol
        # that has none -- never a silent zero there.
        self.spread = spread


    def _run_channel_breakout(
        self,
        candles: Sequence[Candle],
        rows: Sequence[FeatureRow],
        variant: StrategyVariant,
        run_id: str,
        split_index: Optional[int] = None,
        walkforward_window: int = 0,
    ) -> RunResult:
        """Exact sealed-card replay: next-bar open, 2 ATR stop from the
        filled entry, 3R target, 48-held-bar time exit at the close.

        Stop wins a same-bar stop/target tie; the entry bar itself is
        managed; a signal on the exit bar may enter the next bar
        (``signal_index < busy_until`` is the only overlap refusal) --
        identical semantics to the card runner behind the Instabox
        evidence, so lab metrics reproduce it number for number.
        """
        params = variant.definition.params
        signals = detect_channel_breakouts(
            candles,
            channel_bars=int(params.get("channel_bars", 20)),
            ema_period=int(params.get("ema_period", 50)),
            ema_slope_bars=int(params.get("ema_slope_bars", 4)),
            atr_period=int(params.get("atr_period", 14)),
            min_breakout_atr=float(params.get("min_breakout_atr", 0.1)),
            stop_atr=float(params.get("sl_atr", 2.0)),
            target_r=float(params.get("min_rr", 3.0)),
            max_bars=int(params.get("time_stop_bars", 48)),
        )
        row_by_time: Dict[float, FeatureRow] = {r.time: r for r in rows}
        obs: List[TradeObservation] = []
        equity = [0.0]
        busy_until = -1
        for signal in signals:
            entry_index = signal.signal_index + 1
            if entry_index >= len(candles) or signal.signal_index < busy_until:
                continue
            sign = 1.0 if signal.direction == "long" else -1.0
            entry = candles[entry_index].open
            sl_dist = signal.stop_distance
            if sl_dist <= 0:
                continue
            if (self.min_stop_pct > 0
                    and sl_dist / entry < self.min_stop_pct):
                continue
            sl = entry - sign * sl_dist
            tp = entry + sign * signal.target_r * sl_dist
            row = row_by_time.get(candles[signal.signal_index].time)
            if row is None:
                continue
            pos = _Position(
                row, signal.direction, entry, candles[entry_index].time,
                entry_index, sl, tp, sl_dist, signal.max_bars)
            last_index = min(len(candles) - 1,
                             entry_index + signal.max_bars - 1)
            exit_price = candles[last_index].close
            reason = (ExitReason.TIME_STOP
                      if last_index == entry_index + signal.max_bars - 1
                      else ExitReason.END_OF_SAMPLE)
            exit_index = last_index
            for j in range(entry_index, last_index + 1):
                bar = candles[j]
                if signal.direction == "long":
                    pos.mf = max(pos.mf, bar.high - entry)
                    pos.mae = max(pos.mae, entry - bar.low)
                    hit_sl = bar.low <= sl
                    hit_tp = bar.high >= tp
                else:
                    pos.mf = max(pos.mf, entry - bar.low)
                    pos.mae = max(pos.mae, bar.high - entry)
                    hit_sl = bar.high >= sl
                    hit_tp = bar.low <= tp
                if hit_sl:
                    exit_price, reason, exit_index = sl, ExitReason.STOP, j
                    break
                if hit_tp:
                    exit_price, reason, exit_index = tp, ExitReason.TARGET, j
                    break
            obs.append(pos.realize(
                exit_price, reason, candles[:exit_index + 1], split_index,
                self.cost_r, variant, walkforward_window,
                fee_rate=self.fee_rate, spread=self.spread))
            equity.append(round(equity[-1] + obs[-1].r_multiple, 4))
            busy_until = exit_index
        return RunResult(
            run_id=run_id,
            variant_hash=variant.variant_hash,
            trade_count=len(obs),
            observations=obs,
            equity=equity[1:],
            realized_rs=[o.r_multiple for o in obs],
            geometry_rejections={},
        )

    def run(
        self,
        candles: Sequence[Candle],
        rows: Sequence[FeatureRow],
        variant: StrategyVariant,
        run_id: str,
        split_index: Optional[int] = None,
        walkforward_window: int = 0,
    ) -> RunResult:
        if variant.family is StrategyFamily.CHANNEL_BREAKOUT:
            return self._run_channel_breakout(
                candles, rows, variant, run_id, split_index,
                walkforward_window)
        row_by_time: Dict[float, FeatureRow] = {r.time: r for r in rows}
        params = variant.definition.params
        spec = VariantSpec(
            trigger_model=variant.definition.trigger_model,
            exit_model=variant.definition.exit_model,
            min_rr=params.get("min_rr", 1.5),
            size_r=params.get("size_r", 1.0),
            sl_atr=params.get("sl_atr", 1.0),
            time_stop_bars=int(params.get("time_stop_bars", 6)),
            trail_after_r=params.get("trail_after_r", 1.2),
        )
        target_family = variant.family

        obs: List[TradeObservation] = []
        geometry_rejections: Dict[str, int] = {}

        def _reject(reason: str) -> None:
            geometry_rejections[reason] = (
                geometry_rejections.get(reason, 0) + 1)

        def _actual_stop_dist(direction: str, actual_entry: float,
                              sl: float,
                              tp: Optional[float]) -> Optional[float]:
            """Stop distance at the ACTUAL entry, or None+reason.

            Confirm/retest entries fill away from the signal bar,
            so the geometry that must carry the fee is the filled
            geometry: stop on the wrong side, below the floor, or
            a target compressed under the RR floor all reject by
            name instead of opening a trade the signal gate never
            approved.
            """
            signed = 1.0 if direction == "long" else -1.0
            dist = (actual_entry - sl) * signed
            if (actual_entry <= 0 or dist <= 0
                    or dist / actual_entry < self.min_stop_pct):
                _reject(STOP_TOO_NARROW_REASON)
                return None
            if tp is not None:
                # The design floor (1.5R), not the variant's
                # requested RR: a confirm fill toward the target
                # always compresses the requested multiple, and
                # the fee question is only whether 1.5R survives.
                tp_dist = (tp - actual_entry) * signed
                if tp_dist < self.min_target_rr * dist:
                    _reject(TARGET_RR_TOO_LOW_REASON)
                    return None
            return dist

        equity = [0.0]
        pos: Optional[_Position] = None
        pending_retest: Optional[dict] = None

        n = len(candles)
        i = 0
        while i < n:
            bar_i = candles[i]
            fr = row_by_time.get(bar_i.time)

            # ---- close out a stale pending-retest entry ---------------------
            if pending_retest is not None and pos is None:
                pr = pending_retest
                long_hit = (pr["direction"] == "long" and bar_i.low <= pr["entry"]
                            and bar_i.close >= pr["entry"])
                short_hit = (pr["direction"] == "short" and bar_i.high >= pr["entry"]
                             and bar_i.close <= pr["entry"])
                if long_hit or short_hit:
                    sl_dist = pr["sl_dist"]
                    if self.min_stop_pct > 0:
                        sl_dist = _actual_stop_dist(
                            pr["direction"], bar_i.close, pr["sl"],
                            pr["tp"])
                    if sl_dist is not None:
                        pos = _Position(
                            fr, pr["direction"], bar_i.close,
                            bar_i.time, i, pr["sl"], pr["tp"],
                            sl_dist, pr["time_stop"])
                    pending_retest = None
                elif i - pr["bar"] > RETEST_BARS:
                    pending_retest = None

            # ---- manage an open position ------------------------------------
            if pos is not None:
                if pos.direction == "long":
                    pos.mf = max(pos.mf, bar_i.high - pos.entry)
                    pos.mae = max(pos.mae, pos.entry - bar_i.low)
                    hit_tp = pos.tp is not None and bar_i.high >= pos.tp
                    hit_sl = bar_i.low <= pos.sl
                else:
                    pos.mf = max(pos.mf, pos.entry - bar_i.low)
                    pos.mae = max(pos.mae, bar_i.high - pos.entry)
                    hit_tp = pos.tp is not None and bar_i.low <= pos.tp
                    hit_sl = bar_i.high >= pos.sl

                exit_price: Optional[float] = None
                reason = ExitReason.END_OF_SAMPLE
                if hit_sl and hit_tp:
                    exit_price, reason = pos.sl, ExitReason.STOP
                elif hit_sl:
                    exit_price, reason = pos.sl, ExitReason.STOP
                elif hit_tp:
                    exit_price, reason = pos.tp, ExitReason.TARGET

                if exit_price is None and (
                        spec.exit_model is ExitModel.STRUCTURE_TRAIL
                        and pos.mf / pos.sl_dist >= spec.trail_after_r):
                    if pos.direction == "long":
                        pos.sl = max(
                            pos.original_sl,
                            min(pos.entry + (TRAIL_FRACTION * pos.mf),
                                pos.entry + pos.sl_dist))
                        if bar_i.low <= pos.sl:
                            exit_price, reason = pos.sl, ExitReason.TRAIL_STOP
                    else:
                        pos.sl = min(
                            pos.original_sl,
                            max(pos.entry - (TRAIL_FRACTION * pos.mf),
                                pos.entry - pos.sl_dist))
                        if bar_i.high >= pos.sl:
                            exit_price, reason = pos.sl, ExitReason.TRAIL_STOP

                if exit_price is None and (
                        spec.exit_model in (ExitModel.TIME_STOP,
                                            ExitModel.FIXED_R_TIME_STOP)
                        and pos.used_bars >= spec.time_stop_bars):
                    exit_price, reason = bar_i.close, ExitReason.TIME_STOP

                pos.used_bars += 1
                if exit_price is not None:
                    if pos.direction == "long":
                        pos.mae = max(pos.mae, pos.entry - bar_i.low)
                    else:
                        pos.mae = max(pos.mae, bar_i.high - pos.entry)
                    obs.append(pos.realize(exit_price, reason, candles[: i + 1],
                                           split_index, self.cost_r, variant,
                                           walkforward_window,
                                           fee_rate=self.fee_rate,
                                           spread=self.spread))
                    equity.append(round(equity[-1] + obs[-1].r_multiple, 4))
                    pos = None
                i += 1
                continue

            # ---- entry logic -------------------------------------------------
            if fr is not None and (
                fr.matrix_trade
                and family_for(fr.matrix_best_family) == target_family
                and fr.event_direction in ("long", "short")
                and (not variant.definition.sessions
                     or fr.session in variant.definition.sessions)
                and (not variant.definition.regimes_allowed
                     or fr.regime in variant.definition.regimes_allowed)
            ):
                direction = fr.event_direction
                sign = 1.0 if direction == "long" else -1.0
                sl_dist = max(fr.atr * spec.sl_atr, 1e-9)
                entry = fr.close
                sl = entry - sign * sl_dist
                rr_floor = max(spec.min_rr, self.min_target_rr)
                # Per-signal geometry gate (design 1.4): reject
                # before any target/trigger work, by name.
                geometry_ok = True
                if self.min_stop_pct > 0 and (
                        entry <= 0
                        or sl_dist / entry < self.min_stop_pct):
                    _reject(STOP_TOO_NARROW_REASON)
                    geometry_ok = False
                tp: Optional[float] = None
                if spec.exit_model is ExitModel.LIQUIDITY_TARGET:
                    # Legacy accepts the nearest pool beyond 0.2R;
                    # fee-aware geometry accepts only the nearest
                    # pool at or beyond the RR floor, else falls
                    # back to the floor multiple -- never a near
                    # target against a wide stop.
                    min_tp = (rr_floor if self.min_target_rr > 0
                              else 0.2) * sl_dist
                    if direction == "long" and fr.buy_above:
                        tp = next(
                            (c for c in sorted(fr.buy_above)
                             if (c - entry) > min_tp
                             or (self.min_target_rr > 0
                                 and (c - entry) >= min_tp)),
                            None)
                    elif direction == "short" and fr.sell_below:
                        tp = next(
                            (c for c in sorted(fr.sell_below,
                                               reverse=True)
                             if (entry - c) > min_tp
                             or (self.min_target_rr > 0
                                 and (entry - c) >= min_tp)),
                            None)
                    if tp is None:
                        tp = entry + sign * rr_floor * sl_dist
                elif spec.exit_model in (ExitModel.FIXED_R,
                                         ExitModel.FIXED_R_TIME_STOP):
                    tp = entry + sign * rr_floor * sl_dist

                if not geometry_ok:
                    pass
                elif spec.trigger_model is TriggerModel.RETEST_CONFIRM:
                    pending_retest = {
                        "direction": direction, "entry": entry, "bar": i,
                        "sl": sl, "tp": tp, "sl_dist": sl_dist,
                        "time_stop": spec.time_stop_bars,
                    }
                elif spec.trigger_model is TriggerModel.CLOSE_CONFIRM:
                    if i + 1 < n:
                        nxt = candles[i + 1]
                        confirmed = (direction == "long" and nxt.close > fr.close) or (
                            direction == "short" and nxt.close < fr.close)
                        if confirmed:
                            actual_dist = sl_dist
                            if self.min_stop_pct > 0:
                                actual_dist = _actual_stop_dist(
                                    direction, nxt.close, sl, tp)
                            if actual_dist is not None:
                                pos = _Position(
                                    fr, direction, nxt.close,
                                    nxt.time, i + 1, sl, tp,
                                    actual_dist, spec.time_stop_bars)
                else:  # ZONE_TOUCH / M1_REFINEMENT
                    pos = _Position(fr, direction, entry, fr.time, i, sl, tp,
                                    sl_dist, spec.time_stop_bars)
            i += 1

        # ---- force-close any open position at the end of the series ---------
        if pos is not None:
            last = candles[-1]
            obs.append(pos.realize(last.close, ExitReason.END_OF_SAMPLE,
                                   candles, split_index, self.cost_r, variant,
                                   walkforward_window,
                                   fee_rate=self.fee_rate,
                                   spread=self.spread))
            equity.append(round(equity[-1] + obs[-1].r_multiple, 4))

        return RunResult(
            run_id=run_id,
            variant_hash=variant.variant_hash,
            trade_count=len(obs),
            observations=obs,
            equity=equity[1:],
            realized_rs=[o.r_multiple for o in obs],
            geometry_rejections=geometry_rejections,
        )


def run_variant(
    candles: Sequence[Candle],
    variant: StrategyVariant,
    windows=(),
    minute_of_day=None,
    oos_ratio: float = 0.3,
    cost_r: float = 0.0,
    run_id: str = "manual",
    fee_rate: float = 0.0,
    spread: float = 0.0,
    min_stop_pct: float = 0.0,
    min_target_rr: float = 0.0,
) -> RunResult:
    """Convenience: extract features and sweep one variant across the series.

    `windows` / `minute_of_day` come from schools.pulse (see extract_features).
    Returns the RunResult with oos-tagged trades.
    """
    from .features import extract_features

    engine = ReplayEngine()
    engine.load_series(candles)
    _, _, split = engine.split_series(oos_ratio)
    rows = extract_features(candles, variant.asset, windows, None, minute_of_day)
    return StrategyRunner(cost_r=cost_r, fee_rate=fee_rate,
                          spread=spread, min_stop_pct=min_stop_pct,
                          min_target_rr=min_target_rr).run(
        candles, rows, variant,
                                             run_id=run_id, split_index=split,
                                             walkforward_window=0)
