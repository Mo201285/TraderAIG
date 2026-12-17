"""Hutchinson channel-breakout detector: lab + board + simulation.

Exact sealed card ``sci-hutchinson-currency-channel-momentum``:
20-bar channel, 0.1 ATR(14) margin, EMA50 4-bar slope, next-bar-open
entry, 2 ATR stop from the filled entry, 3R target, 48-bar time exit.
Research only -- no registry, promotion, clearance or live authority.
"""
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.contracts import Candle, TradeDirection  # noqa: E402
from intelligence.channel_breakout import (  # noqa: E402
    detect_channel_breakout,
    detect_channel_breakouts,
)
from operations.live_stream_simulation import (  # noqa: E402
    SimulationConfig,
    SimulationCriteria,
    run_live_stream_simulation,
)
from research.strategy_lab.contracts import (  # noqa: E402
    ExitModel,
    ExitReason,
    StrategyFamily,
    TriggerModel,
)
from research.strategy_lab.features import extract_features  # noqa: E402
from research.strategy_lab.genome import generate_variants  # noqa: E402
from research.strategy_lab.runner import StrategyRunner  # noqa: E402
from schools.board import SchoolBoard  # noqa: E402
from schools.channel_breakout import channel_breakout_school  # noqa: E402
from schools.registry import APPROVED_SCHOOL_IDS, by_id  # noqa: E402

BASE = 1767225600.0


def _bar(i, close, symbol="EURUSD", timeframe="M15", open_=None,
         high=None, low=None):
    return Candle(
        symbol=symbol, timeframe=timeframe, time=BASE + i * 900,
        open=close if open_ is None else open_,
        high=close + 0.01 if high is None else high,
        low=close - 0.01 if low is None else low,
        close=close, volume=10.0, tick_volume=10.0)


def _breakout_series(held_bars=60, entry_open=100.75):
    """55 gently rising bars, one breakout close, then flat held bars."""
    candles = [_bar(i, 100.0 + i * 0.01) for i in range(55)]
    signal_close = candles[-1].close + 0.20
    candles.append(_bar(55, signal_close, open_=candles[-1].close,
                        high=signal_close + 0.01,
                        low=candles[-1].close - 0.01))
    for j in range(held_bars):
        candles.append(_bar(56 + j, entry_open, open_=entry_open,
                            high=entry_open + 0.01, low=entry_open - 0.01))
    return candles


def test_detector_exact_long_signal_terms():
    candles = _breakout_series()
    signal = detect_channel_breakout(candles[:56])
    assert signal is not None
    assert signal.direction == "long"
    assert signal.signal_index == 55
    assert signal.breakout_atr >= 0.1
    assert signal.ema50_slope > 0
    assert signal.stop_distance == 2.0 * signal.atr
    assert signal.target_r == 3.0
    assert signal.max_bars == 48
    assert signal.entry_model == "next_bar_open"


def test_detector_no_signal_without_margin_or_slope():
    flat = [_bar(i, 100.0) for i in range(80)]
    assert detect_channel_breakouts(flat) == []
    # Warm-up is part of the card: no signal before index 50.
    assert detect_channel_breakouts(_breakout_series()[:50]) == []


def test_school_research_only_and_card_cells():
    candles = _breakout_series()[:56]
    evid = channel_breakout_school.evaluate(candles, "EURUSD", now=BASE)
    assert len(evid.suggestions) == 1
    sug = evid.suggestions[0]
    assert sug.direction is TradeDirection.LONG
    assert sug.meta["entry_model"] == "next_bar_open"
    assert sug.meta["target_r"] == 3.0
    assert sug.meta["max_bars"] == 48
    assert sug.meta["stop_distance"] > 0
    assert sug.meta["live_effect"] == "none"
    # Outside the card's symbols/timeframes: named refusal, no suggestion.
    assert channel_breakout_school.evaluate(
        candles, "BTCUSD", now=BASE).suggestions == []
    m1 = [_bar(i, c.close, timeframe="M1") for i, c in enumerate(candles)]
    assert channel_breakout_school.evaluate(
        m1, "EURUSD", now=BASE).suggestions == []
    # Registered on the board as research, never approved/live.
    assert by_id("channel_breakout") is channel_breakout_school
    assert "channel_breakout" not in APPROVED_SCHOOL_IDS
    assert channel_breakout_school.status.value == "research"


def test_board_source_isolation_selects_channel_research():
    candles = _breakout_series()[:56]
    board = SchoolBoard(timeframe="M15",
                        allowed_source_ids={"channel_breakout"})
    delib = board.deliberate(candles, "EURUSD", now=BASE + 56 * 900)
    assert delib.selected is not None
    assert delib.selected.school_id == "channel_breakout"
    assert delib.selected.meta.get("research") is True


def test_lab_genome_is_one_exact_variant():
    variants = generate_variants(
        StrategyFamily.CHANNEL_BREAKOUT, "GBPUSD", timeframe="H1")
    assert len(variants) == 1
    definition = variants[0].definition
    assert definition.trigger_model is TriggerModel.NEXT_BAR_OPEN
    assert definition.exit_model is ExitModel.FIXED_R_TIME_STOP
    assert definition.params["channel_bars"] == 20.0
    assert definition.params["ema_period"] == 50.0
    assert definition.params["atr_period"] == 14.0
    assert definition.params["min_breakout_atr"] == 0.1
    assert definition.params["sl_atr"] == 2.0
    assert definition.params["min_rr"] == 3.0
    assert definition.params["time_stop_bars"] == 48.0


def test_lab_runner_next_bar_entry_and_48_bar_time_exit():
    candles = _breakout_series(held_bars=60, entry_open=100.75)
    variant = generate_variants(
        StrategyFamily.CHANNEL_BREAKOUT, "EURUSD", timeframe="M15")[0]
    rows = extract_features(candles, "EURUSD")
    assert any(r.channel_direction == "long" for r in rows)
    result = StrategyRunner(spread=0.0).run(candles, rows, variant, "t")
    assert result.trade_count == 1
    obs = result.observations[0]
    # Filled at the bar AFTER the signal, at its open -- not signal close.
    assert obs.entry_time == candles[56].time
    assert obs.entry_price == 100.75
    # Flat held bars: neither stop nor 3R target, so the 48th held bar
    # (entry_index + 47) closes the trade at its close.
    assert obs.exit_reason is ExitReason.TIME_STOP
    assert obs.exit_time == candles[56 + 47].time
    assert obs.exit_price == 100.75


class _CardBoard:
    """Board stub emitting card terms in suggestion meta."""

    def deliberate(self, candles, symbol, now=None):
        close = candles[-1].close
        selected = SimpleNamespace(
            school_id="channel_breakout", pattern="channel_breakout",
            direction=TradeDirection.LONG,
            stop_loss=close - 0.002, take_profit=[close + 0.006],
            meta={"stop_distance": 0.002, "target_r": 3.0, "max_bars": 3})
        return SimpleNamespace(selected=selected, blocked=False,
                               blocked_by="")


def test_simulation_time_exit_and_fill_bound_geometry():
    bars = []
    for i in range(40):
        bars.append({"time": BASE + i * 900, "open": 1.10,
                     "high": 1.1001, "low": 1.0999, "close": 1.10})
    report = run_live_stream_simulation(
        strategy_id="eurusd:channel_breakout:v0:m15", symbol="EURUSD",
        venue="mt5", bars=bars, board=_CardBoard(), now=BASE + 40 * 900,
        criteria=SimulationCriteria(min_trades=1, min_window_days=0,
                                    min_oos_days=0),
        config=SimulationConfig(warmup_bars=2, inject_every_n_bars=0,
                                one_position_only=True))
    assert report["trades"], report["refusals"]
    first = report["trades"][0]
    assert first["exit_reason"] == "time_stop"
    # Entry bar + 2 more held bars = 3 held bars, exit at that close.
    entry_i = int((__import__("datetime").datetime.strptime(
        first["entry_time"], "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=__import__("datetime").timezone.utc).timestamp()
        - BASE) // 900)
    exit_i = int((__import__("datetime").datetime.strptime(
        first["exit_time"], "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=__import__("datetime").timezone.utc).timestamp()
        - BASE) // 900)
    assert exit_i - entry_i == 2
    # Stop/target recomputed from the filled entry (slippage included).
    assert abs((first["entry"] - first["stop"]) - 0.002) < 1e-9
    assert abs((first["target"] - first["entry"]) - 0.006) < 1e-9
