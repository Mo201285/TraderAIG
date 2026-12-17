"""Live-stream simulation gate (design adopted 2026-12-15).

The lab measures the strategy as written; December proved the live
stream is a different object (SchoolBoard selection on M15 under a
legacy name, governance/risk vetoes, stale bars, execution-time
spread). This gate replays the live pipeline itself -- the real
``SchoolBoard.deliberate``, geometry/cost/risk refusals under their
live names -- bar by bar over venue bars only, with stressed costs,
simulated latency, and injected stale/gap bars, against criteria
registered before the run. Passing opens the governance decision;
it never grants clearance. December's active clearance is protected:
the adoption block in ``operations.lab_cycle_hook`` applies to NEW
entries only, never to an already-active entry's update.

Forks as recommended in the design: mandatory for paper and live,
90-day window (30 out-of-sample), 1.5x spread stress when no actual
spread is recorded, 60-day pass validity.
"""
from __future__ import annotations

import hashlib
import math
import os
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from core.contracts import Candle, TradeDirection

#: Named refusal / failure codes (closed vocabulary, live names kept).
VENUE_BARS_REQUIRED = "venue_bars_required"
BARS_STALE = "bars_stale"
BARS_GAP = "bars_gap"
SPREAD_REFERENCE_MISSING = "spread_reference_missing"
SIMULATION_MISSING = "live_stream_simulation_missing"
SIMULATION_FAILED = "live_stream_simulation_failed"
SIMULATION_EXPIRED = "live_stream_simulation_expired"
SIMULATION_STRATEGY_MISMATCH = "live_stream_simulation_strategy_mismatch"
SIMULATION_CRITERIA_WEAKENED = "live_stream_simulation_criteria_weakened"
SIMULATION_STALE_EXECUTION = "live_stream_simulation_stale_execution"

VENUE_SOURCES = ("venue", "mt5", "cex", "terminal", "exchange")
TIMEFRAME_SECONDS = {"M15": 900, "H1": 3600}
PASS_VALIDITY_DAYS = 60


@dataclass(frozen=True)
class SimulationCriteria:
    """Pre-registered pass criteria; weakening any is a new run."""

    min_trades: int = 30
    min_ev_r: float = 0.0          # strictly greater
    min_pf: float = 1.1            # strictly greater
    max_drawdown_pct: float = 8.0  # strictly less
    min_window_days: float = 90.0
    min_oos_days: float = 30.0
    max_stale_executions: int = 0


@dataclass(frozen=True)
class SimulationConfig:
    """Documented account/cost assumptions, recorded in the report."""

    starting_balance: float = 100000.0
    risk_pct_per_trade: float = 1.0
    daily_loss_limit_pct: float = 3.0
    trailing_drawdown_limit_pct: float = 10.0
    one_position_only: bool = True
    spread_stress_multiple: float = 1.5
    mt5_slippage_spread_multiple: float = 0.25
    cex_slippage_rate: float = 0.0005
    mt5_latency_seconds: float = 5.0
    cex_latency_seconds: float = 2.0
    inject_every_n_bars: int = 500
    warmup_bars: int = 60
    history_window: int = 300


@dataclass
class _Bar:
    time: float
    open: float
    high: float
    low: float
    close: float
    spread: Optional[float] = None
    injected: Optional[str] = None  # BARS_STALE / BARS_GAP when injected


@dataclass
class _Position:
    direction: int  # +1 long, -1 short
    entry: float
    stop: float
    target: Optional[float]
    sl_dist: float
    cost_r: float
    entry_time: float
    signal_time: float
    school_id: str = ""
    pattern: str = ""
    injected_entry: bool = False
    entry_index: int = -1
    max_bars: Optional[int] = None


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(
        float(epoch), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(text: Any) -> Optional[float]:
    try:
        dt = datetime.strptime(str(text), "%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError):
        return None
    return dt.replace(tzinfo=timezone.utc).timestamp()


def pipeline_fingerprint() -> str:
    """Hash of the live pipeline files this gate replays, so a pass
    is tied to the board/cost logic that produced it."""
    digest = hashlib.sha256()
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for rel in ("schools/board.py",
                "schools/channel_breakout.py",
                "intelligence/channel_breakout.py",
                "research/strategy_lab/cost_model.py",
                "operations/live_stream_simulation.py"):
        try:
            with open(os.path.join(root, rel), "rb") as handle:
                digest.update(handle.read())
        except OSError:
            digest.update(rel.encode("utf-8"))
    return digest.hexdigest()


def _normalise_bars(bars: Sequence[Any]) -> List[_Bar]:
    out: List[_Bar] = []
    for raw in bars:
        if isinstance(raw, dict):
            get = raw.get
        else:
            get = lambda key, _r=raw: getattr(_r, key, None)  # noqa: E731
        spread = get("spread")
        out.append(_Bar(
            time=float(get("time")), open=float(get("open")),
            high=float(get("high")), low=float(get("low")),
            close=float(get("close")),
            spread=(None if spread is None else float(spread))))
    out.sort(key=lambda b: b.time)
    for prev, cur in zip(out, out[1:]):
        if cur.time <= prev.time:
            raise ValueError("non-chronological venue bars at %s -> %s"
                             % (prev.time, cur.time))
    return out


def _inject_faults(bars: List[_Bar], every: int) -> None:
    """Deterministic stale/gap injection: every Nth bar alternates
    stale (presented 2x timeframe late) and gap (interval skipped).
    The harness must refuse these by name; executing on one is a
    full gate failure however profitable the run."""
    if every <= 0:
        return
    count = 0
    for index, bar in enumerate(bars):
        if (index + 1) % every == 0:
            bar.injected = BARS_STALE if count % 2 == 0 else BARS_GAP
            count += 1


def run_live_stream_simulation(
        *, strategy_id: str, symbol: str, venue: str,
        bars: Sequence[Any], bar_source: str = "venue",
        criteria: SimulationCriteria = SimulationCriteria(),
        config: SimulationConfig = SimulationConfig(),
        board: Any = None,
        now: Optional[float] = None) -> Dict[str, Any]:
    """Replay the live pipeline over venue bars, bar by bar.

    ``board`` defaults to the real ``SchoolBoard`` for the strategy's
    tagged timeframe; tests may inject a stub with the same
    ``deliberate(candles, symbol, now=...)`` shape. The board only
    ever sees bars up to and including the current closed bar -- no
    lookahead by construction. A signal fills at the NEXT bar's open
    adjusted for slippage, never at the signal bar's close.
    """
    from research.strategy_lab.cost_model import (
        LEGACY_CLEARANCE_BLOCK_REASON, fee_r, reference_spread,
        timeframe_of_strategy_id)

    venue_key = str(venue or "").strip().lower()
    symbol_key = str(symbol or "").strip().upper()
    timeframe = timeframe_of_strategy_id(strategy_id)
    refusals: Counter = Counter()
    trades: List[Dict[str, Any]] = []
    base: Dict[str, Any] = {
        "schema": "live_stream_simulation/v1",
        "strategy_id": str(strategy_id),
        "symbol": symbol_key,
        "venue": venue_key,
        "timeframe": timeframe,
        "bar_source": str(bar_source or "").strip().lower(),
        "criteria": asdict(criteria),
        "config": asdict(config),
        "pipeline_fingerprint": pipeline_fingerprint(),
        "generated_at": _iso(now if now is not None
                             else datetime.now(timezone.utc).timestamp()),
    }
    if timeframe is None:
        return dict(base, passed=False,
                    reason=LEGACY_CLEARANCE_BLOCK_REASON,
                    refusals={LEGACY_CLEARANCE_BLOCK_REASON: 1},
                    trades=[], metrics={})
    if base["bar_source"] not in VENUE_SOURCES:
        return dict(base, passed=False, reason=VENUE_BARS_REQUIRED,
                    refusals={VENUE_BARS_REQUIRED: 1},
                    trades=[], metrics={})
    if venue_key not in ("mt5", "cex"):
        return dict(base, passed=False, reason="venue_unknown",
                    refusals={"venue_unknown": 1}, trades=[], metrics={})

    series = _normalise_bars(bars)
    _inject_faults(series, config.inject_every_n_bars)
    tf_seconds = TIMEFRAME_SECONDS[timeframe]
    if board is None:
        from schools.board import SchoolBoard
        # A channel-breakout strategy is measured on its own research
        # school alone (confirmers/gates still run); otherwise an
        # approved school's suggestion would be measured under this
        # strategy's name.
        family = str(strategy_id).split(":")[1] if ":" in str(strategy_id) else ""
        board = SchoolBoard(
            timeframe=timeframe,
            allowed_source_ids=(
                {"channel_breakout"} if family == "channel_breakout"
                else None))

    history: List[Candle] = []
    position: Optional[_Position] = None
    pending: Optional[Dict[str, Any]] = None
    balance_pct = 100.0
    peak_pct = 100.0
    max_dd_pct = 0.0
    day_key: Optional[str] = None
    day_pnl_pct = 0.0
    warmup_left = config.warmup_bars
    prev_time: Optional[float] = None
    stale_executions = 0
    injected = Counter()

    def close_position(pos: _Position, exit_price: float,
                       exit_time: float, why: str) -> None:
        nonlocal balance_pct, peak_pct, max_dd_pct, day_pnl_pct
        gross_r = pos.direction * (exit_price - pos.entry) / pos.sl_dist
        net_r = gross_r - pos.cost_r
        pnl_pct = net_r * config.risk_pct_per_trade
        balance_pct += pnl_pct
        day_pnl_pct += pnl_pct
        peak_pct = max(peak_pct, balance_pct)
        if peak_pct > 0:
            max_dd_pct = max(
                max_dd_pct, (peak_pct - balance_pct) / peak_pct * 100.0)
        trades.append({
            "direction": "long" if pos.direction > 0 else "short",
            "signal_time": _iso(pos.signal_time),
            "entry_time": _iso(pos.entry_time),
            "exit_time": _iso(exit_time),
            "entry": round(pos.entry, 8),
            "exit": round(exit_price, 8),
            "stop": round(pos.stop, 8),
            "target": (None if pos.target is None
                       else round(pos.target, 8)),
            "gross_r": round(gross_r, 6),
            "cost_r": round(pos.cost_r, 6),
            "net_r": round(net_r, 6),
            "exit_reason": why,
            "school_id": pos.school_id,
            "pattern": pos.pattern,
            "injected_entry": pos.injected_entry,
        })

    for bar_index, bar in enumerate(series):
        bar_day = _iso(bar.time)[:10]
        if bar_day != day_key:
            day_key = bar_day
            day_pnl_pct = 0.0

        # -- fill a pending signal at this bar's open (latency) --
        if pending is not None:
            signal = pending
            pending = None
            if bar.injected:
                refusals[bar.injected] += 1
            elif position is not None and config.one_position_only:
                refusals["position_open_on_symbol"] += 1
            else:
                direction = signal["direction"]
                slip = signal["slippage"]
                entry = bar.open + direction * slip
                stop = signal["stop"]
                target = signal["target"]
                if signal.get("stop_distance"):
                    # Card terms bind at the filled entry, not at the
                    # signal close (Hutchinson: 2 ATR stop, 3R target).
                    stop = entry - direction * signal["stop_distance"]
                    if signal.get("target_r"):
                        target = (entry + direction * signal["target_r"]
                                  * signal["stop_distance"])
                sl_dist = direction * (entry - stop)
                if sl_dist <= 0:
                    refusals["stop_invalid_after_latency"] += 1
                else:
                    if venue_key == "mt5":
                        cost_r = (signal["spread"] / sl_dist
                                  + 2.0 * slip / sl_dist)
                    else:
                        cost_r = (fee_r(entry, sl_dist)
                                  + 2.0 * slip / sl_dist)
                    position = _Position(
                        direction=direction, entry=entry, stop=stop,
                        target=target, sl_dist=sl_dist,
                        cost_r=cost_r, entry_time=bar.time,
                        signal_time=signal["signal_time"],
                        school_id=signal["school_id"],
                        pattern=signal["pattern"],
                        injected_entry=bool(bar.injected),
                        entry_index=bar_index,
                        max_bars=signal.get("max_bars"))
                    if bar.injected:
                        stale_executions += 1

        # -- manage the open position on this bar (SL first) --
        # Card positions (max_bars set) are also managed on their entry
        # bar and time-exit at the close of the max_bars-th held bar;
        # legacy positions keep the historical next-bar management.
        if position is not None and (
                bar.time > position.entry_time
                or position.max_bars is not None):
            pos = position
            hit_stop = (bar.low <= pos.stop if pos.direction > 0
                        else bar.high >= pos.stop)
            hit_target = (
                pos.target is not None
                and (bar.high >= pos.target if pos.direction > 0
                     else bar.low <= pos.target))
            if hit_stop:
                close_position(pos, pos.stop, bar.time, "stop_loss")
                position = None
            elif hit_target:
                close_position(pos, float(pos.target), bar.time,
                               "take_profit")
                position = None
            elif (pos.max_bars is not None and pos.entry_index >= 0
                    and bar_index - pos.entry_index + 1 >= pos.max_bars):
                close_position(pos, bar.close, bar.time, "time_stop")
                position = None

        # -- stream integrity: injected / real gap / stale --
        gap = (prev_time is not None
               and bar.time - prev_time > tf_seconds * 1.5)
        history.append(Candle(
            symbol=symbol_key, timeframe=timeframe, time=bar.time,
            open=bar.open, high=bar.high, low=bar.low,
            close=bar.close, volume=0.0, tick_volume=0.0))
        prev_time = bar.time
        if bar.injected:
            injected[bar.injected] += 1
            refusals[bar.injected] += 1
            warmup_left = config.warmup_bars
            continue
        if gap:
            refusals[BARS_GAP] += 1
            warmup_left = config.warmup_bars
            continue
        if warmup_left > 0:
            warmup_left -= 1
            continue

        # -- live pipeline on closed bars only --
        window = history[-config.history_window:]
        delib = board.deliberate(window, symbol_key,
                                 now=bar.time + tf_seconds)
        selected = getattr(delib, "selected", None)
        if selected is None:
            refusals["no_signal"] += 1
            continue
        if getattr(delib, "blocked", False):
            refusals[str(getattr(delib, "blocked_by", "") or "blocked")] += 1
            continue
        direction_value = getattr(selected.direction, "value",
                                  selected.direction)
        if direction_value == TradeDirection.FLAT.value:
            refusals["no_signal"] += 1
            continue
        direction = 1 if direction_value == TradeDirection.LONG.value else -1
        stop = float(selected.stop_loss)
        meta = getattr(selected, "meta", None) or {}
        stop_distance = meta.get("stop_distance")
        stop_distance = (float(stop_distance)
                         if stop_distance and float(stop_distance) > 0
                         else None)
        sl_dist_ref = (stop_distance if stop_distance is not None
                       else direction * (bar.close - stop))
        if sl_dist_ref <= 0:
            refusals["stop_invalid"] += 1
            continue
        if position is not None and config.one_position_only:
            refusals["position_open_on_symbol"] += 1
            continue
        if day_pnl_pct <= -config.daily_loss_limit_pct:
            refusals["daily_loss_limit"] += 1
            continue
        if peak_pct > 0 and (
                (peak_pct - balance_pct) / peak_pct * 100.0
                >= config.trailing_drawdown_limit_pct):
            refusals["risk_line_breach"] += 1
            continue

        # -- geometry + cost gates, live names --
        spread: Optional[float] = None
        if venue_key == "mt5":
            if bar.spread is not None and bar.spread > 0:
                spread = bar.spread
            else:
                try:
                    spread = (reference_spread(symbol_key)
                              * config.spread_stress_multiple)
                except ValueError:
                    refusals[SPREAD_REFERENCE_MISSING] += 1
                    continue
            if sl_dist_ref < 5.0 * spread:
                refusals["stop_too_narrow_for_spread"] += 1
                continue
            slippage = config.mt5_slippage_spread_multiple * spread
        else:
            if bar.close > 0 and sl_dist_ref / bar.close < 0.0075:
                refusals["stop_too_narrow_for_fees"] += 1
                continue
            slippage = config.cex_slippage_rate * bar.close

        targets = list(getattr(selected, "take_profit", []) or [])
        max_bars = meta.get("max_bars")
        pending = {
            "direction": direction,
            "stop": stop,
            "target": (float(targets[0]) if targets else None),
            "spread": spread,
            "slippage": slippage,
            "signal_time": bar.time,
            "school_id": str(getattr(selected, "school_id", "")),
            "pattern": str(getattr(selected, "pattern", "")),
            "stop_distance": stop_distance,
            "target_r": (float(meta["target_r"])
                         if meta.get("target_r") else None),
            "max_bars": (int(max_bars) if max_bars else None),
        }

    if position is not None and series:
        close_position(position, series[-1].close, series[-1].time,
                       "window_end")
        position = None

    window_days = ((series[-1].time - series[0].time) / 86400.0
                   if len(series) > 1 else 0.0)
    oos_start = (series[-1].time - criteria.min_oos_days * 86400.0
                 if series else 0.0)
    oos_trades = [t for t in trades
                  if (_parse_iso(t["entry_time"]) or 0) >= oos_start]
    net_rs = [t["net_r"] for t in trades]
    wins = sum(r for r in net_rs if r > 0)
    losses = -sum(r for r in net_rs if r < 0)
    pf = (wins / losses if losses > 0
          else (math.inf if wins > 0 else 0.0))
    ev_r = sum(net_rs) / len(net_rs) if net_rs else 0.0
    metrics = {
        "trades": len(trades),
        "ev_r": round(ev_r, 6),
        "pf": (None if math.isinf(pf) else round(pf, 6)),
        "pf_infinite": bool(math.isinf(pf)),
        "max_drawdown_pct": round(max_dd_pct, 6),
        "window_days": round(window_days, 4),
        "oos_days": criteria.min_oos_days,
        "oos_trades": len(oos_trades),
        "oos_ev_r": (round(sum(t["net_r"] for t in oos_trades)
                           / len(oos_trades), 6) if oos_trades else None),
        "bars": len(series),
        "window_start": _iso(series[0].time) if series else None,
        "window_end": _iso(series[-1].time) if series else None,
        "refusal_total": int(sum(refusals.values())),
        "gate_refusal_rate": (
            round(sum(refusals.values())
                  / max(1, sum(refusals.values()) + len(trades)), 6)),
    }
    checks = [
        {"name": "min_trades", "threshold": criteria.min_trades,
         "actual": len(trades), "passed": len(trades) >= criteria.min_trades},
        {"name": "ev_r", "threshold": criteria.min_ev_r,
         "actual": metrics["ev_r"], "passed": ev_r > criteria.min_ev_r},
        {"name": "pf", "threshold": criteria.min_pf,
         "actual": metrics["pf"], "passed": pf > criteria.min_pf},
        {"name": "max_drawdown_pct",
         "threshold": criteria.max_drawdown_pct,
         "actual": metrics["max_drawdown_pct"],
         "passed": max_dd_pct < criteria.max_drawdown_pct},
        {"name": "window_days", "threshold": criteria.min_window_days,
         "actual": metrics["window_days"],
         "passed": window_days >= criteria.min_window_days},
        {"name": "oos_window_present",
         "threshold": criteria.min_oos_days,
         "actual": metrics["window_days"],
         "passed": window_days >= criteria.min_oos_days},
        {"name": "stale_executions",
         "threshold": criteria.max_stale_executions,
         "actual": stale_executions,
         "passed": stale_executions <= criteria.max_stale_executions},
    ]
    passed = all(c["passed"] for c in checks)
    generated = _parse_iso(base["generated_at"]) or 0.0
    return dict(
        base, passed=passed,
        reason=None if passed else "criteria_not_met",
        checks=checks, metrics=metrics, trades=trades,
        refusals=dict(sorted(refusals.items())),
        injected={"stale": int(injected[BARS_STALE]),
                  "gap": int(injected[BARS_GAP]),
                  "executions_on_injected": stale_executions},
        latency_seconds=(config.mt5_latency_seconds
                         if venue_key == "mt5"
                         else config.cex_latency_seconds),
        valid_until=_iso(generated + PASS_VALIDITY_DAYS * 86400.0),
    )


def validate_simulation_evidence(
        evidence: Any, strategy_id: str,
        now: Optional[float] = None) -> Dict[str, Any]:
    """Adoption-side check: a NEW clearance needs a passing, current,
    unweakened simulation for this exact strategy in its evidence."""
    sim = (evidence.get("live_stream_simulation")
           if isinstance(evidence, dict) else None)
    if not isinstance(sim, dict) or not sim:
        return {"ok": False, "reason": SIMULATION_MISSING}
    if str(sim.get("strategy_id") or "") != str(strategy_id):
        return {"ok": False, "reason": SIMULATION_STRATEGY_MISMATCH}
    if sim.get("passed") is not True:
        return {"ok": False, "reason": SIMULATION_FAILED}
    injected = sim.get("injected") or {}
    if int(injected.get("executions_on_injected") or 0) > 0:
        return {"ok": False, "reason": SIMULATION_STALE_EXECUTION}
    if str(sim.get("bar_source") or "").lower() not in VENUE_SOURCES:
        return {"ok": False, "reason": VENUE_BARS_REQUIRED}
    crit = sim.get("criteria") or {}
    defaults = SimulationCriteria()
    weakened = (
        float(crit.get("min_trades") or 0) < defaults.min_trades
        or float(crit.get("min_pf") or 0) < defaults.min_pf
        or float(crit.get("max_drawdown_pct") or 999)
        > defaults.max_drawdown_pct
        or float(crit.get("min_window_days") or 0)
        < defaults.min_window_days
        or float(crit.get("min_oos_days") or 0) < defaults.min_oos_days
        or int(crit.get("max_stale_executions") or 0)
        > defaults.max_stale_executions)
    if weakened:
        return {"ok": False, "reason": SIMULATION_CRITERIA_WEAKENED}
    metrics = sim.get("metrics") or {}
    pf = metrics.get("pf")
    pf_ok = bool(metrics.get("pf_infinite")) or (
        pf is not None and float(pf) > defaults.min_pf)
    if (int(metrics.get("trades") or 0) < defaults.min_trades
            or float(metrics.get("ev_r") or 0) <= defaults.min_ev_r
            or not pf_ok
            or float(metrics.get("max_drawdown_pct") or 999)
            >= defaults.max_drawdown_pct
            or float(metrics.get("window_days") or 0)
            < defaults.min_window_days):
        return {"ok": False, "reason": SIMULATION_FAILED}
    valid_until = _parse_iso(sim.get("valid_until"))
    moment = (now if now is not None
              else datetime.now(timezone.utc).timestamp())
    if valid_until is None or valid_until < moment:
        return {"ok": False, "reason": SIMULATION_EXPIRED}
    return {"ok": True, "reason": None}
