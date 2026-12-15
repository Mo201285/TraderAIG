"""End-to-end Strategy Laboratory run (STRATEGY_LAB_SPEC.md 7.7).

Runs all matrix-variant combinations through the full pipeline:
  candles → features → runner → observations → validation → ranking → registry

Sources:
  mt5       – live terminal (candles per asset on the generation
              frame, M15 by default)
  csv       – cached CSV files (same format as scripts/backtest.py)
  synthetic – deterministic random-walk for dry-run testing
  twelvedata – Twelve Data API (OHLCV for the provider's pairs; needs
               TWELVEDATA_API_KEY in the environment)

Usage:
    python scripts/strategy_lab_run.py --source synthetic --count 3000
    python scripts/strategy_lab_run.py --source mt5 --count 25000
    python scripts/strategy_lab_run.py --source twelvedata --count 3000
"""

from __future__ import annotations

import json
import random
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.contracts import Candle  # noqa: E402
from core.market_plane import (  # noqa: E402
    canonical_timeframe, is_known_timeframe)
from research.strategy_lab.contracts import (  # noqa: E402
    MATRIX_FAMILIES,
    DrawdownMode,
    DrawdownPolicy,
    OosSplit,
    PromotionStage,
    StrategyFamily,
    TradeObservation,
    ValidationReport,
    classify_venue,
)
from research.strategy_lab.cost_model import (  # noqa: E402
    DEFAULT_FEE_MODE,
    MIN_SIGNAL_STOP_PCT,
    MIN_TARGET_RR,
    TAGGED_TIMEFRAMES,
    cost_tag,
    fee_rate_for,
    geometry_gate,
    reference_spread,
    spread_cost_tag,
    spread_geometry_gate,
)
from research.strategy_lab.features import extract_features  # noqa: E402
from research.strategy_lab.genome import matrix_variants  # noqa: E402
from research.strategy_lab.observations import ObservationRecorder  # noqa: E402
from governance.identity import drawdown_policy as governance_drawdown_policy  # noqa: E402
from research.strategy_lab.ranking import rank_strategies  # noqa: E402
from research.strategy_lab.registry import StrategyRegistry  # noqa: E402
from research.strategy_lab.runner import StrategyRunner  # noqa: E402
from research.strategy_lab.validation import ValidationLab  # noqa: E402
from operations.pairs_provider import pairs_by_class  # noqa: E402


def _default_assets() -> tuple:
    """The lab's research universe, from the fixed pairs provider.

    The set is the provider's universe (forex + crypto + metal +
    indices), never hardcoded here, so a versioned change to
    ``operations/pairs.yaml`` reaches the lab without a code change.
    The order is the lab's historical convention (metal, crypto,
    forex, indices) so the original xauusd/btcusd pair still runs
    first. An unreadable provider yields no assets (fail-closed);
    ``run_all`` then refuses with "no assets selected".
    """
    assets: list = []
    for cls in ("metal", "crypto", "forex", "indices"):
        for sym in pairs_by_class(cls):
            low = str(sym).strip().lower()
            if low and low not in assets:
                assets.append(low)
    return tuple(assets)


# Research universe, from the fixed pairs provider (see _default_assets).
# The provider's pairs are the standard majors plus BTCUSD/XAUUSD, the
# terminal-verified indices and the terminal-verified cryptos; the lab
# researches the provider's pairs.
ASSETS = _default_assets()
DATA_DIR = ROOT / "research" / "strategy_lab" / "data"


def _resolve_drawdown_policy(out_dir: Path) -> DrawdownPolicy:
    """Interactive lab choice wins (persisted in results.json); otherwise the
    governance default applies so the lab stays WITH governance."""
    path = out_dir / "results.json"
    if path.exists():
        try:
            with open(path, "r", encoding="utf-8") as fh:
                d = json.load(fh).get("drawdown_policy")
            if d:
                return DrawdownPolicy(
                    mode=DrawdownMode(d["mode"]),
                    lab_cap_r=float(d.get("lab_cap_r", 3.0)),
                    gov_cap_r=float(d.get("gov_cap_r", 12.0)),
                    gov_override=bool(d.get("gov_override", False)),
                )
        except (KeyError, TypeError, ValueError, OSError):
            pass
    return governance_drawdown_policy()


#: Stages an automated generation run must never touch. A validated, paper
#: or production entry is governed: only ReviewLoop moves it, and only an
#: explicit governed reinstate brings a quarantined entry back.
_GENERATION_PROTECTED_STAGES = (
    PromotionStage.VALIDATED,
    PromotionStage.PAPER,
    PromotionStage.PRODUCTION,
    PromotionStage.QUARANTINED,
)


def _sync_registry_entry(registry: StrategyRegistry, sid: str,
                         variant_hash: str, family: StrategyFamily,
                         asset: str, report: ValidationReport,
                         generation_guard: bool = False,
                         venue: str = "mt5",
                         cost_model: Optional[Dict] = None,
                         timeframe: Optional[str] = None) -> None:
    """Register/refresh a strategy's entry from the current run's evidence.

    Always attaches the latest validation so the registry never carries a
    stale (earlier-run) report. Passing evidence may advance research and
    candidate entries to validated; paper and production transitions remain
    explicit operator actions.

    With ``generation_guard`` (the automated generation loop only), the
    run may write research/candidate stages and nothing else:

    * a governed entry (validated / paper / production / quarantined)
      is left completely untouched -- in particular a failing report
      can never quarantine a live paper strategy from an automated run;
    * a candidate entry gets its evidence refreshed but never advances
      past CANDIDATE -- VALIDATED and above are ReviewLoop's alone;
    * a research entry may advance to CANDIDATE on a passing report,
      which is the generation semantic itself (a passing new strategy
      is a candidate by definition), not a governed promotion.

    All mutations batch into a single registry write per call (see
    StrategyRegistry.batch_saves); the per-asset loop in run_all
    batches further to one write per asset. The entry is tagged
    with ``venue`` (``mt5`` or ``cex``); an asset whose derived
    venue (USDT suffix -> cex, else mt5) does not match ``venue``
    raises ValueError before any registry write.
    """
    expected_venue = classify_venue(asset)
    if str(venue or "mt5").strip().lower() != expected_venue:
        raise ValueError(
            "asset %s belongs to venue %s, not %s"
            % (asset, expected_venue, venue))
    # One write per variant: register + attach_validation + promote
    # used to cost up to three full registry rewrites each.
    with registry.batch_saves():
        existing = registry.get(sid)
        if (generation_guard and existing is not None
                and existing.stage in _GENERATION_PROTECTED_STAGES):
            return
        if existing is None:
            registry.register(sid, variant_hash, family, asset,
                               venue=venue, cost_model=cost_model,
                               timeframe=timeframe)
        else:
            # Pre-existing rows were registered before the classifier
            # existed (or before it could read their asset), so their
            # stored type can still be "unknown" even though the
            # classifier reads the symbol fine today. Re-derive it on
            # every run so a classifiable strategy never sits barred
            # from paper/production on a stale label. Typed rows are
            # untouched; the change is a label only, never a stage.
            registry.refresh_instrument_type(sid)
            registry.refresh_venue(sid)
            if cost_model is not None:
                # Fee-assumption context for the net numbers below;
                # a label only, never a stage move. Governed
                # entries returned above under the guard, untouched.
                registry.tag_cost_model(sid, cost_model)
        registry.attach_validation(sid, report)
        entry = registry.get(sid)
        if report.passed and entry:
            if generation_guard:
                if entry.stage is PromotionStage.RESEARCH:
                    registry.promote(sid, report)
            elif entry.stage in (
                    PromotionStage.RESEARCH, PromotionStage.CANDIDATE):
                registry.promote(sid, report)


# ---------------------------------------------------------------------------
# Candle loading
# ---------------------------------------------------------------------------

def load_csv(path: Path, symbol: str, timeframe: str) -> List[Candle]:
    import csv
    candles = []
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            candles.append(Candle(
                symbol=symbol, timeframe=timeframe,
                time=float(row["timestamp"]),
                open=float(row["open"]), high=float(row["high"]),
                low=float(row["low"]), close=float(row["close"]),
                volume=float(row.get("volume", 1.0) or 1.0),
                tick_volume=float(row.get("tick_volume",
                                          row.get("volume", 1.0) or 1.0)),
            ))
    return candles


def load_mt5(symbol: str, timeframe: str, count: int,
             start_pos: int = 0) -> List[Candle]:
    from execution.mt5_adapter import mt5_adapter
    if not mt5_adapter.connect():
        raise RuntimeError(
            f"MT5 unavailable: {mt5_adapter._last_error or 'no connection'}")
    candles = mt5_adapter.fetch_candles(
        symbol, timeframe, count=count, start_pos=start_pos)
    if not candles:
        raise RuntimeError(f"MT5 returned no candles for {symbol}")
    return candles


#: Twelve Data interval -> lab timeframe label.
_TWELVEDATA_TIMEFRAMES = {
    "1min": "M1", "5min": "M5", "15min": "M15", "30min": "M30",
    "45min": "M45", "1h": "H1", "2h": "H2", "4h": "H4", "8h": "H8",
    "1day": "D1", "1week": "W1", "1month": "MN1",
}


def _twelvedata_bar_time(value: str) -> float:
    """Parse a Twelve Data bar datetime to epoch seconds (UTC).

    Intraday bars carry "YYYY-MM-DD HH:MM:SS"; daily+ bars carry
    "YYYY-MM-DD".
    """
    from datetime import datetime, timezone

    text = str(value or "").strip()
    parsed = None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(text, fmt)
            break
        except ValueError:
            continue
    if parsed is None:
        raise ValueError("unparseable Twelve Data bar time %r" % (value,))
    return parsed.replace(tzinfo=timezone.utc).timestamp()


def load_twelvedata(symbol: str, count: int,
                    interval: str = "1min") -> List[Candle]:
    """OHLCV bars for one pair from the Twelve Data API.

    The client reads its key from ``TWELVEDATA_API_KEY``; a missing key,
    an API error, or an empty series raises ``RuntimeError`` -- the caller
    records the asset as skipped and the run continues with the other
    pairs. Nothing is ever invented here: no data means no candles.
    Twelve Data returns newest-first; the lab pipeline wants
    chronological order, so the bars are reversed.
    """
    from operations.twelvedata_client import TwelveDataClient, TwelveDataError

    if interval not in _TWELVEDATA_TIMEFRAMES:
        raise ValueError(
            "unsupported Twelve Data interval %r; supported: %s"
            % (interval, ", ".join(_TWELVEDATA_TIMEFRAMES)))
    client = TwelveDataClient()
    try:
        bars = client.time_series(symbol, interval=interval, outputsize=count)
    except TwelveDataError as exc:
        raise RuntimeError(
            "Twelve Data returned no candles for %s: %s" % (symbol, exc)
        ) from exc
    if not bars:
        raise RuntimeError("Twelve Data returned no candles for %s" % symbol)
    timeframe = _TWELVEDATA_TIMEFRAMES[interval]
    candles: List[Candle] = []
    try:
        for bar in reversed(bars):
            candles.append(Candle(
                symbol=symbol, timeframe=timeframe,
                time=_twelvedata_bar_time(bar.get("datetime")),
                open=float(bar["open"]), high=float(bar["high"]),
                low=float(bar["low"]), close=float(bar["close"]),
                volume=float(bar.get("volume") or 1.0),
                tick_volume=float(bar.get("volume") or 1.0),
            ))
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError(
            "Twelve Data returned a malformed bar for %s: %s" % (symbol, exc)
        ) from exc
    return candles


def generate_synthetic(symbol: str, count: int, seed: int = 42,
                       timeframe: str = "M15") -> List[Candle]:
    """Deterministic mean-reverting random walk."""
    rng = random.Random(seed)
    base = 2340.0 if "xau" in symbol.lower() else 64000.0
    vol = 0.8 if "xau" in symbol.lower() else 60.0
    price = base
    t0 = 1_700_000_000.0
    candles: List[Candle] = []
    for i in range(count):
        drift = -0.001 * (price - base) / vol
        shock = rng.gauss(0, 1) * vol * 0.001
        change = drift + shock
        o = price
        h = price + abs(rng.gauss(0, 1) * vol * 0.0005)
        l = price - abs(rng.gauss(0, 1) * vol * 0.0005)
        c = price + change
        if l > min(o, c):
            l = min(o, c) - abs(rng.gauss(0, 1) * vol * 0.0001)
        if h < max(o, c):
            h = max(o, c) + abs(rng.gauss(0, 1) * vol * 0.0001)
        candles.append(Candle(
            symbol=symbol, timeframe=timeframe,
            time=t0 + i * 60, open=o, high=h, low=l, close=c,
            volume=float(rng.randint(10, 200)),
            tick_volume=float(rng.randint(10, 200)),
        ))
        price = c
    return candles


def load_candles(source: str, symbol: str, count: int,
                 csv_path: Optional[Path] = None,
                 start_pos: int = 0,
                 interval: str = "1min",
                 timeframe: str = "M1") -> List[Candle]:
    if source == "mt5":
        # The generation frame is the caller's (M15/H1); the loader
        # default stays M1 only for direct historical reads.
        if not is_known_timeframe(timeframe):
            raise ValueError(f"unknown timeframe {timeframe!r}")
        return load_mt5(symbol, canonical_timeframe(timeframe), count,
                        start_pos=start_pos)
    if source == "csv":
        if start_pos:
            raise ValueError("start_pos is supported only for source 'mt5'")
        if csv_path is None:
            raise ValueError("csv_path is required when source is 'csv'")
        # The csv leg carries the caller's timeframe (the engine's M15
        # for a venue revalidation); it used to hardcode M1, which
        # silently evaluated a different bar series than the engine
        # signals on.
        # Strict: canonical_timeframe is a normalizer (junk -> default),
        # so an unknown spelling must fail here, never silently relabel
        # the bars.
        if not is_known_timeframe(timeframe):
            raise ValueError(f"unknown timeframe {timeframe!r}")
        return load_csv(csv_path, symbol, canonical_timeframe(timeframe))
    if source == "synthetic":
        return generate_synthetic(
            symbol, count,
            timeframe=(canonical_timeframe(timeframe)
                       if is_known_timeframe(timeframe) else "M15"))
    if source == "twelvedata":
        if start_pos:
            raise ValueError("start_pos is supported only for source 'mt5'")
        return load_twelvedata(symbol, count, interval=interval)
    raise ValueError(
        f"unsupported candle source {source!r}; "
        "choose 'mt5', 'csv', 'synthetic', or 'twelvedata'")


# ---------------------------------------------------------------------------
# Pulse windows / minute-of-day
# ---------------------------------------------------------------------------

def _get_pulse():
    from schools.pulse import _pulse_windows, _minute_of_day, _profile
    prof = _profile("XAUUSD") or {}
    return _pulse_windows(prof), _minute_of_day


# ---------------------------------------------------------------------------
# Feature extraction + OOS tagging
# ---------------------------------------------------------------------------

def _extract(candles: List[Candle], symbol: str, windows, minute_of_day):
    return extract_features(candles, symbol, windows, None, minute_of_day)


def _assign_folds(observations, candles, split_ratio: float = 0.8, n_folds: int = 4):
    """Tag observations with walkforward_window + OOS split (immutable copy)."""
    from dataclasses import replace
    n = len(candles)
    split_idx = int(n * split_ratio)
    fold_size = max(1, n // n_folds)
    time_to_bar = {c.time: i for i, c in enumerate(candles)}
    out = []
    for obs in observations:
        bar = time_to_bar.get(obs.entry_time, 0)
        fold = min(bar // fold_size, n_folds - 1)
        split = (OosSplit.OUT_OF_SAMPLE if bar >= split_idx
                 else OosSplit.IN_SAMPLE)
        out.append(replace(obs, walkforward_window=fold, oos_split=split))
    return out


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def run_asset(asset: str, candles: List[Candle], windows, minute_of_day,
              cost_r: float = 0.0, progress_cb=None,
              venue: str = "mt5", timeframe: str = "M15",
              fee_mode: str = DEFAULT_FEE_MODE) -> Dict:
    """Run all matrix variants for one asset; returns dict with all outputs.

    Both legs generate on M15/H1 only (lab-live ICT alignment
    2026-12-14), setup = trigger = frame, timeframe tagged into
    variant identity. On the CEX leg every trade is charged its
    own round-trip fee in R (cost_model.fee_r, taker by default)
    inside the replay; on the MT5 leg every trade is charged its
    own spread cost in R (cost_model.spread_r from the symbol's
    dated reference spread). EV/PF/DD/OOS/WF/MC are net from
    birth on both legs. A non-generation frame (M1 included)
    refuses by name, and an MT5 symbol with no reference spread
    refuses by name -- never costed as zero.
    """
    symbol_upper = asset.upper()
    is_cex = str(venue or "mt5").strip().lower() == "cex"
    frame = str(timeframe or "M15").strip().upper()
    if frame not in TAGGED_TIMEFRAMES:
        raise ValueError(
            "generation timeframe %r refused: lab generation is "
            "M15/H1 only since 2026-12-14 (legacy M1-trigger "
            "identity is reconstruction-only)" % (timeframe,))
    spread = 0.0 if is_cex else reference_spread(symbol_upper)
    variants = matrix_variants(
        MATRIX_FAMILIES.keys(), symbol_upper, timeframe=frame)
    if not variants:
        return {"error": "no variants", "trades": 0}

    rows = _extract(candles, symbol_upper, windows, minute_of_day)
    if not rows:
        return {"error": "no features (series too short?)", "trades": 0}

    runner = StrategyRunner(
        cost_r=cost_r,
        fee_rate=fee_rate_for(fee_mode) if is_cex else 0.0,
        spread=spread,
        # Fee-aware per-signal geometry on the CEX leg only
        # (wider-stop design 1.4); MT5 keeps its spread model.
        min_stop_pct=MIN_SIGNAL_STOP_PCT if is_cex else 0.0,
        min_target_rr=MIN_TARGET_RR if is_cex else 0.0)
    recorder = ObservationRecorder()
    all_obs: List[TradeObservation] = []
    family_stats: Dict[str, Dict] = {}
    signal_geometry_rejections: Dict[str, Dict[str, int]] = {}

    for vi, var in enumerate(variants):
        if progress_cb:
            progress_cb(f"  [{asset}] variant {vi+1}/{len(variants)} "
                        f"{var.definition.strategy_id}")
        result = runner.run(candles, rows, var, run_id=var.variant_hash)
        if result.geometry_rejections:
            signal_geometry_rejections[var.definition.strategy_id] = (
                dict(result.geometry_rejections))
        folded = _assign_folds(result.observations, candles)
        recorder.extend(folded)
        all_obs.extend(folded)

        fid = var.family.value
        if fid not in family_stats:
            family_stats[fid] = {"trades": 0, "r_total": 0.0, "wins": 0}
        family_stats[fid]["trades"] += result.trade_count
        family_stats[fid]["r_total"] += sum(result.realized_rs)
        family_stats[fid]["wins"] += sum(1 for r in result.realized_rs if r > 0)

    for fid, st in family_stats.items():
        st["r_total"] = round(st["r_total"], 4)
        st["win_rate"] = round(st["wins"] / st["trades"], 4) if st["trades"] else 0

    return {
        "asset": symbol_upper,
        "bar_count": len(candles),
        "variant_count": len(variants),
        "feature_count": len(rows),
        "regime": rows[-1].regime,           # last bar's regime label
        "total_trades": sum(s["trades"] for s in family_stats.values()),
        "family_stats": family_stats,
        "signal_geometry_rejections": signal_geometry_rejections,
        "observations": all_obs,
        "recorder": recorder,
        "timeframe": frame,
        "cost_model": (cost_tag(fee_mode) if is_cex
                       else spread_cost_tag(symbol_upper, frame)),
    }


def run_all(source: str, count: int, csv_path: Optional[Path] = None,
            cost_r: float = 0.0, output_dir: Optional[Path] = None,
            progress_cb=None, start_pos: int = 0,
            assets: Optional[Sequence[str]] = None,
            interval: str = "1min",
            generation_guard: bool = False,
            venue: str = "mt5", timeframe: str = "M15",
            fee_mode: str = DEFAULT_FEE_MODE) -> Dict:
    """Full pipeline across the selected assets (default: ASSETS).

    With ``generation_guard`` the run is an automated generation cycle:
    registry writes stop at CANDIDATE, governed entries are untouched,
    and the live-ledger feed fold is skipped (it writes performance
    metadata onto entries, which a generation cycle must not do).
    """
    if start_pos < 0:
        raise ValueError("start_pos must be non-negative")
    t0 = time.time()
    out_dir = output_dir or DATA_DIR
    out_dir.mkdir(parents=True, exist_ok=True)

    windows, minute_of_day = _get_pulse()
    lab = ValidationLab()
    drawdown_policy = _resolve_drawdown_policy(out_dir)
    registry = StrategyRegistry(str(out_dir / "registry.json"))
    registry.load()

    selected = [str(a).strip().lower()
                for a in (assets if assets is not None else ASSETS)]
    selected = [a for a in selected if a]
    if not selected:
        raise ValueError("no assets selected for the lab run")

    is_cex = str(venue or "mt5").strip().lower() == "cex"
    frame = str(timeframe or "M15").strip().upper()
    if frame not in TAGGED_TIMEFRAMES:
        raise ValueError(
            "generation timeframe %r refused: lab generation is "
            "M15/H1 only since 2026-12-14 (legacy M1-trigger "
            "identity is reconstruction-only)" % (timeframe,))
    # Resolve (and validate) the fee mode before any asset runs:
    # an unknown mode refuses the run, never silently costs free.
    # The MT5 cost tag is per symbol (its reference spread); the
    # run-level tag names the model and its measurement date.
    tag = cost_tag(fee_mode) if is_cex else None
    geometry_rejections: List[Dict] = []

    asset_outputs: Dict[str, Dict] = {}
    all_reports: List[ValidationReport] = []

    for asset in selected:
        sym = asset.upper()
        if progress_cb:
            progress_cb(f"Loading {sym} ({source}, {count} bars)...")
        try:
            candles = load_candles(source, sym, count, csv_path, start_pos,
                                   interval=interval, timeframe=timeframe)
        except (RuntimeError, ValueError) as exc:
            # A failed load skips this asset and is reported in the run
            # output; it never invents data and never aborts the others.
            asset_outputs[asset] = {"error": str(exc), "trades": 0}
            if progress_cb:
                progress_cb(f"  {sym}: skipped ({exc})")
            continue
        if progress_cb:
            progress_cb(f"Running {sym} ({len(candles)} bars)...")
        try:
            out = run_asset(asset, candles, windows, minute_of_day,
                            cost_r, progress_cb, venue=venue,
                            timeframe=timeframe, fee_mode=fee_mode)
        except (RuntimeError, ValueError) as exc:
            # A refused asset (e.g. reference_spread_missing) is
            # recorded by name and skipped; it never registers
            # entries costed as free and never aborts the others.
            asset_outputs[asset] = {"error": str(exc), "trades": 0}
            if progress_cb:
                progress_cb(f"  {sym}: skipped ({exc})")
            continue
        asset_outputs[asset] = out

        if "error" in out:
            if progress_cb:
                progress_cb(f"  {sym}: {out['error']}")
            continue

        # Group observations by strategy_id, validate each
        obs_by_strat: Dict[str, List[TradeObservation]] = {}
        for obs in out["observations"]:
            obs_by_strat.setdefault(obs.strategy_id, []).append(obs)

        # One write per asset: the per-variant syncs batch inside this
        # block (see StrategyRegistry.batch_saves), so an asset with 24
        # variants costs one registry rewrite instead of ~72.
        with registry.batch_saves():
            asset_tag = out.get("cost_model") or tag
            for sid, obs_list in obs_by_strat.items():
                variant = next(
                    (v for v in matrix_variants(
                        MATRIX_FAMILIES.keys(), sym, timeframe=frame)
                     if v.definition.strategy_id == sid), None)
                if variant is None:
                    continue
                # Geometry gate before validation, both legs: a
                # variant whose median stop cannot carry its cost
                # (CEX round-trip fee / MT5 reference spread) is
                # rejected by name and consumes no gate evaluation.
                # Its (net) evidence still syncs at
                # research/candidate under the guard as usual.
                gate = (geometry_gate(obs_list) if is_cex
                        else spread_geometry_gate(obs_list, sym))
                if not gate["passed"]:
                    geometry_rejections.append(
                        {"strategy_id": sid, **gate})
                    report = ValidationReport(
                        strategy_id=sid, asset=sym,
                        samples=len(obs_list), passed=False,
                        gates={gate["reason"]: False},
                        timeframe=frame)
                    all_reports.append(report)
                    _sync_registry_entry(
                        registry, sid, variant.variant_hash,
                        variant.family, sym, report,
                        generation_guard=generation_guard,
                        venue=venue, cost_model=asset_tag,
                        timeframe=frame)
                    continue
                report = lab.evaluate(sid, sym, obs_list,
                                      drawdown=drawdown_policy,
                                      timeframe=frame)
                all_reports.append(report)
                _sync_registry_entry(registry, sid, variant.variant_hash,
                                     variant.family, sym, report,
                                     generation_guard=generation_guard,
                                     venue=venue, cost_model=asset_tag,
                                     timeframe=frame)
            # A CEX variant whose every signal died at the
            # per-signal geometry gate has no observations, but
            # its named refusal still belongs in the registry at
            # research -- otherwise the generation budget it
            # consumed leaves no trace governance can read.
            for sid, reasons in out.get(
                    "signal_geometry_rejections", {}).items():
                if sid in obs_by_strat:
                    continue
                variant = next(
                    (v for v in matrix_variants(
                        MATRIX_FAMILIES.keys(), sym, timeframe=frame)
                     if v.definition.strategy_id == sid), None)
                if variant is None:
                    continue
                primary = sorted(reasons)[0]
                geometry_rejections.append({
                    "strategy_id": sid, "passed": False,
                    "reason": primary, "median_stop_pct": None,
                    "min_median_stop_pct": MIN_SIGNAL_STOP_PCT,
                    "samples": 0,
                    "signal_rejections": dict(reasons)})
                report = ValidationReport(
                    strategy_id=sid, asset=sym, samples=0,
                    passed=False,
                    gates={reason: False for reason in reasons},
                    timeframe=frame)
                all_reports.append(report)
                _sync_registry_entry(
                    registry, sid, variant.variant_hash,
                    variant.family, sym, report,
                    generation_guard=generation_guard,
                    venue=venue, cost_model=asset_tag,
                    timeframe=frame)

        # Export observations to jsonl (fresh per run; append is a crash hazard)
        obs_path = out_dir / f"observations_{asset}.jsonl"
        if obs_path.exists():
            obs_path.unlink()
        recorder = out["recorder"]
        recorder.export_jsonl(str(obs_path))
        if progress_cb:
            progress_cb(f"  {sym}: {out['total_trades']} trades, "
                        f"{len(obs_by_strat)} strategies, "
                        f"exported {obs_path}")

    # Ranking
    ranked = rank_strategies(all_reports)
    ranking = [{"strategy_id": sid, "score": sc,
                "passed": rep.passed, "ev": rep.expected_value,
                "trades": rep.samples, "survival": rep.monte_carlo_survival}
               for sid, sc, rep in ranked]

    # L3 (appendix B): fold real executed performance into the corpus so the
    # next scan sees live evidence alongside the simulation report.
    # Skipped under the generation guard: the fold writes performance
    # metadata onto registry entries (including governed ones), which an
    # automated generation cycle must not do.
    live_feed_result = {}
    if not generation_guard:
        try:
            from learning.experience import ledger as _ledger
            from research.strategy_lab.live_feed import feed_registry_from_ledger
            _ledger.load_from_db()
            live_feed_result = feed_registry_from_ledger(registry, _ledger.all())
        except Exception:  # noqa: BLE001
            live_feed_result = {}

    # L4 (appendix B): intake proposals are written by the operator console;
    # surface them in the lab summary so that write has a reader.
    proposals = []
    try:
        from ai.dspy.intake import list_proposals
        proposals = list_proposals()
    except Exception:  # noqa: BLE001
        proposals = []

    elapsed = round(time.time() - t0, 2)
    summary = {
        "run_id": f"run_{int(t0)}",
        "ran_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source": source,
        "count": count,
        "timeframe": timeframe,
        "start_pos": start_pos,
        "cost_r": cost_r,
        "venue": venue,
        "fee_mode": fee_mode if is_cex else None,
        "cost_model": (tag if is_cex else {
            "venue": "mt5",
            "model": "per_trade_spread_r",
            "timeframe": frame,
        }),
        "geometry_rejections": geometry_rejections,
        "elapsed_seconds": elapsed,
        "drawdown_policy": drawdown_policy.as_dict(),
        "assets": {},
        "ranking": ranking,
        "live_feed": {sid: {"total_trades": s["total_trades"],
                            "net_pnl": s["net_pnl"],
                            "win_rate": s["win_rate"]}
                      for sid, s in live_feed_result.get("fed", {}).items()},
        "live_feed_skipped": live_feed_result.get("skipped", {}),
        "proposals": [{"program": p.get("program"),
                       "candidate": p.get("candidate"),
                       "compiled_score": (p.get("dossier") or {}).get("compiled_score"),
                       "created_at": p.get("proposal_created_at")}
                      for p in proposals],
        "validation_reports": [r.as_dict() for r in all_reports],
        "registry": [e.as_dict() for e in registry.list()],
    }
    for asset, out in asset_outputs.items():
        summary["assets"][asset] = {
            k: v for k, v in out.items()
            if k not in ("observations", "recorder")
        }

    results_path = str(out_dir / "results.json")
    with open(results_path, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2, ensure_ascii=False)
    if progress_cb:
        progress_cb(f"\nResults written to {results_path}")

    return summary


# ---------------------------------------------------------------------------
# Terminal summary
# ---------------------------------------------------------------------------

def print_summary(summary: Dict) -> None:
    print(f"\n{'='*72}")
    print(f"  Strategy Laboratory Run: {summary['run_id']}")
    print(f"  Source: {summary['source']}  |  Bars: {summary['count']}  |  "
          f"Elapsed: {summary['elapsed_seconds']}s")
    print(f"{'='*72}")
    for asset, info in summary.get("assets", {}).items():
        print(f"\n  {asset.upper()}: {info.get('bar_count',0)} bars, "
              f"{info.get('variant_count',0)} variants, "
              f"{info.get('total_trades',0)} trades")
        for fid, st in info.get("family_stats", {}).items():
            print(f"    {fid:36s}  trades={st['trades']:4d}  "
                  f"win={st.get('win_rate',0):.1%}  "
                  f"R={st.get('r_total',0):+.2f}")
    print("\n  Ranking (top 10):")
    for i, entry in enumerate(summary.get("ranking", [])[:10], 1):
        print(f"    {i:2d}. {entry['strategy_id']:40s}  "
              f"score={entry['score']:+.4f}  "
              f"EV={entry['ev']:+.3f}  "
              f"trades={entry['trades']:3d}  "
              f"surv={entry['survival']:.2f}  "
              f"{'PASS' if entry['passed'] else 'FAIL'}")
    total = len(summary.get("validation_reports", []))
    passed = sum(1 for r in summary.get("validation_reports", [])
                 if r.get("passed"))
    print(f"\n  Validation: {passed}/{total} passed all gates")
    print(f"  Registry: {len(summary.get('registry', []))} entries")
    print(f"{'='*72}\n")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source",
                    choices=["mt5", "csv", "synthetic", "twelvedata"],
                    default="synthetic")
    ap.add_argument("--interval", type=str, default="15min",
                    help="Twelve Data interval (only for --source twelvedata; "
                    "default 15min = M15, the generation frame)")
    ap.add_argument("--timeframe", type=str, default="M15",
                    help="generation frame (M15 or H1 only; default M15). "
                    "M1 generation closed 2026-12-14: legacy "
                    "M1-trigger identity is reconstruction-only")
    ap.add_argument("--count", type=int, default=3000,
                    help="number of candles per asset (mt5: fetch count)")
    ap.add_argument("--start-pos", type=int, default=0,
                    help="MT5 bar offset; use a disjoint historical window")
    ap.add_argument("--csv-path", type=Path, default=None,
                    help="CSV file path when --source csv")
    ap.add_argument("--cost-r", type=float, default=0.0,
                    help="spread/slippage cost in R per trade")
    ap.add_argument("--fee-mode", type=str, default=DEFAULT_FEE_MODE,
                    choices=["taker", "maker"],
                    help="CEX fee assumption charged per trade in R "
                    "(default taker 0.10%%/side; maker is a "
                    "sensitivity only)")
    ap.add_argument("--output-dir", type=Path, default=DATA_DIR)
    ap.add_argument("--assets", type=str, default=None,
                    help="comma-separated asset subset (default: all of ASSETS); "
                    "lets one pair run bounded, e.g. --assets eurusd")
    ap.add_argument("--venue", type=str, default="mt5",
                    choices=["mt5", "cex"],
                    help="venue leg to run (default mt5); the asset's "
                    "derived venue must match, else the run refuses")
    ap.add_argument("--generation-guard", action="store_true",
                    help="automated generation mode: registry writes stop at "
                    "CANDIDATE, governed entries (validated/paper/production/"
                    "quarantined) are never touched, and the live-ledger "
                    "feed fold is skipped")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)
    if not is_known_timeframe(args.timeframe):
        ap.error(f"--timeframe: unknown timeframe {args.timeframe!r}")
    timeframe = canonical_timeframe(args.timeframe)

    def log(msg):
        if not args.quiet:
            print(msg)

    summary = run_all(
        source=args.source, count=args.count, csv_path=args.csv_path,
        cost_r=args.cost_r, output_dir=args.output_dir,
        progress_cb=log, start_pos=args.start_pos,
        assets=(args.assets.split(",") if args.assets else None),
        interval=args.interval,
        generation_guard=args.generation_guard,
        venue=args.venue,
        timeframe=timeframe,
        fee_mode=args.fee_mode,
    )
    print_summary(summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
