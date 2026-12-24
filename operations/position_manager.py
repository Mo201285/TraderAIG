"""Position manager: live SL/TP management for open positions.

Applies deterministic management rules to open positions every cycle:

  * Breakeven lock — once price moves >= 1R in favour, move SL to entry
  * Ladder TP     — close partial volume at TP2 (ladder middle level)

Each rule is applied once per position; tracked state lives in
`_managed[position_id]` to avoid redundant broker calls.

Live mode: uses `MT5Adapter.modify_position()` / `close_partial()`.
Paper mode: updates canonical state directly (PaperExecutor handles
its own intrabar logic).
"""
from __future__ import annotations

import inspect
import json
import os
from typing import Any, Dict, Optional

from core.contracts import TradeDirection
from core.logging import get_logger
from core.state import CanonicalState, PositionState, state
from execution.mt5_adapter import MT5Adapter
from operations.management_proof import record_proof_event

log = get_logger("position_manager")

# Management-relevant attribution keys only: the board meta can carry
# arbitrary school evidence, but only these drive the manager's rules.
# Persisting the allowlist (never the whole meta) keeps the attribution
# file small, JSON-safe and auditable.
_MANAGEMENT_META_KEYS = ("time_stop_seconds", "ladder", "school_id",
                         "pattern", "strategy_id")


class PositionManager:
    """Deterministic position lifecycle manager."""

    def __init__(self, adapter: Optional[MT5Adapter] = None,
                 paper: bool = False,
                 ledger_path: Optional[str] = None,
                 state_ref: Optional[CanonicalState] = None) -> None:
        self._adapter = adapter
        self._state = state_ref if state_ref is not None else state
        self._paper = paper
        self._ledger_path = ledger_path
        self._managed: Dict[str, Dict[str, Any]] = {}
        # Durable attribution, keyed by venue position id, in a sibling
        # file next to the management ledger. The board's in-memory map
        # is wiped on every worker restart; without this file a position
        # opened before the restart loses its time-stop and ladder even
        # once the attribution key itself is correct.
        self._attribution_path = (
            f"{ledger_path}.attribution.json" if ledger_path else None)
        self._attrib_persisted: Dict[str, Dict[str, Any]] = {}
        self._dirty = False
        if ledger_path:
            self._managed = self._load_ledger()
            self._attrib_persisted = self._load_attribution()

    # -- Public entry point ------------------------------------------------
    def tick(self, candle_by_sym: Dict[str, Any],
             attribution: Any = None) -> None:
        """Called once per cycle with the latest closed candle per symbol.

        Args:
            candle_by_sym: {symbol: Candle} latest bar per symbol.
            attribution:   board provider with `attribution_for(ticket)`.
        """
        for pos in self._state.open_positions():
            if pos.symbol not in candle_by_sym:
                continue
            candle = candle_by_sym[pos.symbol]
            meta = self._resolve_meta(pos, attribution)
            state_ = self._managed.setdefault(pos.position_id, {})

            # Remember the volume we first observed so a partial close can be
            # detected later even after a restart cleared `tp2_done`.
            if "entry_volume" not in state_:
                state_["entry_volume"] = pos.volume
                self._dirty = True

            # Derive flags from reality -- never trust memory alone. The
            # broker may have moved SL/TP or halved the size while we were
            # offline, so re-apply nothing that already happened on purpose.
            if state_.get("entry_volume", 0.0) - pos.volume > 1e-6 \
                    and not state_.get("tp2_done"):
                state_["tp2_done"] = True
                self._dirty = True
                self._record_proof(pos, meta, "tp2", "opportunity",
                                   {"observed": True})
                self._record_proof(pos, meta, "tp2", "fire",
                                   {"outcome": "observed"})
            if self._breakeven_applied(pos) and not state_.get("be_done"):
                state_["be_done"] = True
                self._dirty = True
                self._record_proof(pos, meta, "breakeven", "opportunity",
                                   {"observed": True})
                self._record_proof(pos, meta, "breakeven", "fire",
                                   {"outcome": "observed"})

            self._apply_breakeven(pos, state_, meta, candle)
            self._apply_ladder_tp2(pos, state_, meta, candle)
            if not self._paper:
                self._apply_time_stop(pos, state_, meta, candle)
        self._commit()

    def _apply_time_stop(self, pos: PositionState, state_: Dict,
                         meta: Dict, candle: Any) -> None:
        """Live scalp time stop: close when the family schedule expires.

        Paper positions are time-stopped by PaperExecutor.mark instead, so
        this must never run in paper mode (would double-close).
        """
        if state_.get("time_stopped"):
            return
        tss = meta.get("time_stop_seconds")
        if not tss:
            # No time-stop configured for this position: no opportunity
            # exists to count, but the gap itself is measured once
            # per position.
            if not state_.get("ts_noconfig"):
                state_["ts_noconfig"] = True
                self._dirty = True
                self._record_proof(pos, meta, "time_stop", "observation",
                                   {"configured": False})
            return
        elapsed = candle.time - pos.open_time
        if elapsed < tss:
            return
        if not state_.get("ts_opp"):
            state_["ts_opp"] = True
            self._dirty = True
            self._record_proof(pos, meta, "time_stop", "opportunity",
                               {"elapsed": elapsed,
                                "time_stop_seconds": tss})
        state_["time_stopped"] = True
        self._dirty = True
        price = candle.close if candle is not None else pos.current_price
        ok = self._adapter.close_position(pos.position_id, price)
        if ok:
            log.info(f"Live {pos.symbol}: time stop after {elapsed:.0f}s @ {price}")
        else:
            log.warning(f"Live {pos.symbol}: time-stop close rejected")
        self._record_proof(pos, meta, "time_stop", "fire",
                           {"outcome": "ok" if ok else "failed",
                            "elapsed": elapsed})

    @staticmethod
    def _breakeven_applied(pos: PositionState) -> bool:
        """True when the broker-side SL already sits at/behind entry."""
        if pos.sl is None:
            return False
        if pos.direction == TradeDirection.LONG:
            return pos.sl >= pos.entry_price
        return pos.sl <= pos.entry_price

    # -- Persistence -------------------------------------------------------
    def _load_ledger(self) -> Dict[str, Dict[str, Any]]:
        try:
            with open(self._ledger_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _load_attribution(self) -> Dict[str, Dict[str, Any]]:
        try:
            with open(self._attribution_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _commit_attribution(self) -> None:
        """Persist attribution beside the ledger (same atomic pattern)."""
        if not self._attribution_path:
            return
        try:
            tmp = f"{self._attribution_path}.tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self._attrib_persisted, fh)
            os.replace(tmp, self._attribution_path)
        except OSError as exc:
            log.warning(f"Could not persist attribution ledger: {exc}")

    def _resolve_meta(self, pos: PositionState, attribution: Any) -> Dict:
        """Management meta for a position: live board first, durable
        file second. A non-empty board answer is stored durably on the
        spot so the next restart still finds it."""
        board_meta = (attribution.attribution_for(pos.position_id)
                      if attribution else {})
        if board_meta:
            keep = {k: board_meta[k] for k in _MANAGEMENT_META_KEYS
                    if k in board_meta}
            if keep and self._attrib_persisted.get(pos.position_id) != keep:
                self._attrib_persisted[pos.position_id] = keep
                self._dirty = True
            return board_meta
        return dict(self._attrib_persisted.get(pos.position_id, {}))

    def _commit(self) -> None:
        """Persist management state when it changed; drop closed positions."""
        if not self._dirty or not self._ledger_path:
            return
        open_ids = {p.position_id for p in self._state.open_positions()}
        self._managed = {k: v for k, v in self._managed.items() if k in open_ids}
        self._attrib_persisted = {
            k: v for k, v in self._attrib_persisted.items() if k in open_ids}
        try:
            tmp = f"{self._ledger_path}.tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self._managed, fh)
            os.replace(tmp, self._ledger_path)
            self._dirty = False
        except OSError as exc:
            log.warning(f"Could not persist manager ledger: {exc}")
        self._commit_attribution()

    def _record_proof(self, pos: PositionState, meta: Dict,
                      action: str, kind: str,
                      detail: Optional[Dict[str, Any]] = None) -> None:
        """Record one proof event. Fail-closed: never raises into the
        management path (see operations/management_proof)."""
        record_proof_event(
            self._state,
            account_id=getattr(pos, "account_id", "") or "",
            symbol=pos.symbol,
            strategy_id=meta.get("strategy_id"),
            position_id=pos.position_id,
            action=action, kind=kind, detail=detail or {},
        )

    # -- Breakeven lock ----------------------------------------------------
    def _modify_position(self, position_id: str, **kwargs) -> bool:
        """Adapter guard: not every venue adapter implements SLTP modify.

        Positions are still managed with what the adapter actually supports
        (E2 appendix B) - the cycle never crashes; the capability gap is
        logged honestly instead of raising AttributeError every tick.
        """
        if not hasattr(self._adapter, "modify_position"):
            log.warning(
                f"{getattr(self._adapter, '__class__', 'adapter').__name__} "
                f"lacks modify_position; management modify skipped")
            return False
        return self._adapter.modify_position(position_id, **kwargs)

    def _close_partial(self, position_id: str, volume: float,
                       condition_price: Optional[float] = None,
                       condition_source: str = "") -> bool:
        """Adapter guard for partial (ladder TP2) closes (E2 appendix B).

        ``condition_price``/``condition_source`` are measurement-only
        (P2 manager gap): the ladder tp2 level that governed this
        decision, forwarded so the adapter can seal it into the
        trigger state before dispatch. Adapters whose close_partial
        does not accept them are called exactly as before -- the
        measurement plumbing never changes who can close.
        """
        if not hasattr(self._adapter, "close_partial"):
            log.warning(
                f"{getattr(self._adapter, '__class__', 'adapter').__name__} "
                f"lacks close_partial; partial close skipped")
            return False
        try:
            params = inspect.signature(
                self._adapter.close_partial).parameters
        except (TypeError, ValueError):
            params = {}
        if "condition_price" in params or any(
                p.kind is inspect.Parameter.VAR_KEYWORD
                for p in params.values()):
            return self._adapter.close_partial(
                position_id, volume,
                condition_price=condition_price,
                condition_source=condition_source)
        return self._adapter.close_partial(position_id, volume)

    def _apply_breakeven(self, pos: PositionState, state_: Dict,
                         meta: Dict, candle: Any) -> None:
        """Move SL to entry once price has travelled >= 1R in our favour."""
        if state_.get("be_done"):
            return
        risk = abs(pos.entry_price - (pos.sl or 0))
        if risk <= 0:
            return
        if pos.direction == TradeDirection.LONG:
            reached = candle.close >= pos.entry_price + risk
        else:
            reached = candle.close <= pos.entry_price - risk
        if not reached:
            return
        if not state_.get("be_opp"):
            state_["be_opp"] = True
            self._dirty = True
            self._record_proof(pos, meta, "breakeven", "opportunity",
                               {"trigger_price": candle.close,
                                "risk": risk})

        state_["be_done"] = True
        self._dirty = True
        new_sl = round(pos.entry_price, 5)
        pos.sl = new_sl
        if self._paper:
            self._state.update_position(pos)
            log.info(f"Paper {pos.symbol}: stop moved to breakeven ({new_sl})")
            outcome = "ok"
        else:
            ok = self._modify_position(pos.position_id, new_sl=new_sl)
            if ok:
                log.info(f"Live {pos.symbol}: stop moved to breakeven ({new_sl})")
            else:
                log.warning(f"Live {pos.symbol}: breakeven modify failed")
            outcome = "ok" if ok else "failed"
        self._record_proof(pos, meta, "breakeven", "fire",
                           {"outcome": outcome, "new_sl": new_sl})

    # -- Ladder TP2 partial close -----------------------------------------
    def _apply_ladder_tp2(self, pos: PositionState, state_: Dict,
                          meta: Dict, candle: Any) -> None:
        """Close 50% of position at the second take-profit level."""
        if state_.get("tp2_done"):
            return
        ladder = meta.get("ladder") or []
        if len(ladder) < 2:
            return
        tp2_price = ladder[1]["price"]
        if tp2_price is None:
            return
        hit = ((pos.direction == TradeDirection.LONG and
                candle.high >= tp2_price) or
               (pos.direction == TradeDirection.SHORT and
                candle.low <= tp2_price))
        if not hit:
            return
        if not state_.get("tp2_opp"):
            state_["tp2_opp"] = True
            self._dirty = True
            self._record_proof(pos, meta, "tp2", "opportunity",
                               {"tp2_price": tp2_price})
        state_["tp2_done"] = True
        self._dirty = True
        half_vol = round(pos.volume * 0.5, 2)
        if half_vol < 0.01:
            self._record_proof(pos, meta, "tp2", "fire",
                               {"outcome": "skipped_volume_too_small",
                                "half_vol": half_vol})
            return
        if self._paper:
            remaining = round(pos.volume - half_vol, 2)
            realized = (tp2_price - pos.entry_price) * half_vol * (
                1 if pos.direction == TradeDirection.LONG else -1)
            pos.volume = remaining
            # Book the partial into the daily guard (E4) just like the live
            # adapter path, so paper and live economics match.
            self._state.settle_realized(pos.position_id, realized)
            if remaining < 1e-6:
                self._state.close_position(pos.position_id, tp2_price)
            else:
                self._state.update_position(pos)
            log.info(f"Paper {pos.symbol}: partial TP2 close {half_vol} @ {tp2_price}")
            outcome = "ok"
        else:
            ladder_source = str(ladder[1].get("source") or "")
            ok = self._close_partial(
                pos.position_id, half_vol,
                condition_price=float(tp2_price),
                condition_source=(
                    f"ladder_tp2:{ladder_source}"
                    if ladder_source else "ladder_tp2"))
            if ok:
                log.info(f"Live {pos.symbol}: partial TP2 close {half_vol} @ {tp2_price}")
            # Move SL to TP1 after partial (best-effort on the adapter).
            tp1_price = ladder[0]["price"]
            self._modify_position(pos.position_id, new_sl=tp1_price)
            outcome = "ok" if ok else "failed"
        self._record_proof(pos, meta, "tp2", "fire",
                           {"outcome": outcome, "half_vol": half_vol,
                            "tp2_price": tp2_price})

    # -- Reset (for tests) -------------------------------------------------
    def reset(self) -> None:
        self._managed.clear()
        self._attrib_persisted.clear()
        self._dirty = False
