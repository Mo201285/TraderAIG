"""Evaluator chain (integration-design step 10, design §2/§3.3/§6).

One chain for every account: the evaluator that turns cleared
strategies + venue bars into recommendations, wired to the loop --
recommendation -> step-8 pre-trade check -> step-9 sizing in
measure mode -- and to the chart-alerts step (b) boundary, the
alert event it will emit.

The two evaluators that exist today live in two places with two
shapes (FundedNext ``scripts/fundednext_recommend.py``; FundingPips
``hidden_files/fundingpips_recommend.py`` on the VM). The design keeps one evaluator per venue in
practice -- the transports differ (MT5 terminal vs Match-Trader
REST/MCP) and the venue terms differ (competition caps, commission
net-EV) -- so this module does NOT rewrite them. It is the one
chain contract they all plug into: one canonical recommendation
shape, one venue-scoped cleared-file check, one venue-bar-only
source, one set of fail-closed rules, one runner, one run record.
A later tap refactors the two live evaluators to call the chain;
until then they keep working as-is, and this module is the
contract they converge on.

The chain, in order, for one account (``run_chain``):

    profile valid -> cleared file re-read + venue-scoped ->
    terminal/transport connect + login verified -> offered
    symbols discovered -> live context (equity / day-start /
    peak / open positions) -> global risk lines (profile-derived)
    -> per cleared strategy: offered? -> open position on the
    symbol? -> variant regenerated + hash asserted -> venue bars
    only (fresh, forming dropped) -> fresh signal on the last
    completed bar -> SL floor -> step-9 sizing in measure mode
    (recorded) -> commission net-EV (venue term) -> canonical
    recommendation -> step-8 pre-trade check (recorded) ->
    alert event (the step (b) seam -- built here, pushed there).

Sizing runs BEFORE the check, not after it: the check verifies
the size, so the size must exist first. The parent brief's loose
order ("recommendation -> pre-trade check -> sizing") is corrected
here and recorded in the step-10 build note.

Execution modes (design §2): ``advisory`` accounts get
recommendations; ``auto`` accounts get none -- the engine is the
loop output, and the chain verifies profile + cleared file only
and records the mode decision. It attaches to no terminal for an
auto account.

Hard rules, all inherited, none re-decided here:

* Advisory/manual venues only ever get recommendations. The
  chain NEVER orders, NEVER attaches an EA, NEVER touches an
  account's state beyond reading it.
* No recommendation without a strategy cleared for THAT venue.
  The cleared file is re-read at evaluation time, venue-scoped
  (broker + venue + server when both sides state them; the file's
  ``account`` is provenance, not identity -- a different login on
  the same server is a note, not a refusal).
* Venue bars only. No cloud-bar fallback anywhere: a stale or
  missing feed is a failed read (``ChainError``), never
  "no signal". The adapter gate is a last bar older than 900s
  after warmup (the FundedNext evaluator's rule, carried
  verbatim); the step-8 check then applies its own stricter
  2x-timeframe bar-age gate per recommendation, so a
  recommendation built on an old bar still fails the check.
* The 6% nominal cap is NOT re-decided here: ``compute_size``
  records ``nominal_cap_exceeded`` exactly as step 9 does (the
  step-9 fork stands -- governance must define what "nominal"
  binds before any enforcement).
* Every run writes one complete-by-construction run record, and
  every recommendation one row: a cycle with no written output
  does not exist in the loop (design §1).

The alert event (chart-alerts design §1) is built by the chain
and returned in the result; an optional ``alert_sink`` callable
receives it together with the evaluation bars it was built on.
The chain never pushes anything itself -- step (b) owns the push
to the mirror, and the push needs THOSE bars (a re-fetch would
be a different window). A failing sink is logged and noted,
never fatal to the run.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import tempfile
import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from operations.account_profile import (
    OWNER_DAILY_CAP_PCT,
    OWNER_TRAILING_CAP_PCT,
    AccountProfile,
)
from operations.manual_pretrade_check import (
    AccountState,
    FeedSnapshot,
    build_check_record,
    check_recommendation,
    record_check,
)
from operations.mirror import timeframe_seconds
from operations.position_sizing import (
    build_sizing_record,
    compute_size,
    record_sizing,
)

logger = logging.getLogger(__name__)

BARS_M1 = 300            # recent M1 window per symbol (features need >= 30)
FORMING_MARGIN_S = 60    # step 2 (m10 fork, decided here): a bar
    # is complete at its close -- 60s after it opens. Feed lag is
    # the 900s staleness gate's and the step-8 120s freshness
    # check's job, not the margin's: with a 60s margin the last
    # accepted bar is 60-120s old, so the freshness check passes
    # for the whole minute instead of a ~30s window (the old 90s
    # margin refused BARS_STALE on ~50% of scheduled runs).
STALE_BAR_MAX_S = 900    # last bar older than 15 min (server time) = blind
ENTRY_HALF_RANGE_R = 0.25  # entry range = entry +/- 0.25 x sl_dist
RISK_PCT = 0.01
WARMUP_TRIES = 3         # terminal cache warmup (FundedNext evaluator)
WARMUP_WAIT_S = 30
MIN_COMPLETED_BARS = 30

#: The evaluation frame. M1 today: the cleared evidence was
#: produced on M1 venue bars, so the live evaluation replays M1
#: (chart-alerts design §9 question 1 is still open -- moving the
#: evaluator to M15/H1 moves the alert with it, it does not change
#: these rules).
TIMEFRAME = "M1"
TIMEFRAME_MINUTES = 1.0


class ChainError(RuntimeError):
    """A read failed: the evaluation is blind, never "no signal".

    Raised only when a read itself failed (cleared file unreadable
    or invalid, terminal/transport unavailable, bars stale or
    missing, symbols undiscoverable). A refusal of a strategy or
    of the whole run for a rule reason is data in the result, not
    an exception.
    """

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


class ChainReasonCode(str, Enum):
    """Closed refusal codes for the chain (the step-8/9 pattern:
    no free-text reasons in a verdict). ``coerce`` maps a backend
    message to the closest code; unknown text is ``unknown``,
    never a guessed code.
    """

    PROFILE_INVALID = "profile_invalid"
    CLEARED_FILE_MISSING = "cleared_file_missing"
    CLEARED_FILE_UNREADABLE = "cleared_file_unreadable"
    CLEARED_FILE_INVALID = "cleared_file_invalid"
    CLEARED_FILE_VENUE_MISMATCH = "cleared_file_venue_mismatch"
    CLEARED_FILE_SERVER_MISMATCH = "cleared_file_server_mismatch"
    CLEARED_FILE_BROKER_MISMATCH = "cleared_file_broker_mismatch"
    CLEARED_EMPTY = "cleared_empty"
    TERMINAL_UNAVAILABLE = "terminal_unavailable"
    WRONG_ACCOUNT = "wrong_account"
    WRONG_SERVER = "wrong_server"
    SYMBOLS_UNDISCOVERED = "symbols_undiscovered"
    SYMBOL_NOT_OFFERED = "symbol_not_offered"
    BARS_UNAVAILABLE = "bars_unavailable"
    BARS_STALE = "bars_stale"
    BARS_TOO_FEW = "bars_too_few"
    FEED_UNKNOWN = "feed_unknown"
    PER_LOT_UNKNOWN = "per_lot_unknown"
    VARIANT_UNDEFINED = "variant_undefined"
    VARIANT_HASH_DRIFT = "variant_hash_drift"
    EVIDENCE_INCOMPLETE = "evidence_incomplete"
    NO_SIGNAL = "no_signal"
    POSITION_OPEN_ON_SYMBOL = "position_open_on_symbol"
    MAX_POSITIONS_OPEN = "max_positions_open"
    RISK_LINE_BREACH = "risk_line_breach"
    SL_BELOW_FLOOR = "sl_below_floor"
    SIZE_REFUSED = "size_refused"
    COMMISSION_KILLS_EV = "commission_kills_ev"
    FEES_UNKNOWN = "fees_unknown"
    PRETRADE_CHECK_FAILED = "pretrade_check_failed"
    TRANSPORT_UNAVAILABLE = "transport_unavailable"
    CEX_LIVE_CONSENT_REQUIRED = "cex_live_consent_required"
    PUSH_UNCONFIGURED = "push_unconfigured"
    SIGNAL_BACKEND_UNAVAILABLE = "signal_backend_unavailable"
    AUTO_MODE_NO_RECOMMENDATION = "auto_mode_no_recommendation"
    UNKNOWN = "unknown"

    @classmethod
    def coerce(cls, value: Any) -> "ChainReasonCode":
        text = str(value or "").strip()
        for code in cls:
            if text == code.value:
                return code
        return cls.UNKNOWN


def _norm_server(server: Any) -> str:
    """Server names differ in spacing between sources: the portal
    and the cleared file write "FundedNext-Server3", the terminal
    reports "FundedNext-Server 3". Whitespace is not identity --
    compare without it. (Case is kept: it is part of the name.)"""
    return "".join(str(server or "").split())


def _opt_float(value: Any) -> Optional[float]:
    try:
        out = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if math.isnan(out) or math.isinf(out):
        return None
    return out


def _utc_iso(epoch_s: float) -> str:
    return datetime.fromtimestamp(
        float(epoch_s), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(value: Any) -> Optional[float]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.strptime(
            value.strip(), "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def next_h1_close_iso(now: Optional[float] = None) -> str:
    """Expiry of a recommendation: the next H1 close (UTC), per
    bundle §7.2 -- the same rule both live evaluators use."""
    moment = datetime.fromtimestamp(
        time.time() if now is None else float(now), tz=timezone.utc)
    nxt = moment.replace(minute=0, second=0, microsecond=0)
    if nxt <= moment:
        from datetime import timedelta

        nxt = nxt + timedelta(hours=1)
    return nxt.strftime("%Y-%m-%dT%H:%M:%SZ")


def measure_stamp_offset(last_bar_time_s: int, now_utc_s: float) -> int:
    """Measure the server stamp offset from one fresh last bar.

    The forming bar's stamp is the start of the current minute in
    server time; ``now_utc_s`` floored to the minute is the same
    instant in UTC. The difference is the offset, rounded to the
    nearest hour (MT5 servers use whole-hour offsets). Carried
    verbatim from the FundedNext evaluator fetch (same terminal,
    same measure). Match-Trader stamps are
    UTC milliseconds: offset 0, no measure.
    """
    minute_start = (int(now_utc_s) // 60) * 60
    raw = last_bar_time_s - minute_start
    return int(round(raw / 3600.0)) * 3600


# ---------------------------------------------------------------------------
# Canonical types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class VenueBar:
    """One completed venue bar, UTC epoch. The chain never sees a
    forming bar and never sees a cloud bar: adapters drop the
    forming bar and fetch venue bars only."""

    time: float
    open: float
    high: float
    low: float
    close: float
    tick_volume: float = 0.0
    volume: float = 0.0


@dataclass(frozen=True)
class VenueContext:
    """Live account figures for one evaluation run, from the
    venue itself (terminal or Match-Trader portfolio) plus the
    UTC-day risk state. A field the venue cannot establish is
    None -- and a None here refuses the run's risk lines, never
    passes them on a guessed zero (the step-8 rule, applied to
    the whole run)."""

    equity: Optional[float] = None
    day_start_equity: Optional[float] = None
    peak_equity: Optional[float] = None
    start_equity: Optional[float] = None
    open_symbols: Tuple[str, ...] = ()
    open_count: int = 0
    notes: Tuple[str, ...] = ()


@dataclass(frozen=True)
class Recommendation:
    """The canonical recommendation: the §7.2 shape both live
    evaluators already emit, plus the alert fields the
    chart-alerts design §1 adds (``alert_id``, ``issued_at``,
    ``bar_window_ref``) and the loop fields the run record needs
    (``account``, ``venue``, ``server``).

    ``to_dict`` is the wire shape: identical to the §7.2 dicts
    the evaluators emit today, so the watch and the chart-alerts
    design read it unchanged. ``lots`` and ``risk_usd`` are the
    step-9 measured size -- a recommendation never carries a
    size the sizer did not compute, and never carries a size the
    step-8 check did not pass.
    """

    strategy_id: str
    symbol: str
    direction: str  # "long" | "short"
    entry: float
    entry_range: Tuple[float, float]
    entry_bar_time: str  # ISO UTC of the bar the signal fired on
    expires_at: str  # ISO UTC, next H1 close
    stop_loss: float
    sl_distance: float
    sl_distance_usd_per_lot: float
    risk_usd: float
    risk_pct_equity: float
    take_profit_1: float
    take_profit_2: float
    lots: float
    volume_min: float
    volume_max: float
    volume_step: float
    competition_max_lots: Optional[float]
    commission_usd: float
    net_ev_usd: float
    reason: Dict[str, Any]
    invalidation: str
    condition: Optional[str]
    key: str  # strategy_id:direction:entry_time (dedup key)
    alert_id: str  # == key (chart-alerts §1)
    issued_at: str  # ISO UTC
    bar_window_ref: Dict[str, Any]
    account: str
    venue: str
    server: str
    # -- step 2 (generalised chain): mandatory from step 2.
    # Defaults keep pre-step-2 records loadable (from_dict);
    # new producers must fill them (build_recommendation does).
    broker: str = ""
    family: str = ""
    version: str = ""
    variant_hash: Optional[str] = None
    status: str = "open"
    source: str = "evaluator-chain"

    def to_dict(self) -> Dict[str, Any]:
        """The §7.2 wire shape + the alert fields."""
        return {
            "strategy_id": self.strategy_id,
            "symbol": self.symbol,
            "direction": self.direction,
            "direction_ar": "شراء" if self.direction == "long" else "بيع",
            "entry": self.entry,
            "entry_range": [self.entry_range[0], self.entry_range[1]],
            "entry_bar_time": self.entry_bar_time,
            "expires_at": self.expires_at,
            "stop_loss": self.stop_loss,
            "sl_distance": self.sl_distance,
            "sl_distance_usd_per_lot": self.sl_distance_usd_per_lot,
            "risk_usd": self.risk_usd,
            "risk_pct_equity": self.risk_pct_equity,
            "take_profit_1": self.take_profit_1,
            "take_profit_2": self.take_profit_2,
            "lots": self.lots,
            "volume_min": self.volume_min,
            "volume_max": self.volume_max,
            "volume_step": self.volume_step,
            "competition_max_lots": self.competition_max_lots,
            "commission_usd": self.commission_usd,
            "net_ev_usd": self.net_ev_usd,
            "reason": dict(self.reason),
            "invalidation": self.invalidation,
            "condition": self.condition,
            "key": self.key,
            "alert_id": self.alert_id,
            "issued_at": self.issued_at,
            "bar_window_ref": dict(self.bar_window_ref),
            "account": self.account,
            "venue": self.venue,
            "server": self.server,
            "broker": self.broker,
            "family": self.family,
            "version": self.version,
            "variant_hash": self.variant_hash,
            "status": self.status,
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Recommendation":
        """Rebuild from ``to_dict`` (the record reader). A missing
        field is a corrupt record, not a defaulted one -- except
        the six step-2 fields, which pre-step-2 records do not
        carry and which default here (``broker``/``family``/
        ``version`` "", ``variant_hash`` None, ``status``
        "open", ``source`` "evaluator-chain"); the schema flags
        a record missing them as a problem when validated."""
        entry_range = data["entry_range"]
        return cls(
            strategy_id=str(data["strategy_id"]),
            symbol=str(data["symbol"]).upper(),
            direction=str(data["direction"]),
            entry=float(data["entry"]),
            entry_range=(float(entry_range[0]), float(entry_range[1])),
            entry_bar_time=str(data["entry_bar_time"]),
            expires_at=str(data["expires_at"]),
            stop_loss=float(data["stop_loss"]),
            sl_distance=float(data["sl_distance"]),
            sl_distance_usd_per_lot=float(
                data["sl_distance_usd_per_lot"]),
            risk_usd=float(data["risk_usd"]),
            risk_pct_equity=float(data["risk_pct_equity"]),
            take_profit_1=float(data["take_profit_1"]),
            take_profit_2=float(data["take_profit_2"]),
            lots=float(data["lots"]),
            volume_min=float(data["volume_min"]),
            volume_max=float(data["volume_max"]),
            volume_step=float(data["volume_step"]),
            competition_max_lots=(
                None if data.get("competition_max_lots") is None
                else float(data["competition_max_lots"])),
            commission_usd=float(data["commission_usd"]),
            net_ev_usd=float(data["net_ev_usd"]),
            reason=dict(data["reason"]),
            invalidation=str(data["invalidation"]),
            condition=data.get("condition"),
            key=str(data["key"]),
            alert_id=str(data.get("alert_id") or data["key"]),
            issued_at=str(data["issued_at"]),
            bar_window_ref=dict(data["bar_window_ref"]),
            account=str(data["account"]),
            venue=str(data["venue"]),
            server=str(data["server"]),
            broker=str(data.get("broker") or ""),
            family=str(data.get("family") or ""),
            version=str(data.get("version") or ""),
            variant_hash=(None if data.get("variant_hash") is None
                          else str(data["variant_hash"])),
            status=str(data.get("status") or "open"),
            source=str(data.get("source") or "evaluator-chain"),
        )


# ---------------------------------------------------------------------------
# Signal: repo genome + features + runner (the reused strategy logic)
# ---------------------------------------------------------------------------


def to_candles(bars: Sequence[VenueBar], symbol: str) -> List[Any]:
    """Venue bars -> repo Candle objects (UTC times, tick_volume
    as-is, volume as-is). The import is lazy: importing this
    module never pulls the strategy lab."""
    from core.contracts import Candle

    return [Candle(symbol=symbol, timeframe=TIMEFRAME,
                   time=float(b.time),
                   open=float(b.open), high=float(b.high),
                   low=float(b.low), close=float(b.close),
                   volume=float(b.volume),
                   tick_volume=float(b.tick_volume))
            for b in bars]


class SignalBackend(ABC):
    """The signal half of a venue adapter: regenerate a cleared
    strategy from the genome (and assert its recorded hash) and
    sweep the venue bars for a fresh signal. The repo backend
    below is the default; a venue whose strategy code lives
    elsewhere (the FundingPips vendored copy) supplies its own
    backend that honours the same contract. A backend that
    cannot evaluate refuses with a named problem, never with a
    fabricated signal."""

    @abstractmethod
    def build_variant(
            self, entry: Dict[str, Any],
            definitions: Dict[str, Any],
    ) -> Tuple[Optional[Any], Optional[str]]:
        """Return (variant, None), or (None, problem)."""

    @abstractmethod
    def fresh_signal(
            self, variant: Any, candles: Sequence[Any],
    ) -> Tuple[Optional[Any], Optional[str]]:
        """Return (observation, None), or (None, problem)."""


class RepoSignalBackend(SignalBackend):
    """The repo's own signal path (the FundedNext evaluator's
    wiring, carried verbatim): genome regeneration + hash assert,
    then the StrategyRunner sweep for a fresh entry on the last
    completed bar. Fresh means: still open at the end of the
    sweep AND filled on the final completed bar. Anything older
    is a stale signal."""

    def build_variant(self, entry, definitions):
        from research.strategy_lab.contracts import StrategyFamily
        from research.strategy_lab.genome import generate_variants

        sid = entry["strategy_id"]
        snap = (definitions.get("strategies") or {}).get(sid)
        if snap is None:
            return None, f"no definition snapshot for {sid}"
        variants = generate_variants(StrategyFamily(entry["family"]),
                                     entry["asset"].upper())
        variant = next(
            (v for v in variants if v.strategy_id == sid), None)
        if variant is None:
            return None, f"genome does not generate {sid}"
        if variant.variant_hash != snap["variant_hash"]:
            return None, (f"variant_hash drift for {sid}: regenerated "
                          f"{variant.variant_hash} != recorded "
                          f"{snap['variant_hash']}")
        return variant, None

    def fresh_signal(self, variant, candles):
        from research.strategy_lab.features import extract_features
        from research.strategy_lab.runner import StrategyRunner
        from schools.pulse import _minute_of_day, _profile, _pulse_windows

        prof = _profile("XAUUSD") or {}  # same wiring as strategy_lab_run.py
        windows = _pulse_windows(prof)
        rows = extract_features(candles, variant.asset.upper(), windows,
                                None, _minute_of_day)
        if not rows:
            return None, "no features (series too short?)"
        result = StrategyRunner(cost_r=0.0).run(
            candles, rows, variant, run_id=variant.variant_hash)
        last_time = candles[-1].time
        for obs in result.observations:
            if (obs.exit_reason.value == "end_of_sample"
                    and obs.entry_time == last_time):
                return obs, None
        return None, "no signal on the last completed bar"


# ---------------------------------------------------------------------------
# Inputs: cleared file (venue-scoped), risk state, risk lines
# ---------------------------------------------------------------------------

CLEARED_STATUSES = ("active", "revoked")


def validate_cleared(
        data: Any, account: Dict[str, Any],
) -> Tuple[List[str], List[str]]:
    """Clearance is venue-scoped: broker + venue + server must
    match the configured account -- but only where BOTH sides
    state the field. The FundedNext file states all three; the
    FundingPips file states venue only (no broker, no server).
    A field one side does not state cannot mismatch; a field
    both state must agree. The file's ``account`` is provenance
    (the account the clearance was adopted for): a different
    login on the same server is a note, not a refusal (the
    FundedNext evaluator's rule, carried verbatim)."""
    problems: List[str] = []
    notes: List[str] = []
    if not isinstance(data, dict):
        return ["document is not an object"], notes
    if (data.get("broker") is not None
            and account.get("broker") is not None
            and data.get("broker") != account.get("broker")):
        problems.append(
            f"broker is {data.get('broker')!r}, expected "
            f"{account.get('broker')!r}")
    if (data.get("venue") is not None
            and account.get("venue") is not None
            and data.get("venue") != account.get("venue")):
        problems.append(
            f"venue is {data.get('venue')!r}, expected "
            f"{account.get('venue')!r}")
    if (data.get("server") is not None
            and account.get("server") is not None
            and _norm_server(data.get("server"))
            != _norm_server(account.get("server"))):
        problems.append(
            f"server is {data.get('server')!r}, expected "
            f"{account.get('server')!r}")
    if data.get("account") not in (None, account.get("login")):
        notes.append(
            f"clearance was adopted for account {data.get('account')!r} "
            f"and is applied here to {account.get('login')!r} on the same "
            f"{account.get('server')!r} feed -- governance to confirm on "
            f"the next clearance review")
    cleared = data.get("cleared")
    if not isinstance(cleared, list):
        problems.append("'cleared' is not a list")
        return problems, notes
    for i, entry in enumerate(cleared):
        for key in ("strategy_id", "asset", "family", "status",
                    "cleared_at", "cleared_by", "evidence"):
            if key not in entry:
                problems.append(f"cleared[{i}] missing {key!r}")
        if entry.get("status") not in CLEARED_STATUSES:
            problems.append(
                f"cleared[{i}] status {entry.get('status')!r} is not "
                f"one of {CLEARED_STATUSES}")
        # Per-entry venue is optional in the FundedNext file (the
        # top-level venue above is the binding one); when present
        # it must match. The FundingPips file states it per entry.
        if (entry.get("venue") is not None
                and account.get("venue") is not None
                and entry.get("venue") != account.get("venue")):
            problems.append(
                f"cleared[{i}] venue is not {account.get('venue')!r}")
    return problems, notes


def load_cleared(
        path: Any, account: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], Dict[str, Any], List[str]]:
    """Re-read the cleared file at evaluation time and return
    (active entries, document, notes). A missing, corrupt or
    venue-mismatched file is a failed read (``ChainError``),
    never an empty evaluation: the emptiness of a VALID file is
    the gate, not an error. Only ``active`` entries are returned;
    ``revoked`` entries are in the document, never evaluated."""
    path = Path(str(path))
    if not path.exists():
        raise ChainError(
            ChainReasonCode.CLEARED_FILE_MISSING,
            f"cleared file {path} does not exist")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ChainError(
            ChainReasonCode.CLEARED_FILE_UNREADABLE,
            f"cleared file unreadable: {exc}") from exc
    except ValueError as exc:
        raise ChainError(
            ChainReasonCode.CLEARED_FILE_INVALID,
            f"cleared file corrupt: {exc}") from exc
    problems, notes = validate_cleared(data, account)
    if problems:
        raise ChainError(
            ChainReasonCode.CLEARED_FILE_INVALID,
            f"cleared file {path} is invalid: {problems}")
    active = [e for e in data["cleared"] if e.get("status") == "active"]
    return active, data, notes


def load_definitions(path: Any) -> Dict[str, Any]:
    """The definitions snapshot (live-registry variant hashes).
    A missing or corrupt snapshot is a failed read."""
    path = Path(str(path))
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ChainError(
            ChainReasonCode.CLEARED_FILE_UNREADABLE,
            f"definitions snapshot unreadable: {exc}") from exc


def _atomic_write_json(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def _risk_state_path(run_dir: str, login: str) -> str:
    return os.path.join(run_dir, f"evaluator_state_{login}.json")


def load_risk_state(
        run_dir: str, login: str, equity: float,
        now: Optional[float] = None,
        state_path: Optional[str] = None) -> Dict[str, Any]:
    """Day-start / peak for the risk lines, per account, UTC day
    boundary. Seeded from live equity on the first run of the
    day -- the same rule the FundedNext evaluator and the watches
    use. The state file is the evaluator's own; the chain reads
    and writes it, it never invents the numbers."""
    moment = datetime.fromtimestamp(
        time.time() if now is None else float(now), tz=timezone.utc)
    today = moment.strftime("%Y-%m-%d")
    path = (state_path if state_path is not None
            else _risk_state_path(run_dir, login))
    try:
        with open(path, encoding="utf-8") as fh:
            state = json.load(fh)
    except (OSError, ValueError):
        state = {}
    if not isinstance(state, dict) or state.get("day") != today:
        state = {"day": today, "day_start_equity": float(equity),
                 "peak_equity": float(equity)}
    else:
        state["day_start_equity"] = float(state["day_start_equity"])
        state["peak_equity"] = max(float(state["peak_equity"]),
                                   float(equity))
    return state


def save_risk_state(
        run_dir: str, login: str, state: Dict[str, Any],
        state_path: Optional[str] = None) -> None:
    _atomic_write_json(
        state_path if state_path is not None
        else _risk_state_path(run_dir, login), state)


def risk_line_breach(
        profile: AccountProfile, context: VenueContext,
) -> Optional[str]:
    """The global refusal: any risk line breached stops ALL
    entries. The arithmetic is the step-8 check §8, verbatim,
    minus the per-trade would-breach legs (this is a run-level
    refusal, not a per-trade check): owner daily 3% of
    day-start, owner trailing 10% from the peak, provider daily
    and provider overall from the profile's provider limits when
    present. A provider overall line without a start equity is
    untestable -- the caller records it as a note, never a
    refusal on its own (the step-8 unknown, same words)."""
    equity = context.equity
    day_start = context.day_start_equity
    peak = context.peak_equity
    start = context.start_equity
    if equity is None or equity <= 0:
        return ("equity unknown; risk lines cannot be checked")
    if day_start is None or day_start <= 0:
        return ("day-start equity unknown; the daily loss line "
                "cannot be checked")
    daily_pnl = equity - day_start
    budget = OWNER_DAILY_CAP_PCT / 100.0 * day_start
    if daily_pnl <= -budget:
        return (f"owner daily line breached: daily P&L {daily_pnl:.2f} "
                f"(limit -{budget:.2f})")
    # Owner overall warning (step 2, FundedNext terms): an
    # optional ``overall_warning_pct`` in limits_owner (7% for
    # FundedNext: equity <= 93,000 at the $100,000 baseline).
    # Checked here, with the owner lines, before the provider
    # lines -- the step-8 order: an owner line is the binding
    # one and is named first. Without a start equity the line
    # is untestable (the caller notes it, never a refusal on
    # its own).
    owner = profile.limits_owner
    if isinstance(owner, dict):
        warn_pct = _opt_float(owner.get("overall_warning_pct"))
        if warn_pct is not None and warn_pct > 0:
            if start is not None and start > 0:
                warn_floor = start * (1.0 - warn_pct / 100.0)
                if equity <= warn_floor:
                    return (f"owner overall warning breached: "
                            f"equity {equity:.2f} <= "
                            f"{warn_floor:.2f} ({warn_pct:.1f}% "
                            f"of start {start:.2f})")
    provider = profile.limits_provider
    if isinstance(provider, dict):
        daily_pct = _opt_float(provider.get("daily_pct"))
        if daily_pct is not None and daily_pct > 0:
            p_budget = daily_pct / 100.0 * day_start
            if daily_pnl <= -p_budget:
                return (f"provider daily line breached: daily P&L "
                        f"{daily_pnl:.2f} (limit -{p_budget:.2f})")
    # Owner trailing BEFORE provider overall: the step-8 check §8
    # order is owner daily, provider daily, owner trailing,
    # provider overall, and the two 10% floors coincide exactly
    # when peak == start equity -- the owner line is the binding
    # one and must be the one named.
    if peak is None or peak <= 0:
        return ("equity peak unknown; the trailing drawdown line "
                "cannot be checked")
    floor = peak * (1.0 - OWNER_TRAILING_CAP_PCT / 100.0)
    if equity <= floor:
        return (f"owner trailing line breached: equity {equity:.2f} "
                f"<= {floor:.2f} (90% of peak {peak:.2f})")
    if isinstance(provider, dict):
        overall_pct = _opt_float(provider.get("overall_pct"))
        if overall_pct is not None and overall_pct > 0:
            if start is not None and start > 0:
                p_floor = start * (1.0 - overall_pct / 100.0)
                if equity <= p_floor:
                    return (f"provider overall line breached: equity "
                            f"{equity:.2f} <= {p_floor:.2f}")
    return None


# ---------------------------------------------------------------------------
# Venue adapters: one contract, one transport per venue
# ---------------------------------------------------------------------------


class VenueAdapter(ABC):
    """One venue's transport + venue terms, behind one contract.

    The chain runner only ever calls these methods; it never
    knows whether the bars came from an MT5 terminal or a
    Match-Trader API. A venue term the adapter cannot establish
    is None (no cap, no commission gate) -- never a guessed
    number. ``signal`` is the strategy backend: the repo backend
    by default; a venue whose strategy code lives elsewhere
    supplies its own.
    """

    venue: str = ""
    signal: Optional[SignalBackend]

    def __init__(self, signal: Optional[SignalBackend] = None) -> None:
        # None means "no backend wired": a venue whose strategy
        # code lives elsewhere supplies its own backend; calling
        # require_signal() without one refuses by name.
        self.signal = signal

    def require_signal(self) -> SignalBackend:
        """The venue's signal backend, or a named refusal when
        none was wired (the Match-Trader repo adapter has no
        backend: its strategy code is the VM-side vendored copy,
        supplied by the caller)."""
        if self.signal is None:
            raise ChainError(
                ChainReasonCode.SIGNAL_BACKEND_UNAVAILABLE,
                "no signal backend wired for this adapter -- the "
                "venue's strategy code lives outside this checkout")
        return self.signal

    @abstractmethod
    def connect(self, account: Dict[str, Any]) -> Dict[str, Any]:
        """Attach to the venue and verify the configured login.
        Returns the account info ({login, server, balance,
        equity}). Raises ChainError on any failure."""

    @abstractmethod
    def discover_offered(self) -> Dict[str, Any]:
        """The account's offered symbols, from the venue itself.
        Returns {SYMBOL: spec}. None (a failed read) raises
        ChainError; an empty dict is a fact -- every strategy is
        then skipped as not offered, not a failure."""

    #: Timeframes this adapter can fetch venue bars for. The
    #: evaluator chain only ever asks for M1; the outcome job may
    #: ask for more (M15 for December alerts). An adapter
    #: declares what it supports here and refuses anything else
    #: instead of fetching the wrong timeframe's bars.
    SUPPORTED_TIMEFRAMES: Tuple[str, ...] = ("M1",)

    @abstractmethod
    def fetch_bars(
            self, symbol: str, limit: int = BARS_M1,
            now_s: Optional[float] = None,
            timeframe: str = "M1",
    ) -> Tuple[List[VenueBar], int]:
        """Newest completed venue bars on ``timeframe`` (M1 unless
        the caller asks for one of SUPPORTED_TIMEFRAMES),
        ascending, UTC times, forming bar dropped. Returns (bars,
        offset_s). A stale or missing feed raises ChainError --
        never "no signal"."""

    @abstractmethod
    def spread_snapshot(self, symbol: str) -> Dict[str, Any]:
        """Live {bid, ask, spread, tick, spec} for one symbol,
        from the venue itself. Raises ChainError when unreadable."""

    @abstractmethod
    def live_context(
            self, risk_state: Optional[Dict[str, Any]] = None,
            now: Optional[float] = None,
    ) -> VenueContext:
        """Live equity + open positions from the venue, with the
        UTC-day risk state applied. ``risk_state`` None seeds
        day-start/peak from current equity (first-run semantics,
        noted)."""

    @abstractmethod
    def usd_per_lot(
            self, symbol: str, spec: Any,
    ) -> Tuple[Optional[float], Optional[str]]:
        """USD value of a 1.0 price move for one lot. Returns
        (value, None), or (None, problem)."""

    def instrument_type(
            self, strategy_id: str,
            definitions: Dict[str, Any]) -> str:
        """forex / commodity / index, from the definitions
        snapshot (default "forex" when unstated)."""
        return ((definitions.get("strategies") or {})
                .get(strategy_id, {}).get("instrument_type")
                or "forex")

    def commission_per_lot(self, instrument_type: str) -> float:
        """Round-trip commission per lot, in USD. The default is
        no commission gate; a venue that charges one overrides
        it (the MT5 adapter: FundedNext terms)."""
        return 0.0

    def commission_for(
            self, symbol: str, instrument_type: str, lots: float,
            entry_price: float) -> Optional[float]:
        """Round-trip commission in USD for one sized trade, or
        None when the venue cannot price it. The default is the
        per-lot term x lots x 2 sides (the MT5/Match-Trader
        shape). A venue whose fee is ad valorem (CEX: a taker
        fraction of notional) overrides this and returns None
        while its fee tier is unknown -- an unknown fee refuses
        the recommendation, it is never guessed as zero."""
        return (self.commission_per_lot(instrument_type)
                * float(lots) * 2.0)

    def max_lots(self, instrument_type: str) -> Optional[float]:
        """Venue/competition lot cap for one trade. None means
        the venue states no cap -- the venue volumeMax still
        applies, and the sizer still refuses above it."""
        return None

    def max_open_positions(self) -> Optional[int]:
        """Competition cap on open positions. None means the
        venue states no cap."""
        return None


def _load_mt5():
    """Import MetaTrader5 lazily: importable only on Windows
    with a terminal installed; tests run against a fake mt5
    module instead."""
    import MetaTrader5 as mt5

    return mt5


class Mt5VenueAdapter(VenueAdapter):
    """The MT5 terminal adapter: path-only attach, configured
    login/server verification, symbol discovery, M1 venue bars
    with warmup, live tick + specs, USD-per-lot conversion.

    Generalized from the FundedNext evaluator
    (``scripts/fundednext_recommend.py``): same
    connect/discover/fetch/spread/usd-per-lot, parameterized by the
    account dict instead of hardcoded to FundedNext.
    The account dict carries: login, server, broker, venue,
    terminal_path, and optionally baseline (start equity),
    commission_per_lot, competition_max_lots {forex, other},
    max_open_positions. A term the account does not state is
    None -- the adapter never invents a competition term.
    """

    venue = "mt5"

    #: Timeframes this adapter can fetch venue bars for (the
    #: outcome job asks for M15 for December alerts; the
    #: evaluator chain only ever asks for M1).
    SUPPORTED_TIMEFRAMES: Tuple[str, ...] = ("M1", "M15")

    def __init__(self, mt5: Any = None,
                 signal: Optional[SignalBackend] = None) -> None:
        super().__init__(signal=signal or RepoSignalBackend())
        self._mt5 = mt5
        self._account: Dict[str, Any] = {}

    def _terminal(self) -> Any:
        if self._mt5 is None:
            self._mt5 = _load_mt5()
        return self._mt5

    def connect(self, account: Dict[str, Any]) -> Dict[str, Any]:
        """Path-only attach: no login/password/server is ever
        passed, so the adapter cannot log in as any other
        account. Aborts unless the terminal is logged in as the
        CONFIGURED login on the CONFIGURED server."""
        mt5 = self._terminal()
        self._account = dict(account)
        terminal_path = account.get("terminal_path")
        if not terminal_path:
            raise ChainError(
                ChainReasonCode.TERMINAL_UNAVAILABLE,
                "account has no terminal_path")
        if not mt5.initialize(path=terminal_path):
            raise ChainError(
                ChainReasonCode.TERMINAL_UNAVAILABLE,
                f"mt5.initialize(path={terminal_path!r}) failed: "
                f"{mt5.last_error()}")
        info = mt5.account_info()
        if info is None:
            raise ChainError(
                ChainReasonCode.TERMINAL_UNAVAILABLE,
                "mt5.account_info() returned None: no login")
        login = str(getattr(info, "login", ""))
        server = str(getattr(info, "server", ""))
        if login != str(account.get("login")):
            raise ChainError(
                ChainReasonCode.WRONG_ACCOUNT,
                f"terminal is logged in as {login}, not "
                f"{account.get('login')}: refusing to evaluate "
                f"from the wrong account")
        if _norm_server(server) != _norm_server(account.get("server")):
            raise ChainError(
                ChainReasonCode.WRONG_SERVER,
                f"terminal is logged in on {server!r}, not "
                f"{account.get('server')!r}: refusing to evaluate "
                f"from the wrong server")
        return {"login": login, "server": server,
                "balance": float(getattr(info, "balance", 0.0) or 0.0),
                "equity": float(getattr(info, "equity", 0.0) or 0.0)}

    def discover_offered(self) -> Dict[str, Any]:
        mt5 = self._terminal()
        all_symbols = mt5.symbols_get()
        if all_symbols is None:
            raise ChainError(
                ChainReasonCode.SYMBOLS_UNDISCOVERED,
                f"symbols_get() failed: {mt5.last_error()}")
        offered: Dict[str, Any] = {}
        for sym in all_symbols:
            name = str(getattr(sym, "name", "") or "").upper()
            if name:
                offered[name] = sym
        return offered

    @staticmethod
    def _field(row: Any, name: str, default: float = 0.0) -> float:
        """Dict-or-numpy-void field read: the real terminal
        returns numpy void records (no .get), the tests may use
        plain dicts."""
        try:
            value = row[name]
        except (KeyError, IndexError, TypeError):
            return default
        return default if value is None else float(value)

    def fetch_bars(
            self, symbol: str, limit: int = BARS_M1,
            now_s: Optional[float] = None,
            timeframe: str = "M1",
    ) -> Tuple[List[VenueBar], int]:
        """Newest venue bars on ``timeframe`` (M1/M15), forming
        bar dropped, ascending, UTC times. Warmup: the terminal's
        bar cache goes cold for symbols nobody selected recently
        -- select, then retry up to 3 times, sleeping 30s between
        tries, until the last bar is fresh. A feed whose last bar
        is stale after warmup is a failed read, never "no
        signal". The forming bar is dropped by the timeframe's
        own length (a bar is complete at its close): 60s for M1
        -- the decided m10 margin, unchanged -- 900s for M15.
        The stamp-offset measure still holds for M15: offsets
        are whole hours, and the forming bar's open is at most
        one bar length from the minute floor, inside the
        rounding."""
        mt5 = self._terminal()
        tf = str(timeframe or "").strip().upper()
        if tf == "M1":
            tf_const = mt5.TIMEFRAME_M1
        elif tf == "M15":
            tf_const = mt5.TIMEFRAME_M15
        else:
            raise ChainError(
                ChainReasonCode.BARS_UNAVAILABLE,
                f"{symbol}: unsupported timeframe {timeframe!r} for "
                f"MT5 bars (supported: M1, M15)")
        now = time.time() if now_s is None else float(now_s)
        info = mt5.symbol_info(symbol)
        if info is None:
            raise ChainError(
                ChainReasonCode.BARS_UNAVAILABLE,
                f"{symbol}: symbol_info returned None")
        if not mt5.symbol_select(symbol, True):
            raise ChainError(
                ChainReasonCode.BARS_UNAVAILABLE,
                f"{symbol}: symbol_select failed: {mt5.last_error()}")
        last_error = "copy_rates_from_pos returned no bars"
        rates: Any = None
        offset_s = 0
        now_server = now
        for attempt in range(WARMUP_TRIES):
            if attempt:
                time.sleep(WARMUP_WAIT_S)
                now = now + WARMUP_WAIT_S
            rates = mt5.copy_rates_from_pos(
                symbol, tf_const, 0, limit)
            if rates is None or len(rates) == 0:
                last_error = ("copy_rates_from_pos returned no bars: "
                              f"{mt5.last_error()}")
                continue
            offset_s = measure_stamp_offset(int(rates[-1]["time"]), now)
            now_server = now + offset_s
            last_server = int(rates[-1]["time"])
            if now_server - last_server <= STALE_BAR_MAX_S:
                break
            last_error = (f"last bar is "
                          f"{int(now_server - last_server)}s stale "
                          f"(> {STALE_BAR_MAX_S}s)")
        else:
            raise ChainError(
                ChainReasonCode.BARS_STALE,
                f"{symbol}: {last_error} after {WARMUP_TRIES} warmup "
                f"tries -- terminal feed is blind, refusing to "
                f"evaluate on old bars")
        bars: List[VenueBar] = []
        margin = timeframe_seconds(tf)
        for row in rates:
            ts_server = int(row["time"])
            if ts_server + margin > now_server:
                continue  # forming bar: not a completed signal bar
            bars.append(VenueBar(
                time=float(ts_server - offset_s),
                open=float(row["open"]), high=float(row["high"]),
                low=float(row["low"]), close=float(row["close"]),
                tick_volume=self._field(row, "tick_volume"),
                volume=self._field(row, "real_volume")))
        if len(bars) < MIN_COMPLETED_BARS:
            raise ChainError(
                ChainReasonCode.BARS_TOO_FEW,
                f"{symbol}: only {len(bars)} completed {tf} bars "
                f"(need >= {MIN_COMPLETED_BARS} for features)")
        bars.sort(key=lambda b: b.time)
        return bars, offset_s

    def spread_snapshot(self, symbol: str) -> Dict[str, Any]:
        mt5 = self._terminal()
        tick = mt5.symbol_info_tick(symbol)
        info = mt5.symbol_info(symbol)
        if tick is None or info is None:
            raise ChainError(
                ChainReasonCode.FEED_UNKNOWN,
                f"{symbol}: no live tick or symbol info")
        return {"bid": float(tick.bid), "ask": float(tick.ask),
                "spread": float(tick.ask) - float(tick.bid),
                "tick": float(getattr(info, "point", 0) or 0),
                "spec": info}

    def live_context(
            self, risk_state: Optional[Dict[str, Any]] = None,
            now: Optional[float] = None,
    ) -> VenueContext:
        mt5 = self._terminal()
        info = mt5.account_info()
        if info is None:
            raise ChainError(
                ChainReasonCode.TERMINAL_UNAVAILABLE,
                "account_info() returned None")
        equity = float(info.equity)
        positions = mt5.positions_get() or []
        open_symbols = tuple(sorted(
            {str(p.symbol).upper() for p in positions
             if getattr(p, "symbol", None)}))
        if risk_state is None:
            return VenueContext(
                equity=equity, day_start_equity=equity,
                peak_equity=equity,
                start_equity=_opt_float(
                    self._account.get("baseline")),
                open_symbols=open_symbols,
                open_count=len(positions),
                notes=("day-start/peak seeded from current equity "
                       "(first run of the day)",))
        return VenueContext(
            equity=equity,
            day_start_equity=_opt_float(
                risk_state.get("day_start_equity")),
            peak_equity=_opt_float(risk_state.get("peak_equity")),
            start_equity=_opt_float(
                self._account.get("baseline")),
            open_symbols=open_symbols,
            open_count=len(positions),
            notes=())

    def usd_per_lot(
            self, symbol: str, spec: Any,
    ) -> Tuple[Optional[float], Optional[str]]:
        """USD value of a 1.0 price move for one lot:
        trade_contract_size converted from the symbol's profit
        currency to USD at the live terminal tick. USD pairs are
        1.0."""
        contract = float(getattr(spec, "trade_contract_size", 0) or 0)
        if contract <= 0:
            return None, f"no contract size for {symbol}"
        profit_ccy = str(getattr(spec, "currency_profit", "") or "").upper()
        if profit_ccy == "USD":
            return contract, None
        if not profit_ccy:
            return None, f"no profit currency for {symbol}"
        mt5 = self._terminal()
        for pair, invert in ((profit_ccy + "USD", False),
                             ("USD" + profit_ccy, True)):
            try:
                mt5.symbol_select(pair, True)
            except Exception:
                pass
            tick = mt5.symbol_info_tick(pair)
            if tick is None:
                continue
            bid = float(tick.bid)
            if bid <= 0:
                continue
            rate = bid if not invert else 1.0 / bid
            return contract * rate, None
        return None, (f"no USD conversion for profit currency "
                      f"{profit_ccy} ({symbol})")

    def commission_per_lot(self, instrument_type: str) -> float:
        """FundedNext terms, from the account config when stated
        (default $3/lot forex + commodities, round trip; $0
        indices). The term lives in the account, not the chain:
        another MT5 competition states its own."""
        if instrument_type in ("forex", "commodity"):
            return float(self._account.get("commission_per_lot", 3.0))
        return 0.0

    def max_lots(self, instrument_type: str) -> Optional[float]:
        caps = self._account.get("competition_max_lots") or {}
        if instrument_type == "forex":
            return _opt_float(caps.get("forex", 5.0))
        return _opt_float(caps.get("other", 3.0))

    def max_open_positions(self) -> Optional[int]:
        value = _opt_float(self._account.get("max_open_positions"))
        return None if value is None else int(value)


class MatchTraderVenueAdapter(VenueAdapter):
    """The Match-Trader adapter (FundingPips): REST candles /
    quotes / symbols + MCP portfolio, M1 venue bars.

    Generalized from ``hidden_files/fundingpips_recommend.py``:
    same transport shape, same M1-only rule, same forming-bar
    drop, same per-lot formula (contractSize x multiplier when
    present, else contractSize). Two things the repo cannot
    carry, so both are injected:

    * The transport: ``rest(*args)`` and ``mcp(name, arguments)``
      callables, supplied by the caller (on the VM, the
      ``custom.match-trader`` connector CLIs -- ``mt.py`` /
      ``mcp_client.py`` -- behind the evaluator's ``rest`` /
      ``mcp_tool``). With no transport the adapter refuses
      ``transport_unavailable`` by name; it never fabricates
      bars, quotes or a portfolio.
    * The signal backend: the repo backend cannot run here --
      the FundingPips strategy code is the VM-side vendored copy
      (``hidden_files/fundingpips_vendor/``, pinned to
      device-main a2e1e10). The caller supplies a backend that
      honours the ``SignalBackend`` contract against the vendored
      code; with none wired, ``require_signal`` refuses.

    The login cannot be verified at this transport: the
    portfolio payload carries no account id (verified from the
    watch -- ``summary`` / ``positions`` only), so the token is
    the identity and the cleared file's ``account`` field is the
    binding check (``load_cleared`` refuses a file adopted for
    another account). That limit is recorded as a note on every
    run, not hidden.
    """

    venue = "match-trader"

    def __init__(
            self, rest: Optional[Callable[..., Any]] = None,
            mcp: Optional[Callable[..., Any]] = None,
            signal: Optional[SignalBackend] = None) -> None:
        super().__init__(signal=signal)
        self._rest = rest
        self._mcp = mcp
        self._account: Dict[str, Any] = {}
        self._symbols: Optional[Dict[str, Any]] = None

    def _require_rest(self) -> Callable[..., Any]:
        if self._rest is None:
            raise ChainError(
                ChainReasonCode.TRANSPORT_UNAVAILABLE,
                "no Match-Trader REST transport wired -- the "
                "connector CLIs (mt.py) live on the VM, not in "
                "this checkout")
        return self._rest

    def _require_mcp(self) -> Callable[..., Any]:
        if self._mcp is None:
            raise ChainError(
                ChainReasonCode.TRANSPORT_UNAVAILABLE,
                "no Match-Trader MCP transport wired -- the "
                "connector CLIs (mcp_client.py) live on the VM, "
                "not in this checkout")
        return self._mcp

    def _call(self, fn: Callable[..., Any], *args: Any) -> Any:
        try:
            return fn(*args)
        except ChainError:
            raise
        except Exception as exc:
            raise ChainError(
                ChainReasonCode.TERMINAL_UNAVAILABLE,
                f"Match-Trader transport failed: {exc}") from exc

    def connect(self, account: Dict[str, Any]) -> Dict[str, Any]:
        self._account = dict(account)
        portfolio = self._call(
            self._require_mcp(), "get_portfolio_state", {})
        if not isinstance(portfolio, dict):
            raise ChainError(
                ChainReasonCode.TERMINAL_UNAVAILABLE,
                "get_portfolio_state returned no portfolio")
        summary = portfolio.get("summary") or {}
        equity = _opt_float(summary.get("equity"))
        if equity is None:
            raise ChainError(
                ChainReasonCode.TERMINAL_UNAVAILABLE,
                "get_portfolio_state returned no equity")
        return {"login": str(account.get("login") or ""),
                "server": str(account.get("server") or ""),
                "balance": _opt_float(summary.get("balance")) or 0.0,
                "equity": equity,
                "note": ("login not verifiable at the Match-Trader "
                         "transport (token-scoped); the cleared "
                         "file's account field is the binding check")}

    def discover_offered(self) -> Dict[str, Any]:
        body = self._call(self._require_rest(), "symbols")
        if not isinstance(body, dict):
            raise ChainError(
                ChainReasonCode.SYMBOLS_UNDISCOVERED,
                "symbols call returned no body")
        symbols = {s["symbol"]: s for s in body.get("symbols") or []}
        self._symbols = symbols
        return symbols

    def _spec(self, symbol: str) -> Optional[Dict[str, Any]]:
        if self._symbols is None:
            self.discover_offered()
        return (self._symbols or {}).get(symbol)

    def fetch_bars(
            self, symbol: str, limit: int = BARS_M1,
            now_s: Optional[float] = None,
            timeframe: str = "M1",
    ) -> Tuple[List[VenueBar], int]:
        """Newest M1 venue bars, forming bar dropped, ascending,
        UTC times. Match-Trader stamps are UTC milliseconds:
        offset 0, no measure. A last bar older than 900s is a
        failed read, never "no signal". M1 only: any other
        timeframe is refused, never fetched as M1 bars."""
        if str(timeframe or "").strip().upper() != "M1":
            raise ChainError(
                ChainReasonCode.BARS_UNAVAILABLE,
                f"{symbol}: unsupported timeframe {timeframe!r} for "
                f"Match-Trader bars (supported: M1)")
        now = time.time() if now_s is None else float(now_s)
        body = self._call(
            self._require_rest(), "candles", "--symbol", symbol,
            "--interval", "M1", "--limit", str(limit))
        if not isinstance(body, dict):
            raise ChainError(
                ChainReasonCode.BARS_UNAVAILABLE,
                f"{symbol}: candles call returned no body")
        raw = body.get("candles") or []
        if len(raw) < MIN_COMPLETED_BARS:
            raise ChainError(
                ChainReasonCode.BARS_TOO_FEW,
                f"{symbol}: only {len(raw)} M1 bars "
                f"(need >= {MIN_COMPLETED_BARS} for features)")
        bars: List[VenueBar] = []
        for b in raw:
            ts = float(b["timestamp"]) / 1000.0
            if ts + FORMING_MARGIN_S > now:
                continue  # forming bar: not a completed signal bar
            bars.append(VenueBar(
                time=ts,
                open=float(b["open"]), high=float(b["high"]),
                low=float(b["low"]), close=float(b["close"]),
                tick_volume=float(b.get("tickCount") or 0),
                volume=0.0))
        if len(bars) < MIN_COMPLETED_BARS:
            raise ChainError(
                ChainReasonCode.BARS_TOO_FEW,
                f"{symbol}: only {len(bars)} completed M1 bars "
                f"(need >= {MIN_COMPLETED_BARS})")
        bars.sort(key=lambda b: b.time)
        if now - bars[-1].time > STALE_BAR_MAX_S:
            raise ChainError(
                ChainReasonCode.BARS_STALE,
                f"{symbol}: last bar is "
                f"{int(now - bars[-1].time)}s stale "
                f"(> {STALE_BAR_MAX_S}s)")
        return bars, 0

    def spread_snapshot(self, symbol: str) -> Dict[str, Any]:
        body = self._call(
            self._require_rest(), "quotes", "--symbols", symbol)
        if not isinstance(body, dict):
            raise ChainError(
                ChainReasonCode.FEED_UNKNOWN,
                f"{symbol}: quotes call returned no body")
        quotes = {q["symbol"]: q for q in body.get("quotes") or []}
        quote = quotes.get(symbol)
        if quote is None:
            raise ChainError(
                ChainReasonCode.FEED_UNKNOWN,
                f"{symbol}: no live quote")
        spec = self._spec(symbol)
        if spec is None:
            raise ChainError(
                ChainReasonCode.FEED_UNKNOWN,
                f"{symbol}: no venue spec")
        return {"bid": float(quote["bid"]), "ask": float(quote["ask"]),
                "spread": float(quote["ask"]) - float(quote["bid"]),
                "tick": float(spec.get("sizeOfOnePoint") or 0),
                "spec": spec}

    def live_context(
            self, risk_state: Optional[Dict[str, Any]] = None,
            now: Optional[float] = None,
    ) -> VenueContext:
        portfolio = self._call(
            self._require_mcp(), "get_portfolio_state", {})
        if not isinstance(portfolio, dict):
            raise ChainError(
                ChainReasonCode.TERMINAL_UNAVAILABLE,
                "get_portfolio_state returned no portfolio")
        summary = portfolio.get("summary") or {}
        equity = _opt_float(summary.get("equity"))
        if equity is None:
            raise ChainError(
                ChainReasonCode.TERMINAL_UNAVAILABLE,
                "get_portfolio_state returned no equity")
        positions = portfolio.get("positions") or []
        open_symbols = tuple(sorted(
            {str(p.get("symbol")).upper() for p in positions
             if p.get("symbol")}))
        if risk_state is None:
            return VenueContext(
                equity=equity, day_start_equity=equity,
                peak_equity=equity,
                start_equity=_opt_float(
                    self._account.get("baseline")),
                open_symbols=open_symbols,
                open_count=len(positions),
                notes=("day-start/peak seeded from current equity "
                       "(first run of the day)",))
        return VenueContext(
            equity=equity,
            day_start_equity=_opt_float(
                risk_state.get("day_start_equity")),
            peak_equity=_opt_float(risk_state.get("peak_equity")),
            start_equity=_opt_float(
                self._account.get("baseline")),
            open_symbols=open_symbols,
            open_count=len(positions),
            notes=())

    def usd_per_lot(
            self, symbol: str, spec: Any,
    ) -> Tuple[Optional[float], Optional[str]]:
        """USD value of a 1.0 price move for one lot: contractSize
        x multiplier when multiplier is present, else contractSize
        (the FundingPips evaluator's formula, mirrored from the
        watch)."""
        if not isinstance(spec, dict):
            return None, f"no venue spec for {symbol}"
        contract = _opt_float(spec.get("contractSize")) or 0.0
        mult = _opt_float(spec.get("multiplier")) or 0.0
        value = contract * mult if mult else contract
        if value <= 0:
            return None, f"no per-lot value for {symbol}"
        return value, None

    def commission_per_lot(self, instrument_type: str) -> float:
        """No commission gate is recorded for FundingPips: the
        FundingPips evaluator carries no commission check, and
        the chain invents no venue term. A commission term, when
        the venue states one, belongs in the account config."""
        return 0.0


class SpotLongOnlySignalBackend(SignalBackend):
    """A signal backend that only lets long observations through.

    OKX spot (``tdMode: "cash"``) has no short side: a short signal
    cannot be executed on the venue, so it is refused here -- the
    chain records it as no signal with the reason in the text, never
    as a short recommendation a manual trader could not fill. Perps
    (a later fork, design §8.2) would carry their own backend.
    """

    def __init__(self, inner: SignalBackend) -> None:
        self._inner = inner

    def build_variant(
            self, entry: Dict[str, Any],
            definitions: Dict[str, Any],
    ) -> Tuple[Optional[Any], Optional[str]]:
        return self._inner.build_variant(entry, definitions)

    def fresh_signal(
            self, variant: Any, candles: Sequence[Any],
    ) -> Tuple[Optional[Any], Optional[str]]:
        obs, problem = self._inner.fresh_signal(variant, candles)
        if problem:
            return None, problem
        if str(getattr(obs, "direction", "")) != "long":
            return None, (
                "short signal refused: CEX spot has no short side "
                "-- a short observation is not a recommendation "
                "on this venue")
        return obs, None


class CexVenueAdapter(VenueAdapter):
    """The CEX spot venue adapter: public venue bars, book
    spread, marked balances, ad valorem taker fees.

    The venue is injected -- a bound venue from the m8 bind
    (``bind_cex_engine``), or a factory that builds one at
    connect time. The adapter never builds a venue itself, never
    resolves credentials, never starts an engine: connect is the
    bind (or the re-check of an already-bound venue), and the
    live-consent gate is re-checked there for a live profile
    (the bind enforces it first; this is defence-in-depth).
    Bars are the bound venue's history candles only (OKX or
    Bybit) -- no Twelve Data, no cloud-bar fallback anywhere.
    Venue times are real UTC
    (design §8.4: no MT5 +3600s offset), so the bar offset is
    always 0. The staleness gate is the chain's 900s -- stricter
    than the design's 2h crypto outer bound (§8.3), which it
    subsumes. The SL floor is the chain's max(2x spread, 10x
    tick): on spot the spread is the live book (best ask minus
    best bid, from the public ticker) and the tick is the
    instrument's tickSz -- both exist on spot, so the rule
    applies directly. One unit of base is one "lot": the USD
    value of a 1.0 price move for one lot is $1.00 on a
    USDT-quoted instrument (the m9 USDT-only equity convention).
    Fees are ad valorem: the round trip is 2 x taker x lots x
    entry price, taker from the account's fee tier (the binding's
    discovery, else a lazy venue read); an unknown fee tier
    refuses the recommendation (FEES_UNKNOWN), it is never
    guessed as zero. An open position on spot is a base-currency
    balance at or above the instrument's minimum size.
    """

    venue = "cex"

    def __init__(
            self, venue: Any = None,
            venue_factory: Optional[Callable[[], Tuple[Any, Any]]] = None,
            profile: Optional[AccountProfile] = None,
            binding: Any = None,
            signal: Optional[SignalBackend] = None,
            paper_equity: Optional[float] = None) -> None:
        super().__init__(
            signal=signal
            or SpotLongOnlySignalBackend(RepoSignalBackend()))
        self._venue = venue
        self._venue_factory = venue_factory
        self._profile = profile
        self._binding = binding
        self._paper_equity = _opt_float(paper_equity)
        self._account: Dict[str, Any] = {}
        self._specs: Dict[str, Dict[str, Any]] = {}
        # Base currency -> listed USDT instrument, for VALUATION of
        # balance holdings only (e.g. OKB on OKX). Deliberately a
        # separate map from `_specs`: being priceable must never make
        # an asset offered, cleared, or evaluable -- that vocabulary
        # is CEX_ASSET_TO_INST plus a governance decision.
        self._valuation_insts: Dict[str, str] = {}
        self._fees: Dict[str, Optional[float]] = {}
        self._discovery_notes: List[str] = []
        self._discovered = False

    def _require_venue(self) -> Any:
        if self._venue is None:
            raise ChainError(
                ChainReasonCode.TRANSPORT_UNAVAILABLE,
                "CEX venue is not connected -- connect() builds the "
                "bound venue first")
        return self._venue

    def _asset_table(self) -> Dict[str, str]:
        from research.strategy_lab.contracts import cex_asset_to_inst

        exchange = ""
        if self._profile is not None:
            exchange = str(self._profile.exchange or "")
        if not exchange:
            exchange = str(self._account.get("exchange") or "okx")
        return cex_asset_to_inst(exchange)

    def _inst_for(self, symbol: str) -> str:
        inst = self._asset_table().get(
            str(symbol or "").strip().lower())
        if not inst:
            raise ChainError(
                ChainReasonCode.BARS_UNAVAILABLE,
                f"{symbol}: no instrument mapping for this "
                f"exchange -- the asset is not in the CEX "
                f"vocabulary")
        return inst

    def _spec_for(self, symbol: str) -> Dict[str, Any]:
        key = str(symbol or "").upper()
        if not self._discovered:
            self.discover_offered()
        spec = self._specs.get(key)
        if spec is None:
            raise ChainError(
                ChainReasonCode.FEED_UNKNOWN,
                f"{symbol}: no usable instrument spec (not offered "
                f"or unparsable)")
        return spec

    def connect(self, account: Dict[str, Any]) -> Dict[str, Any]:
        """Build (or re-check) the bound venue. The bind is the
        m8 construction site: profile validation, the live gate,
        registry clearance, exchange discovery. A bind refusal
        is a ChainError -- the run aborts, exit 2, never a
        recommendation on an unbound venue."""
        self._account = dict(account)
        if self._venue is None:
            if self._venue_factory is None:
                raise ChainError(
                    ChainReasonCode.TRANSPORT_UNAVAILABLE,
                    "no CEX venue or venue factory wired -- the bind "
                    "(m8) builds the venue from the profile")
            try:
                venue, binding = self._venue_factory()
            except ChainError:
                raise
            except Exception as exc:
                raise ChainError(
                    ChainReasonCode.TRANSPORT_UNAVAILABLE,
                    f"CEX bind failed: {exc}") from exc
            self._venue = venue
            if binding is not None:
                self._binding = binding
        venue = self._venue
        if self._profile is not None:
            if (self._profile.mode or "").lower() == "live" and not bool(
                    getattr(venue, "live_armed", False)):
                raise ChainError(
                    ChainReasonCode.CEX_LIVE_CONSENT_REQUIRED,
                    f"CEX live evaluation for profile "
                    f"{self._profile.name!r} needs live consent: mode "
                    f"is live but the venue is not live_armed")
        login = str(account.get("login") or "")
        if not login and self._profile is not None:
            login = self._profile.name
        return {"login": login, "server": ""}

    def discover_offered(self) -> Dict[str, Any]:
        """The exchange's listed spot instruments, keyed by the
        chain's symbol (the registry asset, upper-cased). An
        instrument outside the CEX_ASSET_TO_INST vocabulary, a
        non-USDT quote, or an unparsable spec is skipped and
        noted -- it is then SYMBOL_NOT_OFFERED, never evaluated
        on a guessed spec. An empty discovery is a failed read,
        never an empty offered set. Every listed USDT instrument is
        also recorded in `_valuation_insts` (base currency -> instId)
        so a balance holding outside the strategy vocabulary -- OKB
        in an OKX demo balance, 2026-12-22 -- can still be marked at
        its live ticker for equity; that map prices holdings, it
        offers and clears nothing."""
        from operations.cex_registry_bind import discover_cex_instruments

        venue = self._require_venue()
        instruments = discover_cex_instruments(venue)
        if not instruments:
            raise ChainError(
                ChainReasonCode.SYMBOLS_UNDISCOVERED,
                "instrument discovery returned nothing -- the "
                "exchange read failed or lists no spot instruments")
        reverse = {inst: asset
                   for asset, inst in self._asset_table().items()}
        offered: Dict[str, Any] = {}
        valuation: Dict[str, str] = {}
        notes: List[str] = []
        for inst, spec in instruments.items():
            base_ccy = str(spec.get("base_ccy") or "").strip().upper()
            if (base_ccy
                    and str(spec.get("quote_ccy") or "").upper() == "USDT"):
                valuation.setdefault(base_ccy, inst)
            asset = reverse.get(inst)
            if asset is None:
                continue
            if str(spec.get("quote_ccy") or "").upper() != "USDT":
                notes.append(
                    f"{inst}: quote is "
                    f"{spec.get('quote_ccy')!r}, not USDT -- skipped")
                continue
            min_sz = spec.get("min_sz")
            tick_sz = spec.get("tick_sz")
            lot_sz = spec.get("lot_sz")
            if (min_sz is None or min_sz <= 0
                    or tick_sz is None or tick_sz <= 0
                    or lot_sz is None or lot_sz <= 0):
                notes.append(
                    f"{inst}: instrument spec unparsable (min/tick/"
                    f"lot) -- skipped")
                continue
            offered[asset.upper()] = {
                "volumeMin": min_sz, "volumeMax": None,
                "volumeStep": lot_sz, "contractSize": 1.0,
                "tick": tick_sz, "instId": inst,
                "base_ccy": spec.get("base_ccy"),
                "quote_ccy": spec.get("quote_ccy"),
            }
        self._specs = offered
        self._valuation_insts = valuation
        self._discovery_notes = notes
        self._discovered = True
        return offered

    def fetch_bars(
            self, symbol: str, limit: int = BARS_M1,
            now_s: Optional[float] = None,
            timeframe: str = "M1",
    ) -> Tuple[List[VenueBar], int]:
        """Newest M1 OKX history candles, forming bar dropped,
        ascending, real UTC times. Offset is always 0 (design
        §8.4: no MT5 server offset). A last bar older than 900s
        is a failed read, never "no signal"."""
        if str(timeframe or "").strip().upper() != "M1":
            raise ChainError(
                ChainReasonCode.BARS_UNAVAILABLE,
                f"{symbol}: unsupported timeframe {timeframe!r} for "
                f"CEX bars (supported: M1)")
        venue = self._require_venue()
        inst = self._inst_for(symbol)
        now = time.time() if now_s is None else float(now_s)
        try:
            rows = venue.fetch_history_candles(
                inst, timeframe="M1", count=int(limit))
        except Exception as exc:
            raise ChainError(
                ChainReasonCode.BARS_UNAVAILABLE,
                f"{symbol}: history-candles read failed: "
                f"{exc}") from exc
        if not rows:
            raise ChainError(
                ChainReasonCode.BARS_UNAVAILABLE,
                f"{symbol}: history-candles returned no bars")
        bars: List[VenueBar] = []
        try:
            for row in rows:
                ts = float(getattr(row, "time", 0.0))
                if ts + FORMING_MARGIN_S > now:
                    continue  # forming bar: not a completed signal bar
                bars.append(VenueBar(
                    time=ts,
                    open=float(getattr(row, "open")),
                    high=float(getattr(row, "high")),
                    low=float(getattr(row, "low")),
                    close=float(getattr(row, "close")),
                    tick_volume=float(getattr(row, "tick_volume", 0.0)
                                      or 0.0),
                    volume=float(getattr(row, "volume", 0.0) or 0.0)))
        except (AttributeError, TypeError, ValueError) as exc:
            raise ChainError(
                ChainReasonCode.BARS_UNAVAILABLE,
                f"{symbol}: history-candles row unparsable: "
                f"{exc}") from exc
        if len(bars) < MIN_COMPLETED_BARS:
            raise ChainError(
                ChainReasonCode.BARS_TOO_FEW,
                f"{symbol}: only {len(bars)} completed M1 bars "
                f"(need >= {MIN_COMPLETED_BARS} for features)")
        bars.sort(key=lambda b: b.time)
        if now - bars[-1].time > STALE_BAR_MAX_S:
            raise ChainError(
                ChainReasonCode.BARS_STALE,
                f"{symbol}: last bar is "
                f"{int(now - bars[-1].time)}s stale "
                f"(> {STALE_BAR_MAX_S}s)")
        return bars, 0

    def spread_snapshot(self, symbol: str) -> Dict[str, Any]:
        """Live book from the public ticker: best bid/ask, spread,
        tick from the instrument spec. A missing, zero, or crossed
        book is a failed read -- a 0.0 spread refuses, never
        passes (the step-8 rule)."""
        venue = self._require_venue()
        inst = self._inst_for(symbol)
        try:
            ticker = venue.fetch_ticker(inst)
        except Exception as exc:
            raise ChainError(
                ChainReasonCode.FEED_UNKNOWN,
                f"{symbol}: ticker read failed: {exc}") from exc
        if not isinstance(ticker, dict) or not ticker.get("ok"):
            error = (ticker.get("error") if isinstance(ticker, dict)
                     else "no data")
            raise ChainError(
                ChainReasonCode.FEED_UNKNOWN,
                f"{symbol}: no live ticker ({error})")
        bid = _opt_float(ticker.get("bid"))
        ask = _opt_float(ticker.get("ask"))
        if (bid is None or ask is None or bid <= 0 or ask <= 0
                or ask <= bid):
            raise ChainError(
                ChainReasonCode.FEED_UNKNOWN,
                f"{symbol}: ticker bid/ask unusable "
                f"(bid={ticker.get('bid')!r}, "
                f"ask={ticker.get('ask')!r}) -- a crossed or zero "
                f"book refuses, never passes")
        spec = self._spec_for(symbol)
        return {"bid": bid, "ask": ask, "spread": ask - bid,
                "tick": float(spec["tick"]), "spec": spec}

    def _mark_inst(self, ccy: str) -> Optional[str]:
        """The listed USDT instrument a holding is marked on: the
        offered spec's instrument when the currency is in the
        strategy vocabulary, else any USDT instrument the venue
        lists for it (`_valuation_insts`, valuation only). None
        when the venue lists no such instrument -- the holding is
        then a named unknown upstream, never valued at zero."""
        for spec in self._specs.values():
            if str(spec.get("base_ccy") or "").upper() == ccy.upper():
                return spec.get("instId")
        return self._valuation_insts.get(ccy.upper())

    def _mark_price(self, ccy: str) -> Optional[float]:
        """The live mid price of one base currency in USDT, or
        None when it cannot be marked (no listed USDT instrument,
        no ticker, a crossed book). Marking is a real valuation off
        the public ticker, never a guessed rate."""
        inst = self._mark_inst(ccy)
        if not inst:
            return None
        try:
            ticker = self._require_venue().fetch_ticker(inst)
        except Exception:
            return None
        if not isinstance(ticker, dict) or not ticker.get("ok"):
            return None
        bid = _opt_float(ticker.get("bid"))
        ask = _opt_float(ticker.get("ask"))
        if (bid is None or ask is None or bid <= 0 or ask <= 0
                or ask <= bid):
            return None
        return (bid + ask) / 2.0

    def live_context(
            self, risk_state: Optional[Dict[str, Any]] = None,
            now: Optional[float] = None,
    ) -> VenueContext:
        """Live equity + open positions from the venue. Testnet /
        live read the account balances: equity is the USDT free
        balance plus each base holding marked at its live ticker
        mid (a real mark-to-market, never a guessed valuation) --
        a currency with no listed USDT instrument, or an unreadable
        ticker, leaves equity unknown (named, never zero). A holding
        outside the strategy vocabulary (OKB) is marked the same way
        and noted as valuation only: it counts toward equity, never
        toward the offered set or open positions. An open position
        on spot is a base-currency balance at or above the offered
        instrument's minimum size. Paper has no venue account to
        read: equity is the configured paper_equity seed, and paper holdings
        are not visible (noted, never assumed empty)."""
        venue = self._require_venue()
        notes = list(self._discovery_notes)
        equity: Optional[float] = None
        open_symbols: Tuple[str, ...] = ()
        open_count = 0
        mode = (getattr(venue, "mode", "") or "").lower()
        if mode == "paper":
            if self._paper_equity is None:
                raise ChainError(
                    ChainReasonCode.TERMINAL_UNAVAILABLE,
                    "paper profile needs paper_equity in the account "
                    "config -- a paper account has no venue balances "
                    "to read")
            equity = self._paper_equity
            notes.append(
                "paper equity is the configured paper_equity seed, "
                "not a venue read")
            notes.append(
                "paper holdings are not visible to the evaluator "
                "(no engine read) -- a paper position on the same "
                "symbol is not detected")
        else:
            try:
                balances = venue.fetch_balances()
            except Exception as exc:
                balances = {"ok": False, "error": str(exc)}
            if not isinstance(balances, dict) or not balances.get("ok"):
                notes.append(
                    "balances unreadable -- equity unknown, risk "
                    "lines cannot be checked")
            else:
                items = balances.get("balances") or {}
                if not self._discovered:
                    self.discover_offered()
                if not items:
                    notes.append("no balances -- equity unknown")
                else:
                    total = 0.0
                    unvalued: List[str] = []
                    offered_ccys = {
                        str(spec.get("base_ccy") or "").upper()
                        for spec in self._specs.values()}
                    for ccy, row in items.items():
                        free = _opt_float(row.get("free")) or 0.0
                        if free <= 0:
                            continue
                        if ccy == "USDT":
                            total += free
                            continue
                        price = self._mark_price(ccy)
                        if price is None:
                            unvalued.append(ccy)
                            continue
                        total += free * price
                        if ccy.upper() not in offered_ccys:
                            notes.append(
                                f"{ccy} valued at the live "
                                f"{self._mark_inst(ccy)} ticker "
                                f"(valuation only -- not an offered "
                                f"or cleared asset)")
                    if unvalued:
                        notes.append(
                            "cannot value "
                            f"{', '.join(sorted(unvalued))} at the "
                            f"live ticker -- equity unknown")
                    else:
                        equity = total
                held: List[str] = []
                for asset, spec in self._specs.items():
                    row = items.get(spec.get("base_ccy") or "") or {}
                    free = _opt_float(row.get("free")) or 0.0
                    if free >= float(spec["volumeMin"]):
                        held.append(asset)
                open_symbols = tuple(sorted(held))
                open_count = len(open_symbols)
        if risk_state is None:
            seeded = (("day-start/peak seeded from current equity "
                       "(first run of the day)",)
                      if equity is not None else ())
            return VenueContext(
                equity=equity, day_start_equity=equity,
                peak_equity=equity,
                start_equity=_opt_float(
                    self._account.get("baseline")),
                open_symbols=open_symbols,
                open_count=open_count,
                notes=tuple(list(notes) + list(seeded)))
        return VenueContext(
            equity=equity,
            day_start_equity=_opt_float(
                risk_state.get("day_start_equity")),
            peak_equity=_opt_float(risk_state.get("peak_equity")),
            start_equity=_opt_float(
                self._account.get("baseline")),
            open_symbols=open_symbols,
            open_count=open_count,
            notes=tuple(notes))

    def usd_per_lot(
            self, symbol: str, spec: Any,
    ) -> Tuple[Optional[float], Optional[str]]:
        """USD value of a 1.0 price move for one lot: $1.00 on a
        USDT-quoted spot instrument (one unit of base moves $1
        per $1 of price). Anything else is unknown, never a
        guessed conversion."""
        quote = ""
        if isinstance(spec, dict):
            quote = str(spec.get("quote_ccy") or "").upper()
        if quote != "USDT":
            return None, (f"no USD value for {symbol}: quote "
                          f"currency is {quote or 'unknown'!r}, "
                          f"not USDT")
        return 1.0, None

    def instrument_type(
            self, strategy_id: str,
            definitions: Dict[str, Any]) -> str:
        """Crypto unless the definitions snapshot states otherwise
        (the base default of "forex" would mislabel a CEX
        strategy)."""
        return ((definitions.get("strategies") or {})
                .get(strategy_id, {}).get("instrument_type")
                or "crypto")

    def commission_per_lot(self, instrument_type: str) -> float:
        """Unused on CEX: the fee is ad valorem, priced by
        commission_for (taker fraction of notional), not per
        lot. Kept at the 0.0 default so no per-lot term is ever
        invented."""
        return 0.0

    def commission_for(
            self, symbol: str, instrument_type: str, lots: float,
            entry_price: float) -> Optional[float]:
        """Round-trip commission in USD: 2 x taker x lots x entry
        price (market orders pay taker). None while the taker
        tier is unknown -- the chain then refuses FEES_UNKNOWN."""
        taker = self._taker_fee(symbol)
        if taker is None:
            return None
        return 2.0 * float(taker) * float(lots) * float(entry_price)

    def _taker_fee(self, symbol: str) -> Optional[float]:
        """The taker fraction for one instrument: the binding's
        discovery first (no extra call), else one lazy venue
        read, cached. Unknown or negative is None."""
        inst = self._inst_for(symbol)
        if inst in self._fees:
            return self._fees[inst]
        value: Optional[float] = None
        if self._binding is not None:
            known = (self._binding.fees or {}).get(inst)
            if isinstance(known, dict):
                value = _opt_float(known.get("taker"))
        if value is None:
            venue = self._require_venue()
            try:
                from operations.cex_registry_bind import (
                    discover_cex_fees)
                fees, _unknown = discover_cex_fees(venue, [inst])
            except Exception:
                fees = {}
            if inst in fees:
                value = _opt_float(fees[inst].get("taker"))
        if value is None or value < 0:
            self._fees[inst] = None
            return None
        self._fees[inst] = float(value)
        return self._fees[inst]



# ---------------------------------------------------------------------------
# Recommendation build: SL floor -> step-9 sizing -> net-EV -> step-8 check
# ---------------------------------------------------------------------------


def _spec_volume(spec: Any) -> Tuple[float, Optional[float], float]:
    """(volume_min, volume_max, volume_step) from a venue spec,
    MT5 attribute style or Match-Trader dict style. Defaults are
    the sizer's own (min 0.01, no max, step 0.01)."""
    if isinstance(spec, dict):
        vol_min = _opt_float(spec.get("volumeMin"))
        vol_max = _opt_float(spec.get("volumeMax"))
        step = _opt_float(spec.get("volumeStep"))
    else:
        vol_min = _opt_float(getattr(spec, "volume_min", None))
        vol_max = _opt_float(getattr(spec, "volume_max", None))
        step = _opt_float(getattr(spec, "volume_step", None))
    return (vol_min if vol_min is not None and vol_min > 0 else 0.01,
            vol_max, step if step is not None and step > 0 else 0.01)


def _spec_contract_size(spec: Any) -> Optional[float]:
    """Contract size from a venue spec, either style."""
    if isinstance(spec, dict):
        return _opt_float(spec.get("contractSize"))
    return _opt_float(getattr(spec, "trade_contract_size", None))


@dataclass
class RecommendationBuild:
    """The outcome of building one recommendation: the
    recommendation itself, or the refusal (problem + code).
    ``sizing`` is the step-9 decision (recorded either way) and
    ``check`` the step-8 result (None when the build stopped
    before the check)."""

    recommendation: Optional[Recommendation] = None
    problem: Optional[str] = None
    code: Optional[str] = None
    sizing: Any = None
    check: Any = None


def build_recommendation(
        *,
        entry: Dict[str, Any],
        obs: Any,
        context: VenueContext,
        profile: AccountProfile,
        account: Dict[str, Any],
        adapter: VenueAdapter,
        spec: Any,
        quote: Dict[str, Any],
        per_lot_usd: float,
        instrument_type: str,
        bars: Sequence[VenueBar],
        now: Optional[float] = None,
        base_dir: Optional[Path] = None,
        record: bool = True,
        session: Optional[Any] = None,
        source: str = "evaluator-chain",
        variant_hash: Optional[str] = None,
) -> RecommendationBuild:
    """Turn a fresh entry observation into a canonical
    recommendation, or refuse it with a named code.

    Order matters and is the point of this step: the SL floor
    first (a stop below the live floor is not a trade), then the
    step-9 sizing in measure mode (the size is computed and
    recorded, never applied), then the commission net-EV gate
    (no recommendation the commission kills), then the step-8
    pre-trade check on the sized recommendation (the check
    verifies the size -- that is why sizing precedes it).
    A refusal at any step stops this strategy, with the reason
    recorded; the sizing decision is recorded either way."""
    symbol = str(entry["asset"]).upper()
    equity = context.equity
    direction = str(obs.direction)  # "long" | "short"
    sign = 1.0 if direction == "long" else -1.0
    sl_dist = float(obs.sl_dist)
    entry_price = float(obs.entry_price)
    spread = float(quote["ask"]) - float(quote["bid"])
    tick = float(quote.get("tick") or 0.0)
    floor = max(2.0 * spread, 10.0 * tick)
    if sl_dist < floor:
        return RecommendationBuild(
            problem=(f"SL distance {sl_dist:.6f} below the live floor "
                     f"{floor:.6f} (2x spread {2.0 * spread:.6f}, "
                     f"10 ticks {10.0 * tick:.6f})"),
            code=ChainReasonCode.SL_BELOW_FLOOR.value)

    # -- step-9 sizing, measure mode (compute + record, do not apply).
    vol_min, vol_max, vol_step = _spec_volume(spec)
    adapter_max = adapter.max_lots(instrument_type)
    if adapter_max is not None and vol_max is not None:
        vol_max = min(vol_max, adapter_max)
    elif adapter_max is not None:
        vol_max = adapter_max
    sizing = compute_size(
        account_id=str(account.get("login") or ""),
        symbol=symbol,
        strategy_id=str(entry["strategy_id"]),
        equity=equity,
        peak=context.peak_equity,
        sl_distance_usd_per_lot=sl_dist * per_lot_usd,
        price=entry_price,
        contract_size=_spec_contract_size(spec),
        volume_min=vol_min,
        volume_max=vol_max,
        volume_step=vol_step,
        mode="measure",
        decided_at=now,
    )
    if record:
        record_sizing(build_sizing_record(sizing), session=session)
    if not sizing.ok:
        return RecommendationBuild(
            problem=("sizing refused: "
                     + "; ".join(sizing.codes())),
            code=ChainReasonCode.SIZE_REFUSED.value,
            sizing=sizing)

    # -- commission net-EV (venue term): the round trip is charged
    # against the cleared EV, in dollars. No recommendation the
    # commission kills.
    evidence = entry.get("evidence") or {}
    ev_r = _opt_float(evidence.get("ev_r"))
    if ev_r is None:
        return RecommendationBuild(
            problem=(f"no ev_r in the cleared evidence for {symbol}"),
            code=ChainReasonCode.EVIDENCE_INCOMPLETE.value,
            sizing=sizing)
    commission = adapter.commission_for(
        symbol, instrument_type, sizing.lots, entry_price)
    if commission is None:
        return RecommendationBuild(
            problem=(f"fees unknown for {symbol} -- the taker fee "
                     f"tier is not established, so net EV cannot be "
                     f"computed and no recommendation is issued"),
            code=ChainReasonCode.FEES_UNKNOWN.value,
            sizing=sizing)
    net_ev_usd = ev_r * sizing.risk_usd - commission
    if net_ev_usd <= 0:
        return RecommendationBuild(
            problem=(f"net EV after commission is ${net_ev_usd:.2f} "
                     f"(ev_r {ev_r} x ${sizing.risk_usd:.2f} risk minus "
                     f"${commission:.2f} commission) -- refused"),
            code=ChainReasonCode.COMMISSION_KILLS_EV.value,
            sizing=sizing)

    # -- the canonical recommendation.
    issued = time.time() if now is None else float(now)
    sl_price = entry_price - sign * sl_dist
    tp1 = entry_price + sign * 1.0 * sl_dist
    tp2 = entry_price + sign * 2.0 * sl_dist
    half = ENTRY_HALF_RANGE_R * sl_dist
    key = (f"{entry['strategy_id']}:{direction}:"
           f"{int(float(obs.entry_time))}")
    window = {
        "venue": adapter.venue,
        "symbol": symbol,
        "timeframe": TIMEFRAME,
        "from": _utc_iso(bars[0].time) if bars else None,
        "to": _utc_iso(bars[-1].time) if bars else None,
        "bars": len(bars),
    }
    rec = Recommendation(
        strategy_id=str(entry["strategy_id"]),
        symbol=symbol,
        direction=direction,
        entry=round(entry_price, 6),
        entry_range=(round(entry_price - half, 6),
                     round(entry_price + half, 6)),
        entry_bar_time=_utc_iso(float(obs.entry_time)),
        expires_at=next_h1_close_iso(issued),
        stop_loss=round(sl_price, 6),
        sl_distance=round(sl_dist, 6),
        sl_distance_usd_per_lot=round(sl_dist * per_lot_usd, 2),
        risk_usd=round(sizing.risk_usd, 2),
        risk_pct_equity=RISK_PCT * 100.0,
        take_profit_1=round(tp1, 6),
        take_profit_2=round(tp2, 6),
        lots=round(sizing.lots, 2),
        volume_min=vol_min,
        volume_max=vol_max if vol_max is not None else 0.0,
        volume_step=vol_step,
        competition_max_lots=adapter_max,
        commission_usd=round(commission, 2),
        net_ev_usd=round(net_ev_usd, 2),
        reason={
            "strategy": entry["strategy_id"],
            "family": entry["family"],
            "decision": entry.get("decision"),
            "expected_value_r": evidence.get("ev_r"),
            "profit_factor": evidence.get("pf"),
            "trades": evidence.get("trades"),
            "oos_ev_r": evidence.get("oos_ev"),
            "walkforward": evidence.get("walkforward"),
            "survival": evidence.get("survival"),
            "gates_passed": evidence.get("gates_passed"),
            "sensitivity_ev_r": (evidence.get("sensitivity") or {}).get(
                "ev_r"),
            "sensitivity_pf": (evidence.get("sensitivity") or {}).get(
                "pf"),
            "verdicts_file": evidence.get("verdicts_file"),
            "window_utc": evidence.get("window_utc"),
        },
        invalidation=(f"a candle close beyond the stop loss "
                      f"{sl_price:.6f}, or the daily loss line "
                      f"breached before entry, or expiry at "
                      f"{next_h1_close_iso(issued)}"),
        condition=entry.get("condition"),
        key=key,
        alert_id=key,
        issued_at=_utc_iso(issued),
        bar_window_ref=window,
        account=str(account.get("login") or ""),
        venue=adapter.venue,
        server=str(account.get("server") or ""),
        # -- the six step-2 fields (mandatory from step 2) ----
        broker=str(account.get("broker") or ""),
        family=str(entry.get("family") or ""),
        version=str(entry["strategy_id"]).split(":")[-1],
        variant_hash=variant_hash,
        status="open",
        source=source,
    )

    # -- step-8 pre-trade check on the sized recommendation.
    state = AccountState(
        equity=context.equity,
        equity_peak=context.peak_equity,
        day_start_equity=context.day_start_equity,
        start_equity=context.start_equity,
    )
    feed = FeedSnapshot(
        last_bar_time=float(bars[-1].time) if bars else None,
        timeframe_minutes=TIMEFRAME_MINUTES,
        spread=spread,
        tick=tick if tick > 0 else None,
        per_lot_usd=per_lot_usd,
    )
    check = check_recommendation(
        recommendation=rec.to_dict(), profile=profile, state=state,
        feed=feed, base_dir=base_dir, now=issued)
    if record:
        record_check(
            build_check_record(
                recommendation=rec.to_dict(), profile=profile,
                result=check, checked_at=issued),
            session=session)
    if not check.ok:
        return RecommendationBuild(
            problem=("pre-trade check failed: "
                     + "; ".join(check.codes())),
            code=ChainReasonCode.PRETRADE_CHECK_FAILED.value,
            sizing=sizing, check=check)
    return RecommendationBuild(
        recommendation=rec, sizing=sizing, check=check)


def build_alert_event(recommendation: Recommendation) -> Dict[str, Any]:
    """The chart-alerts step (b) seam: the §1 alert event for one
    issued recommendation. The chain builds it and returns it in
    the run result (and to the optional ``alert_sink``, with the
    evaluation bars); it never pushes it anywhere itself --
    step (b) owns the push to the mirror. ``status`` starts
    ``open``; the outcome job (step (c)) moves it from there."""
    event = recommendation.to_dict()
    event["status"] = "open"
    return event


# ---------------------------------------------------------------------------
# Run record + the chain runner
# ---------------------------------------------------------------------------


@dataclass
class ChainRunResult:
    """One evaluation run, complete: every strategy's row, every
    issued recommendation, every alert event, the global refusal
    when one stopped the run. ``to_dict`` is the CLI/JSON shape
    (the FundedNext evaluator's result shape, extended with the
    chain's run id, mode and alert events)."""

    run_id: str
    profile_name: str
    account: str
    venue: str
    server: str
    mode: str  # "advisory" | "auto"
    generated_at_utc: str
    cleared_seen: int
    offered_symbols: Tuple[str, ...] = ()
    evaluated: List[Dict[str, Any]] = field(default_factory=list)
    recommendations: List[Recommendation] = field(default_factory=list)
    alert_events: List[Dict[str, Any]] = field(default_factory=list)
    global_refusal: Optional[str] = None
    global_refusal_code: Optional[str] = None
    notes: List[str] = field(default_factory=list)
    recorded: bool = False
    # Live equity once the run reached the live context (§4);
    # None on the early returns (profile/cleared/auto), where
    # no live read happened -- the FundedNext output contract
    # carries ``equity`` only from that point, as before.
    equity: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "run_id": self.run_id,
            "profile": self.profile_name,
            "account": self.account,
            "venue": self.venue,
            "server": self.server,
            "mode": self.mode,
            "generated_at_utc": self.generated_at_utc,
            "cleared_seen": self.cleared_seen,
            "offered_symbols": list(self.offered_symbols),
            "evaluated": [dict(row) for row in self.evaluated],
            "recommendations": [r.to_dict()
                                for r in self.recommendations],
            "alert_events": [dict(e) for e in self.alert_events],
            "global_refusal": self.global_refusal,
            "global_refusal_code": self.global_refusal_code,
            "notes": list(self.notes),
            "recorded": self.recorded,
            "equity": self.equity,
        }


def build_run_record(result: ChainRunResult) -> Dict[str, Any]:
    """The run record -- complete by construction (the
    ``build_check_record`` / ``build_sizing_record`` pattern):
    no field left to a later caller, no NULL where the chain
    knew the value. A re-run is a second event with a new
    ``run_id``, never an overwrite of the first row."""
    verdict = "completed"
    if result.mode == "auto":
        verdict = "auto"
    elif result.global_refusal is not None:
        verdict = "global_refusal"
    return {
        "run_id": result.run_id,
        "account_id": result.account,
        "profile_name": result.profile_name,
        "venue": result.venue,
        "server": result.server,
        "mode": result.mode,
        "verdict": verdict,
        "cleared_seen": result.cleared_seen,
        "recommendations_count": len(result.recommendations),
        "evaluated_count": len(result.evaluated),
        "global_refusal": result.global_refusal,
        "global_refusal_code": result.global_refusal_code,
        "notes": list(result.notes),
        "evaluated": [dict(row) for row in result.evaluated],
        "recommendations": [r.to_dict()
                            for r in result.recommendations],
        "alert_events": [dict(e) for e in result.alert_events],
        "generated_at": _parse_iso(result.generated_at_utc) or 0.0,
        "source": "evaluator_chain",
    }


def record_run(
        row: Dict[str, Any], *, session: Optional[Any] = None,
) -> bool:
    """Persist one run record (run + its recommendations)
    through the EvaluatorChainRepository. Fail-closed like the
    step-4 ledger and the step-8/9 recorders: a persistence
    failure is logged and reported as False, never raised into
    the caller's path -- the run already happened and was
    printed."""
    try:
        from persistence.repositories import EvaluatorChainRepository

        repo = EvaluatorChainRepository(session)
        repo.save_run(row)
        for rec in row.get("recommendations") or []:
            repo.save_recommendation(row["run_id"], rec)
        return True
    except Exception:  # noqa: BLE001 -- persistence must not kill
        # a run result; the failure is the finding, not a crash.
        logger.exception("evaluator_chain: failed to persist run record")
        return False


def _refusal_row(strategy_id: str, symbol: str, code: str,
                 message: str) -> Dict[str, Any]:
    return {"strategy_id": strategy_id, "symbol": symbol,
            "signal": False, "recommendation": None,
            "refusal_code": code, "refusal_reason": message,
            "skipped_not_offered": False}


def run_chain(
        *,
        profile: AccountProfile,
        adapter: VenueAdapter,
        account: Dict[str, Any],
        definitions: Dict[str, Any],
        cleared_path: Any,
        run_dir: Optional[Any] = None,
        risk_state: Optional[Dict[str, Any]] = None,
        bars_limit: int = BARS_M1,
        now: Optional[float] = None,
        base_dir: Optional[Path] = None,
        alert_sink: Optional[Callable[[Dict[str, Any],
                                       Sequence[VenueBar]], None]] = None,
        record: bool = True,
        session: Optional[Any] = None,
        source: str = "evaluator-chain",
        risk_state_file: Optional[str] = None,
) -> ChainRunResult:
    """Evaluate every active cleared strategy for one account,
    through the chain. Raises ChainError only when a read itself
    failed (cleared file, terminal/transport, bars, symbols) --
    a refusal of a strategy or of the whole run for a rule
    reason is data in the result, never an exception.

    ``account`` is the venue account (login, server, broker,
    venue, terminal_path, baseline, competition terms) -- the
    FundedNext evaluator's config shape, not the profile: the
    profile carries the loop rules, the account carries the
    venue connection. ``run_dir`` (when given) holds the
    UTC-day risk-state file; without it the state is seeded
    per-run and noted.

    ``alert_sink`` (when given) receives each issued alert event
    together with the evaluation bars it was built on. The push
    (step (b)) needs those bars themselves: the alert window must
    BE the evaluation window, and only the chain holds it.

    ``source`` is stamped on every recommendation the run issues
    (the step-2 mandatory ``source`` field; runners pass their
    own, e.g. ``evaluator-chain:fundednext``).
    ``risk_state_file`` (when given) is the risk-state file the
    run reads/writes instead of the default
    ``evaluator_state_<login>.json`` in the run dir -- a runner
    keeps its own state-file name across a migration (the
    FundedNext script's ``fundednext_evaluator_state_`` file).
    """
    issued = time.time() if now is None else float(now)
    run_id = str(uuid.uuid4())
    login = str(account.get("login") or "")
    # Live equity, once §4 establishes it (see the equity field
    # on ChainRunResult).
    equity_value: List[Optional[float]] = [None]
    notes: List[str] = []
    evaluated: List[Dict[str, Any]] = []
    recommendations: List[Recommendation] = []
    alert_events: List[Dict[str, Any]] = []

    def finish(
            mode: str, cleared_seen: int,
            offered: Tuple[str, ...] = (),
            global_refusal: Optional[str] = None,
            global_code: Optional[str] = None,
    ) -> ChainRunResult:
        result = ChainRunResult(
            run_id=run_id, profile_name=profile.name,
            account=login, venue=adapter.venue,
            server=str(account.get("server") or ""),
            mode=mode, generated_at_utc=_utc_iso(issued),
            cleared_seen=cleared_seen, offered_symbols=offered,
            evaluated=[dict(row) for row in evaluated],
            recommendations=list(recommendations),
            alert_events=[dict(e) for e in alert_events],
            global_refusal=global_refusal,
            global_refusal_code=global_code, notes=list(notes),
            equity=equity_value[0])
        if record:
            result.recorded = record_run(
                build_run_record(result), session=session)
        return result

    # -- 0. the profile -------------------------------------------------
    if not isinstance(profile, AccountProfile):
        return finish(
            mode="advisory", cleared_seen=0,
            global_refusal="profile is not an AccountProfile",
            global_code=ChainReasonCode.PROFILE_INVALID.value)
    validation = profile.validate(base_dir=base_dir)
    if not validation.ok:
        codes = ", ".join(validation.codes())
        return finish(
            mode="advisory", cleared_seen=0,
            global_refusal=f"profile {profile.name} is invalid: {codes}",
            global_code=ChainReasonCode.PROFILE_INVALID.value)
    mode = str(profile.execution_mode)

    # -- 1. the cleared file, re-read at evaluation time --------------
    active, _cleared_doc, cleared_notes = load_cleared(
        cleared_path, account)
    notes.extend(cleared_notes)
    if not active:
        # Empty cleared file: no entry recommendations, and no
        # terminal attach at all. The emptiness is the gate,
        # not an error.
        notes.append("cleared file holds no active entries -- "
                     "no recommendations, no terminal attach")
        return finish(mode=mode, cleared_seen=0)

    # -- 2. auto mode: the engine is the loop output -------------------
    if mode == "auto":
        notes.append(
            "auto mode -- no advisory recommendation is issued; "
            "the engine executes from the cleared file")
        return finish(mode="auto", cleared_seen=len(active))

    # -- 3. connect + discover ------------------------------------------
    info = adapter.connect(account)
    if info.get("note"):
        notes.append(str(info["note"]))
    if (str(info.get("server") or "")
            != str(account.get("server") or "")):
        notes.append(
            f"terminal reports the server as "
            f"{info.get('server')!r} (config: "
            f"{account.get('server')!r}) -- matched after whitespace "
            f"normalization")
    offered = adapter.discover_offered()
    offered_names = tuple(sorted(offered))

    # -- 4. live context + UTC-day risk state ---------------------------
    context = adapter.live_context()
    if risk_state is not None:
        context = replace(
            context,
            day_start_equity=_opt_float(
                risk_state.get("day_start_equity")),
            peak_equity=_opt_float(risk_state.get("peak_equity")))
    elif (run_dir is not None or risk_state_file is not None) \
            and context.equity:
        state = load_risk_state(
            str(run_dir) if run_dir is not None else "",
            login, context.equity, now=issued,
            state_path=risk_state_file)
        save_risk_state(
            str(run_dir) if run_dir is not None else "",
            login, state, state_path=risk_state_file)
        context = replace(
            context,
            day_start_equity=_opt_float(
                state.get("day_start_equity")),
            peak_equity=_opt_float(state.get("peak_equity")))
    notes.extend(context.notes)
    equity_value[0] = _opt_float(context.equity)
    provider = profile.limits_provider
    if (isinstance(provider, dict)
            and _opt_float(provider.get("overall_pct")) is not None
            and (_opt_float(provider.get("overall_pct")) or 0) > 0
            and context.start_equity is None):
        notes.append("provider_overall_untestable: start equity unknown")
    owner_limits = profile.limits_owner
    if (isinstance(owner_limits, dict)
            and _opt_float(owner_limits.get("overall_warning_pct"))
            is not None
            and (_opt_float(
                owner_limits.get("overall_warning_pct")) or 0) > 0
            and context.start_equity is None):
        notes.append("owner_overall_warning_untestable: "
                     "start equity unknown")

    # -- 5. global risk lines (profile-derived) --------------------------
    breach = risk_line_breach(profile, context)
    if breach:
        for entry in active:
            evaluated.append(_refusal_row(
                str(entry["strategy_id"]),
                str(entry["asset"]).upper(),
                ChainReasonCode.RISK_LINE_BREACH.value,
                f"global refusal: {breach}"))
        return finish(
            mode=mode, cleared_seen=len(active),
            offered=offered_names,
            global_refusal=breach,
            global_code=ChainReasonCode.RISK_LINE_BREACH.value)

    # -- 6. max open positions (competition cap, when stated) ------------
    cap = adapter.max_open_positions()
    if cap is not None and context.open_count >= cap:
        breach = (f"{context.open_count} open positions -- the "
                  f"competition refuses another")
        for entry in active:
            evaluated.append(_refusal_row(
                str(entry["strategy_id"]),
                str(entry["asset"]).upper(),
                ChainReasonCode.MAX_POSITIONS_OPEN.value,
                f"global refusal: {breach}"))
        return finish(
            mode=mode, cleared_seen=len(active),
            offered=offered_names,
            global_refusal=breach,
            global_code=ChainReasonCode.MAX_POSITIONS_OPEN.value)

    # -- 7. per cleared strategy ------------------------------------------
    signal = adapter.require_signal()
    open_symbols = {s.upper() for s in context.open_symbols}
    bars_by_symbol: Dict[str, Tuple[List[VenueBar], int]] = {}
    for entry in active:
        sid = str(entry["strategy_id"])
        symbol = str(entry["asset"]).upper()
        row: Dict[str, Any] = {
            "strategy_id": sid, "symbol": symbol, "signal": False,
            "recommendation": None, "refusal_code": None,
            "refusal_reason": None, "skipped_not_offered": False}
        evaluated.append(row)
        if symbol not in offered:
            row["refusal_code"] = \
                ChainReasonCode.SYMBOL_NOT_OFFERED.value
            row["refusal_reason"] = (
                f"symbol {symbol} is not offered by account {login} "
                f"({len(offered)} symbols offered) -- skipped, not a "
                f"failure")
            row["skipped_not_offered"] = True
            continue
        if symbol in open_symbols:
            row["refusal_code"] = \
                ChainReasonCode.POSITION_OPEN_ON_SYMBOL.value
            row["refusal_reason"] = (
                f"position already open on {symbol} -- no second "
                f"1%-risk entry on the same symbol")
            continue
        variant, problem = signal.build_variant(entry, definitions)
        if problem:
            code = (ChainReasonCode.VARIANT_HASH_DRIFT
                    if "drift" in str(problem)
                    else ChainReasonCode.VARIANT_UNDEFINED)
            row["refusal_code"] = code.value
            row["refusal_reason"] = str(problem)
            continue
        if symbol not in bars_by_symbol:
            # A blind feed aborts the whole run (ChainError) --
            # never "no signal".
            bars_by_symbol[symbol] = adapter.fetch_bars(
                symbol, bars_limit, now_s=issued)
        bars, _offset = bars_by_symbol[symbol]
        candles = to_candles(bars, symbol)
        obs, problem = signal.fresh_signal(variant, candles)
        if problem:
            row["refusal_code"] = ChainReasonCode.NO_SIGNAL.value
            row["refusal_reason"] = str(problem)
            continue
        row["signal"] = True
        snap = adapter.spread_snapshot(symbol)
        spec = snap["spec"]
        per_lot_usd, problem = adapter.usd_per_lot(symbol, spec)
        if problem:
            row["refusal_code"] = \
                ChainReasonCode.PER_LOT_UNKNOWN.value
            row["refusal_reason"] = str(problem)
            continue
        built = build_recommendation(
            entry=entry, obs=obs, context=context, profile=profile,
            account=account, adapter=adapter, spec=spec, quote=snap,
            per_lot_usd=per_lot_usd,
            instrument_type=adapter.instrument_type(sid, definitions),
            bars=bars, now=issued, base_dir=base_dir,
            record=record, session=session, source=source,
            variant_hash=getattr(variant, "variant_hash", None))
        if built.problem:
            row["refusal_code"] = built.code
            row["refusal_reason"] = built.problem
            continue
        assert built.recommendation is not None
        row["recommendation"] = built.recommendation.to_dict()
        recommendations.append(built.recommendation)
        event = build_alert_event(built.recommendation)
        alert_events.append(event)
        if alert_sink is not None:
            try:
                alert_sink(event, bars)
            except Exception as exc:  # noqa: BLE001 -- a failing
                # sink is a finding, never fatal to the run.
                logger.exception(
                    "evaluator_chain: alert sink failed for %s",
                    built.recommendation.alert_id)
                notes.append(
                    f"alert sink failed for "
                    f"{built.recommendation.alert_id}: {exc}")

    return finish(mode=mode, cleared_seen=len(active),
                  offered=offered_names)


# ---------------------------------------------------------------------------
# CLI: one evaluation run for one account
# ---------------------------------------------------------------------------


def _load_json_arg(path: Any, what: str) -> Dict[str, Any]:
    try:
        data = json.loads(Path(str(path)).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ChainError(
            ChainReasonCode.CLEARED_FILE_UNREADABLE,
            f"{what} unreadable: {exc}") from exc
    except ValueError as exc:
        raise ChainError(
            ChainReasonCode.CLEARED_FILE_INVALID,
            f"{what} corrupt: {exc}") from exc
    if not isinstance(data, dict):
        raise ChainError(
            ChainReasonCode.CLEARED_FILE_INVALID,
            f"{what} is not a JSON object")
    return data


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Evaluator chain: one evaluation run for one "
                    "account (read-only -- recommendations only, "
                    "never an order).")
    parser.add_argument("--profile", required=True,
                        help="account profile name in the registry")
    parser.add_argument("--registry", default=None,
                        help="registry path (default: "
                        "config/account_profiles.json)")
    parser.add_argument("--adapter", required=True,
                        choices=("mt5", "match-trader"),
                        help="venue adapter")
    parser.add_argument("--account-config", required=True,
                        help="JSON account (login, server, broker, "
                        "venue, terminal_path, baseline, competition "
                        "terms)")
    parser.add_argument("--definitions", required=True,
                        help="definitions snapshot (variant hashes)")
    parser.add_argument("--cleared-file", required=True,
                        help="venue cleared file, re-read at run time")
    parser.add_argument("--run-dir", default=None,
                        help="run dir holding the UTC-day risk-state "
                        "file (omit to seed the state per-run)")
    parser.add_argument("--context-file", default=None,
                        help="JSON risk state (day_start_equity, "
                        "peak_equity) -- overrides the run-dir state")
    parser.add_argument("--bars", type=int, default=BARS_M1)
    parser.add_argument("--no-record", action="store_true",
                        help="do not persist the run / sizing / check "
                        "records")
    parser.add_argument("--push-alerts", action="store_true",
                        help="push issued alerts to the mirror "
                        "(chart-alerts step (b); needs --push-state "
                        "or --run-dir for the pushed-alert state)")
    parser.add_argument("--push-state", default=None,
                        help="pushed-alert state file (default: "
                        "<run-dir>/alert_push_state.json)")
    parser.add_argument("--format", default="text",
                        choices=("text", "json"))
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Exit 0 on a completed run (even with zero
    recommendations -- "no signal" is a result, not a failure),
    2 when a read itself failed or the inputs were unusable --
    the evaluators' contract, so a blind run fails loudly
    instead of evaluating on an assumption."""
    args = _parse_args(argv)
    try:
        from operations.account_profile import load_profile

        profile = load_profile(
            args.profile,
            Path(args.registry) if args.registry else None)
        account = _load_json_arg(args.account_config, "account config")
        definitions = _load_json_arg(args.definitions, "definitions")
        risk_state = None
        if args.context_file:
            risk_state = _load_json_arg(
                args.context_file, "context file")
        if args.adapter == "mt5":
            adapter: VenueAdapter = Mt5VenueAdapter()
        else:
            adapter = MatchTraderVenueAdapter()
        sink = None
        pusher = None
        if args.push_alerts:
            from operations.alert_push import (
                AlertPushError, AlertPusher)
            state_path = args.push_state
            if state_path is None and args.run_dir:
                state_path = str(
                    Path(args.run_dir) / "alert_push_state.json")
            if state_path is None:
                raise ChainError(
                    ChainReasonCode.PUSH_UNCONFIGURED,
                    "--push-alerts needs --push-state or --run-dir")
            try:
                pusher = AlertPusher.from_env(
                    published_by="TAIG-Evaluator-Chain",
                    state_path=state_path)
            except AlertPushError as exc:
                raise ChainError(
                    ChainReasonCode.TRANSPORT_UNAVAILABLE,
                    str(exc)) from exc
            sink = pusher.make_sink()
        result = run_chain(
            profile=profile, adapter=adapter, account=account,
            definitions=definitions, cleared_path=args.cleared_file,
            run_dir=args.run_dir, risk_state=risk_state,
            bars_limit=args.bars, record=not args.no_record,
            alert_sink=sink)
    except ChainError as exc:
        print(json.dumps({"verdict": "ERROR", "code": exc.code,
                          "error": exc.detail,
                          "generated_at_utc": _utc_iso(time.time())},
                         ensure_ascii=False))
        return 2
    except Exception as exc:  # noqa: BLE001 -- the CLI must fail
        # loudly, never with a traceback as the only record.
        print(json.dumps({"verdict": "ERROR", "code": "unknown",
                          "error": str(exc)[:500],
                          "generated_at_utc": _utc_iso(time.time())},
                         ensure_ascii=False))
        return 2
    receipts = list(pusher.receipts) if pusher is not None else []
    if args.format == "json":
        out = result.to_dict()
        out["push"] = [dict(receipt) for receipt in receipts]
        print(json.dumps(out, indent=2,
                         ensure_ascii=False, default=str))
    else:
        print(f"run {result.run_id} -- profile {result.profile_name} "
              f"({result.account} on {result.venue}) -- "
              f"{len(result.recommendations)} recommendation(s), "
              f"{len(result.evaluated)} evaluated, "
              f"cleared seen {result.cleared_seen}")
        if result.global_refusal:
            print(f"GLOBAL REFUSAL [{result.global_refusal_code}]: "
                  f"{result.global_refusal}")
        for row in result.evaluated:
            if row.get("recommendation"):
                rec = row["recommendation"]
                print(f"RECOMMEND {rec['strategy_id']} {rec['symbol']} "
                      f"{rec['direction']} {rec['lots']} lots "
                      f"(risk ${rec['risk_usd']:.2f}; "
                      f"alert {rec['alert_id']})")
            elif row.get("refusal_reason"):
                print(f"REFUSE {row['strategy_id']} "
                      f"[{row.get('refusal_code')}]: "
                      f"{row['refusal_reason']}")
        for note in result.notes:
            print(f"note: {note}")
        for receipt in receipts:
            if receipt.get("pushed"):
                print(f"PUSHED {receipt['alert_id']} "
                      f"({receipt['window_bars']} bars)")
            else:
                print(f"PUSH SKIP {receipt['alert_id']}: "
                      f"{receipt.get('skipped')}")
        print(f"recorded: {result.recorded}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
