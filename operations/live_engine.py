"""Live trading engine: real MT5 market feed + the decision pipeline.

Runs the full flow on live broker data for each configured symbol:

    MT5 -> candles/account/market -> TradingLoop pipeline ->
    approved candidate -> LiveMT5Executor -> real order -> reconcile

Used by `python main.py --mt5` and by the API under lazy start.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from core.config import settings
from core.logging import get_logger
from core.market_plane import MarketPlane, market_plane
from core.pipeline import TradingLoop, recon_engine
from core.state import state
from execution.mt5_adapter import LiveMT5Executor, MT5Adapter, mt5_adapter
from execution.worker_client import WorkerError
from governance.identity import RiskPolicy
from learning.experience import ledger
from operations.backtest import PaperExecutor
from operations.macro_feed import macro_updater
from operations.cloud_feed import CloudFeed
from operations.okx_feed import OKXFeed
from operations.pairs_provider import provider_symbols
from operations.position_manager import PositionManager, _MANAGEMENT_META_KEYS
from operations.twelvedata_feed import TwelveDataFeed
from research.strategy_lab.contracts import classify_venue
from schools.board import school_board


log = get_logger("live")


def _stop_record_path() -> Path:
    """Durable path for the last engine stop record (beside system.log)."""
    try:
        directory = Path(str(getattr(settings.logging, "directory", "logs")))
    except Exception:  # noqa: BLE001 - logging must never break the engine
        directory = Path("logs")
    return directory / "engine_last_stop.json"

#: Stages the risk governor will accept a candidate from.
#: Mirrors `RiskGovernor._stage_order` / `_PROMOTION_FLOOR`; kept as literals
#: rather than imported so this module stays importable without the governor.
ORDER_ELIGIBLE_STAGES = ("paper", "production")


def mt5_live_armed() -> bool:
    """Whether the operator has explicitly consented to real venue orders.

    Default off, and read from the environment on every call rather than cached
    at import, so arming is a deliberate, visible act and disarming does not need
    a restart. Same convention as `CEX_LIVE_ALLOWED` / `PAYMENTS_LIVE_ALLOWED`.
    """
    raw = str(os.getenv("MT5_LIVE_TRADING", "") or "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _load_registry_entries() -> List[Dict[str, Any]]:
    """Parse the strategy-lab registry file; [] on any error (fail-closed).

    A single reader for every "what is cleared" question, so the engine, the
    launch gate and the symbol derivation cannot disagree about the file.
    """
    try:
        from research.strategy_lab.priors import registry_path_for

        path = registry_path_for()
        if not path or not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as fh:
            entries = json.load(fh)
        return entries if isinstance(entries, list) else []
    except Exception:  # noqa: BLE001
        return []


def _is_order_eligible(entry: Dict[str, Any],
                         venue: str = "mt5") -> bool:
    """Whether one registry entry is a promotion-cleared strategy.

    The same predicate the governor's strategy floor applies: stage `paper`
    or `production`, and an instrument type that is actually classified (an
    `unknown` or tokenized-equity type is not a strategy the desk can grade,
    so it never counts as cleared). The entry must also belong to the
    asking venue: a CEX entry never clears for the MT5 engine and vice
    versa. A missing venue is derived from the asset (the engine reads
    the raw registry file, so legacy rows stored before the ``venue``
    field existed carry no key); a stored-but-invalid venue never
    clears for any venue.
    """
    stage = str(entry.get("stage") or "").strip().lower()
    instrument_type = str(
        entry.get("instrument_type") or "unknown").strip().lower()
    venue_raw = str(entry.get("venue") or "").strip().lower()
    if not venue_raw:
        venue_raw = classify_venue(str(entry.get("asset") or ""))
    if venue_raw != str(venue or "mt5").strip().lower():
        return False
    return (stage in ORDER_ELIGIBLE_STAGES
            and instrument_type not in ("", "unknown", "tokenized_equity"))


def _governance_blocked_strategy_ids(now: Optional[float] = None,
                                     path: Optional[Path] = None) -> set:
    """Strategy ids under an active owner governance block.

    One clearance source of truth (2026-12-23 repair): the lab registry
    stage says what evidence a strategy earned; `config/
    governance_blocks.json` -- the same file the Risk Governor vetoes
    from -- says what governance has since revoked. Until this fix the
    cleared list read only the stage, so USDCAD v7 stayed labelled
    promotion-cleared while every candidate it produced was vetoed:
    two sources, one of them silently contradicting the other.

    Semantics mirror `risk/governor.py` exactly: a missing file means
    no blocks; a malformed file is logged and treated as no blocks
    (the governor does the same, and the two must never disagree);
    an unparsable `expires_at` keeps the block in force; an expired
    block lapses. Excluding a blocked id here changes no effective
    eligibility -- the governor already refused its orders -- it only
    stops the cleared label, and the symbol derivation built on it,
    from claiming otherwise.
    """
    from datetime import datetime, timezone

    if path is None:
        path = (Path(__file__).resolve().parents[1]
                / "config" / "governance_blocks.json")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        return set()
    except ValueError as exc:
        log.error("governance blocks file %s is not valid JSON (%s); "
                  "treating as no blocks, as the governor does", path, exc)
        return set()
    blocks = raw.get("blocks") if isinstance(raw, dict) else None
    if not isinstance(blocks, list):
        log.error("governance blocks file %s has no 'blocks' list; "
                  "treating as no blocks, as the governor does", path)
        return set()
    moment = time.time() if now is None else float(now)
    out = set()
    for entry in blocks:
        if not isinstance(entry, dict):
            continue
        sid = str(entry.get("strategy_id") or "").strip()
        if not sid:
            continue
        expires = entry.get("expires_at")
        if expires is not None and str(expires).strip() != "":
            try:
                parsed = datetime.fromisoformat(
                    str(expires).strip().replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                if parsed.timestamp() <= moment:
                    continue  # lapsed
            except ValueError:
                pass  # unparsable expiry: block stays in force
        out.add(sid)
    return out


def promotion_cleared_strategies(venue: str = "mt5") -> List[str]:
    """Strategy ids the governor would let reach an order right now.

    Reads the same persisted registry file, and the same stage vocabulary, that
    `live_stage_resolver` gives the risk governor -- so a quarantine landed
    through governance shows up here immediately rather than at the next
    restart. A strategy under an active governance block is excluded even
    at paper/production stage: the governor would veto it, so calling it
    cleared would be a second, contradicting source of truth. Returns an
    empty list on any error: an unreadable registry must never read as
    "cleared".
    """
    blocked = _governance_blocked_strategy_ids()
    out: List[str] = []
    for entry in _load_registry_entries():
        sid = str(entry.get("strategy_id") or "").strip()
        if sid and sid not in blocked and _is_order_eligible(entry, venue=venue):
            out.append(sid)
    return out


def promotion_cleared_symbols(venue: str = "mt5") -> List[str]:
    """Symbols with at least one promotion-cleared strategy.

    The symbol comes from the registry entry's explicit `asset` field (e.g.
    "BTCUSD") -- the strategy-id prefix (`btcusd:`) is a naming convention,
    not a contract, and is never parsed. An entry with no asset contributes
    nothing. Returns an empty list on any error: an unreadable registry must
    never read as "cleared".
    """
    blocked = _governance_blocked_strategy_ids()
    out: List[str] = []
    for entry in _load_registry_entries():
        sid = str(entry.get("strategy_id") or "").strip()
        if sid in blocked or not _is_order_eligible(entry, venue=venue):
            continue
        asset = str(entry.get("asset") or "").strip().upper()
        if asset and asset not in out:
            out.append(asset)
    return out


def derive_active_symbols(configured: Sequence[str],
                          state_ref: Optional[Any] = None,
                          venue: str = "mt5") -> List[str]:
    """The engine's active symbols: provider ∩ configured ∩ cleared ∩ policy-allowed.

    - `provider` is the fixed pairs provider's universe (``operations/
      pairs.yaml``: forex + crypto + metals), the same for every account.
      A symbol outside it is never considered, however cleared it is. An
      unreadable provider yields no symbols at all (fail-closed).
    - `configured` is the per-account ceiling (``MT5_SYMBOLS`` for the
      singleton, the per-account ``symbols`` for a managed engine). It can
      only narrow the provider, never widen it.
    - `cleared` is the set of symbols with at least one promotion-cleared
      strategy, from the registry's explicit `asset` field.
    - `policy` is the governing challenge policy's instruments, read through
      the same `InstrumentPolicy.verdict` the risk governor uses, so the
      engine and the gate agree. No governing policy (an ordinary account)
      means no policy filter. A governing policy that cannot be resolved
      means no symbols at all (fail-closed).

    Never raises and never guesses: an unreadable provider or registry, an
    empty cleared set, or an unresolvable governing policy all yield []
    (the engine idles).
    """
    provider = provider_symbols()
    if not provider:
        log.warning("derive_active_symbols: pairs provider unreadable; "
                    "no symbols")
        return []
    configured_set = set()
    for value in configured or []:
        sym = str(value or "").strip().upper()
        if sym:
            configured_set.add(sym)
    # Provider order is the canonical desk order; configured only narrows.
    universe = [sym for sym in provider if sym in configured_set]
    if not universe:
        return []
    cleared = set(promotion_cleared_symbols(venue=venue))
    if not cleared:
        return []
    candidates = [sym for sym in universe if sym in cleared]
    if not candidates:
        return []
    try:
        from challenge.live import tournament_status
        from challenge.policy import Restriction
    except Exception:  # noqa: BLE001 - challenge layer unavailable
        # The governor treats its policy check as inactive in the same
        # situation, so the engine does the same (no policy filter) rather
        # than inventing a restriction.
        return candidates
    try:
        status = tournament_status(state_ref)
    except Exception:  # noqa: BLE001 - unresolvable policy fails closed
        log.warning("derive_active_symbols: challenge policy resolution "
                    "failed; no symbols")
        return []
    if not status.applies:
        return candidates
    policy = status.policy
    if policy is None:
        log.warning("derive_active_symbols: a tournament governs this "
                    "account but its terms are unknown; no symbols")
        return []
    instruments = getattr(policy, "instruments", None)
    if instruments is None:
        return []
    return [sym for sym in candidates
            if instruments.verdict(sym) == Restriction.ALLOWED]


def quarantined_strategies() -> List[Dict[str, str]]:
    """Strategies sitting in the governed quarantine sink, with the reason.

    The live start gate refuses with "no promotion-cleared strategy". That
    sentence is true and useless on its own: the operator has to see WHICH
    strategy was pulled out of the market and WHY, or the desk stays silent
    for hours with the only explanation living in a registry file.
    """
    try:
        from research.strategy_lab.priors import registry_path_for

        path = registry_path_for()
        if not path or not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as fh:
            entries = json.load(fh)
        out: List[Dict[str, str]] = []
        for entry in entries if isinstance(entries, list) else []:
            sid = str(entry.get("strategy_id") or "").strip()
            stage = str(entry.get("stage") or "").strip().lower()
            if not sid or stage != "quarantined":
                continue
            reason = ""
            for tag in reversed(list(entry.get("history") or [])):
                if isinstance(tag, str) and tag.startswith("quarantine#"):
                    reason = tag.split("#", 1)[1]
                    break
            out.append({"strategy_id": sid, "reason": reason or "unknown"})
        return out
    except Exception:  # noqa: BLE001
        return []

class LiveEngine:
    """Owns the live connection and the per-symbol decision loops.

    paper=True: watch mode. The same live MT5 feed drives the pipeline, but
    every approved candidate is filled on a PaperExecutor desk instead of the
    broker. No orders reach the terminal, nothing is synced that would mutate
    the live account, and closed paper trades feed the learning loop.
    """

    def __init__(self, symbols: Optional[Sequence[str]] = None,
                 timeframe: str = "M15",
                 adapter: Optional[MT5Adapter] = None,
                 account_id: Optional[str] = None,
                 use_school_board: bool = True,
                 learn_every: int = 5,
                 htf_timeframe: Optional[str] = None,
                 htf_refresh_seconds: float = 300.0,
                 poll_seconds: float = 15.0,
                 plane: Optional["MarketPlane"] = None,
                 paper: bool = False,
                 ledger_name: str = "position_manager.json",
                 risk_policy_resolver: Optional[
                     Callable[[str], RiskPolicy]] = None,
                 state_ref: Optional[Any] = None,
                 candidate_board_ref: Optional[Any] = None,
                 opportunity_board_ref: Optional[Any] = None,
                 opportunity_engine_ref: Optional[Any] = None,
                 school_board_ref: Optional[Any] = None,
                 governor_ref: Optional[Any] = None,
                 ledger_ref: Optional[Any] = None,
                 reconciliation_ref: Optional[Any] = None,
                 position_manager_ref: Optional[Any] = None,
                 strategy_prior_resolver: Optional[Callable[..., Any]] = None,
                 eligible_strategies_provider: Optional[
                     Callable[[], List[str]]] = None,
                 launch_checks_provider: Optional[
                     Callable[["LiveEngine", bool], List[Dict[str, Any]]]] = None,
                 require_worker: bool = False,
                 history_sync_enabled: bool = True,
                 history_sync_interval: float = 0.0,
                 history_initial_days: int = 7,
                 stop_paper_engine_on_live: bool = True,
                 disconnect_on_stop: bool = True,
                 reconciliation_evidence: Optional[Any] = None,
                 stop_record_name: Optional[str] = None,
                 signal_source: str = "cloud") -> None:
        self._adapter = adapter or mt5_adapter
        # The configured universe: the operator's explicit list, or
        # MT5_SYMBOLS. It narrows the fixed pairs provider's ceiling, never
        # widens it. The ACTIVE set is derived from both (see
        # `_refresh_symbols`) and is what `self._symbols` holds once the
        # engine runs; at construction the two are the same, so a
        # directly-driven engine keeps its configured symbols.
        self._configured_symbols = (list(symbols) if symbols
                                    else self._default_symbols())
        self._symbols = list(self._configured_symbols)
        self._timeframe = timeframe
        self._use_school_board = use_school_board
        self._learn_every = learn_every
        self._htf_timeframe = htf_timeframe
        self._htf_refresh_seconds = htf_refresh_seconds
        self._poll_seconds = float(poll_seconds)
        self._paper = paper
        self._risk_policy_resolver = risk_policy_resolver
        self._state = state_ref if state_ref is not None else state
        self._candidate_board = candidate_board_ref
        self._opportunity_board = opportunity_board_ref
        self._opportunity_engine = opportunity_engine_ref
        self._school_board = (school_board_ref if school_board_ref is not None
                              else school_board)
        self._governor = governor_ref
        self._ledger = ledger_ref if ledger_ref is not None else ledger
        self._reconciliation = (
            reconciliation_ref if reconciliation_ref is not None
            else recon_engine)
        self._strategy_prior_resolver = strategy_prior_resolver
        self._eligible_strategies_provider = eligible_strategies_provider
        self._launch_checks_provider = launch_checks_provider
        self._require_worker = bool(require_worker)
        self._history_sync_enabled = bool(history_sync_enabled)
        self._history_sync_interval = max(0.0, float(history_sync_interval))
        self._history_initial_days = int(history_initial_days)
        if self._history_initial_days < 1:
            raise ValueError("history_initial_days must be positive")
        self._history_last_sync = 0.0
        self._history_initial_pending = True
        self._stop_paper_engine_on_live = bool(stop_paper_engine_on_live)
        # A worker-hosted engine shares its worker's adapter: stopping
        # the engine must never disconnect the terminal session the
        # worker itself serves (candles/health/sync), so the worker
        # build passes disconnect_on_stop=False. The singleton keeps
        # the default: a stop releases the terminal.
        self._disconnect_on_stop = bool(disconnect_on_stop)
        # The launch gate's reconciliation evidence. None means the
        # process-global reconciliation engine (the singleton's path).
        # A worker engine passes its own sync evidence: the worker's
        # 5s sync loop is its reconciliation pass, and the global
        # engine in the worker process has no data before a first
        # start, so the gate would never go green without it.
        self._reconciliation_evidence = reconciliation_evidence
        # The stop-record file suffix (an account id8). None keeps the
        # legacy shared file, which is the singleton's behaviour.
        self._stop_record_name = (
            str(stop_record_name).strip() if stop_record_name else None)
        # Signal-source migration (step 6): the venue path is available
        # behind an explicit, default-off switch. "cloud" (the default)
        # keeps today's behaviour exactly; "venue" pins this engine's
        # windows to the terminal's bars. The live cutover is a
        # governance decision, not a code default -- nothing here flips
        # it. An unknown value fails fast at construction.
        src = str(signal_source or "cloud").strip().lower()
        if src not in ("cloud", "venue"):
            raise ValueError(
                f"signal_source must be 'cloud' or 'venue', "
                f"got {signal_source!r}")
        self._signal_source = src
        self._signal_source_preferences: List[Tuple[str, str]] = []
        self._paper_seeded = False
        self._paper_desks: Dict[str, PaperExecutor] = {}
        # The engine's account: explicit when constructed for a named
        # account (Option A), else the adapter's own identity. An explicit
        # id is a construction fact -- a re-attach never changes it.
        if account_id:
            self._account_id = str(account_id).strip()
        else:
            try:
                self._account_id = self._adapter.account_id()
            except Exception:  # noqa: BLE001 - identity is optional metadata
                self._account_id = ""
        self._executor = LiveMT5Executor(
            self._adapter, account_id=self._account_id or None,
            state_ref=self._state, require_worker=self._require_worker)
        self._loops = {}
        # The engine is the wiring point for the live feed: the plane never
        # imports MetaTrader, it is *given* this terminal's candle fetcher, and
        # every consumer (engine, API, schools, strategy lab) then shares one
        # window instead of hitting the terminal on its own. An injectable plane
        # keeps tests and simulations off the live singleton.
        self._plane = plane if plane is not None else market_plane
        self._plane.register_feed("mt5", self._adapter.fetch_candles)
        # The cloud is the primary candle source: one shared Twelve Data
        # cache and budget on the cloud backend. When it raises (cloud
        # unreachable, no key, budget spent) the pull falls back to the
        # direct Twelve Data feed below, then MT5, then OKX. (Unless the
        # venue signal-source switch pins the window to MT5 -- step 6.)
        self._plane.register_feed("cloud", CloudFeed())
        # Twelve Data direct is the fallback when the cloud feed fails.
        # The plane tries its registered feeds in rank order, so when this
        # feed raises (no key, API failure, budget spent) the pull falls
        # back to the MT5 feed above and the window honestly says so.
        self._plane.register_feed("twelvedata", TwelveDataFeed())
        # OKX Demo is the third candle layer (crypto only, rank 90): it
        # sits below MT5, so the plane only reaches it when Twelve Data
        # and MT5 both fail. No strategy trades live on OKX bars until
        # re-validated on them through governance.
        self._plane.register_feed("cex", OKXFeed())
        # Step 6: when the venue switch is on, pin this engine's windows
        # to the terminal's bars. The pin is set at construction (and
        # cleared at stop), so a venue engine never reads a cloud bar
        # and a cloud engine is untouched by this switch.
        if self._signal_source == "venue":
            timeframes = [self._timeframe]
            if self._htf_timeframe:
                timeframes.append(self._htf_timeframe)
            for sym in self._symbols:
                for tf in timeframes:
                    self._plane.set_source_preference(sym, tf, "mt5")
                    self._signal_source_preferences.append((sym, tf))
            log.warning(
                "LiveEngine signal source VENUE for %s: windows pinned to "
                "mt5 bars (governance cutover); the cloud path is not live",
                ",".join(self._symbols))
        self._pos_manager = PositionManager(
            adapter=self._adapter, paper=paper,
            ledger_path=str(settings.logging.directory / ledger_name),
            state_ref=self._state)
        self._build_loops(self._symbols)
        self._last_bar_time: Dict[str, float] = {}
        # Venue position ids whose attribution backfill is settled
        # (resolved, already attributed, or definitively absent).
        # Lookup failures are NOT added: they are retried next cycle.
        self._attribution_backfill_attempted: set = set()
        self._htf_last_fetch: Dict[str, float] = {}
        self._macro_last_refresh: float = 0.0
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._cycles: int = 0
        self._errors: List[str] = []
        self._last_stop: Optional[Dict[str, Any]] = None
        self._last_error: Optional[Dict[str, Any]] = None
        self._reconciled_once = False

    # -- Bootstrap ------------------------------------------------------
    @property
    def account_id(self) -> str:
        """This engine's registry account id ("" when unknown)."""
        return self._account_id

    @property
    def signal_source(self) -> str:
        """'cloud' (default) or 'venue': where this engine's bars come from."""
        return self._signal_source

    @property
    def adapter(self) -> MT5Adapter:
        """This engine's MT5 adapter (its own terminal/account)."""
        return self._adapter

    @staticmethod
    def _default_symbols() -> List[str]:
        raw = getattr(settings.mt5, "symbols", "XAUUSD") or "XAUUSD"
        return [s.strip().upper() for s in raw.split(",") if s.strip()]

    def _make_loop(self, sym: str) -> TradingLoop:
        """One per-symbol decision loop (and its paper desk, if any)."""
        desk = PaperExecutor() if self._paper else None
        if desk is not None:
            desk.scorecard_account_id = self._account_id
            self._paper_desks[sym] = desk
        return TradingLoop(
            sym, self._timeframe, enable_execution=True,
            executor=desk if self._paper else self._executor,
            use_school_board=self._use_school_board,
            htf_timeframe=self._htf_timeframe or "H1",
            account_id=self._account_id,
            state_ref=self._state,
            candidate_board_ref=self._candidate_board,
            opportunity_board_ref=self._opportunity_board,
            opportunity_engine_ref=self._opportunity_engine,
            school_board_ref=self._school_board,
            governor_ref=self._governor,
            ledger_ref=self._ledger,
            # Paper loops resolve the same per-account policy as live
            # loops: a desk-built paper engine (a guard rehearsal)
            # carries the account's resolver, so per-account flags
            # such as `one_position_only` apply on paper too. An
            # engine with no resolver (the module paper watch) still
            # passes None here.
            risk_policy_resolver=self._risk_policy_resolver,
            strategy_prior_resolver=self._strategy_prior_resolver)

    def _build_loops(self, symbols: Sequence[str]) -> None:
        """(Re)build the per-symbol loops from scratch for `symbols`."""
        self._loops = {}
        for sym in symbols:
            self._loops[sym] = self._make_loop(sym)

    def configure_symbols(self, symbols: Sequence[str]) -> List[str]:
        """Replace the configured symbol universe while stopped.

        The route uses this only after the engine is stopped, and it validates
        every symbol before rebuilding a loop. `symbols` is the per-account
        ceiling -- the most the engine may ever consider *within* the fixed
        pairs provider's universe -- and is what is returned here. It is NOT
        the active set: the active set is derived from the provider, narrowed
        by this ceiling (cleared strategies, intersected with the governing
        policy's allow-list) when the engine starts and on every cycle after
        that (`_refresh_symbols`), so a stopped engine still reports the
        configured set. An empty derived set is valid (the engine idles);
        only an empty *configured* universe is refused.
        """
        if self._thread and self._thread.is_alive():
            raise RuntimeError("stop the live engine before changing symbols")
        normalized = []
        for value in symbols or []:
            sym = str(value or "").strip().upper()
            if not sym:
                continue
            if not sym.replace(".", "").replace("_", "").replace("-", "").isalnum():
                raise ValueError(f"invalid symbol {value!r}")
            if sym not in normalized:
                normalized.append(sym)
        if not normalized:
            raise ValueError("at least one symbol is required")
        if len(normalized) > 50:
            raise ValueError("at most 50 symbols may be configured")
        self._configured_symbols = normalized
        self._symbols = normalized
        self._build_loops(self._symbols)
        self._last_bar_time = {}
        self._htf_last_fetch = {}
        return list(normalized)

    def _refresh_symbols(self) -> None:
        """Re-derive the active symbol set; rebuild loops only on change.

        Called by the background loop before every cycle, so a strategy
        promoted (or quarantined) through governance is picked up (or
        dropped) without an engine restart. A bare `cycle()` call does not
        refresh -- a directly-driven engine keeps its configured symbols --
        which is what keeps the loop honest for the caller that owns it.

        Loops for symbols that stay active are kept as-is (their in-memory
        state survives); only added symbols get a new loop and removed
        symbols lose theirs. Fail-closed: an unreadable pairs provider or
        registry, or an unresolvable governing policy, yields no active
        symbols, and the engine idles (and logs it) rather than polling the
        full universe.
        """
        if self._paper:
            # The paper desk's per-symbol PaperExecutor loops are structural:
            # they are what guarantees an approved candidate is filled on
            # paper and no venue order path is ever constructed (pinned by
            # test_paper_engine_never_builds_a_venue_order_path). The
            # promotion registry governs LIVE trading decisions, not the
            # paper desk's wiring -- and the governor still vetoes
            # candidates without cleared strategies, so a paper engine with
            # configured loops produces no paper trades for uncleared
            # symbols; it just keeps its wiring. Derivation (configured,
            # cleared, and policy-allowed) applies only to the live
            # engine, where fail-closed idling is the correct behaviour.
            # In CI the registry file is absent (gitignored runtime
            # data), so deriving here would wipe the paper desk's loops
            # on every refresh.
            return
        try:
            active = derive_active_symbols(self._configured_symbols,
                                           self._state, venue="mt5")
        except Exception as exc:  # noqa: BLE001 - derive is total; never kill the loop
            log.error("LiveEngine symbol refresh failed: %s", exc)
            return
        if active == list(self._symbols):
            return
        old = list(self._symbols)
        added = [sym for sym in active if sym not in old]
        removed = [sym for sym in old if sym not in active]
        for sym in removed:
            self._loops.pop(sym, None)
            self._paper_desks.pop(sym, None)
            self._last_bar_time.pop(sym, None)
            self._htf_last_fetch.pop(sym, None)
        for sym in added:
            self._loops[sym] = self._make_loop(sym)
        self._symbols = list(active)
        if active:
            log.info("LiveEngine symbols refreshed: %s -> %s", old, active)
        else:
            log.warning("LiveEngine symbols refreshed: %s -> none; no "
                        "promotion-cleared strategy (or no governing policy "
                        "allows one), so the engine idles", old)

    def connect(self) -> bool:
        if not self._adapter.connect():
            log.error("LiveEngine: failed to connect to MT5")
            return False
        log.info(f"LiveEngine connected (session={self._adapter.status().get('session_login')})")
        return True

    # -- Attribution backfill -------------------------------------------
    def _backfill_attribution(self, ledger=None, order_lookup=None) -> Dict[str, int]:
        """Restore management meta for open positions that have none.

        Pre-restart positions lost their board attribution with the
        worker (the board is in-memory) and their fills were recorded
        under a random UUID ticket, so the board never knew them. The
        decision ledger still holds the fill's meta under the order's
        candidate id; the order row is found by the venue ticket (the
        position id). Best-effort and never raises: a position whose
        fill left no record (a manual terminal trade) is marked
        attempted and left alone; a lookup failure is retried on the
        next cycle."""
        board = self._school_board
        if board is None:
            return {"resolved": 0, "skipped": 0}
        attempted = self._attribution_backfill_attempted
        ledger = ledger if ledger is not None else self._ledger
        lookup = (order_lookup if order_lookup is not None
                  else self._order_by_venue_ref)
        pending = []
        for pos in self._state.open_positions():
            pid = str(pos.position_id)
            if pid in attempted:
                continue
            try:
                if board.attribution_for(pid):
                    attempted.add(pid)
                    continue
            except Exception:  # noqa: BLE001 - board read is best-effort
                pass
            pending.append(pid)
        if not pending:
            return {"resolved": 0, "skipped": len(attempted)}
        try:
            ledger.load_from_db()
        except Exception:  # noqa: BLE001 - ledger read is best-effort
            pass
        resolved = 0
        for pid in pending:
            try:
                order = lookup(self._account_id, pid)
            except Exception as exc:  # noqa: BLE001 - retried next cycle
                log.warning(f"Attribution backfill: order lookup failed "
                            f"for {pid}: {exc}")
                continue
            if not order or not order.get("candidate_id"):
                attempted.add(pid)
                continue
            try:
                records = ledger.by_candidate(str(order["candidate_id"]))
            except Exception:  # noqa: BLE001 - retried next cycle
                continue
            meta = None
            for rec in records:
                md = getattr(rec, "metadata", None) or {}
                keep = {k: md[k] for k in _MANAGEMENT_META_KEYS if k in md}
                if keep.get("time_stop_seconds") or keep.get("ladder"):
                    meta = keep
            if not meta:
                attempted.add(pid)
                continue
            try:
                board.attribute_ticket(pid, dict(meta))
            except Exception as exc:  # noqa: BLE001 - retried next cycle
                log.warning(f"Attribution backfill: attribute failed "
                            f"for {pid}: {exc}")
                continue
            attempted.add(pid)
            resolved += 1
            log.info(f"Attribution backfill: restored meta for {pid} "
                     f"(keys={sorted(meta)})")
        return {"resolved": resolved, "skipped": len(pending) - resolved}

    @staticmethod
    def _order_by_venue_ref(account_id, position_id):
        """Default order lookup for the backfill (TradeOrderRepository)."""
        from persistence.repositories_trades import TradeOrderRepository
        return TradeOrderRepository().get_order_by_venue_ref(
            account_id, position_id)

    # -- One cycle ------------------------------------------------------
    def cycle(self) -> int:
        """Pull live data once and run the decision pipeline per symbol."""
        if self._paper:
            return self._cycle_paper()
        if not self._adapter.connected and not self._adapter.connect():
            return -1

        self._refresh_macro_context()
        if self._adapter.sync_account() is None:
            raise RuntimeError("MT5 account sync failed")
        # Compare before syncing so external venue changes are still visible.
        # _reconcile synchronizes positions after taking its own baseline.
        self._reconcile()
        now = time.monotonic()
        if self._history_sync_enabled and (
                self._history_last_sync == 0.0
                or self._history_sync_interval == 0.0
                or now - self._history_last_sync >= self._history_sync_interval):
            sync_history = getattr(self._adapter, "sync_history", None)
            if callable(sync_history):
                self._history_last_sync = now
                days = self._history_initial_days if self._history_initial_pending else 7
                try:
                    if days == 7:
                        sync_history()
                    else:
                        sync_history(days=days)
                except WorkerError as exc:
                    self._errors.append(f"history sync: {exc}")
                    log.warning("LiveEngine account history sync failed: %s", exc)
                else:
                    # A refused sync (identity quarantine) returns []
                    # with last_error set: keep the initial window
                    # pending so the correct session still pulls it.
                    sync_error = getattr(
                        self._adapter, "_last_error", None)
                    if sync_error:
                        self._errors.append(f"history sync: {sync_error}")
                        log.warning(
                            "LiveEngine account history sync refused: %s",
                            sync_error)
                    else:
                        self._history_initial_pending = False

        latest: Dict[str, Any] = {}
        for sym in self._symbols:
            try:
                self._adapter.sync_market(sym)
                # One canonical read per symbol per cycle: the plane owns the
                # window, so the quote that `sync_market` just published and the
                # bars the decision loop analyses are provably from the same
                # source and version (28.6 provenance).
                read = self._plane.read(sym, self._timeframe, 300,
                                         max_age_seconds=self._poll_seconds)
                candles = read.candles
                if not candles:
                    log.warning(
                        f"LiveEngine cycle({sym}): no market data "
                        f"(source={read.source or 'none'}, "
                        f"freshness={read.freshness})")
                    continue
                latest[sym] = candles[-1]
                # A new bar is a NEW BAR TIME, not a longer buffer: the plane
                # caps the window at 300 bars, so its length stops growing after
                # warm-up. A length test would then stop feeding the pipeline for
                # ever while `cycles` kept climbing and the engine kept reporting
                # healthy -- the silent failure this guard exists to avoid.
                bar_time = candles[-1].time
                if bar_time > self._last_bar_time.get(sym, 0.0):
                    self._last_bar_time[sym] = bar_time
                    loop = self._loops[sym]
                    # refresh HTF context occasionally (cycles, not ticks)
                    if self._htf_timeframe and \
                            time.time() - self._htf_last_fetch.get(sym, 0) \
                            >= self._htf_refresh_seconds:
                        htf = self._plane.read(sym, self._htf_timeframe, 300)
                        if htf.candles:
                            loop.on_htf_candles(list(htf.candles[-200:]))
                        self._htf_last_fetch[sym] = time.time()
                    loop.on_new_candle(list(candles[-120:]))
            except Exception as exc:  # noqa: BLE001
                log.error(f"LiveEngine cycle({sym}) failed: {exc}")
                self._errors.append(str(exc))

        self._cycles += 1
        if not self._require_worker:
            self._executor.sync_remote_accounts()
        # Pre-restart positions lost their board attribution with the
        # worker; restore it from the decision ledger before the
        # manager ticks, so time-stop/TP2 see them again. Best-effort:
        # never breaks a cycle.
        try:
            self._backfill_attribution()
        except Exception as exc:  # noqa: BLE001 - backfill never breaks a cycle
            log.warning(f"LiveEngine attribution backfill failed: {exc}")
        self._pos_manager.tick(latest, attribution=self._school_board)
        if self._use_school_board and self._cycles % self._learn_every == 0:
            self._school_board.learn_from_ledger(self._ledger.all())
            self._feed_labs(self._ledger.all())
        return self._cycles

    def _cycle_paper(self) -> int:
        """Watch-mode cycle: live data in, paper fills out, no broker orders."""
        if not self._adapter.connected and not self._adapter.connect():
            return -1

        self._refresh_macro_context()
        if self._adapter.sync_account() is None:
            raise RuntimeError("MT5 account sync failed")
        self._reconcile()
        if not self._paper_seeded:
            self._paper_seeded = True
            log.info(f"Paper desk seeded from live account "
                     f"({self._state.get_account().balance:.2f})")

        latest: Dict[str, Any] = {}
        for sym in self._symbols:
            try:
                self._adapter.sync_market(sym)
                read = self._plane.read(sym, self._timeframe, 300,
                                         max_age_seconds=self._poll_seconds)
                candles = read.candles
                if not candles:
                    log.warning(
                        f"LiveEngine paper cycle({sym}): no market data "
                        f"(source={read.source or 'none'}, "
                        f"freshness={read.freshness})")
                    continue
                latest[sym] = candles[-1]
                loop = self._loops[sym]
                # Same new-bar test as the live cycle: the capped window means
                # length is not a proxy for "a new candle closed".
                bar_time = candles[-1].time
                if bar_time > self._last_bar_time.get(sym, 0.0):
                    self._last_bar_time[sym] = bar_time
                    if self._htf_timeframe and \
                            time.time() - self._htf_last_fetch.get(sym, 0) \
                            >= self._htf_refresh_seconds:
                        htf = self._plane.read(sym, self._htf_timeframe, 300)
                        if htf.candles:
                            loop.on_htf_candles(list(htf.candles[-200:]))
                        self._htf_last_fetch[sym] = time.time()
                    loop.on_new_candle(list(candles[-120:]))
                self._paper_desks[sym].mark(candles[-1])
            except Exception as exc:  # noqa: BLE001
                log.error(f"LiveEngine paper cycle({sym}) failed: {exc}")
                self._errors.append(str(exc))

        self._cycles += 1
        self._pos_manager.tick(latest, attribution=self._school_board)
        if self._use_school_board and self._cycles % self._learn_every == 0:
            self._school_board.learn_from_ledger(self._ledger.all())
            self._feed_labs(self._ledger.all())
        return self._cycles

    def _feed_labs(self, records: Sequence[Any]) -> None:
        """L3 (appendix B): periodic real-Performance -> strategy corpus.

        Best-effort and metadata-only: if the lab registry does not exist yet
        (no scan has ever run) there is nothing to attach and the call is a
        no-op. Stage promotion is never touched here.
        """
        try:
            from research.strategy_lab.live_feed import (
                default_registry, feed_registry_from_ledger)
            registry = default_registry()
            if not registry.list():
                return
            feed_registry_from_ledger(registry, records)
        except Exception as exc:  # noqa: BLE001
            log.debug(f"lab live feed skipped: {exc}")

    def _refresh_macro_context(self, force: bool = False) -> None:
        try:
            snap = macro_updater.refresh(force=force)
            self._macro_last_refresh = snap.updated_at
        except Exception as exc:  # noqa: BLE001
            log.warning(f"Macro refresh failed: {exc}")
            self._errors.append(f"macro:{exc}")

    # -- Reconciliation -------------------------------------------------
    def _reconcile(self) -> None:
        # Snapshot pre-sync so verify measures REAL divergence (an external
        # close or volume/entry tampering) instead of re-checking the state
        # sync_positions just rewrote to match the broker (E3 appendix B).
        #
        # Scoped to this terminal's account: positions mirrored from another
        # account's worker are not "missing remotely" just because this login
        # cannot see them, and each worker's own sync owns their closure.
        # Venue positions only, for the same reason as reconcile_once:
        # simulated desks sharing this state tag theirs venue="paper"/""
        # and they can never exist at the venue.
        acct = self._account_id
        before = {p.position_id: p.as_dict()
                  for p in self._state.open_positions()
                  if (not acct or not p.account_id or p.account_id == acct)
                  and getattr(p, "venue", "") == "mt5"}
        sync_positions = getattr(self._adapter, "sync_positions", None)
        if not callable(sync_positions):
            return
        remote = [p.as_dict() for p in sync_positions()]
        self._reconciled_once = True
        self._reconciliation.verify(remote, baseline=before)

    def _eligible_strategies(self) -> List[str]:
        if self._eligible_strategies_provider is not None:
            return self._eligible_strategies_provider()
        return promotion_cleared_strategies(venue="mt5")

    def _launch_check_kwargs(self) -> Dict[str, Any]:
        """The per-account identity + evidence for this engine's gate.

        The launch checks grade THIS engine's account (its adapter's
        login/server), never the configured account -- for the
        singleton the two are the same, so its behaviour is unchanged.
        The reconciliation evidence is the worker's own sync evidence
        for a worker engine, else None (the process-global engine).
        An engine without an adapter (a hand-built test double) falls
        back to the configured account, as before.
        """
        from core.config import settings as _settings

        try:
            login, server = self._adapter_login_server(_settings)
        except Exception:  # noqa: BLE001 - no adapter, grade the configured account
            login = str(getattr(_settings.mt5, "login", 0) or "").strip()
            server = str(getattr(_settings.mt5, "server", "") or "").strip()
        return {"login": login, "server": server,
                "reconciliation": getattr(
                    self, "_reconciliation_evidence", None)}

    def _launch_check_kwargs(self) -> Dict[str, Any]:
        """The per-account identity + evidence for this engine's gate.

        The launch checks grade THIS engine's account (its adapter's
        login/server), never the configured account -- for the
        singleton the two are the same, so its behaviour is unchanged.
        The reconciliation evidence is the worker's own sync evidence
        for a worker engine, else None (the process-global engine).
        An engine without an adapter (a hand-built test double) falls
        back to the configured account, as before.
        """
        from core.config import settings as _settings

        try:
            login, server = self._adapter_login_server(_settings)
        except Exception:  # noqa: BLE001 - no adapter, grade the configured account
            login = str(getattr(_settings.mt5, "login", 0) or "").strip()
            server = str(getattr(_settings.mt5, "server", "") or "").strip()
        return {"login": login, "server": server,
                "reconciliation": getattr(
                    self, "_reconciliation_evidence", None)}

    def _launch_checks(self, include_operational: bool
                       ) -> List[Dict[str, Any]]:
        if self._launch_checks_provider is not None:
            return self._launch_checks_provider(self, include_operational)
        from operations.launch import collect_mt5_runtime_checks

        return collect_mt5_runtime_checks(
            engine=self, include_operational=include_operational,
            **self._launch_check_kwargs())

    def _worker_session_probe(self) -> Optional[Dict[str, Any]]:
        """The recorded worker's session evidence for this engine's account.

        None means the account has no recorded worker, so the backend
        adapter is the session rail (single-process deployments). A dict is
        a recorded worker's answer -- healthy or not, it is authoritative
        for this account, and never a reason to grade the local adapter
        instead.
        """
        if not self._account_id:
            return None
        from core.config import settings as _settings
        from operations.worker_reconciliation import probe_worker_session

        login, server = self._adapter_login_server(_settings)
        return probe_worker_session(
            self._account_id, login=login, server=server)

    def _adapter_login_server(self, _settings) -> tuple:
        """This engine's (login, server), from its own adapter.

        The adapter carries its account's identity (Option A: a
        per-account adapter reports its own login/server). A test double
        -- or an adapter without the properties -- falls back to the
        configured account, which is the pre-existing single-account
        behaviour.
        """
        login = getattr(self._adapter, "login", None)
        if login is None:
            login = getattr(_settings.mt5, "login", 0)
        server = getattr(self._adapter, "server", None)
        if server is None:
            server = getattr(_settings.mt5, "server", "")
        return str(login or "").strip(), str(server or "").strip()

    def _require_live_authorization(self) -> None:
        from accounts.live_authorization import (
            LiveAuthorizationError,
            account_live_authorizations,
        )

        # The worker owns the session when one is recorded for this
        # account: consent is verified against the identity that will
        # actually trade, not the backend adapter's own view of a terminal
        # it does not hold.
        probe = self._worker_session_probe()
        if probe is not None:
            identity = probe.get("identity")
            if not probe.get("connected") or not isinstance(identity, dict):
                raise LiveAuthorizationError(
                    "mt5_session_identity_unavailable",
                    str(probe.get("detail")
                        or "the account worker could not report its "
                           "session identity"),
                    403,
                )
            self._verify_session_authorization(identity)
            return

        live_identity = getattr(self._adapter, "live_identity", None)
        if callable(live_identity):
            self._verify_session_authorization(live_identity())
            return
        account_live_authorizations.require_for_account_id(self._account_id)

    def _verify_session_authorization(self, identity) -> None:
        from accounts.live_authorization import (
            LiveAuthorizationError,
            account_live_authorizations,
        )

        authorization = account_live_authorizations.session_status(identity)
        if not authorization.get("authorized"):
            raise LiveAuthorizationError(
                "account_live_authorization_required",
                str(authorization.get("reason")
                    or "account live authorization is required"),
                403,
            )
        authorized_account = str(authorization.get("account_id") or "")
        if self._account_id and authorized_account != self._account_id:
            raise LiveAuthorizationError(
                "mt5_session_account_mismatch",
                "connected MT5 account does not match the authorized account",
                403,
            )

    def _verify_account_for_start(self) -> None:
        """Prove the venue account on the rail that owns the session.

        With a recorded worker, the proof is the worker's own account read
        (the probe already matched its login/server against the configured
        identity) plus a reconciliation recorded through the worker into
        this engine's reconciliation ledger. Without one, the backend
        adapter's sync is the rail. A recorded worker that cannot prove
        the account raises: verifying the local adapter instead would
        prove a session that is not the one about to trade.
        """
        probe = self._worker_session_probe()
        if probe is not None:
            if not (probe.get("connected") and probe.get("account_matches")):
                raise RuntimeError(
                    str(probe.get("detail")
                        or "worker session is not proven"))
            from core.config import settings as _settings
            from operations.worker_reconciliation import reconcile_once

            login, server = self._adapter_login_server(_settings)
            result = reconcile_once(
                self._account_id,
                login=login,
                server=server,
                engine=self._reconciliation, state=self._state)
            if not result.get("recorded"):
                raise RuntimeError(
                    str(result.get("error")
                        or "worker reconciliation could not be recorded"))
            return
        if self._adapter.sync_account() is None:
            raise RuntimeError("MT5 account could not be verified")
        self._reconcile()

    # -- Background loop ------------------------------------------------
    def start(self, interval: float = 30.0) -> bool:
        if self._thread and self._thread.is_alive():
            # A re-start on a running engine is a re-validation, never a
            # kill: every refusal below returns WITHOUT stopping the loop.
            # (2026-11-24: a start attempt with a transiently-red check
            # used to stop the running engine.)
            if not self._paper:
                if not mt5_live_armed():
                    log.error("LiveEngine live start refused: "
                              "MT5_LIVE_TRADING is not enabled")
                    self._errors.append(
                        "live start refused: MT5_LIVE_TRADING not enabled")
                    return False
                try:
                    self._require_live_authorization()
                except Exception as exc:  # noqa: BLE001 - consent fails closed
                    log.error("LiveEngine live start refused: account authorization "
                              "could not be verified (%s)", exc)
                    self._errors.append(
                        "live start refused: account authorization could not be "
                        f"verified ({type(exc).__name__}: {exc})")
                    return False
                current_checks = self._launch_checks(include_operational=True)
                blockers = [check["id"] for check in current_checks
                            if not check["ok"]]
                if blockers:
                    reason = ", ".join(blockers)
                    log.error("LiveEngine live start refused: launch evidence "
                              f"failed ({reason})")
                    self._errors.append(
                        "live engine stopped: launch evidence failed "
                        f"({reason})")
                    return False
            self._clear_stop_record()
            return True
        if not self._paper:
            # The arming check lives HERE, not only on the route, because this
            # object is a module-level singleton with a real LiveMT5Executor
            # already built. Anything that can reach `start()` -- a route, a
            # script, a test, an interactive shell -- would otherwise be one
            # call away from sending venue orders on a challenge account whose
            # drawdown limit is 10%.
            #
            # Two conditions, and both are refusals rather than warnings:
            # MT5_LIVE_TRADING is the operator's explicit consent (same shape as
            # CEX_LIVE_ALLOWED / PAYMENTS_LIVE_ALLOWED, default off), and at
            # least one strategy must have climbed to a stage the governor
            # permits. A live loop with nothing promotion-cleared would burn
            # cycles producing candidates the strategy gate vetoes on their
            # merits, while looking like a running system.
            if not mt5_live_armed():
                log.error("LiveEngine live start refused: MT5_LIVE_TRADING is "
                          "not enabled, so real venue orders stay off")
                self._errors.append("live start refused: MT5_LIVE_TRADING not enabled")
                return False
            cleared = self._eligible_strategies()
            if not cleared:
                # Name the quarantined strategies and their reasons: a desk
                # that refuses to start must say what is holding it back.
                quarantined = quarantined_strategies()
                names = ", ".join(
                    f"{q['strategy_id']} ({q['reason']})" for q in quarantined)
                log.error("LiveEngine live start refused: no strategy is at the "
                          "`paper` or `production` stage, so nothing is "
                          "promotion-cleared and the governor would veto every "
                          f"candidate anyway; quarantined: {names or 'none'}")
                self._errors.append(
                    "live start refused: no promotion-cleared strategy"
                    + (f"; quarantined: {names}" if names else ""))
                return False
            static_checks = self._launch_checks(include_operational=False)
            static_blockers = [
                check["id"] for check in static_checks if not check["ok"]]
            if static_blockers:
                reason = ", ".join(static_blockers)
                log.error("LiveEngine live start refused: launch evidence "
                          f"failed ({reason})")
                self._errors.append(
                    f"live start refused: launch evidence failed ({reason})")
                return False
            log.info(f"LiveEngine LIVE start: {len(cleared)} promotion-cleared "
                     f"strategies {cleared}")
            # One process, one execution loop. A paper desk and a live desk over
            # the same symbols would both consume the same opportunities and
            # count as two exposures, and the paper one would report fills the
            # live account never took.
            if self._stop_paper_engine_on_live \
                    and paper_engine is not None and paper_engine is not self:
                if paper_engine.status().get("running"):
                    log.warning("LiveEngine live start: stopping the paper desk "
                                "so the account is not traded twice")
                    paper_engine.stop()
        self._stop.clear()
        if not self.connect():
            return False
        if self._risk_policy_resolver is not None:
            # The identity refresh and policy proof run for paper
            # engines too: a paper loop resolves its policy on every
            # candidate (TradingLoop._policy_for), and without a
            # proven account id it would raise on every candidate
            # instead of refusing the start cleanly. A paper engine
            # with no resolver (the module paper watch) still skips
            # this block entirely.
            try:
                self._account_id = self._adapter.account_id()
                if not self._account_id:
                    raise RuntimeError("MT5 account identity is unavailable")
                for loop in self._loops.values():
                    loop.account_id = self._account_id
                policy = self._risk_policy_resolver(self._account_id)
                if not isinstance(policy, RiskPolicy):
                    raise RuntimeError("account risk policy is invalid")
            except Exception as exc:  # noqa: BLE001 - unverifiable policy refuses launch
                kind = "live" if not self._paper else "paper"
                log.error(f"LiveEngine {kind} start refused: account risk "
                          "policy could not be verified "
                          f"({type(exc).__name__}: {exc})")
                self._errors.append(
                    f"{kind} start refused: account risk policy could not "
                    f"be verified ({type(exc).__name__}: {exc})")
                if getattr(self, "_disconnect_on_stop", True):
                    self._adapter.disconnect()
                return False
        if not self._paper:
            try:
                self._require_live_authorization()
            except Exception as exc:  # noqa: BLE001 - live consent fails closed
                log.error("LiveEngine live start refused: account authorization "
                          "could not be verified (%s)", exc)
                self._errors.append(
                    "live start refused: account authorization could not be "
                    f"verified ({type(exc).__name__}: {exc})")
                if getattr(self, "_disconnect_on_stop", True):
                    self._adapter.disconnect()
                return False
        if not self._paper:
            # A live desk must prove the venue account before it starts: an
            # unverifiable account is a refusal, not a warning. The paper desk
            # deliberately skips this -- it fills on paper and never reaches the
            # venue, so it must not depend on a live terminal being attached.
            try:
                self._verify_account_for_start()
            except Exception as exc:  # noqa: BLE001 - unverifiable state refuses launch
                log.error("LiveEngine live start refused: initial account verification "
                          f"failed ({type(exc).__name__})")
                self._errors.append(
                    "live start refused: initial account verification failed "
                    f"({type(exc).__name__})")
                if getattr(self, "_disconnect_on_stop", True):
                    self._adapter.disconnect()
                return False
        if not self._paper:
            operational_checks = self._launch_checks(include_operational=True)
            operational_blockers = [
                check["id"] for check in operational_checks if not check["ok"]]
            if operational_blockers:
                reason = ", ".join(operational_blockers)
                log.error("LiveEngine live start refused: operational evidence "
                          f"failed ({reason})")
                self._errors.append(
                    f"live start refused: operational evidence failed ({reason})")
                if getattr(self, "_disconnect_on_stop", True):
                    self._adapter.disconnect()
                return False

        def _run() -> None:
            while not self._stop.is_set():
                started = time.time()
                try:
                    self._refresh_symbols()
                    self.cycle()
                except Exception as exc:  # noqa: BLE001
                    # Observability only: a chained cause used to be discarded
                    # here, leaving only the wrapper's generic message in the
                    # log. exc_info renders the whole chain, cause included.
                    log.error(f"LiveEngine loop: {exc}", exc_info=True)
                    self._errors.append(str(exc))
                    self._last_error = {"at": time.time(),
                                        "error": str(exc)}
                elapsed = time.time() - started
                self._stop.wait(max(1.0, interval - elapsed))

        # Start on the derived set, not the configured universe: the first
        # status read after start() already shows what the engine will poll.
        self._refresh_symbols()
        self._thread = threading.Thread(target=_run, name="live-engine",
                                        daemon=True)
        self._thread.start()
        log.info(f"LiveEngine background loop started (interval={interval}s)")
        self._clear_stop_record()
        return True

    def _record_stop(self, reason: str, caller: str,
                     was_running: bool) -> None:
        """Persist the last stop (reason/caller/time) beside system.log.

        Best-effort and silent: recording must never break a stop, and it
        deliberately bypasses the logging pipeline — the 2026-11-24
        investigation proved the shared system.log can freeze (rotation
        falls back to per-process sidecars), so the stop reason lives in
        its own file the Host can publish.
        """
        record = {
            "at": time.time(),
            "reason": reason or "unspecified",
            "caller": caller or "unknown",
            "cycles": self._cycles,
            "was_running": bool(was_running),
        }
        self._last_stop = record
        try:
            path = self._stop_record_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(record, indent=1), encoding="utf-8")
            tmp.replace(path)
        except OSError:
            pass

    def _stop_record_path(self) -> Path:
        """This engine's stop-record file.

        The module path is the singleton's legacy file; a per-account
        engine (built with ``stop_record_name``) writes its own
        ``engine_last_stop_<name>.json`` beside it, so one engine's
        stop never overwrites another's. The Host reads the record
        through the engine's own status, so the file name only matters
        for isolation. ``getattr`` keeps engines built by hand (tests
        that drive a bare ``__new__`` engine) on the legacy file.
        """
        base = _stop_record_path()
        suffix = getattr(self, "_stop_record_name", None)
        if not suffix:
            return base
        return base.with_name(f"engine_last_stop_{suffix}.json")

    def _clear_stop_record(self) -> None:
        """A successful start supersedes the previous stop record.

        Otherwise an operator stop undone by a manual start would
        block supervised restarts forever on a stale caller.
        """
        self._last_stop = None
        try:
            self._stop_record_path().unlink(missing_ok=True)
        except OSError:
            pass

    def _read_last_stop(self) -> Optional[Dict[str, Any]]:
        """The previous process's stop record, or None when absent."""
        try:
            data = json.loads(
                self._stop_record_path().read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except (OSError, ValueError):
            return None

    def stop(self, reason: str = "", caller: str = "") -> None:
        self._record_stop(reason, caller,
                          bool(self._thread and self._thread.is_alive()))
        self._stop.set()
        # A stopped venue engine releases its pins: the next engine built
        # for these windows decides its own source.
        for sym, tf in list(getattr(self, '_signal_source_preferences', [])):
            try:
                self._plane.clear_source_preference(sym, tf)
            except Exception:  # noqa: BLE001 - stop must never fail on this
                log.warning("LiveEngine: could not clear source preference "
                            "%s/%s", sym, tf)
        self._signal_source_preferences = []
        if self._thread:
            self._thread.join(timeout=5)
        if getattr(self, "_disconnect_on_stop", True):
            self._adapter.disconnect()
        log.info("LiveEngine stopped")

    # -- Status ---------------------------------------------------------
    def _window_sources(self, plane: Any) -> Dict[str, Optional[str]]:
        """Actual window owner per symbol/timeframe, from the plane.

        `signal_source` is the *configured* source; this is the truth
        next to it. On 2026-12-12 a configured-cloud engine served
        venue bars for ~7.5 hours after a transient cloud failure
        re-owned its windows, while status kept reporting "cloud"
        because the window owner was never exposed. A missing window
        reports None -- never the configured source as a guess.
        Fail-soft: a plane without the read (or a broken one) yields {}
        rather than breaking status.
        """
        if plane is None:
            return {}
        timeframes = [self._timeframe]
        if self._htf_timeframe and self._htf_timeframe != self._timeframe:
            timeframes.append(self._htf_timeframe)
        try:
            sources = plane.window_sources(self._symbols, timeframes)
        except Exception:  # noqa: BLE001 - status must never fail on this
            return {}
        if not isinstance(sources, dict):
            return {}
        return {str(key): (str(value) if value else None)
                for key, value in sources.items()}

    def status(self) -> Dict:
        plane = getattr(self, "_plane", None)
        base = self._adapter.status()
        base.update({
            "cycles": self._cycles,
            "symbols": self._symbols,
            "configured_symbols": list(
                getattr(self, "_configured_symbols", None) or self._symbols),
            "timeframe": self._timeframe,
            "htf_timeframe": self._htf_timeframe,
            "paper": self._paper,
            "account_id": self._account_id,
            "signal_source": getattr(self, "_signal_source", "cloud"),
            "signal_source_preferences": (
                plane.source_preferences() if plane is not None else []),
            # Actual window owners, beside the configured signal_source
            # above: the two differing is exactly a live fallback.
            "window_sources": self._window_sources(plane),
            "errors": self._errors[-5:],
            "running": bool(self._thread and self._thread.is_alive()),
            "last_stop": self._last_stop or self._read_last_stop(),
            "last_error": self._last_error,
            "macro": macro_updater.status(),
        })
        if self._paper:
            base["paper_stats"] = {
                sym: self._paper_desks[sym].stats()
                for sym in self._symbols
            }
        return base


def _resolve_account_risk_policy(account_id: str) -> RiskPolicy:
    from accounts.risk_profiles import policy_for_account

    return policy_for_account(account_id)


live_engine = LiveEngine(risk_policy_resolver=_resolve_account_risk_policy)

# -- Per-account engine registry (Option A, Phase 2) ----------------------
# One live engine per trading account, keyed by registry account_id. The
# configured account's engine is the module-level singleton `live_engine`,
# registered here; a second engine is registered by whoever builds it
# (Phase 3). The registry never starts an engine -- it only resolves one
# for the API and the Host. `paper_engine` is deliberately NOT registered:
# it is a paper desk, not a live trading engine.
_engine_registry: Dict[str, "LiveEngine"] = {}


def register_engine(engine: "LiveEngine") -> "LiveEngine":
    """Register an engine under its account_id; returns the engine.

    An engine with no account id (identity unresolvable) is not
    registered -- the API falls back to the singleton for it.
    """
    if engine is not None and getattr(engine, "account_id", ""):
        _engine_registry[str(engine.account_id)] = engine
    return engine


def get_engine(account_id: str) -> Optional["LiveEngine"]:
    """The registered live engine for an account_id, or None."""
    return _engine_registry.get(str(account_id or "").strip())


def registered_engines() -> Dict[str, "LiveEngine"]:
    """A copy of the account_id -> live engine registry."""
    return dict(_engine_registry)


def clear_engine_registry() -> None:
    """Drop every registration (tests only; production never calls this)."""
    _engine_registry.clear()


def resolve_live_engine(account_id: str) -> "LiveEngine":
    """Resolve the live engine for an account_id (Option A registry).

    A registered engine for the id wins. Otherwise the singleton
    ``live_engine`` serves -- the pre-existing behaviour, which never
    checked the id against the engine. That fallback is what keeps the
    single-account path (and its tests, which start with a synthetic
    account id) working unchanged.
    """
    engine = get_engine(account_id) if account_id else None
    return engine if engine is not None else live_engine


register_engine(live_engine)


def has_live_worker_engine(account_id: str) -> bool:
    """True when a worker runtime is recorded for this account.

    The recorded runtime (AccountSupervisor) is the only authority:
    a known connection with a port or a pid means the account's
    engine lives in a worker, so the backend must proxy to it and
    never grade the in-process singleton. A recorded-but-broken
    worker still counts: the proxied call reports it as an
    unreachable red gate (the existing managed behaviour), which
    is fail-closed; grading the singleton instead would report a
    different engine's state. No recorded runtime means no proxy,
    and an unreadable runtime is no evidence of a worker, so the
    singleton fallback stays (the same convention as the registry
    lookup in managed_account_row below).
    """
    account_id = str(account_id or "").strip()
    if not account_id:
        return False
    try:
        from accounts.supervisor import AccountSupervisor

        view = AccountSupervisor().runtime(account_id)
    except Exception:  # noqa: BLE001 - unreadable runtime is no worker
        return False
    if not isinstance(view, dict) or not view.get("known_connection"):
        return False
    return view.get("port") is not None or view.get("pid") is not None


def managed_account_row(account_id: str) -> Optional[Dict[str, Any]]:
    """The registry row for a known managed account, or None.

    "Managed" means the account is registered AND (is not the
    configured account, or has a live worker engine). A configured
    account WITH a worker is managed too: its engine lives in the
    worker, not in this process, so grading the singleton would
    report a stopped engine that can never start. A configured
    account WITHOUT a worker keeps the singleton fallback (e.g.
    1394844: configured, no worker, stopped). An unknown id is not
    managed either, so the pre-existing singleton fallback (which
    the route tests rely on) is preserved. An unreadable registry
    is not managed: the caller falls back to the local engine
    rather than guessing.
    """
    account_id = str(account_id or "").strip()
    if not account_id:
        return None
    try:
        from core.config import settings as _settings
        from persistence.repositories_accounts import (
            AccountRegistryRepository,
        )

        row = AccountRegistryRepository().get(account_id)
    except Exception:  # noqa: BLE001 - an unreadable registry is not managed
        return None
    if not isinstance(row, dict):
        return None
    login = str(row.get("venue_login") or "").strip()
    server = str(row.get("venue_server") or "").strip()
    if not login or not server:
        return None
    cfg_login = str(getattr(_settings.mt5, "login", 0) or "").strip()
    cfg_server = str(getattr(_settings.mt5, "server", "") or "").strip()
    if login == cfg_login and server.casefold() == cfg_server.casefold():
        # The configured account is managed too when it has a live
        # worker engine (see has_live_worker_engine above); without
        # one the singleton fallback stays.
        if not has_live_worker_engine(account_id):
            return None
    return row


def _worker_engine_readiness(account_id: str,
                             row: Dict[str, Any]) -> Dict[str, Any]:
    """The readiness of a managed account's worker-hosted engine.

    The backend has no engine for this account and no reconciliation
    evidence for it, so it asks the worker -- the only process that
    can measure the gate. A worker that cannot be reached is a red
    gate, never a reason to grade the singleton instead: the payload
    below names the worker as the refusal. A worker that answers
    returns its own readiness verbatim (it already carries the same
    shape: armed, would_start, launch_checks, refusals, status).
    """
    login = str(row.get("venue_login") or "").strip()
    server = str(row.get("venue_server") or "").strip()
    armed = mt5_live_armed()
    cleared = promotion_cleared_strategies(venue="mt5")
    quarantined = quarantined_strategies()
    from accounts.live_authorization import account_live_authorizations

    account_authorization = account_live_authorizations.configured_status(
        login=login, server=server)
    refusals = ([] if armed else ["MT5_LIVE_TRADING is not enabled"])
    if not account_authorization["authorized"]:
        refusals.append(account_authorization["reason"])
    if not cleared:
        refusals.extend(
            ["no strategy is at the paper/production stage"] + [
                f"quarantined: {q['strategy_id']} ({q['reason']})"
                for q in quarantined])
    base_status = {"running": False, "connected": False,
                   "available": False, "login": login, "server": server,
                   "last_stop": None}

    def _unreachable(reason: str) -> Dict[str, Any]:
        return {
            "armed": armed,
            "arm_flag": "MT5_LIVE_TRADING",
            "promotion_cleared": cleared,
            "promotion_cleared_count": len(cleared),
            "quarantined": quarantined,
            "eligible_stages": list(ORDER_ELIGIBLE_STAGES),
            "would_start": False,
            "launch_checks": [],
            "account_authorization": {
                "authorized": account_authorization["authorized"],
                "reason": account_authorization["reason"],
                "account_environment": account_authorization.get(
                    "account_environment"),
            },
            "refusals": [*refusals, reason],
            "status": dict(base_status),
        }

    try:
        from execution.worker_client import (
            WorkerClient,
            endpoint_for,
        )

        endpoint = endpoint_for(account_id)
        if endpoint is None:
            return _unreachable(
                f"no worker recorded for account {account_id}")
        payload = WorkerClient(endpoint).engine_status()
    except Exception as exc:  # noqa: BLE001 - an unreadable worker is a red gate
        return _unreachable(
            f"worker engine state unavailable "
            f"({type(exc).__name__}: {exc})")
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        detail = ""
        if isinstance(payload, dict):
            detail = str(payload.get("error") or "")
        return _unreachable(
            "worker engine state unavailable"
            + (f": {detail}" if detail else ""))
    return payload


def live_engine_readiness_for_engine(
        engine: "LiveEngine", account_id: Optional[str] = None, *,
        evaluation_store: Any = None) -> Dict[str, Any]:
    """The readiness of one known engine, measured in this process.

    The worker calls this directly for its own engine: it must never
    call ``live_engine_readiness`` (which would proxy back to itself
    over HTTP). The backend calls it for the singleton / a locally
    registered engine. The launch checks grade the engine's own
    account (its adapter's login/server, via
    ``_launch_check_kwargs``), never the configured account.
    """
    from accounts.live_authorization import account_live_authorizations
    from operations.launch import collect_mt5_runtime_checks

    cleared = promotion_cleared_strategies(venue="mt5")
    quarantined = quarantined_strategies()
    armed = mt5_live_armed()
    # No terminal adapter (cloud): the engine has no MT5 identity to
    # check, so the authorization reads as unauthorized -- a refusal,
    # never a crash on engine.adapter.login. A real adapter still
    # reports its own login/server unchanged.
    adapter = getattr(engine, "adapter", None)
    if adapter is None:
        adapter_login, adapter_server = "", ""
    else:
        adapter_login = getattr(adapter, "login", "") or ""
        adapter_server = getattr(adapter, "server", "") or ""
    account_authorization = account_live_authorizations.configured_status(
        login=adapter_login,
        server=adapter_server,
    )
    launch_kwargs: Dict[str, Any] = {}
    launch_kwargs_fn = getattr(engine, "_launch_check_kwargs", None)
    if callable(launch_kwargs_fn):
        launch_kwargs = launch_kwargs_fn()
    launch_checks = (
        collect_mt5_runtime_checks(
            engine=engine, eligible_strategies=cleared,
            evaluation_store=evaluation_store, **launch_kwargs)
        if armed and cleared else [])
    launch_blockers = [check for check in launch_checks if not check["ok"]]
    refusals = ([] if armed else ["MT5_LIVE_TRADING is not enabled"])
    if not account_authorization["authorized"]:
        refusals.append(account_authorization["reason"])
    if not cleared:
        refusals.extend(
            ["no strategy is at the paper/production stage"] + [
                f"quarantined: {q['strategy_id']} ({q['reason']})"
                for q in quarantined])
    refusals.extend(
        f"{check['id']}: {check['detail']}" for check in launch_blockers)
    return {
        "armed": armed,
        "arm_flag": "MT5_LIVE_TRADING",
        "promotion_cleared": cleared,
        "promotion_cleared_count": len(cleared),
        "quarantined": quarantined,
        "eligible_stages": list(ORDER_ELIGIBLE_STAGES),
        "would_start": bool(
            armed and cleared and not launch_blockers
            and account_authorization["authorized"]),
        "launch_checks": launch_checks,
        "account_authorization": {
            "authorized": account_authorization["authorized"],
            "reason": account_authorization["reason"],
            "account_environment": account_authorization.get(
                "account_environment"),
        },
        "refusals": refusals,
        "status": (engine.status() if adapter is not None else {
            "running": False, "connected": False, "available": False,
            "login": "", "server": ""}),
    }


#: Readiness is a read-only display payload (GET /mt5/engine and the
#: live-state snapshot), never an order gate.  Under memory pressure a
#: single computation can take seconds and concurrent monitors queued
#: behind each other until unrelated routes timed out (2026-12-22
#: investigation: /mt5/engine requests of 10-123s starved the CEX
#: probe's 10s budget).  A short TTL cache with per-account
#: single-flight collapses that stampede to one computation; the age
#: is reported in the payload so a cached read is never passed off as
#: a fresh measurement.
READINESS_CACHE_TTL_S = 5.0
_readiness_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_readiness_locks: Dict[str, threading.Lock] = {}
_readiness_cache_guard = threading.Lock()
_readiness_clock = time.monotonic


def _readiness_cache_clear() -> None:
    """Drop every cached readiness payload (tests / explicit refresh)."""
    with _readiness_cache_guard:
        _readiness_cache.clear()


def _readiness_gate_fingerprint() -> Tuple[Any, ...]:
    """Cheap governing inputs that must invalidate a cached payload.

    The arm flag, the promotion-cleared set and the quarantine set are
    governance state: a payload computed before the operator armed (or
    disarmed) live trading, or before a clearance/quarantine change,
    must never be served as current readiness inside the TTL window.
    Reading them is a registry-file parse -- far cheaper than the
    launch checks the cache exists to collapse -- so they ride in the
    cache key instead of waiting for expiry.
    """
    return (
        mt5_live_armed(),
        tuple(promotion_cleared_strategies(venue="mt5")),
        tuple((q.get("strategy_id", ""), q.get("reason", ""))
              for q in quarantined_strategies()),
    )


def _readiness_lock_for(key: str) -> threading.Lock:
    with _readiness_cache_guard:
        lock = _readiness_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _readiness_locks[key] = lock
        return lock


def _live_engine_readiness_uncached(
        account_id: Optional[str] = None, *,
        evaluation_store: Any = None) -> Dict[str, Any]:
    """The GET /mt5/engine payload, shared by the route and the Phase 1 bridge.

    Read-only: arm state, promotion-cleared strategies, launch evidence
    (including the §5.6 real-account evaluation gate, via
    ``collect_mt5_runtime_checks``), and engine status. No position,
    credential, or order data. The snapshot builder
    (``operations.live_state``) calls this instead of duplicating the
    route's assembly, so the site and the API can never disagree about
    what "ready" means.

    A managed account is proxied to its worker
    (``_worker_engine_readiness``): the backend cannot measure a gate
    for a terminal it does not hold. The managed check comes first
    on purpose: the singleton is registered under the configured
    account's id, so a locally registered engine must never shadow
    a worker-hosted one. An unknown id keeps the pre-existing
    singleton fallback.
    """
    if account_id:
        managed = managed_account_row(account_id)
        if managed is not None:
            return _worker_engine_readiness(account_id, managed)
    engine = (resolve_live_engine(account_id) if account_id
              else live_engine)
    return live_engine_readiness_for_engine(
        engine, account_id, evaluation_store=evaluation_store)


def live_engine_readiness(account_id: Optional[str] = None, *,
                          evaluation_store: Any = None) -> Dict[str, Any]:
    """Cached, single-flight ``_live_engine_readiness_uncached``.

    Concurrent callers for the same account share one computation
    instead of queueing duplicate launch checks behind each other.
    An explicit ``evaluation_store`` bypasses the cache: a caller
    supplying its own evidence store is asking for a measurement
    against that store, not the shared display payload.  Every
    return is a deep copy, so a caller mutating its payload can
    never poison the cached one, and ``readiness_cache`` names the
    hit and the payload's age honestly.
    """
    import copy

    if evaluation_store is not None:
        result = _live_engine_readiness_uncached(
            account_id, evaluation_store=evaluation_store)
        result["readiness_cache"] = {
            "hit": False, "age_s": 0.0, "ttl_s": READINESS_CACHE_TTL_S,
            "bypassed": "evaluation_store"}
        return result
    key = repr((account_id or "", _readiness_gate_fingerprint()))
    now = _readiness_clock()
    with _readiness_cache_guard:
        entry = _readiness_cache.get(key)
    if entry is not None and now - entry[0] < READINESS_CACHE_TTL_S:
        result = copy.deepcopy(entry[1])
        result["readiness_cache"] = {
            "hit": True, "age_s": round(now - entry[0], 3),
            "ttl_s": READINESS_CACHE_TTL_S}
        return result
    with _readiness_lock_for(key):
        # Re-check inside the lock: a concurrent caller may have
        # computed while this one waited (the single-flight point).
        now = _readiness_clock()
        with _readiness_cache_guard:
            entry = _readiness_cache.get(key)
        if entry is not None and now - entry[0] < READINESS_CACHE_TTL_S:
            result = copy.deepcopy(entry[1])
            result["readiness_cache"] = {
                "hit": True, "age_s": round(now - entry[0], 3),
                "ttl_s": READINESS_CACHE_TTL_S}
            return result
        computed = _live_engine_readiness_uncached(account_id)
        with _readiness_cache_guard:
            _readiness_cache[key] = (_readiness_clock(),
                                     copy.deepcopy(computed))
        computed["readiness_cache"] = {
            "hit": False, "age_s": 0.0, "ttl_s": READINESS_CACHE_TTL_S}
        return computed


# The paper watch is a SECOND ENGINE IN THIS PROCESS, never a second process.
#
# `scripts/paper_engine.py` proved a standalone runner can cycle the pipeline
# against real MT5 candles, and was then deleted: a separate process means a
# separate `MarketPlane` singleton, a separate `state` and a separate
# opportunity board, so every paper fill it made was invisible to
# /system/health, /opportunities, /performance and the dashboard. That is
# exactly the "two canonical states" outcome 28.1 forbids, and it would have
# been invisible rather than loud, which is the dangerous kind.
#
# In-process the paper desk therefore shares ONE market plane, ONE canonical
# state and ONE audit trail with the API - and `paper=True` gives every
# approved candidate a `PaperExecutor`, so the loop is real and the venue is
# never touched. The boot path re-asserts it after every reboot exactly like
# the mt5 rail (scripts/ensure_backend.py --start-paper-sync).
paper_engine = LiveEngine(paper=True, htf_timeframe="H1",
                          ledger_name="position_manager_paper.json")
