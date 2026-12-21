"""Risk & Execution Core: the Risk Governor.

The Risk Governor is a hard gate. It can veto any trade regardless of
confidence, and its decisions are recorded in the canonical state.
Position sizing, exposure checks, and daily-loss limits all live here.

Each user may carry their own RiskPolicy; the governor enforces *that*
policy when provided, falling back to institutional defaults otherwise.
The policy can only tighten limits, never widen them (institutional law).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional
import json
import math
import os
import time

from core.contracts import TradeDirection
from core.events import Event, EventType, bus
from core.logging import get_logger
from core.market_plane import DEFAULT_STALE_QUOTE_SECONDS
from core.state import CanonicalState, state
from decision.candidate import TradeCandidate
from governance.identity import RiskPolicy
from operations.position_sizing import slot_breakdown, total_slots
from risk.evaluation import trailing_drawdown_pct
from risk.veto_record import (guard_values_from_checks,
                            primary_reason_code, record_refusal)

# Module-level defaults only. Both are overridden by the registered challenge
# policy when one is active, so the policy stays the authority and these are
# the values that apply to an unmanaged account.
from challenge.leverage import DEFAULT_INTERNAL_MARGIN_FLOOR_PCT
from challenge.portfolio_risk import DEFAULT_TOTAL_RISK_CAP_FRACTION

# The sane-spread bound: a spread wider than this fraction of the price is
# not a tradeable quote. This is the institutional price-quality bound
# (previously the literal 0.002 inside `_check_price_quality`); the
# feed-health check reuses the same bound so the two checks cannot drift
# apart. Same value, no behaviour change.
MAX_SPREAD_RATIO = 0.002

# Venue-vs-cloud (Twelve Data) divergence limit: a signal is refused when
# the executable venue price is further than this fraction from the
# cloud-derived setup price (`candidate.entry`).
#
# PROPOSED STARTING VALUE, NOT A VERIFIED THRESHOLD. The December 5 fault
# it guards against measured +3.65% (venue day -2.61% vs Twelve Data
# -5.32%); 1% is the design's starting value (automation-balance fork f2,
# integration-design §5 m4) and must be re-tuned from the measured gap
# distribution after two weeks of measurement before anyone treats it as
# a calibrated limit. Overridable per deployment with
# TRADERAIG_VENUE_CLOUD_DIVERGENCE_LIMIT; a missing, malformed or
# non-positive value falls back to this constant.
VENUE_CLOUD_DIVERGENCE_LIMIT = 0.01


log = get_logger("risk.governor")

# Governance strategy blocks: the durable record of strategies a
# governance decision has stopped, whatever their stage.
# `config/governance_blocks.json` is the file of record -- one list,
# read by the governor, never a DB table -- with who decided, when,
# why, and when the block lapses (null = until a governance decision
# lifts it). The governor reloads it when the file changes, so a new
# block takes effect on the next candidate without a restart. A
# missing file means no blocks; a malformed file logs an error and is
# treated as no blocks (the file is version-controlled and
# CI-validated as JSON, so malformation is a deploy-time defect).
GOVERNANCE_BLOCKS_PATH = (
    Path(__file__).resolve().parents[1] / "config" / "governance_blocks.json"
)


def _load_governance_blocks(path: Path) -> Dict[str, Dict[str, Any]]:
    """Active blocks keyed by strategy_id, from the blocks file."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        return {}
    except ValueError as exc:
        log.error(f"Governance blocks file {path} is not valid JSON ({exc}); "
                  "treating as no blocks")
        return {}
    blocks = raw.get("blocks") if isinstance(raw, dict) else None
    if not isinstance(blocks, list):
        log.error(f"Governance blocks file {path} has no 'blocks' list; "
                  "treating as no blocks")
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for entry in blocks:
        if not isinstance(entry, dict):
            continue
        sid = str(entry.get("strategy_id") or "").strip()
        if sid:
            out[sid] = entry
    return out


def _block_expiry_ts(value: Any) -> Optional[float]:
    """Epoch seconds for an `expires_at` value, or None when it never lapses.

    Accepts a date ("2026-12-10") or a datetime ("2026-12-10T00:00:00Z").
    Raises ValueError on an unparsable value: the caller keeps the block
    in force rather than letting a typo lapse it.
    """
    if value is None or str(value).strip() == "":
        return None
    parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _challenge_veto_permissions():
    """Ladder rungs that REFUSE a candidate, per §34.7/§34.15.

    `ALLOW` and `ALLOW_REDUCED_RISK` are the only pass rungs: the first needs no
    change, the second is handled in `compute_volume` by capping the size to the
    remaining room instead of vetoing — §34.9's own example resizes a $700 trade
    to fit $420 rather than refusing it.

    `ALLOW_ONLY_HIGH_QUALITY` vetoes here, which looks conservative until you ask
    what would let it through. There is no quality score on the live path, so
    honouring it would mean writing a scorer nobody has validated and treating
    its output as permission. Refusing is the honest reading of an allowance the
    system cannot currently evaluate.
    """
    from challenge.headroom import Permission

    return (Permission.ALLOW_ONLY_HIGH_QUALITY, Permission.RESTRICT,
            Permission.PROTECT, Permission.HALT)


def _proposed_risk(candidate: TradeCandidate,
                   risk_per_lot: Optional[float]) -> float:
    """Cash this candidate would put at risk, for the headroom comparison.

    Multiplies the candidate's size by `_risk_per_lot` - the SAME tick economics
    `compute_volume` sizes with - rather than by the raw stop distance. An
    earlier version of this used `size * |entry - stop|`, which is not dollars:
    on XAUUSD with tick_size 0.01 and tick_value 1.0 that understated a $5,000
    trade as $5, so a position carrying three times the remaining challenge
    headroom reported itself as having room. Understating is the direction that
    lets an account trade past its limit, which is why the arithmetic is taken
    from the function that already knows the answer rather than re-derived.

    When the symbol has no tick economics the fallback is `|entry - stop|`, the
    price distance as dollars per lot. That is the same quantity, priced in the
    wrong unit, and it over- rather than under-states on every instrument whose
    contract size exceeds one unit of the quote currency - which is nearly all
    of them. Returning 0.0 here, as this did before, is the one number that is
    wrong in the unsafe direction: `permission_for` reads a 0 proposal as a
    question about how much room exists, so an unpriced contract was measured
    as though it risked nothing and cleared every limit for free. An over-stated
    guess costs an account one resized trade; a zero costs it the limit.
    """
    size = float(getattr(candidate, "size", 0.0) or 0.0)
    if size <= 0:
        return 0.0
    if risk_per_lot and risk_per_lot > 0:
        return size * float(risk_per_lot)
    entry = getattr(candidate, "entry", None)
    stop = getattr(candidate, "stop_loss", None)
    if entry is None or stop is None:
        return 0.0
    return size * abs(float(entry) - float(stop))


def _first_detail(result: Dict) -> str:
    """The most useful single line out of a challenge verdict, for a veto reason.

    A veto reason has to fit on one line and has to say which limit refused.

    It must be the check that ACTUALLY refused, not merely the first one that
    carries a detail string. The challenge verdict's `checks` list is emitted in
    a fixed order, and an informational rung (`trading_days` -> "minimum trading
    days satisfied", permission `allow`) is listed before the one that halted the
    trade. Returning the first detail blindly made every veto read "challenge
    policy halt: minimum trading days satisfied" while the real blocker was
    `weekend_close_window` ("XAUUSD: its Friday close could not be read from
    MT5") -- a message that named a satisfied rule and hid the one that bit.

    So: prefer the first check whose `permission` is a refusing rung (the same
    set the governor vetoes on), and only fall back to any detail when none is
    marked -- never again let an `allow` line speak for a `halt`.
    """
    checks = (result.get("decision") or {}).get("checks") or []
    refusing = {p.value for p in _challenge_veto_permissions()}
    for check in checks:
        if str(check.get("permission") or "").lower() in refusing \
                and check.get("detail"):
            return str(check["detail"])
    for check in checks:
        detail = check.get("detail")
        if detail:
            return str(detail)
    return ""


class RiskDecisionKind(str, Enum):
    APPROVED = "approved"
    VETOED = "vetoed"
    PENDING = "pending"


@dataclass
class RiskDecision:
    decision_id: str
    candidate_id: str
    kind: RiskDecisionKind
    reason: str = ""
    checks: List[Dict] = field(default_factory=list)

    def as_dict(self) -> Dict:
        return {
            "decision_id": self.decision_id,
            "candidate_id": self.candidate_id,
            "kind": self.kind.value,
            "reason": self.reason,
            "checks": self.checks,
        }


def _sl_guard_params() -> tuple[float, float]:
    """Minimum stop-loss distance guard parameters (SL-distance bundle).

    TRADERAIG_MIN_SL_DISTANCE_SPREADS (default 2.0): the SL distance must
    be at least this many current spreads. TRADERAIG_MIN_SL_DISTANCE_TICKS
    (default 10): ... at least this many tick sizes. Malformed values fall
    back to the defaults; a zero/negative value disables that term.
    """
    try:
        spreads = float(os.getenv("TRADERAIG_MIN_SL_DISTANCE_SPREADS", "2.0"))
    except (TypeError, ValueError):
        spreads = 2.0
    try:
        ticks = float(os.getenv("TRADERAIG_MIN_SL_DISTANCE_TICKS", "10"))
    except (TypeError, ValueError):
        ticks = 10.0
    return (spreads if spreads > 0 else 0.0, ticks if ticks > 0 else 0.0)


def _divergence_limit() -> float:
    """Venue/cloud divergence limit (see VENUE_CLOUD_DIVERGENCE_LIMIT).

    Same env-override pattern as `_sl_guard_params`: a missing, malformed
    or non-positive TRADERAIG_VENUE_CLOUD_DIVERGENCE_LIMIT falls back to
    the constant. Non-positive is not a valid limit (0 would veto every
    signal with any gap at all) so it is treated as misconfiguration,
    not as "refuse everything".
    """
    try:
        limit = float(os.getenv("TRADERAIG_VENUE_CLOUD_DIVERGENCE_LIMIT",
                                str(VENUE_CLOUD_DIVERGENCE_LIMIT)))
    except (TypeError, ValueError):
        return VENUE_CLOUD_DIVERGENCE_LIMIT
    return limit if limit > 0 else VENUE_CLOUD_DIVERGENCE_LIMIT


class RiskGovernor:
    """Hard gate for every trade. Cannot be bypassed by other components."""

    # Institutional defaults; only tightened by a user's own RiskPolicy.
    _DEFAULT = RiskPolicy()

    # M8.3: a candidate carrying a strategy_id may only pass when its strategy
    # cleared at least this promotion stage. PAPER/PRODUCTION are the actual
    # runnable stages; VALIDATED alone never authorizes live sizing.
    _PROMOTION_FLOOR = "paper"

    def __init__(self, state_ref: Optional[CanonicalState] = None,
                 stage_resolver=None,
                 require_strategy_linkage: bool = False,
                 live_execution: bool = False,
                 evaluation_scope_resolver=None,
                 evaluation_halt_store=None,
                 governance_blocks_path=None,
                 trading_windows_shadow_resolver=None,
                 trading_windows_shadow_sink=None) -> None:
        self._state = state_ref or state
        # stage_resolver(candidate) -> Optional[str] of the *current* registry
        # stage. When None, falls back to the stage recorded on the candidate.
        self._stage_resolver = stage_resolver
        # Live-only. When True, a candidate with no strategy linkage is a
        # VETO rather than an inactive gate -- see `_check_strategy_gate`.
        self._require_strategy_linkage = bool(require_strategy_linkage)
        # Live-only, like `require_strategy_linkage`: this governor sits on a
        # path where an approval can reach a broker. It changes how an
        # uninitialized equity baseline is treated (see `_check_daily_loss`).
        self._live_execution = bool(live_execution)
        # Real-account evaluation cycle (bundle §3): a callable
        # returning {"account_id": str, "is_real": bool} or None
        # when this governor has no account scope, and the halt
        # store it checks. Both default to None, which leaves the
        # feature inert: no scope, no halt check.
        self._evaluation_scope_resolver = evaluation_scope_resolver
        self._evaluation_halt_store = evaluation_halt_store
        # Governance strategy blocks (config/governance_blocks.json):
        # re-read when the file changes, so a block takes effect on
        # the next candidate without a restart.
        self._governance_blocks_path = (
            Path(governance_blocks_path)
            if governance_blocks_path is not None
            else GOVERNANCE_BLOCKS_PATH)
        self._governance_blocks: Dict[str, Dict[str, Any]] = {}
        self._governance_blocks_mtime: Optional[float] = None
        # A halt whose persistence failed: still veto, retry on
        # the next call.
        self._pending_evaluation_halt: Optional[Dict[str, Any]] = None
        # The challenge verdict for the candidate most recently gated, with the
        # candidate_id it belongs to. Carries no verdict across candidates, so a
        # `compute_volume()` reached without a preceding `veto_reason()` reads
        # None instead of sizing against the previous trade's headroom.
        self._challenge_verdict: Optional[Dict] = None
        # News/weekend trading windows (approved 2026-12-21): SHADOW
        # ONLY. The resolver(account_id, candidate) returns the
        # per-account settings/calendar inputs or None; the check
        # records would_block in the decision checks and NEVER adds
        # a veto reason. Live enforcement is a separate governance
        # decision after a shadow week. Both default to None, which
        # leaves the check inert and named inactive.
        self._trading_windows_shadow_resolver = (
            trading_windows_shadow_resolver)
        self._trading_windows_shadow_sink = trading_windows_shadow_sink

    # ------------------------------------------------------------------
    def veto_reason(self, candidate: TradeCandidate,
                    policy: Optional[RiskPolicy] = None,
                    spread_ratio_limit: Optional[float] = None,
                    *, account_id: Optional[str] = None) -> RiskDecision:
        """Evaluate and decide; always produces a written RiskDecision.

        `policy` (if given) is the *enforceable* user policy. Limits are
        the minimum of the user policy and the institutional defaults.
        `spread_ratio_limit` tightens the price-quality gate only (used for
        fast timeframes like M1/M5 where spread costs dominate).
        """
        limit = self._enforceable_limits(policy)
        checks: List[Dict] = []
        reasons: List[str] = []

        # Never judge on stale PnL: roll the daily ledger at the day boundary.
        self._state.roll_risk_day()

        # Governance strategy block (config/governance_blocks.json): a
        # strategy stopped by a recorded governance decision vetoes
        # before any numeric check, whatever its stage. The Dec 9
        # 2026 USDCAD v7 loss (-$1,055.56, ticket 62248004) happened
        # because no such record existed: the "block" was an
        # observation (184 candidates, 0 orders) plus a pending
        # decision, never encoded anywhere.
        checks.append(self._check_strategy_block(candidate, reasons))

        # Real-account evaluation cycle: an open halt refuses every
        # candidate before any other gate, and the halt survives the
        # daily reset above -- `roll_risk_day()` zeroes `daily_pnl`,
        # never a halt.
        checks.append(self._check_evaluation_halt(limit, reasons))
        if reasons:
            checks.append(self._check_trading_windows_shadow(
                candidate, account_id))
            return self._finish_decision(candidate, checks, reasons,
                                          account_id=account_id)

        # Feed-health precondition (build step 2): before the SL-distance
        # guard and before any check that trusts the feed -- a broken
        # feed refuses the decision, it never passes on an unmeasured
        # floor. The divergence guard sits next to it: both are
        # preconditions on the feed/signal, not risk limits.
        checks.append(self._check_feed_health(candidate, reasons))
        checks.append(self._check_venue_cloud_divergence(candidate, reasons))
        checks.append(self._check_stop_loss(candidate, limit, reasons))
        checks.append(self._check_sl_distance(candidate, reasons))
        checks.append(self._check_open_positions(limit, reasons))
        checks.append(self._check_one_position(policy, reasons))
        checks.append(self._check_daily_loss(limit, reasons))
        checks.append(self._check_drawdown(limit, reasons))
        checks.append(self._check_symbol_exposure(candidate, limit, reasons))
        checks.append(self._check_size(candidate, limit, reasons))
        checks.append(self._check_price_quality(candidate, reasons,
                                                spread_ratio_limit))
        checks.append(self._check_strategy_gate(candidate, reasons))
        checks.append(self._check_portfolio_allocation(candidate, reasons))
        # After the challenge check, not before: the 2% cap is a registered
        # challenge term, so whether it applies is decided by
        # `_check_challenge_policy` (which resolves whether the account is
        # managed) and the cap is evaluated on the verdict it leaves behind.
        checks.append(self._check_challenge_policy(candidate, reasons))
        checks.append(self._check_total_risk_cap(candidate, reasons))
        # Shadow measurement last: it reads the same candidate the
        # hard checks judged and records would_block; it cannot
        # change the outcome (see _check_trading_windows_shadow).
        checks.append(self._check_trading_windows_shadow(
            candidate, account_id))

        return self._finish_decision(candidate, checks, reasons,
                                      account_id=account_id)

    def _finish_decision(self, candidate: TradeCandidate,
                         checks: List[Dict], reasons: List[str],
                         account_id: Optional[str] = None) -> RiskDecision:
        """Build, record, and emit the decision `veto_reason` reached.

        Split out so the evaluation-halt short-circuit returns the same
        recorded decision shape as the full gate run.
        """
        approved = not reasons
        kind = RiskDecisionKind.APPROVED if approved else RiskDecisionKind.VETOED

        decision = RiskDecision(
            decision_id=str(uuid.uuid4()),
            candidate_id=candidate.candidate_id,
            kind=kind,
            reason="; ".join(reasons) if reasons else "all checks passed",
            checks=checks,
        )

        self._record(decision)
        if approved:
            bus.emit(Event(
                type=EventType.RISK_DECISION_MADE,
                source="risk.governor",
                payload={"decision": decision.as_dict(),
                         "candidate": candidate.as_dict()},
            ))
            log.info(f"Risk approved candidate {candidate.candidate_id[:8]} "
                     f"({candidate.symbol} {candidate.direction.value})")
        else:
            bus.emit(Event(
                type=EventType.RISK_VETO,
                source="risk.governor",
                payload={"decision": decision.as_dict(),
                         "candidate": candidate.as_dict()},
            ))
            self._state.record_veto(self._complete_veto_row(
                decision, candidate, checks, account_id))
            log.warning(f"Risk VETO candidate {candidate.candidate_id[:8]}: "
                        f"{decision.reason}")
        return decision

    def _account_id_for_veto(self) -> str:
        """The account a veto row attributes to, when no registry id was passed.

        The pipeline passes its registry account id explicitly; the local
        MT5 gate has no registry context, so the terminal login is the
        identity it can state. "" means "unattributed", never a guess.
        """
        try:
            login = int(getattr(self._state.account, "login", 0) or 0)
        except (TypeError, ValueError):
            login = 0
        return str(login) if login > 0 else ""

    def _complete_veto_row(self, decision: RiskDecision,
                           candidate: TradeCandidate,
                           checks: List[Dict],
                           account_id: Optional[str]) -> Dict[str, Any]:
        """The governor veto row: decision + strategy link + guard values.

        The failed checks' `detail` dicts ARE the guard values at decision
        time (spread vs limit, SL distance vs floor, exposure current /
        proposed / max, open vs max positions, daily PnL vs limit,
        drawdown) -- recorded as they were, not re-derived later.
        """
        guard = guard_values_from_checks(checks)
        guard["candidate"] = {
            "entry": candidate.entry,
            "stop_loss": candidate.stop_loss,
            "size": candidate.size,
            "direction": candidate.direction.value,
        }
        return {
            **decision.as_dict(),
            "symbol": candidate.symbol,
            "strategy_id": str(candidate.strategy_id or "") or None,
            "strategy_stage": str(getattr(candidate, "strategy_stage", "") or "") or None,
            "thesis_id": str(candidate.thesis_id or "") or None,
            "proposed_size": candidate.size,
            "reason_code": primary_reason_code(checks),
            "guard_values": guard,
            "account_id": account_id or self._account_id_for_veto(),
        }

    def record_refusal(self, candidate: Optional[TradeCandidate] = None, *,
                       reason: str, reason_code: Any,
                       decision_id: Optional[str] = None,
                       account_id: Optional[str] = None,
                       guard_values: Optional[Dict[str, Any]] = None,
                       kind: str = "refused",
                       symbol: Optional[str] = None) -> Dict[str, Any]:
        """Write one complete refusal row for a post-governor refusal.

        Thin delegate over `risk.veto_record.record_refusal` with this
        governor's state and account fallback. Used by the pipeline and
        the executor for refusals the governor itself never saw.
        """
        return record_refusal(
            self._state, candidate, kind=kind, reason=reason,
            reason_code=reason_code, decision_id=decision_id,
            account_id=account_id or self._account_id_for_veto(),
            symbol=symbol, guard_values=guard_values,
        )

    # -- Enforcement ------------------------------------------------
    def _enforceable_limits(self, policy: Optional[RiskPolicy]) -> Dict[str, float]:
        """Merge user policy with institutional defaults; never loosens."""
        p = policy or self._DEFAULT
        return {
            "max_risk_per_trade": min(p.max_risk_per_trade,
                                      self._DEFAULT.max_risk_per_trade),
            "max_daily_loss": min(p.max_daily_loss, self._DEFAULT.max_daily_loss),
            "max_drawdown": min(p.max_drawdown, self._DEFAULT.max_drawdown),
            "max_open_positions": min(p.max_open_positions,
                                      self._DEFAULT.max_open_positions),
            "max_leverage": min(p.max_leverage, self._DEFAULT.max_leverage),
            "require_stop_loss": p.require_stop_loss,
        }

    # -- Individual checks ---------------------------------------------
    def _check_feed_health(self, candidate: TradeCandidate,
                           reasons: List[str]) -> Dict:
        """Feed-health precondition (integration-design build step 2).

        Runs FIRST in `veto_reason`, before the SL-distance guard and
        before any check that trusts the feed. A broken feed must refuse
        the decision, never pass it on an unmeasured floor: on Dec 5 the
        spread read 0.0 in every veto check, so the SL-distance guard's
        floor was 0 and the guard "passed" without measuring anything
        (68/106 checks on Dec 6). The guard's own fail-open arithmetic is
        deliberately untouched -- this check is what refuses instead.

        What is verified, in order:
          * a market state exists for the symbol at all;
          * the spread is present (spread > 0 -- the Dec 5 shape);
          * the spread is sane (spread / last_price below the
            institutional price-quality bound MAX_SPREAD_RATIO);
          * the tick economics are measurable (the publisher's
            `unmeasurable_reason` marker, or tick_size/tick_value > 0 on
            a live quote);
          * the quote is fresh (age since the plane last published it is
            within the plane's quote-freshness rule,
            DEFAULT_STALE_QUOTE_SECONDS).

        The last two sub-checks are LIVE-ONLY: they key on
        `MarketState.published_at`, the wall-clock stamp
        `MarketPlane.publish_quote` writes. A quote that never passed
        through the plane (backtest / paper / test fixture, published_at
        == 0.0) is a simulated feed -- wall-clock freshness and terminal
        contract facts do not apply to it, and the check skips those two
        sub-checks rather than vetoing every simulated decision. The
        spread sub-checks apply to every quote: a zero spread means no
        measurable market in any path. `last_tick_time` is deliberately
        NOT used for freshness: it is the venue's clock (MT5 server-local,
        UTC+1 on FTTrading), so a wall-clock age computed from it reads
        ~0 for every live tick and only fires after a stall longer than
        the server offset.
        """
        mk = self._state.get_market(candidate.symbol)
        detail: Dict[str, Any] = {"spread": mk.spread if mk else None,
                                   "last_price": mk.last_price if mk else None,
                                   "ratio": None,
                                   "limit": MAX_SPREAD_RATIO,
                                   "tick_size": mk.tick_size if mk else None,
                                   "tick_value": mk.tick_value if mk else None,
                                   "unmeasurable_reason": (getattr(
                                       mk, "unmeasurable_reason", None)
                                       if mk else None),
                                   "published_at": (float(getattr(
                                       mk, "published_at", 0.0) or 0.0)
                                       if mk else None),
                                   "quote_age_seconds": None,
                                   "cause": None}
        if mk is None:
            reasons.append(f"no market data for {candidate.symbol}")
            detail["cause"] = "no_market_data"
            return {"name": "feed_health", "passed": False, "detail": detail}

        ok = True
        if mk.spread <= 0:
            # The Dec 5 shape: spread unreadable, so no guard downstream
            # may be evaluated on this quote -- refuse before the
            # SL-distance guard sees a zero floor.
            reasons.append(f"spread unreadable for {candidate.symbol}")
            detail["cause"] = "spread_unreadable"
            ok = False
        elif mk.last_price > 0:
            ratio = mk.spread / mk.last_price
            detail["ratio"] = ratio
            if ratio >= MAX_SPREAD_RATIO:
                reasons.append(
                    f"spread exceeds sane bound for {candidate.symbol} "
                    f"(ratio {ratio:.4f} >= {MAX_SPREAD_RATIO})")
                if detail["cause"] is None:
                    detail["cause"] = "spread_exceeds_sane_bound"
                ok = False

        if mk.unmeasurable_reason is not None:
            reasons.append(
                f"tick economics unmeasurable for {candidate.symbol} "
                f"({mk.unmeasurable_reason})")
            if detail["cause"] is None:
                detail["cause"] = "tick_economics_unmeasurable"
            ok = False

        published_at = float(getattr(mk, "published_at", 0.0) or 0.0)
        if published_at > 0:
            # Live quote (plane-published): terminal contract facts and
            # wall-clock freshness apply. A synthetic quote (published_at
            # == 0.0) carries neither -- see the docstring. The marker
            # above already named the cause when the publisher set it, so
            # the numeric check only fires without the marker.
            if (mk.unmeasurable_reason is None
                    and (mk.tick_size <= 0 or mk.tick_value <= 0)):
                reasons.append(
                    f"tick economics unmeasurable for {candidate.symbol}")
                if detail["cause"] is None:
                    detail["cause"] = "tick_economics_unmeasurable"
                ok = False
            age = time.time() - published_at
            detail["quote_age_seconds"] = age
            if age > DEFAULT_STALE_QUOTE_SECONDS:
                reasons.append(
                    f"quote stale for {candidate.symbol} "
                    f"(age {age:.0f}s > {DEFAULT_STALE_QUOTE_SECONDS:.0f}s)")
                if detail["cause"] is None:
                    detail["cause"] = "quote_stale"
                ok = False

        return {"name": "feed_health", "passed": ok, "detail": detail}

    def _check_venue_cloud_divergence(self, candidate: TradeCandidate,
                                      reasons: List[str]) -> Dict:
        """Venue-vs-cloud divergence guard (integration-design build step 2).

        The signal is computed on cloud candles (Twelve Data via the
        plane) but the order fills at the venue's live tick: a MARKET
        order fills at ask (LONG) / bid (SHORT), never at the candidate's
        entry. When the venue price has moved away from the cloud-derived
        setup price, the fill happens at a price the setup never priced
        -- on Dec 5 the venue sat +3.65% above Twelve Data (venue day
        -2.61% vs Twelve Data -5.32%). Refuse when the gap exceeds
        VENUE_CLOUD_DIVERGENCE_LIMIT.

        The cloud reference is `candidate.entry`: the mean of the thesis
        entry zone, built from the cloud candle window
        (`CandidateBoard.add_candidate`). The venue reference is the
        direction-aware executable price (ask for LONG, bid for SHORT),
        falling back to `last_price` when the book side is unusable.

        LIVE-ONLY: the guard runs only on a plane-published quote
        (`published_at` > 0), where the venue tick and the cloud bars are
        genuinely different series. On a synthetic quote the "venue"
        price IS the bar close (backtest / paper publish the close as
        bid/ask), so the gap would measure how far the entry zone sits
        from the close -- entry-zone distance, not venue/cloud
        divergence -- and the guard skips. When either price is
        unmeasurable the guard passes with a note: the feed-health check
        is the one that vetoes on missing data, like `_check_sl_distance`
        and `_check_price_quality` already do.
        """
        mk = self._state.get_market(candidate.symbol)
        limit = _divergence_limit()
        detail: Dict[str, Any] = {"venue_price": None, "cloud_price": None,
                                   "gap": None, "gap_pct": None,
                                   "limit": limit, "direction": None,
                                   "reason_code": None}
        if mk is None or float(getattr(mk, "published_at", 0.0) or 0.0) <= 0:
            return {"name": "venue_cloud_divergence", "passed": True,
                    "detail": detail}
        cloud_price = float(getattr(candidate, "entry", 0.0) or 0.0)
        detail["cloud_price"] = cloud_price if cloud_price > 0 else None
        direction = getattr(candidate, "direction", None)
        detail["direction"] = (direction.value
                               if direction is not None else None)
        venue_price = 0.0
        if direction == TradeDirection.LONG and mk.ask > 0:
            venue_price = mk.ask
        elif direction == TradeDirection.SHORT and mk.bid > 0:
            venue_price = mk.bid
        elif mk.last_price > 0:
            venue_price = mk.last_price
        detail["venue_price"] = venue_price if venue_price > 0 else None
        if venue_price <= 0 or cloud_price <= 0:
            return {"name": "venue_cloud_divergence", "passed": True,
                    "detail": detail}
        gap = abs(venue_price - cloud_price) / cloud_price
        detail["gap"] = gap
        detail["gap_pct"] = gap * 100.0
        ok = gap <= limit
        if not ok:
            reasons.append(
                f"venue/cloud divergence {gap:.2%} exceeds "
                f"{limit:.0%} limit for {candidate.symbol} "
                f"(venue {venue_price}, cloud entry {cloud_price})")
            detail["reason_code"] = "venue_cloud_divergence"
        return {"name": "venue_cloud_divergence", "passed": ok,
                "detail": detail}

    def _check_stop_loss(self, candidate: TradeCandidate,
                         limit: Dict, reasons: List[str]) -> Dict:
        ok = candidate.stop_loss > 0
        if not ok and limit["require_stop_loss"]:
            reasons.append("no stop loss")
        return {"name": "stop_loss", "passed": ok,
                "detail": {"sl": candidate.stop_loss}}
    def _check_sl_distance(self, candidate: TradeCandidate,
                           reasons: List[str]) -> Dict:
        """Minimum stop-loss distance guard (SL-distance bundle, 2026-11-24).

        The sweep pattern sets SL = zone edge ∓ 0.5×FVG size, so a
        razor-thin FVG yields an SL at the entry itself (trip #16: distance
        ~0.05, closed at breakeven -0.37). The floor is
        max(spread_mult × spread, tick_floor × tick_size) from the live
        market state. When neither term is measurable the check passes:
        fail-open, like _check_price_quality — the market data itself is
        absent, and live markets always carry both fields when the feed
        is up.
        """
        sl_distance = abs(candidate.entry - candidate.stop_loss)
        mk = self._state.get_market(candidate.symbol)
        spread_mult, tick_floor = _sl_guard_params()
        floor = 0.0
        if mk is not None:
            if mk.spread > 0:
                floor = max(floor, spread_mult * mk.spread)
            if mk.tick_size > 0:
                floor = max(floor, tick_floor * mk.tick_size)
        ok = True
        if floor > 0 and sl_distance < floor:
            reasons.append("sl distance below floor")
            ok = False
        return {"name": "sl_distance", "passed": ok,
                "detail": {"sl_distance": sl_distance, "floor": floor,
                           "spread": mk.spread if mk else None,
                           "tick_size": mk.tick_size if mk else None,
                           "unmeasurable_reason": (
                               getattr(mk, "unmeasurable_reason", None)
                               if mk else None)}}

    def _check_open_positions(self, limit: Dict, reasons: List[str]) -> Dict:
        """Position-cap check, counted in fractional slots (step 9).

        A position halved after TP2 counts 0.5 slots, so it frees
        capacity while the operational cap -- 5 slots by default,
        the same number as the old position count -- still bounds
        the total. The cap is a slot budget, not a position count:
        five halved positions (2.5 slots) still leave room for two
        full new positions. The reason keeps the "too many open
        positions" wording the existing tests assert.
        """
        positions = self._state.open_positions()
        used = total_slots(positions)
        max_slots = float(limit["max_open_positions"])
        ok = used < max_slots
        detail: Dict[str, Any] = {
            "open": len(positions),
            "slots_used": used,
            "max": limit["max_open_positions"],
            "slot_weights": slot_breakdown(positions),
        }
        if not ok:
            reasons.append(
                f"too many open positions ({len(positions)} positions, "
                f"{used:g} slots used; max {max_slots:g} slots)")
        return {"name": "position_count", "passed": ok,
                "detail": detail}

    def _check_one_position(self, policy: Optional[RiskPolicy],
                            reasons: List[str]) -> Dict:
        """One-open-position rule.

        When the account's effective policy carries
        `one_position_only`, at most one position may be open: a
        candidate arriving while one is held is refused, and a
        flat account passes. The check is inactive (passed) for
        every account whose policy leaves the flag off, so
        existing accounts keep their `max_open_positions`
        behaviour untouched.

        Fail-closed on unverified state: the position list is
        only as good as the last venue mirror. An account that
        was never synced from the venue (`login == 0`) has no
        trustworthy list -- an empty list there proves nothing
        -- so the candidate is refused rather than read as
        flat. On the live path this cannot fire spuriously: the
        engine syncs the account and reconciles positions at
        the top of every cycle before any candidate is
        evaluated, and the executor records every fill into
        the state immediately.
        """
        effective = policy or self._DEFAULT
        if not bool(getattr(effective, "one_position_only", False)):
            return {"name": "one_position", "passed": True,
                    "detail": {"active": False}}
        if int(getattr(self._state.account, "login", 0) or 0) <= 0:
            reasons.append(
                "one-position state unverified: account has never been "
                "synced from the venue")
            return {"name": "one_position", "passed": False,
                    "detail": {"active": True, "open": None,
                               "reason": "state_unverified"}}
        open_pos = self._state.open_positions()
        if open_pos:
            reasons.append(
                f"one open position already held ({len(open_pos)} open; "
                "one-position rule)")
            return {"name": "one_position", "passed": False,
                    "detail": {"active": True, "open": len(open_pos),
                               "positions": [p.position_id for p in open_pos],
                               "reason": "position_open"}}
        return {"name": "one_position", "passed": True,
                "detail": {"active": True, "open": 0}}

    def _check_one_position(self, policy: Optional[RiskPolicy],
                            reasons: List[str]) -> Dict:
        """One-open-position rule.

        When the account's effective policy carries
        `one_position_only`, at most one position may be open: a
        candidate arriving while one is held is refused, and a
        flat account passes. The check is inactive (passed) for
        every account whose policy leaves the flag off, so
        existing accounts keep their `max_open_positions`
        behaviour untouched.

        Fail-closed on unverified state: the position list is
        only as good as the last venue mirror. An account that
        was never synced from the venue (`login == 0`) has no
        trustworthy list -- an empty list there proves nothing
        -- so the candidate is refused rather than read as
        flat. On the live path this cannot fire spuriously: the
        engine syncs the account and reconciles positions at
        the top of every cycle before any candidate is
        evaluated, and the executor records every fill into
        the state immediately.
        """
        effective = policy or self._DEFAULT
        if not bool(getattr(effective, "one_position_only", False)):
            return {"name": "one_position", "passed": True,
                    "detail": {"active": False}}
        if int(getattr(self._state.account, "login", 0) or 0) <= 0:
            reasons.append(
                "one-position state unverified: account has never been "
                "synced from the venue")
            return {"name": "one_position", "passed": False,
                    "detail": {"active": True, "open": None,
                               "reason": "state_unverified"}}
        open_pos = self._state.open_positions()
        if open_pos:
            reasons.append(
                f"one open position already held ({len(open_pos)} open; "
                "one-position rule)")
            return {"name": "one_position", "passed": False,
                    "detail": {"active": True, "open": len(open_pos),
                               "positions": [p.position_id for p in open_pos],
                               "reason": "position_open"}}
        return {"name": "one_position", "passed": True,
                "detail": {"active": True, "open": 0}}

    def _check_daily_loss(self, limit: Dict, reasons: List[str]) -> Dict:
        rs = self._state.risk
        if rs.peak_equity <= 0:
            # No equity has ever been mirrored, so `peak_equity * ratio` is 0
            # and `daily_pnl > -0` is false for a flat account. The old check
            # therefore vetoed every candidate with "daily loss limit
            # reached", which is a false statement about the account: no loss
            # was taken. The honest answer is "unverified".
            #
            # Paper and backtest desks may proceed: their fills cannot reach a
            # broker, and refusing there only hides every setup behind a
            # missing baseline. A live gate must refuse, because it cannot
            # prove the limit is intact and the next fill is real.
            detail = {"daily_pnl": rs.daily_pnl, "limit": None,
                      "status": "uninitialized"}
            if self._live_execution:
                reasons.append(
                    "daily loss limit unverified: account equity is "
                    "uninitialized")
                return {"name": "daily_loss", "passed": False,
                        "detail": detail}
            return {"name": "daily_loss", "passed": True, "detail": detail}
        limit_abs = rs.peak_equity * limit["max_daily_loss"]
        ok = rs.daily_pnl > -limit_abs
        if not ok:
            reasons.append("daily loss limit reached")
        return {"name": "daily_loss", "passed": ok,
                "detail": {"daily_pnl": rs.daily_pnl, "limit": limit_abs}}

    def _check_drawdown(self, limit: Dict, reasons: List[str]) -> Dict:
        rs = self._state.risk
        if rs.peak_equity <= 0:
            return {"name": "drawdown", "passed": True, "detail": {"dd": 0.0}}
        account = getattr(self._state, "account", None)
        equity = float(getattr(account, "equity", 0.0) or 0.0) if account else 0.0
        # True trailing drawdown from the equity peak -- the same measure
        # the real-account evaluation halt uses (`trailing_drawdown_pct`):
        # the peak-to-current retreat, not the day's PnL. The former
        # formula `|daily_pnl| / peak` is a same-day 10% cap: an account
        # losing 1% a day for ten days never trips it, while a 10%
        # trailing retreat is the policy's actual limit (November
        # evaluation §3). `account.equity` is the live mirrored equity:
        # the engine syncs the account at the top of every cycle
        # (`LiveEngine.cycle` -> `sync_account`), and `set_account`
        # maintains `peak_equity` as its running peak.
        dd = trailing_drawdown_pct(rs.peak_equity, equity)
        if dd is None:
            # Unmeasurable drawdown is not a zero one (the peak was
            # guarded above, so this is unreachable in practice): pass,
            # as the halt does when it cannot measure.
            return {"name": "drawdown", "passed": True, "detail": {"dd": 0.0}}
        # §70: the configured max_drawdown is the effective cap (10%).
        # The former *0.8 action margin made the real cap 8%; removing it is a
        # deliberate loosening, not a safety improvement.
        # Float noise: 1 - 90000/100000 is 0.09999999999999998, a hair
        # below the 10% cap. A retreat at the cap to within 1e-9 is at
        # it -- the same epsilon `_maybe_open_trailing_drawdown_halt`
        # uses, so the gate and the halt agree at the boundary.
        ok = dd + 1e-9 < limit["max_drawdown"]
        if not ok:
            reasons.append(f"drawdown too high ({dd:.2%})")
        return {"name": "drawdown", "passed": ok, "detail": {"dd": dd}}

    def _evaluation_scope(self) -> Optional[Dict[str, Any]]:
        """The account scope this governor gates, if it has one.

        The resolver is a callable the wiring supplies (the desk binds it to
        its account; the adapter binds it lazily to the live terminal). A
        resolver that raises is treated as no scope: the desk resolves
        `is_real` once at start from the stored live-authorization record,
        so the live path never depends on a per-candidate resolver.
        """
        resolver = self._evaluation_scope_resolver
        if resolver is None:
            return None
        try:
            scope = resolver()
        except Exception as exc:  # noqa: BLE001 - a broken resolver is no scope
            log.warning("evaluation scope resolver failed: %s", exc)
            return None
        if not isinstance(scope, dict):
            return None
        return scope

    def _check_evaluation_halt(self, limit: Dict, reasons: List[str]) -> Dict:
        """Real-account evaluation halt: refuse every candidate while open.

        Runs before every other gate. A halt survives the midnight-UTC daily
        reset because it lives in the halt table, not in `daily_pnl` -- the
        reset zeroes the day's PnL and never touches a halt. When the scope
        is not a real account (or there is no scope), this check is inert
        and competition accounts are untouched.
        """
        scope = self._evaluation_scope()
        if scope is None or not scope.get("is_real"):
            return {"name": "evaluation_halt", "passed": True,
                    "detail": {"active": False}}
        account_id = str(scope.get("account_id") or "")
        if not account_id:
            return {"name": "evaluation_halt", "passed": True,
                    "detail": {"active": False}}
        store = self._evaluation_halt_store
        if store is None:
            return {"name": "evaluation_halt", "passed": True,
                    "detail": {"active": False}}
        if self._pending_evaluation_halt is not None:
            # A halt whose persistence failed earlier: retry recording it;
            # veto either way -- an unrecorded halt is still a halt.
            pending = self._pending_evaluation_halt
            try:
                recorded = store.open_halt(
                    account_id, trigger=str(pending.get("trigger") or ""),
                    daily_pnl=pending.get("daily_pnl_at_halt"),
                    peak_equity=pending.get("peak_equity_at_halt"),
                    current_equity=pending.get("current_equity_at_halt"),
                    drawdown_pct=pending.get("drawdown_pct_at_halt"),
                    evidence=self._halt_evidence_snapshot())
                self._pending_evaluation_halt = None
                return self._halt_veto(recorded, reasons)
            except Exception as exc:  # noqa: BLE001 - keep vetoing, retry later
                log.warning("evaluation halt still unrecorded: %s", exc)
                return self._halt_veto(pending, reasons, pending=True)
        try:
            open_halt = store.get_open_halt(account_id)
        except Exception as exc:  # noqa: BLE001 - a halt we cannot read is a halt
            log.warning("evaluation halt status unavailable: %s", exc)
            reasons.append("evaluation halt status unavailable: account "
                           "halted pending evaluation (fail closed)")
            return {"name": "evaluation_halt", "passed": False,
                    "detail": {"active": True, "error": str(exc)}}
        if open_halt is not None:
            return self._halt_veto(open_halt, reasons)
        halt = self._maybe_open_trailing_drawdown_halt(account_id, limit)
        if halt is not None:
            return self._halt_veto(halt, reasons)
        return {"name": "evaluation_halt", "passed": True,
                "detail": {"active": False}}

    @staticmethod
    def _halt_veto(halt: Dict[str, Any], reasons: List[str],
                   pending: bool = False) -> Dict:
        reasons.append(
            f"account halted pending evaluation "
            f"(halt {halt.get('halt_id')}, trigger {halt.get('trigger')})")
        return {"name": "evaluation_halt", "passed": False,
                "detail": {"active": True, "halt_id": halt.get("halt_id"),
                           "trigger": halt.get("trigger"),
                           "pending": pending}}

    def _halt_evidence_snapshot(self) -> List[Dict[str, Any]]:
        """Reconciliation + state-health evidence for a halt being opened.

        Never raises: a snapshot that cannot be built is an empty list,
        and the brief falls back to naming the limit honestly.
        """
        try:
            from risk.evaluation import snapshot_halt_evidence

            return snapshot_halt_evidence(self._state)
        except Exception as exc:  # noqa: BLE001 - evidence is not the gate
            log.warning("halt evidence snapshot unavailable: %s", exc)
            return []

    def _maybe_open_trailing_drawdown_halt(self, account_id: str,
                                           limit: Dict) -> Optional[Dict]:
        """Open a halt when the true trailing drawdown breaches the cap.

        Trailing drawdown is `1 - equity / peak` -- the equity peak the
        state has tracked, not the day's PnL. That is the governor's
        `_check_drawdown` mistake NOT repeated: `|daily_pnl| / peak` is a
        same-day cap, and a real account losing 1% a day for ten days would
        never trip it. This fires at 10% from the peak even when the day's
        loss is small, and does not fire on a daily loss below the trailing
        threshold. Real accounts only: the caller already checked the scope.
        """
        rs = self._state.risk
        peak = float(getattr(rs, "peak_equity", 0.0) or 0.0)
        account = getattr(self._state, "account", None)
        equity = float(getattr(account, "equity", 0.0) or 0.0) if account else 0.0
        drawdown = trailing_drawdown_pct(peak, equity)
        if drawdown is None:
            return None
        # Float noise: 1 - 90000/100000 is 0.09999999999999998, a
        # hair below the 10% cap. A retreat that is at the cap to
        # within 1e-9 is at it.
        if drawdown + 1e-9 < float(limit["max_drawdown"]):
            return None
        try:
            open_positions = self._state.open_positions()
        except Exception:  # noqa: BLE001 - positions are evidence, not the gate
            open_positions = []
        symbols = sorted({
            str(p.get("symbol") if isinstance(p, dict)
                else getattr(p, "symbol", "") or "")
            for p in open_positions} - {""})
        store = self._evaluation_halt_store
        try:
            return store.open_halt(
                account_id, trigger="trailing_drawdown",
                daily_pnl=float(getattr(rs, "daily_pnl", 0.0) or 0.0),
                peak_equity=peak, current_equity=equity,
                drawdown_pct=drawdown,
                open_positions=len(open_positions), open_symbols=symbols,
                evidence=self._halt_evidence_snapshot())
        except Exception as exc:  # noqa: BLE001 - persist later, veto now
            log.warning("evaluation halt could not be recorded: %s", exc)
            self._pending_evaluation_halt = {
                "halt_id": "pending",
                "trigger": "trailing_drawdown",
                "account_id": account_id,
                "daily_pnl_at_halt": float(getattr(rs, "daily_pnl", 0.0) or 0.0),
                "peak_equity_at_halt": peak,
                "current_equity_at_halt": equity,
                "drawdown_pct_at_halt": drawdown,
            }
            return self._pending_evaluation_halt

    def _check_symbol_exposure(self, candidate: TradeCandidate,
                               limit: Dict, reasons: List[str]) -> Dict:
        rs = self._state.risk
        current = rs.exposure_by_symbol.get(candidate.symbol, 0.0)
        max_exposure = limit["max_leverage"] * 0.5
        # The cap binds the size the trade was SIZED at, not the size
        # it will be sent at. The pipeline halves the computed volume
        # for a single-source candidate (see `_resolve_position_size`),
        # but the risk the sizing budget approved was the full computed
        # volume. Judging the halved size let a 7.73-lot candidate
        # through a 5.0-lot cap as 3.87 lots (Dec 9 2026, USDCAD v7,
        # -$1,055.56). `pre_discount_size` is recorded by the pipeline;
        # paths that never size through it carry no such attribute and
        # fall back to the candidate size, exactly as before.
        proposed = getattr(candidate, "pre_discount_size", None)
        if proposed is None:
            proposed = candidate.size
        proposed = float(proposed or 0.0)
        ok = current + proposed <= max_exposure
        if not ok:
            reasons.append("symbol exposure limit exceeded")
        return {"name": "symbol_exposure", "passed": ok,
                "detail": {"current": current, "proposed": proposed,
                           "proposed_post_discount": candidate.size,
                           "max": max_exposure}}

    def _check_size(self, candidate: TradeCandidate,
                    limit: Dict, reasons: List[str]) -> Dict:
        sane_max = self._max_sane_size(limit, candidate.symbol)
        ok = candidate.size > 0 and candidate.size <= sane_max
        if not ok:
            reasons.append("position size out of bounds")
        return {"name": "size", "passed": ok,
                "detail": {"size": candidate.size, "max": sane_max}}

    def _check_price_quality(self, candidate: TradeCandidate,
                             reasons: List[str],
                             spread_ratio_limit: Optional[float] = None) -> Dict:
        mk = self._state.get_market(candidate.symbol)
        if mk is None or mk.spread <= 0:
            return {"name": "price_quality", "passed": True,
                    "detail": {"spread": mk.spread if mk else None}}
        spread_ratio = mk.spread / mk.last_price if mk.last_price else 0
        limit = spread_ratio_limit if spread_ratio_limit is not None else MAX_SPREAD_RATIO
        ok = spread_ratio < limit
        if not ok:
            reasons.append("spread too wide for execution")
        return {"name": "price_quality", "passed": ok,
                "detail": {"spread": mk.spread, "ratio": spread_ratio,
                           "limit": limit}}

    def _governance_block_for(self, strategy_id: str) -> Optional[Dict[str, Any]]:
        """Active governance block for a strategy, or None.

        The blocks file is re-read when it changes, so a governance
        decision takes effect on the next candidate without a restart.
        A missing file means no blocks. A block whose `expires_at` has
        passed is inactive; one with a malformed expiry stays in force
        (fail closed -- a block must lapse by a readable decision,
        never by a typo).
        """
        if not strategy_id:
            return None
        path = self._governance_blocks_path
        try:
            mtime = path.stat().st_mtime
        except OSError:
            self._governance_blocks = {}
            self._governance_blocks_mtime = None
            return None
        if self._governance_blocks_mtime != mtime:
            self._governance_blocks = _load_governance_blocks(path)
            self._governance_blocks_mtime = mtime
        entry = self._governance_blocks.get(strategy_id)
        if entry is None:
            return None
        expires_at = entry.get("expires_at")
        if expires_at is None or str(expires_at).strip() == "":
            return entry
        try:
            expiry = _block_expiry_ts(expires_at)
        except ValueError:
            log.error(f"Governance block for {strategy_id} has an "
                      f"unparsable expires_at {expires_at!r}; keeping it "
                      "in force")
            return entry
        if expiry is not None and time.time() >= expiry:
            return None
        return entry

    def _check_strategy_block(self, candidate: TradeCandidate,
                              reasons: List[str]) -> Dict:
        """Governance blocklist gate (config/governance_blocks.json).

        Runs FIRST in `veto_reason`, before any numeric check: a
        strategy stopped by a recorded governance decision vetoes
        whatever its stage, whatever its stop distance, whatever its
        size. The Dec 9 2026 USDCAD v7 loss (-$1,055.56, ticket
        62248004) happened because no such record existed -- the
        "block" was an observation (184 candidates, 0 orders) plus a
        pending decision, never encoded anywhere -- so the governor's
        numeric checks were the only gate and the wide-stop candidate
        passed them all.
        """
        sid = str(getattr(candidate, "strategy_id", "") or "")
        entry = self._governance_block_for(sid) if sid else None
        if entry is None:
            return {"name": "strategy_blocked", "passed": True,
                    "detail": {"active": False,
                               "strategy_id": sid or None}}
        reasons.append(
            f"strategy {sid} blocked by governance decision "
            f"({entry.get('blocked_by', 'governance')}, "
            f"{entry.get('blocked_at', 'unknown')})")
        return {"name": "strategy_blocked", "passed": False, "active": True,
                "detail": {"strategy_id": sid,
                           "blocked_by": entry.get("blocked_by"),
                           "blocked_at": entry.get("blocked_at"),
                           "reason": entry.get("reason"),
                           "expires_at": entry.get("expires_at")}}

    def _check_strategy_gate(self, candidate: TradeCandidate,
                             reasons: List[str]) -> Dict:
        """M8.3: gate live usage by the strategy's promotion stage.

        Only candidates that resolve a strategy prior (strategy_id set) are
        affected by default. The *authoritative* stage comes from the injected
        registry resolver when available (current truth), else from the stage
        recorded at decision time. A strategy below the floor (or
        quarantined/unknown) vetoes the candidate so un-validated research never
        reaches orders.

        `require_strategy_linkage` closes the hole that default leaves open.
        A candidate only carries a `strategy_id` when the pipeline resolved a
        live-stage prior for it, and `TradingLoop._resolve_prior` returns None
        for every asset/regime/session without one. So on a registry with no
        `paper`/`production` entries, *every* candidate arrives unlinked, this
        gate reports itself inactive, and un-tested generic candidates reach
        `order_send` with the strategy gate never having run. On a challenge
        account that is the difference between "trading what was tested" and
        "trading whatever the loop happened to emit", so the gate in front of
        real venue orders refuses an unlinked candidate instead of standing
        aside. The paper desk keeps the permissive default: its whole purpose
        is to observe un-linked candidates.
        """
        if getattr(candidate, "strategy_id", None) is None:
            if self._require_strategy_linkage:
                reasons.append(
                    "candidate carries no strategy linkage; live orders require "
                    "a promotion-cleared strategy, and this candidate resolved no "
                    "live-stage prior")
                return {"name": "strategy_gate", "passed": False, "active": True,
                        "detail": {"strategy_id": None, "stage": None,
                                   "floor": self._PROMOTION_FLOOR,
                                   "reason": "linkage_required"}}
            return {"name": "strategy_gate", "passed": True,
                    "detail": {"active": False, "strategy_id": None}}
        stage = None
        try:
            if self._stage_resolver is not None:
                stage = self._stage_resolver(candidate)
            if stage is None:
                stage = getattr(candidate, "strategy_stage", None)
        except Exception:  # noqa: BLE001
            stage = getattr(candidate, "strategy_stage", None)
        stage = (stage or "").lower()
        order = self._stage_order()
        floor = self._PROMOTION_FLOOR
        ok = stage in ("paper", "production") and \
            (order.get(stage, -1) >= order.get(floor, 0))
        if not ok:
            reasons.append(
                f"strategy not promotion-cleared "
                f"(stage={stage or 'none'}, floor={floor})")
        return {"name": "strategy_gate", "passed": ok, "active": True,
                "detail": {"strategy_id": candidate.strategy_id,
                           "stage": stage, "floor": floor}}

    @staticmethod
    def _stage_order() -> Dict[str, int]:
        return {
            "research": 0, "candidate": 1, "validated": 2,
            "paper": 3, "production": 4, "quarantined": -1,
        }

    def _check_portfolio_allocation(self, candidate: TradeCandidate,
                                    reasons: List[str]) -> Dict:
        """Capital Allocation gate (phase A portfolio intelligence).

        Institutional law: a strategy with no *explicit* cap is governed by
        the institutional default ceiling and is never blocked here. Once the
        operator assigns an explicit allocation cap to a strategy, this check
        becomes a hard gate: a candidate whose strategy has consumed its
        capital budget is rejected regardless of signal quality.
        """
        from portfolio.investment import (
            INSTITUTIONAL_STRATEGY_CAP,
            allocation_board,
            allocation_gate,
        )
        sid = getattr(candidate, "strategy_id", None)
        if not sid:
            return {"name": "portfolio_allocation", "passed": True,
                    "detail": {"active": False, "strategy_id": None}}
        if not allocation_board.has_cap(str(sid)):
            return {"name": "portfolio_allocation", "passed": True,
                    "active": False,
                    "detail": {"strategy_id": str(sid),
                               "cap_fraction": INSTITUTIONAL_STRATEGY_CAP,
                               "note": "institutional default"}}
        decision = allocation_gate.decide_candidate(candidate)
        if not decision.ok:
            reasons.append(
                f"strategy {decision.strategy_id} capital budget consumed "
                f"({decision.used_fraction:.2%} of {decision.cap_fraction:.2%})")
        return {"name": "portfolio_allocation", "passed": decision.ok,
                "active": True,
                "detail": decision.as_dict()}

    def _check_total_risk_cap(self, candidate: TradeCandidate,
                              reasons: List[str]) -> Dict:
        """The 2% book-wide cap, summed across symbols with no netting.

        A cap on the *book*, not on one trade, so it answers a different
        question from `_check_size`: not "is this position too big" but "is
        there room left at all". A candidate that fits the per-trade limit can
        still be the one that breaks the account's total exposure.

        Scoped to a MANAGED account, because 2% is a registered challenge term
        and not a system-wide risk limit. An account with no challenge policy has
        no such term, and inventing one here would change the default behaviour
        of every unmanaged and demo account in the system. Those keep their
        existing limits, including `require_stop_loss`, which is the field that
        governs stopless positions outside a challenge.

        Unmeasurable risk is a refusal, not a pass. If a held position has no
        stop, or its market state lacks tick economics, the book total cannot
        be computed, and reporting a total from the positions that happened to
        be computable would understate the exposure by exactly the part that is
        unknown -- which is the part most likely to be large.
        """
        inactive = {"name": "total_risk_cap", "passed": True,
                    "detail": {"active": False,
                               "note": "no challenge policy governs this account"}}
        try:
            from challenge.live import is_managed
        except Exception:  # noqa: BLE001
            return inactive
        # Keyed on `is_managed` rather than on a verdict having been computed.
        # The cap is a term attached to the account, so it stays active for a
        # challenge account even when evaluation stopped early -- a closed
        # tournament window refuses the entry, and the book it refused against
        # still has a risk limit. Gating on `_challenge_verdict` instead made the
        # cap go inactive on exactly the path that needed it reported.
        if not is_managed(self._state):
            return inactive
        try:
            from challenge.portfolio_risk import (
                book_risk,
                check_portfolio_risk,
            )
        except Exception:  # noqa: BLE001
            return {"name": "total_risk_cap", "passed": True,
                    "detail": {"active": False,
                               "note": "portfolio risk module unavailable"}}
        positions = self._state.open_positions()
        if not positions:
            return {"name": "total_risk_cap", "passed": True,
                    "detail": {"active": True, "held_symbols": 0,
                               "cap_fraction": self._total_risk_cap_fraction(),
                               "note": "flat book, full room available"}}
        book = book_risk(positions, self._state.get_market)
        if book["unmeasurable"]:
            unmeasurable_reasons = book.get("unmeasurable_reasons", {})
            suffix_parts = [
                f"{entry.get('position_id', symbol)} ({entry.get('reason', '')})"
                for symbol in sorted(unmeasurable_reasons)
                for entry in unmeasurable_reasons[symbol]
            ]
            suffix = ("; unmeasurable: " + ", ".join(suffix_parts)
                      if suffix_parts else "")
            reasons.append(
                f"open risk not measurable for {', '.join(book['unmeasurable'])}; "
                f"cannot verify the {self._total_risk_cap_fraction():.0%} "
                f"total-risk cap{suffix}")
            return {"name": "total_risk_cap", "passed": False,
                    "detail": {"active": True, "cap_fraction":
                               self._total_risk_cap_fraction(),
                               "unmeasurable": book["unmeasurable"],
                               "unmeasurable_reasons": unmeasurable_reasons,
                               "held_risk_by_symbol": book["risk_by_symbol"],
                               "note": "refused: the book's total is unknown"}}
        proposed = self._candidate_risk(candidate)
        result = check_portfolio_risk(book["risk_by_symbol"],
                                      self._state.account.equity, proposed,
                                      self._total_risk_cap_fraction())
        if not result["passed"]:
            reasons.append(result["decision_reason"])
        return {"name": "total_risk_cap", "passed": result["passed"],
                "detail": {"active": True, "cap_fraction": result["cap_fraction"],
                           "cap_usd": result["cap_usd"],
                           "held_risk_by_symbol": book["risk_by_symbol"],
                           "held_total": result["total"],
                           "proposed": proposed,
                           "verdict": result["verdict"],
                           "aggregation": "summed across symbols, not netted",
                           "contributors": result["contributors"]}}

    def _candidate_risk(self, candidate: TradeCandidate) -> float:
        """This candidate's own risk in account currency, or 0.0 if unmeasurable.

        Zero here does not mean "no risk" -- it means "cannot state it", and the
        sizing path has already refused such a candidate because a stop distance
        is required to size at all. Returning 0.0 keeps the cap arithmetic
        total rather than raising inside a check.
        """
        try:
            risk_per_lot = self._risk_per_lot(candidate)
        except Exception:  # noqa: BLE001
            return 0.0
        if not risk_per_lot or risk_per_lot <= 0:
            return 0.0
        try:
            return float(risk_per_lot) * float(candidate.size or 0.0)
        except (TypeError, ValueError):
            return 0.0

    def _check_challenge_policy(self, candidate: TradeCandidate,
                                reasons: List[str]) -> Dict:
        """The 34.15 execution ladder, as one more institutional check.

        §34.23: the Challenge API never executes. It cannot decide to trade, and
        this method is not it deciding to trade either — it is the risk
        governor applying a stricter limit to a trade another component already
        proposed, which is the only place the rule can live without a shortcut
        around governance.

        Inactive when no challenge policy governs the account. That is the point
        of `live_policy()` returning None: an ordinary funded account is not a
        challenge account, and inventing rules for it would be §34.6 guessing.

        Fail-closed once it IS active. An unpurchased entitlement, an unverified
        policy or an unreadable account all refuse, because every one of them is
        a case where the system cannot state what the account's rules are.
        """
        check: Dict = {"name": "challenge_policy", "passed": True,
                       "active": False, "detail": {}}
        self._challenge_verdict = None
        try:
            from challenge.entitlement import challenge_gate
            from challenge.headroom import Permission
            from challenge.live import tournament_status, verdict
        except Exception:  # noqa: BLE001
            return check

        # Asked before `managed`, because the two refusals are different and the
        # more dangerous one is on the `managed == False` side. An account that
        # declares a tournament program nobody registered terms for has nothing
        # to grade it against, so the honest answer is to refuse the entry -- but
        # refusing it is only possible if we ask about `applies` first, since
        # `is_managed` is False there and this function used to return early.
        status = tournament_status(self._state)
        if status.applies and not status.can_open_new_position:
            reason = status.refusal_reason()
            detail = status.as_dict()
            detail["refusal"] = reason
            reasons.append(
                "challenge tournament window: %s" % (status.detail or reason))
            check.update(passed=False, permission="halt", detail=detail)
            return check

        if not status.managed:
            return check
        check["active"] = True

        gate = challenge_gate()
        if not gate.get("active"):
            reason = (f"challenge management not entitled ({gate.get('reason')})"
                      f": {gate.get('detail')}")
            reasons.append(reason)
            check.update(passed=False, permission="halt", detail=gate)
            return check

        proposed = _proposed_risk(candidate, self._risk_per_lot(candidate))
        result = verdict(symbol=candidate.symbol, proposed_risk=proposed,
                         state_ref=self._state)
        self._challenge_verdict = {"candidate_id": candidate.candidate_id,
                                   "result": result}
        permission = (result.get("decision") or {}).get("permission", "halt")
        detail: Dict[str, Any] = {
            "permission": permission,
            "program": result.get("program"),
            "account_id": result.get("account_id"),
            "counts": result.get("counts"),
            "blocking_reasons": result.get("blocking_reasons"),
            "gate": gate,
        }

        if Permission(permission) in _challenge_veto_permissions():
            detail["checks"] = (result.get("decision") or {}).get("checks")
            reasons.append(
                f"challenge policy {permission}: "
                f"{_first_detail(result) or 'no headroom for this trade'}")
            check.update(passed=False, permission=permission, detail=detail)
            return check

        check.update(passed=True, permission=permission, detail=detail)
        return check

    def _check_trading_windows_shadow(
            self, candidate: TradeCandidate,
            account_id: Optional[str]) -> Dict:
        """News/weekend windows, measured in shadow on the live path.

        Approved 2026-12-21: new entries only, +/-5 minutes around a
        high-impact event touching the symbol; existing positions are
        never closed or reduced; per-account dynamic toggles (news
        on by default, weekend off); calendar blindness is named
        fail-closed; crypto is excluded from the weekend guard.

        This check ALWAYS passes and never appends a veto reason:
        ``would_block`` is the shadow-week measurement governance
        reads before any live-enforcement decision. A resolver or
        evaluation failure is named in the detail, never raised into
        the live decision and never silently treated as clear.
        """
        check: Dict = {"name": "trading_windows_shadow", "passed": True,
                       "active": False, "mode": "shadow",
                       "live_effect": "none", "detail": {}}
        resolver = self._trading_windows_shadow_resolver
        if resolver is None:
            check["detail"] = {"reason": "shadow_resolver_not_wired"}
            return check
        try:
            inputs = resolver(account_id, candidate)
            if not inputs:
                check["detail"] = {"reason": "no_account_settings"}
                return check
            from risk.trading_windows import (
                TradingWindowsSettings, evaluate_trading_windows)
            settings = inputs.get("settings")
            if isinstance(settings, dict):
                settings = TradingWindowsSettings.from_dict(settings)
            now = inputs.get("now") or datetime.now(timezone.utc)
            kwargs: Dict[str, Any] = {
                "symbol": candidate.symbol,
                "now": now,
                "settings": settings,
                "calendar": inputs.get("calendar"),
                "action": inputs.get("action", "open"),
                "existing_positions": inputs.get(
                    "existing_positions", ()),
                "provider_block_reasons": inputs.get(
                    "provider_block_reasons", ()),
            }
            if inputs.get("calendar_max_age") is not None:
                kwargs["calendar_max_age"] = inputs["calendar_max_age"]
            decision = evaluate_trading_windows(**kwargs)
        except Exception as exc:  # noqa: BLE001 - shadow must not break live
            check["detail"] = {
                "reason": "shadow_evaluation_failed",
                "error": f"{exc.__class__.__name__}: {exc}",
            }
            return check
        check["active"] = True
        check["would_block"] = decision.would_block
        check["detail"] = decision.as_dict()
        if inputs.get("calendar_problems"):
            check["detail"]["calendar_problems"] = list(
                inputs["calendar_problems"])
        sink = self._trading_windows_shadow_sink
        if sink is not None:
            try:
                sink({
                    "candidate_id": candidate.candidate_id,
                    "account_id": account_id,
                    "symbol": candidate.symbol,
                    "would_block": decision.would_block,
                    "reasons": list(decision.reasons),
                    "mode": "shadow", "live_effect": "none",
                    "at": datetime.now(timezone.utc).isoformat(),
                })
            except Exception as exc:  # noqa: BLE001
                check["detail"]["sink_error"] = (
                    f"{exc.__class__.__name__}: {exc}")
        return check

    def _max_sane_size(self, limit: Dict, symbol: Optional[str] = None) -> float:
        symbol = (symbol or "").upper()
        if "XAU" in symbol:
            return 2.0
        if "BTC" in symbol:
            return 2.0
        # Cap single-position size at 10% *of the risk allowance cap*, not equity,
        # so the user risk policy bounds may actually shrink position size.
        equity = self._state.account.equity
        risk_cap = limit["max_risk_per_trade"] * 10.0
        return max(equity, 0.0) * min(0.10, risk_cap)

    def _normalize_volume(self, volume: float, volume_min: float,
                          volume_step: float, volume_max: float) -> float:
        step = volume_step if volume_step and volume_step > 0 else 0.01
        floor = volume_min if volume_min and volume_min > 0 else step
        ceil = volume_max if volume_max and volume_max > 0 else max(floor, volume)
        normalized = math.floor(max(volume, 0.0) / step) * step
        normalized = max(floor, normalized)
        normalized = min(ceil, normalized)
        decimals = max(0, len(f"{step:.8f}".rstrip("0").split(".")[1]) if "." in f"{step:.8f}" else 0)
        return round(normalized, min(decimals, 8))

    def _risk_per_lot(self, candidate: TradeCandidate) -> Optional[float]:
        mk = self._state.get_market(candidate.symbol)
        if mk is None:
            return None
        sl_distance = abs(candidate.entry - candidate.stop_loss)
        if sl_distance <= 0:
            return None
        if mk.tick_size > 0 and mk.tick_value > 0:
            return (sl_distance / mk.tick_size) * mk.tick_value
        return None

    # -- Sizing --------------------------------------------------------
    def compute_volume(self, candidate: TradeCandidate,
                       policy: Optional[RiskPolicy] = None,
                       max_risk_fraction: Optional[float] = None) -> float:
        """Compute appropriate position size for the risk budget.

        MT5 contract symbols use tick economics when available; otherwise
        fall back to spot-like sizing.

        When a challenge policy governs the account and its permission is
        ALLOW_REDUCED_RISK, the risk budget is capped to the remaining headroom
        so the trade is *resized* rather than refused (§34.9). The cap is applied
        to the cash budget rather than to the resulting lot size because every
        branch below sizes from `risk_capital`; capping one of the branches
        instead would leave the other one unlimited.

        Three limits, each of which can be the binding one:

        1. the per-trade risk fraction, and the challenge headroom above it;
        2. the 2% PORTFOLIO cap, summed across symbols with no netting -- a
           limit on the book, not on this one trade, so it is applied to the
           remaining room rather than to this candidate's own budget;
        3. the broker's measured margin economics, which is a cap on LOTS and
           not on cash, so it is applied after the risk branches have produced a
           volume.

        The third is not the policy's declared `max_leverage`. On this account
        the tournament's 1:500 and the broker's own margin model differ by more
        than an order of magnitude on gold, and the broker's is the one that
        decides whether a position can be carried at all.
        """
        account = self._state.account
        limit = self._enforceable_limits(policy)
        risk_frac = max_risk_fraction or limit["max_risk_per_trade"]
        risk_capital = account.equity * risk_frac

        challenge_cap = self._challenge_risk_cap(candidate)
        if challenge_cap is not None:
            risk_capital = min(risk_capital, challenge_cap)

        portfolio_room = self._portfolio_risk_room()
        if portfolio_room is not None:
            risk_capital = min(risk_capital, portfolio_room)

        sl_distance = abs(candidate.entry - candidate.stop_loss)
        if sl_distance <= 0:
            log.warning(f"Cannot size {candidate.candidate_id}: SL distance zero")
            return 0.0

        mk = self._state.get_market(candidate.symbol)
        risk_per_lot = self._risk_per_lot(candidate)
        if risk_per_lot and risk_per_lot > 0:
            raw_volume = risk_capital / risk_per_lot
            volume = self._normalize_volume(
                raw_volume,
                mk.volume_min if mk else 0.0,
                mk.volume_step if mk else 0.0,
                min(mk.volume_max if mk else raw_volume,
                    self._max_sane_size(limit, candidate.symbol)),
            )
            mode = "contract-aware"
        else:
            raw_volume = risk_capital / max(sl_distance, 1e-9)
            volume = max(0.01, round(min(raw_volume,
                                         self._max_sane_size(limit, candidate.symbol)), 2))
            mode = "fallback"

        # Margin cap, applied LAST and allowed to reach zero.
        #
        # `_normalize_volume` floors the result up to `volume_min`, which is
        # correct while the limit being honoured is a risk budget -- a trade
        # below the minimum is not a trade -- and wrong here. Stretching a
        # margin-capped size back up to 0.01 lots reinstates exactly the margin
        # the cap just removed, so the clamp has to run after normalization and
        # has to be permitted to answer zero.
        margin_cap = self._margin_lot_cap(candidate)
        if margin_cap is not None and margin_cap < volume:
            volume = 0.0 if margin_cap < (mk.volume_min if mk else 0.01) else margin_cap
            mode = f"{mode}+margin-capped"

        candidate.size = volume
        log.info(f"Computed volume {volume} for {candidate.symbol} "
                 f"mode={mode} equity={account.equity:.2f} "
                 f"risk=${risk_capital:.2f} dist={sl_distance:.5f} "
                 f"risk_per_lot={risk_per_lot} "
                 f"portfolio_room={portfolio_room} margin_cap={margin_cap}")
        return volume

    def _portfolio_risk_room(self) -> Optional[float]:
        """Cash left under the 2% book-wide cap, or None when unstateable.

        None rather than 0.0 when the book's risk cannot be computed: a position
        with no stop, or one whose market state lacks tick economics, makes the
        total unknowable, and an unknowable total must not be reported as "full
        room available". `_check_total_risk_cap` refuses those books upstream;
        this is the belt to that suspenders, for the sizing path.

        None also when no challenge policy governs the account, so an unmanaged
        account's size is not quietly capped by a term it was never given.
        """
        if self._challenge_verdict is None:
            return None
        try:
            from challenge.live import is_managed
            from challenge.portfolio_risk import book_risk, portfolio_risk_room
        except Exception:  # noqa: BLE001
            return None
        if not is_managed(self._state):
            return None
        positions = self._state.open_positions()
        if not positions:
            return None
        book = book_risk(positions, self._state.get_market)
        if book["unmeasurable"]:
            log.warning(f"Portfolio risk unmeasurable for {book['unmeasurable']}; "
                        f"declining to state remaining room")
            return None
        room = portfolio_risk_room(book["risk_by_symbol"],
                                   self._state.account.equity,
                                   self._total_risk_cap_fraction())
        if not room["known"]:
            return None
        return room["room"]

    def _total_risk_cap_fraction(self) -> float:
        """The book-wide risk cap as a fraction of equity.

        Read from the challenge policy when one is active, so the number is a
        registered term with a source rather than a constant buried in the
        governor. Falls back to the operator's 2% when no policy is loaded.
        """
        cached = self._challenge_verdict
        if cached is not None:
            try:
                result = cached.get("result") or {}
                policy = result.get("policy")
                if policy is not None:
                    configured = getattr(policy, "total_risk_cap_fraction", None)
                    if configured:
                        return float(configured)
            except Exception:  # noqa: BLE001
                pass
        return DEFAULT_TOTAL_RISK_CAP_FRACTION

    def _margin_lot_cap(self, candidate: TradeCandidate) -> Optional[float]:
        """Lots this symbol may carry under the internal margin floor.

        None when the symbol's margin economics are not measurable, and also
        when the account is not a real one at the venue. A
        non-None cap is the whole point: sizing from the tournament's declared
        1:500 on this account would propose several times what gold's measured
        10:1 can carry at a 300% margin level.

        Scoped to a VENUE account because the measurement is the broker's, not
        the account's. `order_calc_margin` returns FTTrading-Server's margin
        model for whichever terminal happens to be connected, so applying it to
        a simulated account would be borrowing another venue's rules: the
        backtester runs on login 42000 with a synthetic 10k equity, and capping
        it by the live gold margin silently shrank its positions to ~0.08 lots
        and changed the results of a historical replay. A paper or backtest
        account has no broker relationship, so it has no broker margin model to
        apply, and the floor is enforced elsewhere for it by the risk limits it
        already carries.
        """
        if not self._account_is_at_venue():
            return None
        try:
            from challenge.leverage import max_lots_by_margin
        except Exception:  # noqa: BLE001
            return None
        account = self._state.account
        used = self._used_margin()
        floor = self._internal_margin_floor()
        return max_lots_by_margin(candidate.symbol, equity=account.equity,
                                  margin_floor_pct=floor,
                                  used_margin=used)

    def _account_is_at_venue(self, strict_managed: bool = False) -> bool:
        """True when this state's account is the one MT5 is actually connected to.

        The comparison is against the TERMINAL's login, not against the state's
        own. For SIMULATED accounts (backtest/paper) the state login differs
        from a live terminal and must NOT be treated as "at venue".

        Managed accounts: fail closed on MT5 disconnect or login mismatch.
        Unmanaged accounts: exception only when managed is False (do not block
        due to venue mismatch/disconnect in unmanaged contexts).
        """
        try:
            from challenge.live import is_managed
        except Exception:  # noqa: BLE001
            managed = False
        else:
            managed = is_managed(self._state)
        try:
            import MetaTrader5 as mt5  # noqa: PLC0415
        except Exception:  # noqa: BLE001
            if managed or strict_managed:
                return False
            return True
        try:
            venue = mt5.account_info()
        except Exception:  # noqa: BLE001
            return False
        if venue is None:
            return False
        try:
            venue_login = int(getattr(venue, "login", 0) or 0)
            state_login = int(getattr(self._state.account, "login", 0) or 0)
        except (TypeError, ValueError):
            return False
        if venue_login <= 0 or state_login <= 0:
            return False
        return (state_login == venue_login)

    def _internal_margin_floor(self) -> float:
        """Margin level the account must hold, as a percentage.

        The policy value when registered, and 300% otherwise. This floor is the
        engine's own constraint and is independent of any stop-out the provider
        quotes: where a 95% stop-out is also claimed, the stricter of the two
        binds, and an unconfirmed stop-out never loosens this.
        """
        cached = self._challenge_verdict
        if cached is not None:
            try:
                result = cached.get("result") or {}
                policy = result.get("policy")
                if policy is not None:
                    configured = getattr(policy, "internal_margin_floor", None)
                    if configured:
                        return float(configured)
            except Exception:  # noqa: BLE001
                pass
        return DEFAULT_INTERNAL_MARGIN_FLOOR_PCT

    def _used_margin(self) -> float:
        """Margin already committed on the account.

        Read from the account rather than summed from positions: margin is
        charged per open position at the broker's own model including swap and
        any symbol-specific requirement, so re-deriving it here would understate
        what is already committed and over-size the next one.
        """
        try:
            used = self._state.get_account().margin
            return float(used or 0.0)
        except Exception:  # noqa: BLE001
            return 0.0

    def _challenge_risk_cap(self,
                             candidate: Optional[TradeCandidate] = None) -> Optional[float]:
        """Cash this account may still risk, or None for "no challenge cap".

        This is §34.23's "Resize to ≤ $420" becoming a number the sizer can use,
        and §34.9's requirement that the final size sit inside the strictest
        applicable constraint. It fires only on `ALLOW_REDUCED_RISK`, which
        `permission_for` now emits when the proposal overruns the buffered safe
        room but still fits the remaining room -- the case where shrinking works.
        `PROTECT` returns None because nothing here can rescue that candidate,
        and the sizer never sees it anyway.

        None is also the answer for every case where the governor cannot state a
        limit, and it is deliberately not zero. Sizing is reached only after
        `_check_challenge_policy` has passed, so an unknown or unpurchased case
        has already been refused upstream; clamping to 0.0 here would turn "we
        could not evaluate this" into "the size is nothing" and hide the reason.

        The verdict is the one `veto_reason()` already computed, keyed by
        candidate. Evaluating the account a second time here would double the
        per-candidate cost of the gate for no new information, and an uncached
        second read could disagree with the one the decision was made on.
        """
        try:
            from challenge.headroom import Permission
            from challenge.live import safe_room_usd
        except Exception:  # noqa: BLE001
            return None
        cached = self._challenge_verdict
        if cached is None:
            return None
        if candidate is not None \
                and cached.get("candidate_id") != candidate.candidate_id:
            return None
        result = cached.get("result") or {}
        permission = Permission(
            (result.get("decision") or {}).get("permission", "allow"))
        if permission is not Permission.ALLOW_REDUCED_RISK:
            return None
        return safe_room_usd(result)

    def _record(self, decision: RiskDecision) -> None:
        log.debug(f"RiskDecision {decision.decision_id[:8]} -> {decision.kind.value}")


def live_stage_resolver(candidate) -> Optional[str]:
    """Current-truth resolver for the shared governor(s).

    Reads the *persisted* strategy registry (mtime-cached) so a quarantine
    landed through governance vetoes the very next candidate that still
    carries a stale recorded stage — no process restart required. Unknown
    strategies resolve to None (fall back to the recorded stage).
    """
    try:
        from research.strategy_lab.priors import registry_stage_resolver
        return registry_stage_resolver()(candidate)
    except Exception:  # noqa: BLE001 - gate must never break live
        return None


risk_governor = RiskGovernor(stage_resolver=live_stage_resolver)
