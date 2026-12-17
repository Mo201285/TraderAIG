"""Variant genome and experiment-grid generation (STRATEGY_LAB_SPEC.md 7.3).

Deliberately small and bounded: strategy DNA space is parameterized by a few
auditable knobs (family, trigger model, exit model, min RR, size, session,
regime filter) instead of a combinatorial explosion. Every variant carries a
content hash usable as identity across runs.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .contracts import (
    VENUE_CEX,
    ExitModel,
    StrategyDefinition,
    StrategyFamily,
    StrategyVariant,
    TriggerModel,
    classify_venue,
)
from .cost_model import MIN_TARGET_RR
from .models import build_variant, family_for


@dataclass(frozen=True)
class VariantSpec:
    """One parameterized point in a family's DNA space."""

    trigger_model: TriggerModel = TriggerModel.ZONE_TOUCH
    exit_model: ExitModel = ExitModel.LIQUIDITY_TARGET
    min_rr: float = 1.5
    size_r: float = 1.0
    sl_atr: float = 1.0
    time_stop_bars: int = 6
    trail_after_r: float = 1.2
    channel_bars: float = 20.0
    ema_period: float = 50.0
    ema_slope_bars: float = 4.0
    atr_period: float = 14.0
    min_breakout_atr: float = 0.1
    sessions: Tuple[str, ...] = ()
    regimes_allowed: Tuple[str, ...] = ()

    def as_params(self) -> Dict[str, float]:
        params = {
            "min_rr": self.min_rr,
            "size_r": self.size_r,
            "sl_atr": self.sl_atr,
            "time_stop_bars": float(self.time_stop_bars),
            "trail_after_r": self.trail_after_r,
        }
        if self.trigger_model is TriggerModel.NEXT_BAR_OPEN:
            # Exact-card detector parameters; emitted only for the
            # next-bar family so legacy variant hashes are unchanged.
            params.update({
                "channel_bars": float(self.channel_bars),
                "ema_period": float(self.ema_period),
                "ema_slope_bars": float(self.ema_slope_bars),
                "atr_period": float(self.atr_period),
                "min_breakout_atr": float(self.min_breakout_atr),
            })
        return params


# Curated per-family starting grid (spec 5.2 timeframe/efficiency guidance).
# Sweep families favour the session filter; reversal families favour RR.
@dataclass(frozen=True)
class GenomeGrid:
    family: StrategyFamily
    default_params: Dict[str, float]
    specs: Tuple[VariantSpec, ...]

    def as_dict(self) -> dict:
        return {
            "family": self.family.value,
            "default_params": dict(self.default_params),
            "specs": [
                {
                    "trigger_model": s.trigger_model.value,
                    "exit_model": s.exit_model.value,
                    "min_rr": s.min_rr,
                    "size_r": s.size_r,
                    "sessions": list(s.sessions),
                    "regimes_allowed": list(s.regimes_allowed),
                }
                for s in self.specs
            ],
        }


_TRIGGER = {
    "sweep": (TriggerModel.ZONE_TOUCH, TriggerModel.M1_REFINEMENT),
    "continuation": (TriggerModel.CLOSE_CONFIRM, TriggerModel.ZONE_TOUCH),
    "reversal": (TriggerModel.RETEST_CONFIRM, TriggerModel.ZONE_TOUCH),
}

_SESSION_GRID = (
    (),                    # any session
    ("london", "newyork"),
    ("london",),
    ("newyork",),
)

_REGIME_GRID = (
    (),
    ("bullish/normal", "bearish/normal"),
)


def default_grid(family: StrategyFamily) -> GenomeGrid:
    """The default starting genome for a lab family (bounded, ~<=8 variants)."""
    if family is StrategyFamily.CHANNEL_BREAKOUT:
        # Sealed Hutchinson card: one exact variant, no parameter search.
        spec = VariantSpec(
            trigger_model=TriggerModel.NEXT_BAR_OPEN,
            exit_model=ExitModel.FIXED_R_TIME_STOP,
            min_rr=3.0, size_r=1.0, sl_atr=2.0, time_stop_bars=48)
        return GenomeGrid(
            family=family, default_params=spec.as_params(), specs=(spec,))
    base: Dict[str, float] = {"min_rr": 1.5, "size_r": 1.0, "sl_atr": 1.0}
    trigger_set = list(_TRIGGER[_trigger_set_for(family)])
    exit_set = [
        ExitModel.LIQUIDITY_TARGET,
        ExitModel.FIXED_R,
        ExitModel.STRUCTURE_TRAIL,
    ]
    specs: List[VariantSpec] = []
    seen: set = set()
    for tr, ex in ((trigger_set[0], exit_set[0]),
                   (trigger_set[0], exit_set[1]),
                   (trigger_set[0], exit_set[2])):
        for sess in _SESSION_GRID[:2]:
            spec = VariantSpec(trigger_model=tr, exit_model=ex,
                               min_rr=base["min_rr"] if ex
                               is not ExitModel.FIXED_R else 1.8,
                               sessions=sess)
            key = (tr.value, ex.value, spec.min_rr, sess)
            if key in seen:
                continue
            seen.add(key)
            specs.append(spec)
    # RR variation on the flagship combo.
    for rr in (1.2, 2.0):
        spec = VariantSpec(trigger_model=trigger_set[0],
                           exit_model=ExitModel.LIQUIDITY_TARGET,
                           min_rr=rr, sessions=())
        if (spec.trigger_model.value, spec.exit_model.value, rr, ()) not in seen:
            seen.add((spec.trigger_model.value, spec.exit_model.value, rr, ()))
            specs.append(spec)
    return GenomeGrid(family=family, default_params=base, specs=tuple(specs))


def _trigger_set_for(family: StrategyFamily) -> str:
    if family in (StrategyFamily.OB_MITIGATION,
                  StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL):
        return "sweep"
    if family in (StrategyFamily.ICT_FVG_CONTINUATION,
                  StrategyFamily.STRUCTURE_BOS_CONTINUATION,
                  StrategyFamily.PATTERN_GEOMETRY_FLAG_TRIANGLE):
        return "continuation"
    return "reversal"


# Higher-timeframe context per generation frame (CEX leg): the
# signal, execution and measurement all live on the generation
# frame; the HTF is context only, one step above it.
_HTF_FOR_FRAME = {"M15": "H1", "H1": "H4"}


def generate_variants(
    family: StrategyFamily,
    asset: str,
    grid: Optional[GenomeGrid] = None,
    htf_tf: str = "H1",
    setup_tf: str = "M15",
    trigger_tf: str = "M1",
    extra_specs: Sequence[VariantSpec] = (),
    timeframe: Optional[str] = None,
) -> List[StrategyVariant]:
    """Materialize every spec in the grid into deduped StrategyVariants.

    With ``timeframe`` (the M15/H1 generation frames, both legs
    since the 2026-12-14 lab-live ICT alignment), setup and
    trigger both live on that frame and the timeframe is tagged
    into the strategy_id (``...:v3:m15``), so identity and
    fingerprint can never mix frames. Without it, identity is
    exactly the historical M1-trigger form -- that form now exists
    only to reconstruct legacy definitions (evaluator hash
    checks); no generation path produces it any more.
    """
    frame = str(timeframe).strip().upper() if timeframe else None
    if frame is not None:
        if frame not in _HTF_FOR_FRAME:
            raise ValueError(
                "unsupported generation timeframe %r; expected one "
                "of %s" % (timeframe, ", ".join(sorted(_HTF_FOR_FRAME))))
        htf_tf = _HTF_FOR_FRAME[frame]
        setup_tf = frame
        trigger_tf = frame
    grid = grid or default_grid(family)
    specs = list(grid.specs) + list(extra_specs)
    if frame is not None and classify_venue(asset) == VENUE_CEX:
        # Fee-aware geometry (wider-stop design 1.4): CEX
        # generation never spends evaluation budget on a variant
        # whose target floor is below 1.5R -- the runner would
        # floor it to 1.5 anyway, duplicating the flagship
        # variant's evidence under a second identity. Tagged
        # frames only: the untagged legacy form must keep
        # reconstructing historical definitions exactly.
        specs = [spec for spec in specs
                 if spec.min_rr >= MIN_TARGET_RR]
    out: List[StrategyVariant] = []
    seen: set = set()
    for i, spec in enumerate(specs):
        definition = StrategyDefinition(
            strategy_id=(f"{asset.lower()}:{family.value}:v{i}"
                         + (f":{frame.lower()}" if frame else "")),
            family=family,
            asset=asset,
            htf_tf=htf_tf,
            setup_tf=setup_tf,
            trigger_tf=trigger_tf,
            entry_model=("next_bar_open"
                         if spec.trigger_model is TriggerModel.NEXT_BAR_OPEN
                         else "pool_level"),
            trigger_model=spec.trigger_model,
            exit_model=spec.exit_model,
            params=spec.as_params(),
            sessions=spec.sessions,
            regimes_allowed=spec.regimes_allowed,
        )
        variant = build_variant(definition)
        if variant.variant_hash in seen:
            continue
        seen.add(variant.variant_hash)
        out.append(variant)
    return out


def matrix_variants(
    matrix_family_ids: Iterable[str],
    asset: str,
    timeframe: Optional[str] = None,
) -> List[StrategyVariant]:
    """Build lab variants for matrix family ids (drops unmapped ids).

    Matrix -> lab is many-to-one, so each lab family is generated once to
    avoid colliding strategy_ids.
    """
    out: List[StrategyVariant] = []
    seen_families: set = set()
    for fid in matrix_family_ids:
        family = family_for(fid)
        if family is None or family in seen_families:
            continue
        seen_families.add(family)
        out.extend(generate_variants(family, asset, timeframe=timeframe))
    return out
