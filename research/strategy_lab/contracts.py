"""Strategy Laboratory contracts and schemas (STRATEGY_LAB_SPEC.md Phase 1).

Everything is a plain dataclass with an `as_dict` projection so observations
can be serialized (jsonl) and replayed deterministically.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class PromotionStage(str, enum.Enum):
    RESEARCH = "research"
    CANDIDATE = "candidate"
    VALIDATED = "validated"
    PAPER = "paper"
    PRODUCTION = "production"
    QUARANTINED = "quarantined"

    def promotes_to(self, other: "PromotionStage") -> bool:
        order = list(PromotionStage)
        if self in (PromotionStage.PRODUCTION, PromotionStage.QUARANTINED):
            return False
        return order.index(other) > order.index(self)


TOKENIZED_EQUITY_INSTRUMENT_TYPE = "tokenized_equity"
UNKNOWN_INSTRUMENT_TYPE = "unknown"

CRYPTO_INSTRUMENT_TYPE = "crypto"
FOREX_INSTRUMENT_TYPE = "forex"
METAL_INSTRUMENT_TYPE = "metal"


# Venue of a strategy-lab entry: the execution leg it was evaluated on.
# A venue is a property of the entry from birth; the engine and the
# promotion path filter on it so a CEX strategy can never reach an MT5
# account and vice versa.
VENUE_MT5 = "mt5"
VENUE_CEX = "cex"
# Read-only vocabulary for the FundingPips/Match-Trader venue: never
# derivable from an asset (classify_venue never returns it) and never
# writable via register; a stored match-trader entry is kept as-is on
# load and stays blocked from paper/production.
VENUE_MATCH_TRADER = "match-trader"
VENUE_UNKNOWN = "unknown"

# CEX asset -> venue instrument id. The single table the registry bind
# and the lab autogen both read (joint م8): a cleared CEX asset such as
# "btcusdt" becomes the exchange instrument "BTC-USDT" through this
# table only -- never by string surgery, never by guessing. An asset
# with no entry here is dropped by the derivation, never inferred. A
# new CEX asset means a new row here plus a governance decision; the
# table is the registry's vocabulary, not a runtime guess.
CEX_ASSET_TO_INST = {
    "btcusdt": "BTC-USDT",
    "ethusdt": "ETH-USDT",
}

#: Exchange-native instrument ids for the same cleared assets.
#: OKX hyphenates (BTC-USDT); Bybit does not (BTCUSDT). The table
#: is explicit per exchange -- never string surgery at call sites.
CEX_ASSET_TO_INST_BY_EXCHANGE = {
    "okx": dict(CEX_ASSET_TO_INST),
    "bybit": {
        "btcusdt": "BTCUSDT",
        "ethusdt": "ETHUSDT",
    },
}


def cex_asset_to_inst(exchange: str) -> Dict[str, str]:
    """The explicit asset->instrument table for one exchange.

    Unknown exchange -> {} (fail-closed: nothing is derivable)."""
    return dict(CEX_ASSET_TO_INST_BY_EXCHANGE.get(
        str(exchange or "").strip().lower(), {}))


# ISO 4217 alphabetic currency codes. The classifier below is structural: a
# six-letter symbol made of two of these codes is a forex pair. This is the
# standard vocabulary, not a per-pair list -- any forex pair classifies, not
# just the seven majors the lab researches today.
_ISO_4217_CURRENCIES = frozenset((
    "AED", "AFN", "ALL", "AMD", "ANG", "AOA", "ARS", "AUD", "AWG", "AZN",
    "BAM", "BBD", "BDT", "BGN", "BHD", "BIF", "BMD", "BND", "BOB", "BRL",
    "BSD", "BTN", "BWP", "BYN", "BZD", "CAD", "CDF", "CHF", "CLP", "CNY",
    "COP", "CRC", "CUC", "CUP", "CVE", "CZK", "DJF", "DKK", "DOP", "DZD",
    "EGP", "ERN", "ETB", "EUR", "FJD", "FKP", "GBP", "GEL", "GHS", "GIP",
    "GMD", "GNF", "GTQ", "GYD", "HKD", "HNL", "HRK", "HTG", "HUF", "IDR",
    "ILS", "INR", "IQD", "IRR", "ISK", "JMD", "JOD", "JPY", "KES", "KGS",
    "KHR", "KMF", "KPW", "KRW", "KWD", "KZT", "LAK", "LBP", "LKR", "LRD",
    "LSL", "LYD", "MAD", "MDL", "MGA", "MKD", "MMK", "MNT", "MOP", "MRU",
    "MUR", "MVR", "MWK", "MXN", "MYR", "MZN", "NAD", "NGN", "NIO", "NOK",
    "NPR", "NZD", "OMR", "PAB", "PEN", "PGK", "PHP", "PKR", "PLN", "PYG",
    "QAR", "RON", "RSD", "RUB", "RWF", "SAR", "SBD", "SCR", "SDG", "SEK",
    "SGD", "SHP", "SLL", "SOS", "SRD", "SSP", "STN", "SYP", "SZL", "THB",
    "TJS", "TMT", "TND", "TOP", "TRY", "TTD", "TWD", "TZS", "UAH", "UGX",
    "USD", "UYU", "UZS", "VES", "VND", "VUV", "WST", "XAF", "XCD", "XOF",
    "XPF", "YER", "ZAR", "ZMW", "ZWL",
))


def classify_instrument_type(asset: str) -> str:
    """Classify a lab asset symbol into its instrument class.

    Structural, not a per-pair list:

    * a symbol starting with an ISO 4217 metal code (``XAU`` gold,
      ``XAG`` silver) is a metal;
    * a six-letter symbol made of two ISO 4217 currency codes is forex
      (``EURUSD``, ``USDJPY``, ... -- any pair, not just the majors);
    * a six-letter symbol whose base is not a currency code but whose
      quote is one (``BTCUSD``, ``ETHUSD``) is crypto;
    * a seven-letter symbol ending in USDT (``BTCUSDT``, ``ETHUSDT``)
      is crypto on the CEX leg -- the base is not an ISO code and the
      quote is the USDT stablecoin;
    * anything else is ``unknown`` -- fail-closed. Seven-letter symbols
      that do not end in USDT (``DOGEUSD``), longer USDT symbols
      (``DOGEUSDT``, 8 letters), indices (``US30``, ``SPX500``) and
      tokenized equity (``AAPL``) stay unknown until a later expansion
      classifies them.
    """
    sym = str(asset or "").strip().upper()
    if not sym:
        return UNKNOWN_INSTRUMENT_TYPE
    if sym.startswith(("XAU", "XAG")):
        return METAL_INSTRUMENT_TYPE
    if len(sym) == 6 and sym.isalpha():
        base, quote = sym[:3], sym[3:]
        if base in _ISO_4217_CURRENCIES and quote in _ISO_4217_CURRENCIES:
            return FOREX_INSTRUMENT_TYPE
        if base not in _ISO_4217_CURRENCIES and quote in _ISO_4217_CURRENCIES:
            return CRYPTO_INSTRUMENT_TYPE
    # Seven-letter USDT pairs are the CEX leg's crypto: the base is not
    # an ISO code and the quote is the USDT stablecoin (not itself an
    # ISO code). Longer USDT symbols stay unknown until a later
    # expansion classifies them.
    if (len(sym) == 7 and sym.endswith("USDT")
            and sym[:3] not in _ISO_4217_CURRENCIES):
        return CRYPTO_INSTRUMENT_TYPE
    return UNKNOWN_INSTRUMENT_TYPE


def classify_venue(asset: str) -> str:
    """Derive a lab entry's venue from its asset symbol.

    USDT suffix <=> the CEX leg; anything else is the MT5 leg. A venue
    is a function of the asset in this system (MT5 assets never end in
    USDT; CEX assets always do), so this is both the default for new
    entries and the safety net for legacy rows stored before the
    ``venue`` field existed.
    """
    sym = str(asset or "").strip().upper()
    if sym.endswith("USDT"):
        return VENUE_CEX
    return VENUE_MT5


class OosSplit(str, enum.Enum):
    IN_SAMPLE = "is"
    OUT_OF_SAMPLE = "oos"


class TriggerModel(str, enum.Enum):
    ZONE_TOUCH = "zone_touch"
    CLOSE_CONFIRM = "close_confirm"
    RETEST_CONFIRM = "retest_confirm"
    M1_REFINEMENT = "m1_refinement"
    NEXT_BAR_OPEN = "next_bar_open"


class ExitModel(str, enum.Enum):
    FIXED_R = "fixed_r_multiple"
    LIQUIDITY_TARGET = "liquidity_target"
    TIME_STOP = "time_stop"
    STRUCTURE_TRAIL = "structure_trail"
    FIXED_R_TIME_STOP = "fixed_r_time_stop"


class DrawdownMode(str, enum.Enum):
    """Who holds the drawdown verdict between lab science and governance."""
    LAB_VETO = "lab_veto"        # strict lab cap; governance cannot override
    GOVERNED = "governed"        # lab opens; governance holds the cap (DEFAULT)
    GOV_APPROVE = "gov_approve"  # lab strict; governance may override to approve


@dataclass
class DrawdownPolicy:
    mode: DrawdownMode = DrawdownMode.GOVERNED
    lab_cap_r: float = 3.0
    gov_cap_r: float = 12.0
    gov_override: bool = False

    def as_dict(self) -> dict:
        return {
            "mode": self.mode.value,
            "lab_cap_r": self.lab_cap_r,
            "gov_cap_r": self.gov_cap_r,
            "gov_override": self.gov_override,
        }


class StrategyFamily(str, enum.Enum):
    """First detector families per spec section 8 (mapped to the matrix)."""
    STRUCTURE_BOS_CONTINUATION = "structure_bos_continuation"
    STRUCTURE_CHOCH_REVERSAL = "structure_choch_reversal"
    ICT_LIQUIDITY_SWEEP_REVERSAL = "ict_liquidity_sweep_reversal"
    ICT_FVG_CONTINUATION = "ict_fvg_continuation"
    WYCIKOV_SPRING = "wyckoff_spring"
    PATTERN_GEOMETRY_DOUBLE_TOP_BOTTOM = "pattern_geometry_double_top_bottom"
    PATTERN_GEOMETRY_FLAG_TRIANGLE = "pattern_geometry_flag_triangle"
    OB_MITIGATION = "ob_mitigation"
    CHANNEL_BREAKOUT = "channel_breakout"


# matrix family id -> lab StrategyFamily, used by the genome generator.
MATRIX_FAMILIES = {
    "liquidity_bos_retrace": StrategyFamily.STRUCTURE_BOS_CONTINUATION,
    "liquidity_choch_fvg": StrategyFamily.STRUCTURE_CHOCH_REVERSAL,
    "fvg_flip": StrategyFamily.STRUCTURE_CHOCH_REVERSAL,
    "sweep_displacement_fvg": StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL,
    "sweep_ob_reaction": StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL,
    "session_high_low_sweep": StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL,
    "previous_minute_range_sweep": StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL,
    "equal_high_low_sweep": StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL,
    "double_sweep": StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL,
    "fvg_continuation": StrategyFamily.ICT_FVG_CONTINUATION,
    "displacement_continuation": StrategyFamily.ICT_FVG_CONTINUATION,
    "ob_mitigation": StrategyFamily.OB_MITIGATION,
    "breaker": StrategyFamily.STRUCTURE_CHOCH_REVERSAL,
}


class VolatilityBucket(str, enum.Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    EXTREME = "extreme"


class SpreadBucket(str, enum.Enum):
    TIGHT = "tight"
    NORMAL = "normal"
    WIDE = "wide"


class ExitReason(str, enum.Enum):
    TARGET = "target"
    STOP = "stop"
    TIME_STOP = "time_stop"
    TRAIL_STOP = "trail_stop"
    END_OF_SAMPLE = "end_of_sample"


# ---------------------------------------------------------------------------
# Contracts
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StrategyDefinition:
    """A pure, parameterized strategy (detector family + trigger/exit models)."""

    strategy_id: str
    family: StrategyFamily
    asset: str
    htf_tf: str          # HTF context timeframe
    setup_tf: str        # setup timeframe
    trigger_tf: str      # trigger timeframe
    entry_model: str = "pool_level"
    trigger_model: TriggerModel = TriggerModel.ZONE_TOUCH
    exit_model: ExitModel = ExitModel.LIQUIDITY_TARGET
    params: Dict[str, float] = field(default_factory=dict)
    sessions: Tuple[str, ...] = ()
    regimes_allowed: Tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return {
            "strategy_id": self.strategy_id,
            "family": self.family.value,
            "asset": self.asset,
            "htf_tf": self.htf_tf,
            "setup_tf": self.setup_tf,
            "trigger_tf": self.trigger_tf,
            "entry_model": self.entry_model,
            "trigger_model": self.trigger_model.value,
            "exit_model": self.exit_model.value,
            "params": dict(self.params),
            "sessions": list(self.sessions),
            "regimes_allowed": list(self.regimes_allowed),
        }


@dataclass(frozen=True)
class StrategyVariant:
    """A versioned instance of a definition with a content hash."""

    strategy_id: str
    family: StrategyFamily
    asset: str
    definition: StrategyDefinition
    variant_hash: str

    def as_dict(self) -> dict:
        d = self.definition.as_dict()
        d["family"] = self.family.value
        d["variant_hash"] = self.variant_hash
        return d


@dataclass
class ExperimentRun:
    """One controlled experiment over a data series."""

    run_id: str
    asset: str
    series_start: int
    series_end: int
    variant_counts: int = 0
    trade_count: int = 0
    parameters: Dict[str, str] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "asset": self.asset,
            "series_start": self.series_start,
            "series_end": self.series_end,
            "variant_counts": self.variant_counts,
            "trade_count": self.trade_count,
            "parameters": dict(self.parameters),
        }


@dataclass(frozen=True)
class TradeObservation:
    """A single bar-resolved trade fact (spec 7.4)."""

    experiment_id: str
    strategy_id: str
    family: StrategyFamily
    variant_hash: str
    asset: str
    htf_tf: str
    setup_tf: str
    trigger_tf: str
    session: str
    weekday: int
    regime: str
    volatility_bucket: VolatilityBucket
    spread_bucket: SpreadBucket
    entry_type: str
    sl_model: str
    tp_model: str
    pattern_geometry: str
    macro_state: str
    mfe_r: float
    mae_r: float
    exit_reason: ExitReason
    oos_split: OosSplit
    walkforward_window: int
    pnl: float = 0.0
    r_multiple: float = 0.0
    entry_time: float = 0.0
    exit_time: float = 0.0
    entry_price: float = 0.0
    exit_price: float = 0.0
    direction: str = ""
    # Original stop distance in price units (the 1R unit).
    # Flattened from the runner so a spread-derived sensitivity
    # cost can be computed from the realized trades without
    # re-running the replay (see runner._Position.sl_dist).
    sl_dist: float = 0.0
    # Per-trade fee cost actually charged against this trade, in R
    # (CEX leg: cost_model.fee_r from the trade's own stop/entry;
    # 0.0 where no fee model applied).
    fee_r: float = 0.0
    # Per-trade spread cost actually charged against this trade, in
    # R (MT5 leg: cost_model.spread_r from the symbol's dated
    # reference spread and the trade's own stop distance; 0.0 where
    # no spread model applied, e.g. the CEX leg).
    spread_r: float = 0.0

    def as_dict(self) -> dict:
        d = vars(self).copy()
        d["family"] = self.family.value
        d["volatility_bucket"] = self.volatility_bucket.value
        d["spread_bucket"] = self.spread_bucket.value
        d["exit_reason"] = self.exit_reason.value
        d["oos_split"] = self.oos_split.value
        return d


@dataclass
class ValidationReport:
    strategy_id: str
    asset: str
    samples: int = 0
    win_rate: float = 0.0
    expected_value: float = 0.0
    profit_factor: float = 0.0
    max_drawdown: float = 0.0
    avg_mae_r: float = 0.0
    avg_mfe_r: float = 0.0
    oos_ev: Optional[float] = None
    walkforward_wins: int = 0
    walkforward_folds: int = 0
    monte_carlo_survival: float = 0.0
    regime_concentration: Dict[str, float] = field(default_factory=dict)
    session_concentration: Dict[str, float] = field(default_factory=dict)
    session_buckets: List[Dict] = field(default_factory=list)
    regime_buckets: List[Dict] = field(default_factory=list)
    passed: bool = False
    gates: Dict[str, bool] = field(default_factory=dict)
    drawdown_gate: Optional[Dict] = field(default=None)
    # Generation frame the evidence was measured on (M15/H1 for a
    # tagged entry). None on a pre-alignment report: its frame was
    # never recorded, which is exactly the legacy condition -- the
    # registry entry reads as legacy_m1_trigger and cannot promote
    # or clear on this evidence.
    timeframe: Optional[str] = None

    def as_dict(self) -> dict:
        d = vars(self).copy()
        d["max_drawdown"] = round(self.max_drawdown, 4)
        d["expected_value"] = round(self.expected_value, 4)
        d["win_rate"] = round(self.win_rate, 4)
        d["profit_factor"] = round(self.profit_factor, 4)
        d["monte_carlo_survival"] = round(self.monte_carlo_survival, 4)
        if d["drawdown_gate"]:
            d["drawdown_gate"]["max_drawdown_r"] = round(d["drawdown_gate"].get("max_drawdown_r", 0.0), 4)
        return d


@dataclass
class StrategyRegistryEntry:
    strategy_id: str
    variant_hash: str
    family: StrategyFamily
    asset: str
    stage: PromotionStage
    validation: Optional[ValidationReport] = None
    history: List[str] = field(default_factory=list)
    live_performance: Optional[Dict] = field(default_factory=dict)
    instrument_type: str = "unknown"
    venue: str = "mt5"
    # Cost assumption the entry was evaluated under (CEX leg:
    # cost_model.cost_tag; MT5 leg: cost_model.spread_cost_tag;
    # None where no cost model applied, e.g. a legacy entry).
    cost_model: Optional[Dict] = None
    # Generation frame (M15/H1) for a tagged entry;
    # "legacy_m1_trigger" for a pre-alignment entry read from a
    # stored dict with no timeframe field. A legacy entry's stage
    # is frozen as recorded and promotion/clearance are blocked by
    # name until a tagged revalidation exists as a new entry.
    timeframe: Optional[str] = None

    def as_dict(self) -> dict:
        return {
            "strategy_id": self.strategy_id,
            "variant_hash": self.variant_hash,
            "family": self.family.value,
            "asset": self.asset,
            "instrument_type": self.instrument_type,
            "venue": self.venue,
            "stage": self.stage.value,
            "validation": None if self.validation is None
            else self.validation.as_dict(),
            "history": list(self.history),
            "live_performance": self.live_performance,
            "cost_model": (None if self.cost_model is None
                           else dict(self.cost_model)),
            "timeframe": self.timeframe,
        }
