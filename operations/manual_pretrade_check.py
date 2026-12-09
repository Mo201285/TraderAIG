"""Manual pre-trade check: the recorded step before a manual entry.

Integration-design step 8 (design §2/§5/§6, joint m7): on manual
venues the loop's output is a recommendation + a pre-trade check,
never an order. The check verifies, before the user executes, that
the recommendation carries its management by construction -- a
written stop on the correct side at or above the live floor, a size
that risks 1% of current equity, a symbol in THIS venue's cleared
set, a fresh feed with a readable spread, owner risk lines intact,
and a session window that is open and trading. The check itself is
a recorded step: every run (pass or fail) writes one CheckRecord,
so the loop can answer "was the check done? when? with what
verdict?" -- the question the Dec 7 manual XAUUSD trade (3 lots,
no SL, uncleared symbol, -$1,611) could never answer.

Fail-closed everywhere: any missing input -- recommendation field,
profile, cleared file, equity, peak, day-start, bar, spread, tick
-- refuses with a named reason code, never passes on an
assumption. The check collects EVERY failing reason in one run (a
checklist reports all of it at once; the evaluator's stop-at-first
refusal is not the shape here), except for two blocking layers
that return early: an invalid profile (nothing else is meaningful
without one) and a malformed recommendation (its fields cannot be
checked at all).

The module is pure (inputs in, verdict out) except for the record
write, which is fail-closed like the step-4 ledger's record_day: a
persistence failure is logged and reported, never raised into the
caller's path. The check never places an order, never touches a
terminal, never grants consent, and never changes a threshold, cap,
or clearance. Wiring the check to the evaluator (so the snapshot
arrives automatically) is a later step; today the caller supplies
the recommendation, the account state (assembled from the growth
ledger), and the feed snapshot as JSON.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from operations.account_profile import (
    DEFAULT_REGISTRY_PATH,
    OWNER_DAILY_CAP_PCT,
    OWNER_PER_TRADE_CAP_PCT,
    OWNER_TRAILING_CAP_PCT,
    SESSION_MODES,
    AccountProfile,
    ProfileError,
    Reason,
    load_profile,
)
from operations.position_sizing import ladder_multiplier
from risk.evaluation import trailing_drawdown_pct

__all__ = [
    "PretradeReasonCode",
    "AccountState",
    "FeedSnapshot",
    "CheckResult",
    "build_check_record",
    "check_recommendation",
    "load_cleared_file",
    "record_check",
    "main",
]

logger = logging.getLogger(__name__)

# Owner risk caps (design §2, the standing rule): 1% per trade,
# 3% daily loss, 10% trailing drawdown from the equity peak.
# Imported from step 7 so there is one source of truth, never a
# second copy that can drift.
OWNER_PER_TRADE_PCT = OWNER_PER_TRADE_CAP_PCT
OWNER_DAILY_PCT = OWNER_DAILY_CAP_PCT
OWNER_TRAILING_PCT = OWNER_TRAILING_CAP_PCT

# Feed freshness (mirror step (a)): a bar is fresh while its age is
# within 2x the evaluator timeframe.
FEED_FRESHNESS_BARS = 2.0
# A bar stamped more than this far in the future is clock skew, not
# a fresh bar.
FUTURE_BAR_TOLERANCE_S = 60.0
# Two-decimal money: values within a cent agree.
MONEY_EPSILON = 0.01
# A size risking less than half the 1% target no longer represents
# a 1% trade -- the recommendation is stale or the size is wrong.
SIZE_BELOW_FRACTION = 0.5


class PretradeReasonCode(str, Enum):
    """Every reason a pre-trade check can refuse, as a code.

    The recommendation shape first, then the profile, the stop and
    targets, the size, the cleared file, the feed, the risk lines,
    and the session. A code the enum does not know maps to
    UNSPECIFIED -- the free text stays in the reason message.
    """

    # Recommendation shape
    RECOMMENDATION_MALFORMED = "recommendation_malformed"
    RECOMMENDATION_EXPIRED = "recommendation_expired"
    # Profile
    PROFILE_INVALID = "profile_invalid"
    # Stop and targets
    SL_MISSING = "sl_missing"
    SL_WRONG_SIDE = "sl_wrong_side"
    SL_BELOW_FLOOR = "sl_below_floor"
    SL_DISTANCE_MISMATCH = "sl_distance_mismatch"
    TP_MISSING = "tp_missing"
    TP_WRONG_SIDE = "tp_wrong_side"
    TICK_UNKNOWN = "tick_unknown"
    # Size
    SIZE_ABOVE_RISK = "size_above_risk"
    SIZE_BELOW_RISK = "size_below_risk"
    RISK_INCONSISTENT = "risk_inconsistent"
    CONTRACT_SIZE_MISMATCH = "contract_size_mismatch"
    # Cleared file (scope is enforced by profile.validate(); these
    # are the read-at-check-time failures and the membership verdict)
    CLEARED_FILE_MISSING = "cleared_file_missing"
    CLEARED_FILE_UNREADABLE = "cleared_file_unreadable"
    CLEARED_FILE_MALFORMED = "cleared_file_malformed"
    CLEARED_FILE_VENUE_MISMATCH = "cleared_file_venue_mismatch"
    CLEARED_FILE_SERVER_MISMATCH = "cleared_file_server_mismatch"
    STRATEGY_NOT_CLEARED = "strategy_not_cleared"
    CLEARANCE_REVOKED = "clearance_revoked"
    # Feed
    BARS_UNKNOWN = "bars_unknown"
    BARS_STALE = "bars_stale"
    BARS_FUTURE = "bars_future"
    SPREAD_UNREADABLE = "spread_unreadable"
    # Risk lines (account state)
    EQUITY_UNKNOWN = "equity_unknown"
    PEAK_UNKNOWN = "peak_unknown"
    DAY_START_UNKNOWN = "day_start_unknown"
    DAILY_LOSS_BREACH = "daily_loss_breach"
    DAILY_LOSS_WOULD_BREACH = "daily_loss_would_breach"
    TRAILING_DD_BREACH = "trailing_dd_breach"
    TRAILING_DD_WOULD_BREACH = "trailing_dd_would_breach"
    PROVIDER_DAILY_BREACH = "provider_daily_breach"
    PROVIDER_DAILY_WOULD_BREACH = "provider_daily_would_breach"
    PROVIDER_OVERALL_BREACH = "provider_overall_breach"
    PROVIDER_OVERALL_WOULD_BREACH = "provider_overall_would_breach"
    # Session
    SESSION_MISSING = "session_missing"
    SESSION_MALFORMED = "session_malformed"
    SESSION_WINDOW_INVALID = "session_window_invalid"
    SESSION_MODE_UNKNOWN = "session_mode_unknown"
    SESSION_NOT_STARTED = "session_not_started"
    SESSION_ENDED = "session_ended"
    SESSION_MONITORING_ONLY = "session_monitoring_only"
    # Fallback
    UNSPECIFIED = "unspecified"

    @classmethod
    def coerce(cls, value: Any) -> "PretradeReasonCode":
        """Map any value onto a member; unknown/blank -> UNSPECIFIED."""
        raw = str(value or "").strip().lower()
        if not raw:
            return cls.UNSPECIFIED
        try:
            return cls(raw)
        except ValueError:
            return cls.UNSPECIFIED


# ---------------------------------------------------------------------------
# Small pure helpers
# ---------------------------------------------------------------------------


def _opt_float(value: Any) -> Optional[float]:
    """A float, or None when the value is not a number. Booleans are
    not numbers here (True is not 1.0)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _parse_iso(value: Any) -> Optional[datetime]:
    """An ISO-8601 timestamp as an aware UTC datetime, or None when
    it does not parse. Naive stamps are read as UTC. (Same rule as
    step 7's parser; copied, not imported, so this module stays
    self-contained.)"""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _norm_server(server: Any) -> str:
    """Server names differ in spacing between sources (the portal
    and the cleared file write "FundedNext-Server3", the terminal
    reports "FundedNext-Server 3"). Whitespace is not identity --
    compare without it. (Same rule as step 7 and the FundedNext
    evaluator.)"""
    return "".join(str(server or "").split())


def _price_tolerance(sl_distance: float) -> float:
    """How far a price-distance re-derivation may drift from the
    recommendation's own figure: 1% of the SL distance, or 2
    micro-units when the distance is tiny (the recommendation rounds
    prices to 6 decimals)."""
    return max(2e-6, 0.01 * abs(sl_distance))


class ClearedFileError(ValueError):
    """The cleared file cannot be read or is not a usable document.
    The check turns this into a named reason, never a crash.
    ``kind`` is "missing", "unreadable", or "malformed", so the
    caller maps it to the right reason code instead of guessing
    from the message."""

    def __init__(self, message: str, kind: str) -> None:
        super().__init__(message)
        self.kind = kind


# ---------------------------------------------------------------------------
# Inputs: account state (from the growth ledger) and feed snapshot
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AccountState:
    """Live account figures the check reads from the growth ledger
    (step 4): current equity, the equity peak, the day-start equity
    for the daily-loss line, and the start (initial) equity for the
    provider's fixed overall rule. A field the ledger does not
    establish is None -- and a None here refuses the check, never
    passes it on a guessed zero."""

    equity: Optional[float] = None
    equity_peak: Optional[float] = None
    day_start_equity: Optional[float] = None
    start_equity: Optional[float] = None


@dataclass(frozen=True)
class FeedSnapshot:
    """The venue feed at check time, supplied by the caller (today
    assembled from the terminal; later emitted by the evaluator).

    ``last_bar_time`` is the newest completed bar's UTC epoch;
    ``timeframe_minutes`` is the evaluator frame; ``spread`` is the
    live ask-minus-bid; ``tick`` is the venue point size (the
    10-tick leg of the SL floor); ``per_lot_usd`` is the USD value
    of a 1.0 price move for one lot (the evaluator's usd_per_lot
    figure) -- optional; when given, the recommendation's
    sl_distance_usd_per_lot is cross-checked against it."""

    last_bar_time: Optional[float] = None
    timeframe_minutes: float = 1.0
    spread: Optional[float] = None
    tick: Optional[float] = None
    per_lot_usd: Optional[float] = None


@dataclass
class CheckResult:
    """The outcome of check_recommendation().

    ``ok`` is False iff ``reasons`` is non-empty. ``unknowns`` are
    facts the check honestly could not establish (today: the
    provider's fixed overall rule when the start equity is not
    supplied) -- recorded, never guessed, and never a refusal on
    their own. ``guard_values`` carries the numbers the verdict was
    made on, so the record never needs a later re-derivation."""

    ok: bool
    reasons: Tuple[Reason, ...] = ()
    unknowns: Tuple[str, ...] = ()
    guard_values: Dict[str, Any] = field(default_factory=dict)

    def codes(self) -> Tuple[str, ...]:
        """Just the reason codes, in check order."""
        return tuple(r.code for r in self.reasons)


# ---------------------------------------------------------------------------
# Recommendation shape
# ---------------------------------------------------------------------------

#: Fields a recommendation must carry for the check to mean
#: anything. Take-profits are NOT shape fields: a missing TP is a
#: tp_missing refusal, not a malformed document, because the stop
#: is the protection and the TP is the exit plan. The entry range
#: is likewise not required: the check's reference price is the
#: entry itself; the range is the evaluator's fill window.
_SHAPE_NUMBERS = (
    "entry",
    "stop_loss",
    "sl_distance",
    "lots",
    "risk_usd",
    "sl_distance_usd_per_lot",
    "volume_step",
)


def _validate_recommendation_shape(rec: Any) -> List[str]:
    """The recommendation's shape problems, as human-readable items.
    An empty list means the shape is usable."""
    problems: List[str] = []
    if not isinstance(rec, dict):
        return ["recommendation is not an object"]
    strategy = rec.get("strategy_id")
    if not isinstance(strategy, str) or not strategy.strip():
        problems.append("strategy_id is missing or empty")
    symbol = rec.get("symbol")
    if not isinstance(symbol, str) or not symbol.strip():
        problems.append("symbol is missing or empty")
    direction = rec.get("direction")
    if direction not in ("long", "short"):
        problems.append(
            f"direction {direction!r} is not 'long' or 'short'")
    for name in _SHAPE_NUMBERS:
        value = _opt_float(rec.get(name))
        if value is None or value <= 0:
            problems.append(
                f"{name} is missing, not a number, or not positive")
    expires = _parse_iso(rec.get("expires_at"))
    if expires is None:
        problems.append("expires_at is missing or not ISO-8601")
    # The strategy id encodes its own asset ("audusd:ict...:v1");
    # a strategy that disagrees with its symbol is corrupt, not
    # merely unclear.
    if (isinstance(strategy, str) and strategy.strip()
            and isinstance(symbol, str) and symbol.strip()):
        asset = strategy.strip().split(":")[0].upper()
        if asset != symbol.strip().upper():
            problems.append(
                f"strategy_id asset {asset!r} disagrees with "
                f"symbol {symbol!r}")
    return problems


# ---------------------------------------------------------------------------
# Session window
# ---------------------------------------------------------------------------


def _check_session(profile: AccountProfile, now: float) -> List[Reason]:
    """The session the profile declares, against the check time.
    The profile validation (which runs first) already guarantees a
    well-formed session, so in the main flow only the not-started /
    ended / monitoring-only codes fire; the shape codes stay
    reachable here for a profile built by hand."""
    session = profile.session
    if session is None:
        return [Reason(
            PretradeReasonCode.SESSION_MISSING,
            "profile session is missing")]
    if not isinstance(session, dict):
        return [Reason(
            PretradeReasonCode.SESSION_MALFORMED,
            "profile session must be an object")]
    if session.get("mode") == "24/7":
        # CEX sessions are 24/7 with no windows (design §8.2,
        # step 7b): always open. A window on a 24/7 session is
        # contradictory -- the profile layer already refuses it;
        # this is defence-in-depth.
        if (session.get("start") is not None
                or session.get("end") is not None):
            return [Reason(
                PretradeReasonCode.SESSION_MALFORMED,
                "a 24/7 session carries no start/end window")]
        return []
    start = _parse_iso(session.get("start"))
    end_raw = session.get("end")
    end = _parse_iso(end_raw) if end_raw is not None else None
    if start is None or (end_raw is not None and end is None):
        return [Reason(
            PretradeReasonCode.SESSION_MALFORMED,
            "session start (and end, when present) must be ISO-8601")]
    if end is not None and end <= start:
        return [Reason(
            PretradeReasonCode.SESSION_WINDOW_INVALID,
            f"session end {session.get('end')!r} is not after "
            f"start {session.get('start')!r}")]
    mode = session.get("mode")
    if mode is None or (isinstance(mode, str) and not mode.strip()):
        return [Reason(
            PretradeReasonCode.SESSION_MODE_UNKNOWN,
            "session mode is missing")]
    if mode not in SESSION_MODES:
        return [Reason(
            PretradeReasonCode.SESSION_MODE_UNKNOWN,
            f"session mode {mode!r} is not one of {list(SESSION_MODES)}")]
    now_dt = datetime.fromtimestamp(now, tz=timezone.utc)
    if now_dt < start:
        return [Reason(
            PretradeReasonCode.SESSION_NOT_STARTED,
            f"session starts {session.get('start')} (now is "
            f"{now_dt.isoformat()})")]
    if end is not None and now_dt >= end:
        return [Reason(
            PretradeReasonCode.SESSION_ENDED,
            f"session ended {session.get('end')} (now is "
            f"{now_dt.isoformat()})")]
    if mode == "monitoring-only":
        return [Reason(
            PretradeReasonCode.SESSION_MONITORING_ONLY,
            "profile session is monitoring-only; no trade is "
            "checked for entry")]
    return []


# ---------------------------------------------------------------------------
# Cleared file (read at check time)
# ---------------------------------------------------------------------------


def load_cleared_file(path: Path) -> Dict[str, Any]:
    """The cleared document at ``path``. Raises ClearedFileError
    when the file is absent, unreadable, or not a JSON object with a
    ``cleared`` list -- the check turns that into a named reason."""
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ClearedFileError(
            f"cleared file not found: {path}", "missing") from None
    except OSError as exc:
        raise ClearedFileError(
            f"cleared file unreadable: {path} ({exc})",
            "unreadable") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ClearedFileError(
            f"cleared file is not valid JSON: {path} ({exc})",
            "unreadable") from exc
    if not isinstance(data, dict) or not isinstance(
            data.get("cleared"), list):
        raise ClearedFileError(
            f"cleared file is not a cleared document: {path} "
            "(expected an object with a 'cleared' list)",
            "malformed")
    return data


def _check_clearance(
    profile: AccountProfile, rec: Dict[str, Any], base_dir: Optional[Path],
) -> Tuple[List[Reason], Optional[Dict[str, Any]]]:
    """The cleared entry for this recommendation's strategy, from
    THIS venue's file. Returns (reasons, entry-or-None)."""
    if profile.cleared_file is None:
        return ([Reason(
            PretradeReasonCode.CLEARED_FILE_MISSING,
            "profile carries no cleared file")], None)
    # Same resolution as step 7's _validate_cleared_file: relative
    # to the registry's directory, absolute stays absolute.
    base = base_dir or DEFAULT_REGISTRY_PATH.parent
    cleared_path = Path(profile.cleared_file)
    if not cleared_path.is_absolute():
        cleared_path = base / cleared_path
    try:
        data = load_cleared_file(cleared_path)
    except ClearedFileError as exc:
        # The profile layer already refuses a missing, unreadable,
        # or wrong-venue file as profile_invalid; this branch is
        # defence-in-depth for a file that changed between the
        # profile validation and this re-read.
        code = {
            "missing": PretradeReasonCode.CLEARED_FILE_MISSING,
            "malformed": PretradeReasonCode.CLEARED_FILE_MALFORMED,
        }.get(exc.kind, PretradeReasonCode.CLEARED_FILE_UNREADABLE)
        return ([Reason(code, str(exc))], None)
    # Scope, re-checked at check time: a file edited after the
    # profile was validated must not silently change venue.
    file_venue = data.get("venue")
    if isinstance(file_venue, str) and file_venue.strip():
        if file_venue.strip().lower() != profile.venue.lower():
            return ([Reason(
                PretradeReasonCode.CLEARED_FILE_VENUE_MISMATCH,
                f"cleared file venue {file_venue!r} is not the "
                f"profile venue {profile.venue!r}")], None)
    file_server = data.get("server")
    if isinstance(file_server, str) and file_server.strip():
        if _norm_server(file_server) != _norm_server(profile.server):
            return ([Reason(
                PretradeReasonCode.CLEARED_FILE_SERVER_MISMATCH,
                f"cleared file server {file_server!r} is not the "
                f"profile server {profile.server!r}")], None)
    strategy = str(rec.get("strategy_id"))
    symbol = str(rec.get("symbol")).upper()
    entry: Optional[Dict[str, Any]] = None
    for candidate in data["cleared"]:
        if not isinstance(candidate, dict):
            continue
        if str(candidate.get("strategy_id")) == strategy:
            entry = candidate
            break
    if entry is None:
        return ([Reason(
            PretradeReasonCode.STRATEGY_NOT_CLEARED,
            f"strategy {strategy} is not in this venue's cleared "
            f"file ({cleared_path})")], None)
    entry_venue = entry.get("venue")
    if isinstance(entry_venue, str) and entry_venue.strip():
        if entry_venue.strip().lower() != profile.venue.lower():
            return ([Reason(
                PretradeReasonCode.CLEARED_FILE_VENUE_MISMATCH,
                f"cleared entry venue {entry_venue!r} is not the "
                f"profile venue {profile.venue!r}")], None)
    entry_asset = entry.get("asset")
    if isinstance(entry_asset, str) and entry_asset.strip():
        if entry_asset.strip().upper() != symbol:
            return ([Reason(
                PretradeReasonCode.STRATEGY_NOT_CLEARED,
                f"cleared entry asset {entry_asset!r} is not the "
                f"recommendation symbol {symbol!r}")], None)
    status = str(entry.get("status"))
    if status == "revoked":
        detail = ""
        if entry.get("revocation_reason"):
            detail = f" ({entry.get('revocation_reason')})"
        if entry.get("revoked_at"):
            detail += f" revoked at {entry.get('revoked_at')}"
        return ([Reason(
            PretradeReasonCode.CLEARANCE_REVOKED,
            f"clearance for {strategy} was revoked{detail}")], entry)
    if status != "active":
        return ([Reason(
            PretradeReasonCode.CLEARED_FILE_MALFORMED,
            f"cleared entry status {status!r} for {strategy} is "
            "not 'active' or 'revoked'")], None)
    return ([], entry)


# ---------------------------------------------------------------------------
# The check
# ---------------------------------------------------------------------------


def check_recommendation(
    *,
    recommendation: Any,
    profile: Any,
    state: AccountState,
    feed: FeedSnapshot,
    base_dir: Optional[Path] = None,
    now: Optional[float] = None,
) -> CheckResult:
    """The manual pre-trade check, as one checklist.

    Verifies, in order: (0) the profile is valid, (1) the
    recommendation's shape is usable, (2) it has not expired, (3)
    the session window is open and trading, (4) the strategy is
    active in THIS venue's cleared file, (5) the stop is present, on
    the correct side, and at or above the live floor, with targets
    on the correct side, (6) the size risks 1% of equity and agrees
    with the recommendation's own risk figure, (7) the feed is
    fresh with a readable spread, and (8) the owner risk lines --
    daily 3% and trailing 10% from the peak -- hold, and would hold
    after this trade's risk, with the provider's lines alongside
    when the profile carries them.

    Every failing reason is collected in one run (a checklist
    reports all of it at once), except an invalid profile or a
    malformed recommendation, which return early because nothing
    after them can be checked. Any missing input refuses; nothing
    is ever passed on an assumption."""
    now = time.time() if now is None else float(now)
    reasons: List[Reason] = []
    unknowns: List[str] = []
    guards: Dict[str, Any] = {}

    def refuse(code: PretradeReasonCode, message: str) -> None:
        reasons.append(Reason(code, message))

    # -- 0. the profile ------------------------------------------------
    if not isinstance(profile, AccountProfile):
        refuse(
            PretradeReasonCode.PROFILE_INVALID,
            "profile is not an AccountProfile")
        return CheckResult(
            ok=False, reasons=tuple(reasons), unknowns=tuple(unknowns),
            guard_values=guards)
    validation = profile.validate(base_dir=base_dir)
    if not validation.ok:
        codes = ", ".join(validation.codes())
        refuse(
            PretradeReasonCode.PROFILE_INVALID,
            f"profile {profile.name} is invalid: {codes}")
        return CheckResult(
            ok=False, reasons=tuple(reasons), unknowns=tuple(unknowns),
            guard_values=guards)
    guards["profile"] = profile.name
    guards["venue"] = profile.venue
    guards["server"] = profile.server
    guards["account"] = profile.login
    guards["dd_rule"] = profile.effective_dd_rule()

    # -- 1. the recommendation's shape ----------------------------------
    problems = _validate_recommendation_shape(recommendation)
    if problems:
        refuse(
            PretradeReasonCode.RECOMMENDATION_MALFORMED,
            "recommendation is malformed: " + "; ".join(problems))
        return CheckResult(
            ok=False, reasons=tuple(reasons), unknowns=tuple(unknowns),
            guard_values=guards)
    rec = recommendation
    strategy = str(rec["strategy_id"])
    symbol = str(rec["symbol"]).upper()
    direction = rec["direction"]
    entry = float(rec["entry"])
    stop_loss = float(rec["stop_loss"])
    sl_distance = float(rec["sl_distance"])
    lots = float(rec["lots"])
    risk_usd = float(rec["risk_usd"])
    per_lot = float(rec["sl_distance_usd_per_lot"])
    volume_step = float(rec["volume_step"])
    expires = _parse_iso(rec["expires_at"])
    guards.update(
        symbol=symbol, strategy_id=strategy, direction=direction,
        entry=entry, stop_loss=stop_loss, sl_distance=sl_distance,
        lots=lots, risk_usd=risk_usd,
        sl_distance_usd_per_lot=per_lot,
        expires_at=rec["expires_at"])

    # -- 2. expiry ------------------------------------------------------
    if now >= expires.timestamp():
        refuse(
            PretradeReasonCode.RECOMMENDATION_EXPIRED,
            f"recommendation expired at {rec['expires_at']} (now is "
            f"{datetime.fromtimestamp(now, tz=timezone.utc).isoformat()})")

    # -- 3. the session --------------------------------------------------
    reasons.extend(_check_session(profile, now))

    # -- 4. the cleared file --------------------------------------------
    clearance_reasons, cleared_entry = _check_clearance(
        profile, rec, base_dir)
    reasons.extend(clearance_reasons)
    guards["cleared_status"] = (
        cleared_entry.get("status") if cleared_entry else None)
    guards["cleared_decision"] = (
        cleared_entry.get("decision") if cleared_entry else None)

    # -- 5. the stop and the targets -------------------------------------
    spread = _opt_float(getattr(feed, "spread", None))
    tick = _opt_float(getattr(feed, "tick", None))
    guards["spread"] = spread
    guards["tick"] = tick
    sl_right_side = (
        (direction == "long" and stop_loss < entry)
        or (direction == "short" and stop_loss > entry))
    if not sl_right_side:
        refuse(
            PretradeReasonCode.SL_WRONG_SIDE,
            f"stop {stop_loss} is on the wrong side of entry "
            f"{entry} for a {direction}")
    else:
        derived = abs(entry - stop_loss)
        if abs(derived - sl_distance) > _price_tolerance(sl_distance):
            refuse(
                PretradeReasonCode.SL_DISTANCE_MISMATCH,
                f"entry-to-stop distance {derived} disagrees with "
                f"sl_distance {sl_distance}")
        # The floor is the evaluator's sl_below_floor rule, verbatim:
        # max(2x spread, 10x tick), with the evaluator's own
        # tolerance (half a tick). A spread that cannot be read is
        # the feed condition's refusal, not this one -- the floor
        # test is skipped, never passed, when the spread is unreadable.
        if spread is not None and spread > 0 and tick is not None \
                and tick > 0:
            floor = max(2.0 * spread, 10.0 * tick)
            guards["sl_floor"] = floor
            tolerance = max(0.5 * tick, 1e-9)
            if sl_distance < floor - tolerance:
                refuse(
                    PretradeReasonCode.SL_BELOW_FLOOR,
                    f"sl_distance {sl_distance} is below the floor "
                    f"{floor} (max(2x spread {spread}, 10x tick "
                    f"{tick}))")
        elif tick is None or tick <= 0:
            refuse(
                PretradeReasonCode.TICK_UNKNOWN,
                "tick size unknown; the SL floor "
                "(max(2x spread, 10x tick)) cannot be computed")
    tp1 = _opt_float(rec.get("take_profit_1"))
    tp2 = _opt_float(rec.get("take_profit_2"))
    if tp1 is None or tp1 <= 0 or tp2 is None or tp2 <= 0:
        refuse(
            PretradeReasonCode.TP_MISSING,
            "take_profit_1 / take_profit_2 missing or not positive")
    else:
        tp_right_side = (
            (direction == "long" and tp1 > entry and tp2 > tp1)
            or (direction == "short" and tp1 < entry and tp2 < tp1))
        if not tp_right_side:
            refuse(
                PretradeReasonCode.TP_WRONG_SIDE,
                f"targets {tp1} / {tp2} are not beyond entry "
                f"{entry} on the {direction} side")

    # -- 6. the size ------------------------------------------------------
    actual_risk = lots * per_lot
    guards["actual_risk_usd"] = actual_risk
    risk_eps = max(MONEY_EPSILON, 0.001 * risk_usd)
    if actual_risk > risk_usd + risk_eps:
        refuse(
            PretradeReasonCode.RISK_INCONSISTENT,
            f"lots x sl_distance_usd_per_lot = {actual_risk:.2f} "
            f"exceeds the recommendation's own risk_usd {risk_usd:.2f}")
    elif risk_usd - actual_risk > volume_step * per_lot + risk_eps:
        refuse(
            PretradeReasonCode.RISK_INCONSISTENT,
            f"risk_usd {risk_usd:.2f} exceeds lots x "
            f"sl_distance_usd_per_lot {actual_risk:.2f} by more than "
            f"one volume step ({volume_step} lots)")
    per_lot_feed = _opt_float(getattr(feed, "per_lot_usd", None))
    if per_lot_feed is not None and per_lot_feed > 0:
        expected = sl_distance * per_lot_feed
        if abs(per_lot - expected) > max(
                MONEY_EPSILON, 0.01 * expected):
            refuse(
                PretradeReasonCode.CONTRACT_SIZE_MISMATCH,
                f"sl_distance_usd_per_lot {per_lot} disagrees with "
                f"sl_distance x per_lot_usd = {expected:.2f} from "
                f"the venue feed")
    equity = _opt_float(getattr(state, "equity", None))
    if equity is not None and equity > 0:
        # Step 9: the target is the LADDER-ADJUSTED 1% -- the
        # size a recommendation may carry shrinks as the trailing
        # drawdown grows (1.0 below 5% DD, 0.5 at 5-7%, 0.25 at
        # 7-10%, 0.0 at >= 10%). The ladder lives in
        # operations.position_sizing (one definition, shared with
        # the sizer). When the peak is unknown the full target
        # stands and condition 8 refuses with peak_unknown, so no
        # size passes on an assumed peak.
        peak_for_ladder = _opt_float(getattr(state, "equity_peak", None))
        multiplier = ladder_multiplier(equity, peak_for_ladder)
        if multiplier is None:
            multiplier = 1.0
        dd_for_ladder = (
            round(trailing_drawdown_pct(peak_for_ladder, equity), 6)
            if peak_for_ladder is not None and peak_for_ladder > 0
            else None)
        target = multiplier * OWNER_PER_TRADE_PCT / 100.0 * equity
        guards["target_risk_usd"] = target
        guards["risk_multiplier"] = multiplier
        # trailing_dd_pct stays the section-8 guard (a percent);
        # section 8 overwrites it, so section 6 does not write it.
        dd_text = (
            f"{dd_for_ladder * 100:.2f}% trailing DD"
            if dd_for_ladder is not None else "unknown peak")
        if actual_risk > target + max(MONEY_EPSILON, 0.001 * target):
            refuse(
                PretradeReasonCode.SIZE_ABOVE_RISK,
                f"size risks ${actual_risk:.2f}, above the "
                f"ladder-adjusted target (${target:.2f}; "
                f"multiplier {multiplier} at {dd_text})")
        elif actual_risk < SIZE_BELOW_FRACTION * target:
            refuse(
                PretradeReasonCode.SIZE_BELOW_RISK,
                f"size risks ${actual_risk:.2f}, below half the "
                f"ladder-adjusted target (${target:.2f}); the "
                f"recommendation is stale or the size is wrong")
    # Equity unknown: the risk-line condition refuses with
    # equity_unknown below. The size test is skipped, never passed.

    # -- 7. the feed -------------------------------------------------------
    timeframe = _opt_float(getattr(feed, "timeframe_minutes", None))
    last_bar = _opt_float(getattr(feed, "last_bar_time", None))
    if last_bar is None or timeframe is None or timeframe <= 0:
        refuse(
            PretradeReasonCode.BARS_UNKNOWN,
            "last bar time or timeframe unknown; feed freshness "
            "cannot be checked")
    else:
        age = now - last_bar
        guards["bar_age_s"] = age
        guards["timeframe_minutes"] = timeframe
        if age < -FUTURE_BAR_TOLERANCE_S:
            refuse(
                PretradeReasonCode.BARS_FUTURE,
                f"last bar is {abs(age):.0f}s in the future; the "
                "feed clock is not to be trusted")
        elif age > FEED_FRESHNESS_BARS * timeframe * 60.0:
            refuse(
                PretradeReasonCode.BARS_STALE,
                f"last bar is {age:.0f}s old, older than "
                f"{FEED_FRESHNESS_BARS:.0f}x {timeframe:g} min")
    if spread is None or spread <= 0:
        refuse(
            PretradeReasonCode.SPREAD_UNREADABLE,
            "spread is missing or 0.0; a 0.0 spread refuses, never "
            "passes")

    # -- 8. the risk lines --------------------------------------------------
    peak = _opt_float(getattr(state, "equity_peak", None))
    day_start = _opt_float(getattr(state, "day_start_equity", None))
    start = _opt_float(getattr(state, "start_equity", None))
    if equity is None or equity <= 0:
        refuse(
            PretradeReasonCode.EQUITY_UNKNOWN,
            "current equity unknown; risk lines cannot be checked")
    if peak is None or peak <= 0:
        refuse(
            PretradeReasonCode.PEAK_UNKNOWN,
            "equity peak unknown; the trailing drawdown line cannot "
            "be checked")
    if day_start is None or day_start <= 0:
        refuse(
            PretradeReasonCode.DAY_START_UNKNOWN,
            "day-start equity unknown; the daily loss line cannot "
            "be checked")
    if (equity is not None and equity > 0
            and day_start is not None and day_start > 0):
        daily_pnl = equity - day_start
        budget = OWNER_DAILY_PCT / 100.0 * day_start
        guards["daily_pnl"] = daily_pnl
        guards["daily_budget"] = budget
        if daily_pnl <= -budget:
            refuse(
                PretradeReasonCode.DAILY_LOSS_BREACH,
                f"daily P&L {daily_pnl:.2f} has reached the "
                f"{OWNER_DAILY_PCT:g}% line ({-budget:.2f})")
        elif daily_pnl - actual_risk <= -budget:
            refuse(
                PretradeReasonCode.DAILY_LOSS_WOULD_BREACH,
                f"this trade's ${actual_risk:.2f} risk would take "
                f"daily P&L to {daily_pnl - actual_risk:.2f}, past "
                f"the {OWNER_DAILY_PCT:g}% line ({-budget:.2f})")
        provider = profile.limits_provider
        if isinstance(provider, dict):
            daily_pct = _opt_float(provider.get("daily_pct"))
            if daily_pct is not None and daily_pct > 0:
                p_budget = daily_pct / 100.0 * day_start
                guards["provider_daily_budget"] = p_budget
                if daily_pnl <= -p_budget:
                    refuse(
                        PretradeReasonCode.PROVIDER_DAILY_BREACH,
                        f"daily P&L {daily_pnl:.2f} has reached the "
                        f"provider {daily_pct:g}% line "
                        f"({-p_budget:.2f})")
                elif daily_pnl - actual_risk <= -p_budget:
                    refuse(
                        PretradeReasonCode.PROVIDER_DAILY_WOULD_BREACH,
                        f"this trade's ${actual_risk:.2f} risk would "
                        f"take daily P&L to "
                        f"{daily_pnl - actual_risk:.2f}, past the "
                        f"provider {daily_pct:g}% line "
                        f"({-p_budget:.2f})")
    if equity is not None and equity > 0 and peak is not None \
            and peak > 0:
        dd_pct = (peak - equity) / peak * 100.0
        floor = peak * (1.0 - OWNER_TRAILING_PCT / 100.0)
        guards["trailing_dd_pct"] = dd_pct
        guards["trailing_floor"] = floor
        if equity <= floor:
            refuse(
                PretradeReasonCode.TRAILING_DD_BREACH,
                f"equity {equity:.2f} is at or below "
                f"{100.0 - OWNER_TRAILING_PCT:g}% of peak {peak:.2f} "
                f"(trailing DD {dd_pct:.2f}%)")
        elif equity - actual_risk <= floor:
            refuse(
                PretradeReasonCode.TRAILING_DD_WOULD_BREACH,
                f"this trade's ${actual_risk:.2f} risk would take "
                f"equity to {equity - actual_risk:.2f}, past "
                f"{100.0 - OWNER_TRAILING_PCT:g}% of peak "
                f"{peak:.2f}")
    provider = profile.limits_provider
    if isinstance(provider, dict):
        overall_pct = _opt_float(provider.get("overall_pct"))
        if overall_pct is not None and overall_pct > 0:
            if equity is None or equity <= 0 \
                    or start is None or start <= 0:
                unknowns.append(
                    "provider_overall_untestable: start equity unknown")
            else:
                p_floor = start * (1.0 - overall_pct / 100.0)
                guards["provider_overall_floor"] = p_floor
                if equity <= p_floor:
                    refuse(
                        PretradeReasonCode.PROVIDER_OVERALL_BREACH,
                        f"equity {equity:.2f} is at or below the "
                        f"provider {overall_pct:g}% overall floor "
                        f"({p_floor:.2f})")
                elif equity - actual_risk <= p_floor:
                    refuse(
                        PretradeReasonCode.PROVIDER_OVERALL_WOULD_BREACH,
                        f"this trade's ${actual_risk:.2f} risk would "
                        f"take equity to {equity - actual_risk:.2f}, "
                        f"past the provider {overall_pct:g}% overall "
                        f"floor ({p_floor:.2f})")

    return CheckResult(
        ok=not reasons, reasons=tuple(reasons),
        unknowns=tuple(unknowns), guard_values=guards)


# ---------------------------------------------------------------------------
# The record (step-4 ledger pattern: complete by construction)
# ---------------------------------------------------------------------------


def build_check_record(
    *,
    recommendation: Dict[str, Any],
    profile: AccountProfile,
    result: CheckResult,
    checked_at: Optional[float] = None,
    check_id: Optional[str] = None,
) -> Dict[str, Any]:
    """The CheckRecord for one check run -- complete by construction,
    no field left to a later caller, no NULL where the check knew the
    value. The recommendation itself is snapshotted inside the row:
    the verdict is evidence about THAT recommendation, not a pointer
    to a file that may change."""
    now = time.time() if checked_at is None else float(checked_at)
    snapshot = {
        field: recommendation.get(field)
        for field in (
            "key", "strategy_id", "symbol", "direction", "entry",
            "entry_range", "entry_bar_time", "expires_at", "stop_loss",
            "sl_distance", "sl_distance_usd_per_lot", "take_profit_1",
            "take_profit_2", "lots", "risk_usd", "risk_pct_equity",
            "volume_min", "volume_max", "volume_step",
            "competition_max_lots", "commission_usd", "net_ev_usd",
            "reason", "invalidation", "condition")
        if recommendation.get(field) is not None
    }
    return {
        "check_id": check_id or str(uuid.uuid4()),
        "account_id": profile.login,
        "profile_name": profile.name,
        "venue": profile.venue,
        "server": profile.server,
        "symbol": str(recommendation.get("symbol") or "").upper(),
        "strategy_id": str(recommendation.get("strategy_id") or ""),
        "direction": str(recommendation.get("direction") or ""),
        "recommendation_key": (
            recommendation.get("key")
            or recommendation.get("entry_bar_time")),
        "verdict": "pass" if result.ok else "fail",
        "reason_codes": list(result.codes()),
        "reasons": [
            {"code": r.code, "message": r.message}
            for r in result.reasons
        ],
        "guard_values": dict(result.guard_values),
        "unknowns": list(result.unknowns),
        "recommendation": snapshot,
        "checked_at": now,
        "source": "manual_pretrade_check",
    }


def record_check(
    row: Dict[str, Any], *, session: Optional[Any] = None,
) -> bool:
    """Persist one CheckRecord through the PretradeCheckRepository.
    Fail-closed like the step-4 ledger: a persistence failure is
    logged and reported as False, never raised into the caller's
    path -- the verdict was already computed and printed."""
    try:
        from persistence.repositories import PretradeCheckRepository

        PretradeCheckRepository(session).save_check(row)
        return True
    except Exception:  # noqa: BLE001 -- persistence must not kill
        # a check verdict; the failure is the finding, not a crash.
        logger.exception(
            "manual_pretrade_check: failed to persist check record")
        return False


# ---------------------------------------------------------------------------
# CLI: the user runs this before executing a manual recommendation
# ---------------------------------------------------------------------------


def _load_json_file(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ProfileError(f"cannot read {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ProfileError(f"{path} is not valid JSON: {exc}") from exc


def _render_text(
    result: CheckResult, *, profile_name: str, recorded: bool,
) -> str:
    lines = [
        f"manual pre-trade check -- profile {profile_name}",
        f"verdict: {'PASS' if result.ok else 'FAIL'}",
    ]
    if result.reasons:
        lines.append("refusals:")
        for reason in result.reasons:
            # A str-Enum member renders as
            # "PretradeReasonCode.SL_BELOW_FLOOR" in an f-string;
            # the user reads the plain code.
            code = getattr(reason.code, "value", reason.code)
            lines.append(f"  - {code}: {reason.message}")
    if result.unknowns:
        lines.append("unknowns (recorded, not refused):")
        for unknown in result.unknowns:
            lines.append(f"  - {unknown}")
    guards = result.guard_values
    if guards:
        lines.append("guard values:")
        for key in sorted(guards):
            lines.append(f"  {key}: {guards[key]}")
    lines.append(f"record persisted: {'yes' if recorded else 'no'}")
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """python -m operations.manual_pretrade_check --recommendation
    <json> --account-state <json> --feed <json> --profile <name>

    Prints the verdict and exits 0 on PASS, 2 on FAIL or on an
    input error (bad JSON, unknown profile, unreadable file). The
    check itself never raises for a bad trade -- a bad trade is a
    FAIL with named reasons."""
    parser = argparse.ArgumentParser(
        prog="manual_pretrade_check",
        description=(
            "Manual pre-trade check (integration-design step 8): "
            "verify a recommendation before the user executes it. "
            "Prints the verdict and exits 0 on PASS, 2 on FAIL."))
    parser.add_argument(
        "--recommendation", required=True,
        help="JSON file with the evaluator recommendation")
    parser.add_argument(
        "--account-state", required=True,
        help="JSON file with equity / equity_peak / "
        "day_start_equity / start_equity (from the growth ledger)")
    parser.add_argument(
        "--feed", required=True,
        help="JSON file with last_bar_time / timeframe_minutes / "
        "spread / tick / per_lot_usd")
    parser.add_argument(
        "--profile", required=True,
        help="account profile name in the registry")
    parser.add_argument(
        "--registry", default=None,
        help="account profiles registry (default: "
        "config/account_profiles.json)")
    parser.add_argument(
        "--base-dir", default=None,
        help="base for resolving relative cleared-file paths "
        "(default: the registry's directory)")
    parser.add_argument(
        "--no-record", action="store_true",
        help="do not persist the check record")
    parser.add_argument(
        "--format", choices=("text", "json"), default="text",
        help="verdict rendering")
    args = parser.parse_args(argv)

    registry = (
        Path(args.registry) if args.registry
        else DEFAULT_REGISTRY_PATH)
    base_dir = Path(args.base_dir) if args.base_dir else None

    try:
        profile = load_profile(args.profile, registry)
    except ProfileError as exc:
        print(f"profile error: {exc}", file=sys.stderr)
        return 2
    try:
        recommendation = _load_json_file(Path(args.recommendation))
        state_doc = _load_json_file(Path(args.account_state))
        feed_doc = _load_json_file(Path(args.feed))
    except ProfileError as exc:
        print(f"input error: {exc}", file=sys.stderr)
        return 2
    if not isinstance(state_doc, dict) or not isinstance(
            feed_doc, dict):
        print(
            "input error: --account-state and --feed must be JSON "
            "objects", file=sys.stderr)
        return 2
    state = AccountState(
        equity=_opt_float(state_doc.get("equity")),
        equity_peak=_opt_float(state_doc.get("equity_peak")),
        day_start_equity=_opt_float(state_doc.get("day_start_equity")),
        start_equity=_opt_float(state_doc.get("start_equity")))
    feed = FeedSnapshot(
        last_bar_time=_opt_float(feed_doc.get("last_bar_time")),
        timeframe_minutes=_opt_float(
            feed_doc.get("timeframe_minutes")) or 1.0,
        spread=_opt_float(feed_doc.get("spread")),
        tick=_opt_float(feed_doc.get("tick")),
        per_lot_usd=_opt_float(feed_doc.get("per_lot_usd")))

    result = check_recommendation(
        recommendation=recommendation, profile=profile, state=state,
        feed=feed, base_dir=base_dir)
    record = build_check_record(
        recommendation=recommendation if isinstance(
            recommendation, dict) else {},
        profile=profile, result=result)
    recorded = False
    if not args.no_record:
        recorded = record_check(record)
        if not recorded:
            print(
                "warning: check record was NOT persisted "
                "(see log)", file=sys.stderr)

    if args.format == "json":
        print(json.dumps(record, indent=2, default=str))
    else:
        print(_render_text(
            result, profile_name=profile.name, recorded=recorded))
    return 0 if result.ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
