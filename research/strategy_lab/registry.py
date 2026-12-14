"""Strategy Registry (STRATEGY_LAB_SPEC.md 7.6).

Promotion is a guarded state machine: RESEARCH -> CANDIDATE -> VALIDATED ->
PAPER -> PRODUCTION, with QUARANTINED as a demotion sink. Every transition is
a recorded history line so runtime consumption can prove provenance.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from contextlib import contextmanager
from typing import Dict, Iterator, List, Optional

from .contracts import (
    PromotionStage,
    StrategyFamily,
    StrategyRegistryEntry,
    TOKENIZED_EQUITY_INSTRUMENT_TYPE,
    UNKNOWN_INSTRUMENT_TYPE,
    VENUE_CEX,
    VENUE_MATCH_TRADER,
    VENUE_MT5,
    VENUE_UNKNOWN,
    ValidationReport,
    classify_venue,
    classify_instrument_type,
)

_NON_BINDABLE_TOKENIZED_STAGES = {
    PromotionStage.VALIDATED,
    PromotionStage.PAPER,
    PromotionStage.PRODUCTION,
}


def _fsync_directory(directory: str) -> None:
    """Best-effort fsync of a directory entry; never raises.

    On Windows a directory cannot be opened for fsync, so this is a
    no-op there (the OSError is swallowed). The rename below is
    already atomic without it; the directory fsync only hardens the
    entry against an OS crash on platforms that support it.
    """
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


#: Bounded retry policy for the Windows sharing-violation helpers below:
#: 12 attempts, first delay 0.1s, doubling to a 2.0s cap -- up to ~17s
#: of total waiting. Cycle 1 of the lab auto-generation run (2026-12-06)
#: proved the old 20 x 50ms = 1s bound too short: a sharing violation
#: held the destination for over a second (a scanner locking the
#: freshly rewritten ~1MB registry, most likely) and all 20 attempts
#: failed. The bound stays finite and the failure still raises loudly.
_RETRY_ATTEMPTS = 12
_RETRY_INITIAL_DELAY = 0.1
_RETRY_BACKOFF = 2.0
_RETRY_MAX_DELAY = 2.0


def _replace_with_retry(src: str, dst: str, attempts: int = _RETRY_ATTEMPTS,
                        initial_delay: float = _RETRY_INITIAL_DELAY,
                        backoff: float = _RETRY_BACKOFF,
                        max_delay: float = _RETRY_MAX_DELAY) -> None:
    """os.replace with a bounded retry on Windows sharing violations.

    On Windows a replace fails with PermissionError while another
    process holds the destination open (a reader mid-load, or a
    scanner locking a freshly rewritten file). The hold can last
    seconds, so the retry backs off exponentially up to ~17s total;
    after the bound it still raises loudly, exactly as a failed write
    did. Only PermissionError is retried -- any other failure raises at
    once, and the caller still unlinks the temp file.
    """
    last_error = None
    delay = initial_delay
    for _ in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError as exc:
            last_error = exc
            time.sleep(delay)
            delay = min(delay * backoff, max_delay)
    raise last_error


def _read_json_with_retry(path: str, attempts: int = _RETRY_ATTEMPTS,
                          initial_delay: float = _RETRY_INITIAL_DELAY,
                          backoff: float = _RETRY_BACKOFF,
                          max_delay: float = _RETRY_MAX_DELAY) -> list:
    """Read and parse a JSON file, retrying transient Windows opens.

    On Windows, opening a file mid-rename (another process's
    os.replace) fails with PermissionError, and a scanner can hold a
    freshly rewritten file for seconds. The retry backs off
    exponentially up to ~17s total; after the bound it still raises
    loudly, exactly as a plain open did. Only PermissionError is
    retried -- a missing file, a torn JSON document, or any other
    failure raises at once.
    """
    last_error = None
    delay = initial_delay
    for _ in range(attempts):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except PermissionError as exc:
            last_error = exc
            time.sleep(delay)
            delay = min(delay * backoff, max_delay)
    raise last_error


def _atomic_write_json(path: str, payload: list) -> None:
    """Write JSON atomically: temp file in the same directory, flush +
    fsync, then os.replace() onto the target.

    A crash (or an exception) mid-write leaves the previous file
    intact and parseable -- the torn write only ever touches the temp
    file, which is removed on failure. A write failure still raises
    loudly, exactly as the old direct write did; nothing is swallowed
    except the directory fsync, which is best-effort by design.

    This guarantees the file always parses.

    Mirrors the same helper in model_registry.py -- the two
    registries deliberately share no imports. It does NOT serialize
    concurrent updates: two processes saving different states can
    still lose one update (last-writer-wins). A lock is a separate
    decision.
    """
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp-", suffix=".json",
                                    dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        _replace_with_retry(tmp_path, path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    _fsync_directory(directory)


def entry_from_dict(d: Dict) -> StrategyRegistryEntry:
    """Build one registry entry from a stored dict (shared builder).

    The single construction site for ``StrategyRegistry.load()`` and
    ``PriorProvider.load()`` so the two readers cannot drift apart.
    A stored venue of ``mt5``/``cex``/``match-trader`` is kept as-is;
    a missing venue
    is derived from the asset (all pre-venue rows are MT5-leg); a
    stored-but-invalid venue stays ``unknown`` -- fail-closed, never
    silently re-derived.

    Timeframe (lab-live ICT alignment): a stored ``timeframe`` is
    kept as recorded; a missing one reads as ``legacy_m1_trigger``
    -- the entry was validated on the historical M15-setup /
    M1-trigger form with no frame in its identity. The stage is
    frozen exactly as stored (no demotion, no relabel of history);
    promotion and clearance of a legacy entry are blocked by name
    until a tagged M15/H1 revalidation exists as a new entry.
    """
    from .cost_model import LEGACY_TIMEFRAME
    stored_frame = str(d.get("timeframe") or "").strip()
    entry_timeframe = (
        LEGACY_TIMEFRAME
        if not stored_frame
        or stored_frame.lower() == LEGACY_TIMEFRAME
        else stored_frame.upper())
    venue_raw = str(d.get("venue") or "").strip().lower()
    if venue_raw in (VENUE_MT5, VENUE_CEX, VENUE_MATCH_TRADER):
        venue = venue_raw
    elif venue_raw == "":
        venue = classify_venue(d["asset"])
    else:
        venue = VENUE_UNKNOWN
    return StrategyRegistryEntry(
        strategy_id=d["strategy_id"],
        variant_hash=d["variant_hash"],
        family=StrategyFamily(d["family"]),
        asset=d["asset"],
        stage=PromotionStage(d["stage"]),
        validation=ValidationReport(**d["validation"])
        if d.get("validation") else None,
        history=list(d.get("history", [])),
        live_performance=d.get("live_performance") or {},
        instrument_type=str(
            d.get("instrument_type") or "unknown").strip().lower(),
        venue=venue,
        cost_model=(dict(d["cost_model"])
                    if isinstance(d.get("cost_model"), dict) else None),
        timeframe=entry_timeframe,
    )


class StrategyRegistry:
    def __init__(self, path: Optional[str] = None) -> None:
        self.path = path
        self._entries: Dict[str, StrategyRegistryEntry] = {}
        self._defer_depth = 0
        self._deferred_dirty = False

    # ------------------------------------------------------------------
    def register(self, strategy_id: str, variant_hash: str,
                 family: StrategyFamily, asset: str,
                 initial: PromotionStage = PromotionStage.RESEARCH,
                 validation: Optional[ValidationReport] = None,
                 instrument_type: str = "unknown",
                 venue: str = "mt5",
                 cost_model: Optional[Dict] = None,
                 timeframe: Optional[str] = None,
                 ) -> StrategyRegistryEntry:
        requested_type = str(instrument_type or "unknown").strip().lower()
        requested_venue = str(venue or "mt5").strip().lower()
        # Generation frame: explicit wins; otherwise the tagged
        # suffix of the strategy_id; otherwise legacy. A legacy
        # entry may register (history is recorded honestly) but can
        # never promote or clear -- see promotion_block_reason.
        from .cost_model import (
            LEGACY_TIMEFRAME, timeframe_of_strategy_id)
        requested_frame = str(timeframe or "").strip().upper()
        if not requested_frame:
            requested_frame = (
                timeframe_of_strategy_id(strategy_id)
                or LEGACY_TIMEFRAME)
        elif requested_frame.lower() == LEGACY_TIMEFRAME:
            requested_frame = LEGACY_TIMEFRAME
        if requested_venue not in (VENUE_MT5, VENUE_CEX):
            raise ValueError(
                "venue must be 'mt5' or 'cex', got %r" % venue)
        if requested_type == UNKNOWN_INSTRUMENT_TYPE:
            # No type given: derive it from the asset symbol. An explicit
            # type still wins; only a genuinely unclassifiable asset stays
            # "unknown" (and stays barred from paper/production).
            requested_type = classify_instrument_type(asset)
        if strategy_id in self._entries:
            entry = self._entries[strategy_id]
            current_type = str(
                entry.instrument_type or UNKNOWN_INSTRUMENT_TYPE
            ).strip().lower()
            effective_type = (
                requested_type if requested_type != UNKNOWN_INSTRUMENT_TYPE
                else current_type)
            if requested_type != "unknown":
                if (current_type not in ("", UNKNOWN_INSTRUMENT_TYPE)
                        and current_type != requested_type):
                    raise ValueError(
                        f"strategy {strategy_id} already has instrument_type "
                        f"{entry.instrument_type!r}; refusing to replace it "
                        f"with {requested_type!r}")
                if (requested_type == TOKENIZED_EQUITY_INSTRUMENT_TYPE
                        and entry.stage in _NON_BINDABLE_TOKENIZED_STAGES):
                    raise ValueError(
                        "cannot classify an already validated or live-stage "
                        "strategy as tokenized_equity; quarantine it first")
            if entry.stage is PromotionStage.RESEARCH and initial is not PromotionStage.RESEARCH:
                if (effective_type == TOKENIZED_EQUITY_INSTRUMENT_TYPE
                        and initial in _NON_BINDABLE_TOKENIZED_STAGES):
                    raise ValueError(
                        "tokenized_equity strategies cannot register at a "
                        "validated or live-eligible stage")
                if (effective_type == UNKNOWN_INSTRUMENT_TYPE
                        and initial in (PromotionStage.PAPER,
                                        PromotionStage.PRODUCTION)):
                    raise ValueError(
                        "strategies with unknown instrument_type cannot "
                        "register at a live-eligible stage")
                # Re-registering at a higher stage is a promotion;
                # a legacy entry cannot take it (see
                # promotion_block_reason). Initial registration of
                # a new entry at a recorded stage stays provenance.
                from .cost_model import (
                    promotion_block_reason_for_timeframe)
                frame_reason = promotion_block_reason_for_timeframe(
                    entry.timeframe or requested_frame)
                if frame_reason:
                    raise ValueError(
                        "%s: %s cannot move to %s without a tagged "
                        "M15/H1 revalidation"
                        % (frame_reason, strategy_id, initial.value))
                entry.stage = initial
            if requested_type != UNKNOWN_INSTRUMENT_TYPE:
                entry.instrument_type = requested_type
            current_venue = str(entry.venue or VENUE_UNKNOWN).strip().lower()
            if (current_venue in (VENUE_MT5, VENUE_CEX)
                    and current_venue != requested_venue):
                raise ValueError(
                    f"strategy {strategy_id} already has venue "
                    f"{entry.venue!r}; refusing to replace it "
                    f"with {requested_venue!r}")
            if current_venue not in (VENUE_MT5, VENUE_CEX):
                entry.venue = requested_venue
            current_frame = str(entry.timeframe or "").strip()
            if (current_frame and current_frame != LEGACY_TIMEFRAME
                    and requested_frame != LEGACY_TIMEFRAME
                    and current_frame.upper() != requested_frame):
                raise ValueError(
                    f"strategy {strategy_id} already has timeframe "
                    f"{entry.timeframe!r}; refusing to replace it "
                    f"with {requested_frame!r} -- a tagged "
                    "revalidation is a new entry, never a relabel")
            if not current_frame:
                entry.timeframe = requested_frame
            entry.history.append(f"registered#{initial.value}")
            if cost_model is not None:
                self._apply_cost_tag(entry, cost_model)
            self._save()
            return entry
        if (requested_type == TOKENIZED_EQUITY_INSTRUMENT_TYPE
                and initial in _NON_BINDABLE_TOKENIZED_STAGES):
            raise ValueError(
                "tokenized_equity strategies cannot register at a validated "
                "or live-eligible stage")
        if (requested_type == UNKNOWN_INSTRUMENT_TYPE
                and initial in (PromotionStage.PAPER, PromotionStage.PRODUCTION)):
            raise ValueError(
                "strategies with unknown instrument_type cannot register at a "
                "live-eligible stage")
        entry = StrategyRegistryEntry(
            strategy_id=strategy_id,
            variant_hash=variant_hash,
            family=family,
            asset=asset,
            stage=initial,
            validation=validation,
            history=[f"registered#{initial.value}"],
            instrument_type=requested_type,
            venue=requested_venue,
            cost_model=(dict(cost_model)
                        if isinstance(cost_model, dict) else None),
            timeframe=requested_frame,
        )
        if entry.cost_model is not None:
            from .cost_model import cost_history_line
            entry.history.append(cost_history_line(entry.cost_model))
        self._entries[strategy_id] = entry
        self._save()
        return entry

    @staticmethod
    def _apply_cost_tag(entry: StrategyRegistryEntry,
                        cost_model: Dict) -> bool:
        """Store a fee-assumption tag on an entry; history names it.

        Label only, never a stage move. Re-tagging with the same
        assumption is a no-op (no duplicate history line); a
        changed assumption replaces the tag and is recorded, so
        the entry's net numbers always carry the latest context
        and the change itself stays auditable.
        """
        from .cost_model import cost_history_line

        tag = dict(cost_model)
        if entry.cost_model == tag:
            return False
        entry.cost_model = tag
        entry.history.append(cost_history_line(tag))
        return True

    def tag_cost_model(self, strategy_id: str,
                       cost_model: Dict) -> bool:
        """Tag one entry with its fee assumption (see _apply_cost_tag)."""
        entry = self._entries.get(strategy_id)
        if entry is None:
            return False
        changed = self._apply_cost_tag(entry, cost_model)
        if changed:
            self._save()
        return changed

    def refresh_instrument_type(self, strategy_id: str) -> Optional[str]:
        """Re-derive one entry's instrument type from its asset symbol.

        Only fills in rows the classifier can now read: a row whose
        stored type is ``unknown`` and whose asset classifies to
        something else gets the derived type (and a history line).
        Every other row is left untouched -- an explicit type still
        wins, and a genuinely unclassifiable asset stays ``unknown``.

        This is the one-time repair for rows registered before the
        classifier existed (the 2026-11-27 forex expansion): the lab
        run only registers *new* strategies, so pre-existing rows
        never get their type re-derived through the run path. The
        change is a label only -- it never moves a stage, so no
        strategy becomes promotion-eligible by itself; promotion
        still needs a passing report and an explicit operator action.
        """
        entry = self._entries.get(strategy_id)
        if entry is None:
            return None
        current = str(entry.instrument_type or "").strip().lower()
        if current not in ("", UNKNOWN_INSTRUMENT_TYPE):
            return None
        derived = classify_instrument_type(entry.asset)
        if derived in ("", UNKNOWN_INSTRUMENT_TYPE):
            return None
        entry.instrument_type = derived
        entry.history.append(f"reclassify#{derived}")
        self._save()
        return derived

    def refresh_venue(self, strategy_id: str) -> Optional[str]:
        """Re-derive one entry's venue from its asset symbol.

        Mirror of ``refresh_instrument_type``: only fills in rows
        whose stored venue is missing or invalid and whose asset
        classifies cleanly. Every other row is left untouched --
        an explicit venue still wins. The change is a label only;
        it never moves a stage.
        """
        entry = self._entries.get(strategy_id)
        if entry is None:
            return None
        current = str(entry.venue or "").strip().lower()
        if current in (VENUE_MT5, VENUE_CEX, VENUE_MATCH_TRADER):
            return None
        derived = classify_venue(entry.asset)
        if derived in ("", VENUE_UNKNOWN):
            return None
        entry.venue = derived
        entry.history.append(f"reclassify_venue#{derived}")
        self._save()
        return derived

    def get(self, strategy_id: str) -> Optional[StrategyRegistryEntry]:
        return self._entries.get(strategy_id)

    def list(self, stage: Optional[PromotionStage] = None) -> List[StrategyRegistryEntry]:
        entries = list(self._entries.values())
        if stage is not None:
            entries = [e for e in entries if e.stage is stage]
        return entries

    # ------------------------------------------------------------------
    def promote(self, strategy_id: str,
                validation: Optional[ValidationReport] = None) -> bool:
        """Move one stage up (VALIDATED requires a passing report)."""
        entry = self._entries.get(strategy_id)
        if entry is None:
            return False
        if entry.stage is PromotionStage.PRODUCTION:
            return False
        nxt = {
            PromotionStage.RESEARCH: PromotionStage.CANDIDATE,
            PromotionStage.CANDIDATE: PromotionStage.VALIDATED,
            PromotionStage.VALIDATED: PromotionStage.PAPER,
            PromotionStage.PAPER: PromotionStage.PRODUCTION,
        }.get(entry.stage)
        if nxt is None:
            return False
        if self.promotion_block_reason(strategy_id):
            return False
        if nxt is PromotionStage.VALIDATED and (validation is None or not validation.passed):
            return False
        entry.stage = nxt
        if validation is not None:
            entry.validation = validation
        entry.history.append(f"promote#{nxt.value}")
        self._save()
        return True

    def promotion_block_reason(self, strategy_id: str) -> Optional[str]:
        """Return the registry's explicit veto for the next stage, if any."""
        entry = self._entries.get(strategy_id)
        if entry is None:
            return None
        if entry.stage is PromotionStage.QUARANTINED:
            target = self._last_promoted_stage(entry)
        else:
            target = {
                PromotionStage.RESEARCH: PromotionStage.CANDIDATE,
                PromotionStage.CANDIDATE: PromotionStage.VALIDATED,
                PromotionStage.VALIDATED: PromotionStage.PAPER,
                PromotionStage.PAPER: PromotionStage.PRODUCTION,
            }.get(entry.stage)
        instrument_type = str(entry.instrument_type or "").strip().lower()
        if (instrument_type == TOKENIZED_EQUITY_INSTRUMENT_TYPE
                and target in _NON_BINDABLE_TOKENIZED_STAGES):
            return "tokenized_equity_research_only"
        if (instrument_type in ("", UNKNOWN_INSTRUMENT_TYPE)
                and target in (PromotionStage.PAPER, PromotionStage.PRODUCTION)):
            return "instrument_type_unknown_research_only"
        venue = str(entry.venue or "").strip().lower()
        if (venue not in (VENUE_MT5, VENUE_CEX)
                and target in (PromotionStage.PAPER, PromotionStage.PRODUCTION)):
            return "venue_unknown_research_only"
        # Lab-live ICT alignment: a legacy (untagged M1-trigger)
        # entry's stage is frozen as recorded. Any promotion --
        # including reinstatement to a formerly held stage -- is
        # blocked by name until a tagged M15/H1 revalidation
        # exists as a new entry. Demotion/quarantine stay open:
        # governance can always move a legacy entry down.
        from .cost_model import promotion_block_reason_for_timeframe
        frame_reason = promotion_block_reason_for_timeframe(
            entry.timeframe)
        if frame_reason:
            return frame_reason
        return None

    def clearance_block_reason(self, strategy_id: str) -> Optional[str]:
        """Named veto on clearing this entry, if any.

        Mirror of the promotion guard for the clearance file: a
        legacy entry cannot become cleared on M1-trigger evidence;
        clearance needs a tagged M15/H1 revalidation (a new entry).
        An entry already cleared before the alignment (December
        v1/v3) is untouched by this guard -- it blocks becoming
        cleared, never reads or withdraws an existing clearance.
        """
        entry = self._entries.get(strategy_id)
        if entry is None:
            return None
        from .cost_model import clearance_block_reason_for_timeframe
        return clearance_block_reason_for_timeframe(entry.timeframe)

    def demote(self, strategy_id: str, reason: str) -> bool:
        """Demote any stage straight into QUARANTINED (governed sink)."""
        entry = self._entries.get(strategy_id)
        if entry is None or entry.stage is PromotionStage.QUARANTINED:
            return False
        entry.stage = PromotionStage.QUARANTINED
        entry.history.append(f"quarantine#{reason}")
        self._save()
        return True

    def step_down(self, strategy_id: str, reason: str) -> bool:
        """Move exactly one stage down (never into QUARANTINED).

        production -> paper -> validated -> candidate -> research. The
        bottom (research) and the quarantine sink have no step down:
        research is already the lowest stage, and a quarantined strategy
        leaves only via reinstate() on a passing report. Unlike demote(),
        which is the governed sink for a failing report, step_down() is
        the governed way back for a strategy whose evidence no longer
        supports its stage (e.g. a retest failure) without condemning it.
        The reason is carried by the caller (ReviewLoop log, change-request
        history); the registry history line records the new stage only,
        matching promote#<stage>.
        """
        entry = self._entries.get(strategy_id)
        if entry is None:
            return False
        prev = {
            PromotionStage.PRODUCTION: PromotionStage.PAPER,
            PromotionStage.PAPER: PromotionStage.VALIDATED,
            PromotionStage.VALIDATED: PromotionStage.CANDIDATE,
            PromotionStage.CANDIDATE: PromotionStage.RESEARCH,
        }.get(entry.stage)
        if prev is None:
            return False
        entry.stage = prev
        entry.history.append(f"demote#{prev.value}")
        self._save()
        return True

    def reinstate(self, strategy_id: str,
                  validation: Optional[ValidationReport] = None) -> bool:
        """Restore a quarantined strategy to the stage it actually held.

        QUARANTINED has no automatic exit, and that is deliberate: a failing
        report must never sit next to a live stage. But a sink with no exit is
        a one-way door -- a revalidation run under a stricter drawdown cap can
        pull a live strategy out of the market, and then nothing in the system
        can bring it back, so the desk stays silent with no governed way out.

        The reinstatement is therefore explicit and evidence-bound: the caller
        supplies a passing report (scored under the policy in force now), and
        the restored stage is the last stage this strategy was actually
        promoted into -- read from its own history, never invented.
        """
        entry = self._entries.get(strategy_id)
        if entry is None or entry.stage is not PromotionStage.QUARANTINED:
            return False
        if validation is None or not validation.passed:
            return False
        target = self._last_promoted_stage(entry)
        if target is None:
            return False
        if self.promotion_block_reason(strategy_id):
            return False
        entry.stage = target
        entry.validation = validation
        entry.history.append(f"reinstate#{target.value}")
        self._save()
        return True

    @staticmethod
    def _last_promoted_stage(entry: "StrategyRegistryEntry") -> Optional[PromotionStage]:
        """The last stage this strategy was promoted into, from its history."""
        for tag in reversed(entry.history):
            if tag.startswith("promote#"):
                try:
                    return PromotionStage(tag.split("#", 1)[1])
                except ValueError:
                    continue
        return None

    def attach_validation(self, strategy_id: str,
                          validation: ValidationReport) -> bool:
        entry = self._entries.get(strategy_id)
        if entry is None:
            return False
        entry.validation = validation
        # A failing report must never coexist with a live stage. The start gate
        # reads the stage only, while the order path (`PriorProvider`) exposes a
        # strategy only when its report passed -- so leaving a PAPER/PRODUCTION
        # entry with a failing report makes the two gates disagree: the engine
        # reports strategies "promotion-cleared" that can never be linked, and
        # every candidate is then refused for lacking a live-stage prior. Demote
        # to the governed sink in the same write so the registry cannot
        # advertise a strategy the order path will always reject.
        if (not validation.passed
                and entry.stage in (PromotionStage.VALIDATED,
                                    PromotionStage.PAPER,
                                    PromotionStage.PRODUCTION)):
            entry.stage = PromotionStage.QUARANTINED
            entry.history.append("quarantine#revalidation_failed")
        self._save()
        return True

    def attach_live_performance(self, strategy_id: str, stats: Dict) -> bool:
        """Attach real executed-performance metadata (L3 appendix B).

        Never a stage transition: promotion stays governed. This only records
        what the Experience Ledger observed live so the next lab scan sees
        real (not simulated) economics alongside the validation report.
        """
        entry = self._entries.get(strategy_id)
        if entry is None:
            return False
        entry.live_performance = dict(stats)
        entry.history.append(f"live_feed#{stats.get('fed_at', '')}")
        self._save()
        return True

    # ------------------------------------------------------------------
    @contextmanager
    def batch_saves(self) -> Iterator[None]:
        """Defer _save() until the block exits, then write at most once.

        The lab syncs up to 24 variants per asset, and each variant
        used to trigger up to three full rewrites of the ~1MB registry
        (register, attach_validation, promote). Every rewrite is a
        fresh temp file + fsync + os.replace, so one asset produced
        ~72 contention windows against the live feed's own re-saves --
        and cycle 1 of the auto-generation run (2026-12-06) lost two
        assets to a sharing violation that outlasted the replace
        retry. Batching collapses each variant (and each asset, when
        nested) to a single write at the outermost exit.

        The flush happens even when the block raises: that matches the
        old behaviour, where mutations before the failure point were
        already on disk. The atomic write still guarantees the file
        parses. Re-entrant: nested blocks only flush at the outermost
        exit. This is a write-coalescing device only -- it does NOT
        serialize concurrent updates (last-writer-wins stands; a lock
        is a separate decision).
        """
        self._defer_depth += 1
        try:
            yield
        finally:
            self._defer_depth -= 1
            if self._defer_depth == 0 and self._deferred_dirty:
                self._deferred_dirty = False
                self._save()

    def _save(self) -> None:
        if not self.path:
            return
        if self._defer_depth > 0:
            self._deferred_dirty = True
            return
        _atomic_write_json(
            self.path, [e.as_dict() for e in self._entries.values()])

    def load(self, path: Optional[str] = None) -> int:
        self.path = path or self.path
        if not self.path or not os.path.exists(self.path):
            return 0
        data = _read_json_with_retry(self.path)
        for d in data:
            entry = entry_from_dict(d)
            self._entries[entry.strategy_id] = entry
        return len(data)
