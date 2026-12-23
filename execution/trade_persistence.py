"""Best-effort durable persistence for canonical trade/execution records.

This module bridges the live in-memory execution path to the venue-neutral
durable trade schema (`persistence/models_trades.py`). Writes are idempotent
where the repositories support it and must never break or mask the execution
path: durability is critical, but a persistence hiccup must not fabricate a
trade outcome or crash an otherwise-valid live flow. Reconciliation remains the
mechanism that closes gaps.

Authority and provenance:
- `risk_decision_id` is propagated from the governing `RiskDecision` for
  approved/governed orders. Manual/venue-originated records must not invent it.
- `account_id` is the canonical scope; callers must pass the resolved account id
  when available.
"""

from __future__ import annotations

import time
from collections import defaultdict
from typing import Any, Dict, List, Optional

from core.logging import get_logger

log = get_logger("execution.trade_persistence")


def _safe_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _now() -> float:
    return time.time()


def _s(value: Any) -> str:
    return str(value or "").strip()


def persist_order(order: Any, *, decision: Any = None, account_id: str = "",
                  venue: str = "mt5") -> bool:
    """Upsert a canonical order row from an in-memory `OrderState`-like object.

    `decision` (RiskDecision) supplies `decision_id` when the caller did not set
    `order.risk_decision_id`. Returns True on a successful write, False on a
    handled persistence failure.
    """
    try:
        from persistence.repositories_trades import TradeOrderRepository

        order_id = str(getattr(order, "order_id", "") or "").strip()
        acct = str(account_id or getattr(order, "account_id", "") or "").strip()
        if not order_id or not acct:
            return False

        risk_decision_id = str(getattr(order, "risk_decision_id", "") or "").strip()
        if not risk_decision_id and decision is not None:
            risk_decision_id = str(getattr(decision, "decision_id", "") or "").strip()

        status = getattr(order, "status", None)
        status_s = str(getattr(status, "value", status) or "").strip().lower()
        side = getattr(order, "direction", None)
        side_s = str(getattr(side, "value", side) or "").strip().lower()
        otype = getattr(order, "order_type", None)
        otype_s = str(getattr(otype, "value", otype) or "").strip().lower()

        submitted_at = _safe_float(getattr(order, "created_at", None)) or _now()
        filled_at = None
        if status_s in {"filled", "partial"}:
            filled_at = _safe_float(getattr(order, "updated_at", None)) or _now()

        # The stop the venue was given, read off the order itself (`sl` on
        # OrderState; `stop_price` first, mirroring `normalize_order`'s
        # `_first(raw, "stop_price", "sl")`). It was hard-coded to None, so
        # the DB could never prove an SL even though the venue got one.
        # Absent on the order stays absent: None is "no stop", not "zero".
        stop_price = _safe_float(getattr(order, "stop_price", None))
        if stop_price is None:
            stop_price = _safe_float(getattr(order, "sl", None))

        payload: Dict[str, Any] = {
            "order_id": order_id,
            "account_id": acct,
            "venue": str(getattr(order, "venue", "") or venue or ""),
            "venue_order_ref": (str(getattr(order, "venue_order_ref", "") or "").strip()
                                or None),
            "symbol": str(getattr(order, "symbol", "") or ""),
            "side": side_s,
            "order_type": otype_s,
            "status": status_s,
            "requested_qty": _safe_float(getattr(order, "volume", None)),
            "limit_price": _safe_float(getattr(order, "price", None)),
            "stop_price": stop_price,
            "filled_qty": (_safe_float(getattr(order, "volume", None))
                           if status_s == "filled" else _safe_float(
                               getattr(order, "filled_qty", None))),
            "avg_fill_price": _safe_float(getattr(order, "filled_price", None)),
            "currency": str(getattr(order, "currency", "") or "USD"),
            "fee_amount": _safe_float(getattr(order, "commission", None)),
            "candidate_id": str(getattr(order, "candidate_id", "") or ""),
            "thesis_id": str(getattr(order, "thesis_id", "") or ""),
            "strategy_id": str(getattr(order, "strategy_id", "") or ""),
            "risk_decision_id": risk_decision_id,
            "submitted_at": submitted_at,
            "filled_at": filled_at,
        }
        TradeOrderRepository().save_order(payload)
        return True
    except Exception as exc:  # noqa: BLE001 - never break execution
        log.debug(f"Order persistence skipped for "
                  f"{getattr(order, 'order_id', '?')}: {exc}")
        return False


def persist_position(position: Any, *, account_id: str = "",
                     venue: str = "mt5") -> bool:
    """Upsert a canonical position row from an in-memory `PositionState`."""
    try:
        from persistence.repositories_trades import TradePositionRepository

        position_id = str(getattr(position, "position_id", "") or "").strip()
        acct = str(account_id or getattr(position, "account_id", "") or "").strip()
        if not position_id or not acct:
            return False

        status = getattr(position, "status", None)
        status_s = str(getattr(status, "value", status) or "").strip().lower()
        side = getattr(position, "direction", None)
        side_s = str(getattr(side, "value", side) or "").strip().lower()

        payload: Dict[str, Any] = {
            "position_id": position_id,
            "account_id": acct,
            "venue": str(getattr(position, "venue", "") or venue or ""),
            # A venue ticket is a fact the venue supplied, not a fallback. The
            # paper/engine path deliberately sets venue_position_ref=None
            # ("simulated: no venue ticket") while position_id is a system uuid;
            # writing that uuid here would make a reconciliation bug look like a
            # valid broker/exchange identifier -- exactly what the split in
            # models_trades exists to prevent. persist_order already leaves an
            # absent venue_order_ref as None; positions must do the same. MT5 and
            # worker positions arrive with a real ref, so they are unaffected.
            "venue_position_ref": (str(getattr(position, "venue_position_ref", "") or "").strip()
                                   or None),
            "symbol": str(getattr(position, "symbol", "") or ""),
            "side": side_s,
            "volume": _safe_float(getattr(position, "volume", None)),
            "entry_price": _safe_float(getattr(position, "entry_price", None)),
            "current_price": _safe_float(getattr(position, "current_price", None)),
            "sl": _safe_float(getattr(position, "sl", None)),
            "tp": _safe_float(getattr(position, "tp", None)),
            "status": status_s or "open",
            "order_id": str(getattr(position, "order_id", "") or ""),
            "strategy_id": str(getattr(position, "strategy_id", "") or ""),
            "unrealized_pnl": _safe_float(getattr(position, "unrealized_pnl", None)),
            "realized_pnl": _safe_float(getattr(position, "realized_pnl", None)),
            "swap": _safe_float(getattr(position, "swap", None)),
            "opened_at": _safe_float(getattr(position, "open_time", None)),
            # Clock provenance stamped by the sync that converted
            # venue server time (mt5_adapter.sync_positions); absent
            # attributes stay absent, never invented here.
            "venue_open_time_raw": _safe_float(
                getattr(position, "venue_open_time_raw", None)),
            "opened_at_clock_source": (
                str(getattr(position, "opened_at_clock_source", "") or "")
                or None),
            "server_utc_offset_seconds": _safe_float(
                getattr(position, "server_utc_offset_seconds", None)),
            "offset_source": (
                str(getattr(position, "offset_source", "") or "") or None),
            "closed_at": _safe_float(getattr(position, "close_time", None)),
        }
        TradePositionRepository().save_position(payload)
        return True
    except Exception as exc:  # noqa: BLE001 - never break execution
        log.debug(f"Position persistence skipped for "
                  f"{getattr(position, 'position_id', '?')}: {exc}")
        return False


def persist_account_state(account_id: str) -> Dict[str, int]:
    """Best-effort persist in-memory canonical orders/positions for an account.

    Helps close durability gaps when orders/positions exist only in live state.
    """
    stats = {"orders": 0, "positions": 0}
    acct = _s(account_id)
    if not acct:
        return stats
    try:
        from core.state import state as canonical_state
        st = canonical_state
        # Orders
        try:
            for order in list(getattr(st, "orders", {}).values()):
                if _s(getattr(order, "account_id", "")) == acct:
                    if persist_order(order, account_id=acct):
                        stats["orders"] += 1
        except Exception:  # noqa: BLE001
            pass
        # Positions
        try:
            for pos in list(getattr(st, "positions", {}).values()):
                if _s(getattr(pos, "account_id", "")) == acct:
                    if persist_position(pos, account_id=acct):
                        stats["positions"] += 1
        except Exception:  # noqa: BLE001
            pass
    except Exception:  # noqa: BLE001
        return stats
    return stats


def reconcile_positions_from_deals(account_id: str, *, deal_repo: Any = None,
                                   position_repo: Any = None,
                                   limit: int = 5000) -> Dict[str, Any]:
    """Settle durable position rows from deal truth, per account.

    Root cause this closes (2026-12-22/23): `positions` rows are
    upserted from in-memory state, so a close the memory missed left
    the row open for a day after its exit deal (63817188/63817201),
    and a realized_pnl derived from an in-memory price disagreed
    with the deals by 2.47 (63939964). Deals are the accounting
    truth; this pass makes positions agree with them:

    - exit quantity covering entry quantity -> row closed,
      `closed_at` = last exit deal, `realized_pnl` = sum of
      (pnl + fee + swap) over exit deals, unrealized 0;
    - partial exit -> realized_pnl updated from deals, row stays open;
    - complete entry+exit deals with no row -> the closed row is
      created from the deals (never from a guess);
    - incomplete history (exit without entry, unknown pnl, `inout`
      reversal groups) is skipped and named in the stats, never
      settled by assumption.

    Account-scoped throughout: deals and positions are read for this
    account only, so nothing can move between accounts. Idempotent:
    a row already agreeing with its deals is not rewritten.
    """
    acct = _s(account_id)
    stats: Dict[str, Any] = {"ok": False, "account_id": acct, "settled": 0,
                             "corrected": 0, "created": 0,
                             "partial_updated": 0, "skipped": 0}
    if not acct:
        stats["reason"] = "missing_account_id"
        return stats
    try:
        if deal_repo is None or position_repo is None:
            from persistence.repositories_trades import (
                TradeDealRepository, TradePositionRepository)
            deal_repo = deal_repo or TradeDealRepository()
            position_repo = position_repo or TradePositionRepository()
        deals = deal_repo.list_deals(acct, limit=limit)
        positions = position_repo.list_positions(acct, limit=limit)
    except Exception as exc:  # noqa: BLE001 - reconciliation is best-effort
        stats["reason"] = f"unavailable: {exc}"
        return stats

    by_ref: Dict[str, Dict[str, Any]] = {}
    for prow in positions:
        vref = _s(prow.get("venue_position_ref")) or _s(prow.get("position_id"))
        if not vref:
            continue
        # Prefer the row whose position_id is the venue ticket itself;
        # a second row for the same ticket is ambiguous and left alone.
        existing = by_ref.get(vref)
        if existing is None or _s(prow.get("position_id")) == vref:
            by_ref[vref] = prow

    groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for d in deals:
        vref = _s(d.get("venue_position_ref"))
        if vref:
            groups[vref].append(d)

    for vref, items in groups.items():
        kinds = {_s(d.get("deal_kind")).lower() for d in items}
        if "inout" in kinds or "balance" in kinds:
            stats["skipped"] += 1
            continue
        entries = [d for d in items
                   if _s(d.get("deal_kind")).lower() in {"entry", "in"}]
        exits = [d for d in items if _s(d.get("deal_kind")).lower()
                 in {"exit", "out", "out_by"}]
        if not entries or not exits:
            continue  # still open, or history too incomplete to settle
        entry_qty = sum(_safe_float(d.get("qty")) or 0.0 for d in entries)
        exit_qty = sum(_safe_float(d.get("qty")) or 0.0 for d in exits)
        if entry_qty <= 1e-12 or exit_qty <= 1e-12:
            stats["skipped"] += 1
            continue
        if any(_safe_float(d.get("pnl")) is None for d in exits):
            stats["skipped"] += 1  # unknown pnl is never settled as 0
            continue
        realized = round(sum(
            (_safe_float(d.get("pnl")) or 0.0)
            + (_safe_float(d.get("fee")) or 0.0)
            + (_safe_float(d.get("swap")) or 0.0) for d in exits), 2)
        last_exit_at = max((_safe_float(d.get("executed_at")) or 0.0)
                           for d in exits) or None
        row = by_ref.get(vref)
        fully_closed = exit_qty >= entry_qty - 1e-9
        try:
            if fully_closed:
                if row is None:
                    first = min(entries, key=lambda d: (
                        _safe_float(d.get("executed_at")) or 0.0))
                    weighted = sum(
                        (_safe_float(d.get("price")) or 0.0)
                        * (_safe_float(d.get("qty")) or 0.0)
                        for d in entries) / entry_qty
                    position_repo.save_position({
                        "position_id": vref, "account_id": acct,
                        "venue": _s(first.get("venue") or "mt5"),
                        "venue_position_ref": vref,
                        "symbol": _s(first.get("symbol")),
                        "side": ("long" if _s(first.get("side")).lower()
                                 == "buy" else "short"),
                        "volume": entry_qty, "entry_price": weighted,
                        "current_price": _safe_float(
                            max(exits, key=lambda d: (
                                _safe_float(d.get("executed_at")) or 0.0)
                                ).get("price")),
                        "status": "closed", "order_id": "",
                        "strategy_id": "", "unrealized_pnl": 0.0,
                        "realized_pnl": realized, "swap": 0.0,
                        "opened_at": _safe_float(first.get("executed_at")),
                        "closed_at": last_exit_at,
                    })
                    stats["created"] += 1
                    continue
                was_open = _s(row.get("status")).lower() != "closed"
                old_realized = _safe_float(row.get("realized_pnl"))
                differs = (was_open or old_realized is None
                           or abs(old_realized - realized) > 0.005
                           or _safe_float(row.get("closed_at"))
                           != last_exit_at)
                if not differs:
                    continue
                payload = dict(row)
                payload.update({"status": "closed",
                                "realized_pnl": realized,
                                "unrealized_pnl": 0.0,
                                "closed_at": last_exit_at})
                position_repo.save_position(payload)
                stats["settled" if was_open else "corrected"] += 1
            else:
                # Partial exit: bank the deal-truth realized figure,
                # keep the row open. A closed row whose deals show
                # only a partial exit is an inconsistency to name,
                # not to silently reopen.
                if row is None or _s(row.get("status")).lower() == "closed":
                    stats["skipped"] += 1
                    continue
                old_realized = _safe_float(row.get("realized_pnl"))
                if (old_realized is not None
                        and abs(old_realized - realized) <= 0.005):
                    continue
                payload = dict(row)
                payload["realized_pnl"] = realized
                position_repo.save_position(payload)
                stats["partial_updated"] += 1
        except Exception:  # noqa: BLE001 - one row never blocks the rest
            stats["skipped"] += 1
    stats["ok"] = True
    return stats


def rebuild_round_trips_and_cycles(account_id: str, *, strategy_id: str = "",
                                   period_start: Optional[float] = None,
                                   period_end: Optional[float] = None) -> Dict[str, Any]:
    """Derive/update round trips and recompute trade cycles from durable deals.

    Pragmatic MT5-oriented reconciliation:
    - Groups deals by `(account_id, venue_position_ref)` (excluding empty refs).
    - Orders each group by executed_at/deal id.
    - Builds sequential entry/exit pairs into round-trip records using
      `execution.normalize.build_round_trip` and upserts them.
    - Recomputes and upserts one aggregate cycle for the selected window (or all
      closed round trips when no window is supplied).

    This is idempotent in effect (stable deterministic round_trip_id per
    entry/exit deal pair) and conservative: when linkage/values are insufficient,
    resulting fields remain NULL per schema semantics.
    """
    acct = _s(account_id)
    if not acct:
        return {"ok": False, "reason": "missing_account_id"}

    try:
        from execution.normalize import build_round_trip
        from persistence.repositories_trades import (
            RoundTripRepository,
            TradeCycleRepository,
            TradeDealRepository,
            cycle_from_round_trips,
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": "dependencies_unavailable", "detail": str(exc)}

    now = _now()
    start = float(period_start) if period_start is not None else 0.0

    # Positions agree with deals before trips are derived from the
    # same deals (2026-12-23): stale-open rows settle, in-memory
    # realized figures correct to deal truth. Best-effort; a failure
    # here never blocks the round-trip rebuild.
    try:
        positions_reconciled = reconcile_positions_from_deals(acct)
    except Exception as exc:  # noqa: BLE001
        positions_reconciled = {"ok": False, "reason": str(exc)}

    try:
        deals = TradeDealRepository().list_deals(acct, limit=5000)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": "deals_unavailable", "detail": str(exc)}

    # Without an explicit caller window, cover all durable deals, including
    # venue timestamps ahead of local wall-clock (clock skew, synthetic/replay
    # history, or a broker-time offset). Otherwise those round trips would be
    # silently excluded from the rollup simply because `now` was captured
    # before they were derived.
    end = float(period_end) if period_end is not None else max(
        [now] + [(_safe_float(d.get("executed_at")) or 0.0) for d in deals]
    )

    # Best-effort lineage maps from durable positions/orders.
    pos_strategy_by_vref: Dict[str, str] = {}
    try:
        from persistence.repositories_trades import TradePositionRepository, TradeOrderRepository
        for prow in TradePositionRepository().list_positions(acct, limit=2000):
            vref = _s(prow.get("venue_position_ref"))
            sid = _s(prow.get("strategy_id"))
            if vref and sid and vref not in pos_strategy_by_vref:
                pos_strategy_by_vref[vref] = sid
        order_strategy_by_voref: Dict[str, str] = {}
        for orow in TradeOrderRepository().list_orders(acct, limit=2000):
            voref = _s(orow.get("venue_order_ref"))
            sid = _s(orow.get("strategy_id"))
            if voref and sid and voref not in order_strategy_by_voref:
                order_strategy_by_voref[voref] = sid
    except Exception:  # noqa: BLE001
        order_strategy_by_voref = {}

    groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for d in deals:
        vref = _s(d.get("venue_position_ref"))
        if not vref:
            continue
        if _s(d.get("venue", "mt5")) and _s(d.get("symbol")) == "" and _s(d.get("deal_kind")) == "balance":
            continue
        groups[vref].append(d)

    rt_repo = RoundTripRepository()
    upserted = 0
    considered = 0

    for vpos, items in groups.items():
        items.sort(key=lambda r: (float(r.get("executed_at") or 0.0), _s(r.get("deal_id"))))
        # Strategy attribution: prefer explicit param, then position, then order refs in group.
        strat = _s(strategy_id) or pos_strategy_by_vref.get(_s(vpos), "")
        if not strat:
            for it in items:
                voref = _s(it.get("venue_order_ref"))
                if voref and voref in order_strategy_by_voref:
                    strat = order_strategy_by_voref[voref]
                    if strat:
                        break

        # Sequential pairing with pragmatic partial-close handling.
        # Treat entry/in/inout as opening legs, exit/out/out_by as closing legs.
        pending_entries: List[Dict[str, Any]] = []

        def _deal_norm(d: Dict[str, Any], *, symbol_fallback: str = "") -> Dict[str, Any]:
            return {
                "deal_id": _s(d.get("deal_id")),
                "account_id": acct,
                "venue": _s(d.get("venue") or "mt5"),
                "symbol": _s(d.get("symbol") or symbol_fallback),
                "side": _s(d.get("side")),
                "qty": d.get("qty"),
                "price": d.get("price"),
                "fee": d.get("fee"),
                "swap": d.get("swap"),
                "pnl": d.get("pnl"),
                "executed_at": d.get("executed_at"),
            }

        for it in items:
            kind = _s(it.get("deal_kind")).lower()
            if kind in {"entry", "in"}:
                pending_entries.append(dict(it))
                continue
            if kind not in {"exit", "out", "out_by", "inout"}:
                # Unknown/unsupported deal kinds are left for reconciliation refinement.
                continue

            exit_remaining = _safe_float(it.get("qty"))
            if exit_remaining is None:
                exit_remaining = 0.0
            # If there is no pending entry, we cannot form a reliable round trip.
            if not pending_entries:
                continue

            exit_base = dict(it)
            part_index = 0
            while pending_entries and exit_remaining > 1e-12:
                entry = pending_entries.pop(0)
                entry_qty = _safe_float(entry.get("qty"))
                if entry_qty is None or entry_qty <= 1e-12:
                    # Unknown/zero entry quantity: fall back to single pairing.
                    considered += 1
                    entry_norm = _deal_norm(entry)
                    exit_norm = _deal_norm(exit_base, symbol_fallback=entry_norm.get("symbol", ""))
                    trip = build_round_trip(entry_norm, exit_norm)
                    entry_id = _s(trip.get("entry_deal_id") or entry_norm.get("deal_id"))
                    exit_id = _s(trip.get("exit_deal_id") or exit_norm.get("deal_id"))
                    rid = f"rt:{acct}:{vpos}:{entry_id}:{exit_id}:{part_index}"
                    payload = dict(trip)
                    payload.update({
                        "round_trip_id": rid,
                        "account_id": acct,
                        "strategy_id": strat,
                        "entry_deal_id": entry_id,
                        "exit_deal_id": exit_id,
                    })
                    try:
                        rt_repo.save_round_trip(payload)
                        upserted += 1
                    except Exception:  # noqa: BLE001
                        pass
                    exit_remaining = 0.0
                    break

                pair_qty = min(entry_qty, exit_remaining)
                part_index += 1
                considered += 1

                # Allocate proportional fee/swap/pnl when provided on the exit leg.
                exit_alloc = dict(exit_base)
                base_exit_qty = _safe_float(exit_base.get("qty"))
                ratio = 1.0
                if base_exit_qty and base_exit_qty > 1e-12:
                    ratio = pair_qty / base_exit_qty
                for k in ("fee", "swap", "pnl"):
                    v = _safe_float(exit_base.get(k))
                    if v is not None:
                        exit_alloc[k] = v * ratio
                exit_alloc["qty"] = pair_qty

                entry_alloc = dict(entry)
                entry_alloc["qty"] = pair_qty

                entry_norm = _deal_norm(entry_alloc)
                exit_norm = _deal_norm(exit_alloc, symbol_fallback=entry_norm.get("symbol", ""))
                trip = build_round_trip(entry_norm, exit_norm)
                entry_id = _s(trip.get("entry_deal_id") or entry_norm.get("deal_id"))
                exit_id = _s(trip.get("exit_deal_id") or exit_norm.get("deal_id"))
                rid = f"rt:{acct}:{vpos}:{entry_id}:{exit_id}:{part_index}"
                payload = dict(trip)
                payload.update({
                    "round_trip_id": rid,
                    "account_id": acct,
                    "strategy_id": strat,
                    "entry_deal_id": entry_id,
                    "exit_deal_id": exit_id,
                })
                try:
                    rt_repo.save_round_trip(payload)
                    upserted += 1
                except Exception:  # noqa: BLE001
                    pass

                exit_remaining = max(0.0, exit_remaining - pair_qty)
                remainder = max(0.0, entry_qty - pair_qty)
                if remainder > 1e-12:
                    # Keep remaining open portion of the entry for subsequent exits.
                    entry_rem = dict(entry)
                    entry_rem["qty"] = remainder
                    # Entry fee attribution is uncertain for partial splits; keep conservative (no reallocation).
                    pending_entries.insert(0, entry_rem)

            # If exit still has remainder with no entries, remainder is left unresolved (conservative).

    # Recompute cycle(s) over closed round trips in window (or all closed)
    cycles_upserted = 0
    try:
        # Query closed round trips; repository filters by closed_at if provided.
        closed = RoundTripRepository().list_round_trips(
            acct, strategy_id=_s(strategy_id), closed_only=True,
            period_start=start, period_end=end, limit=5000,
        )
        # Group by strategy for per-strategy cycle; if no strategy attribution, use empty string bucket.
        by_strategy: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for r in closed:
            by_strategy[_s(r.get("strategy_id"))].append(r)
        cycle_repo = TradeCycleRepository()
        for sid, rows in by_strategy.items():
            cycle = cycle_from_round_trips(rows, account_id=acct, strategy_id=sid,
                                           period_start=start, period_end=end)
            cycle_repo.upsert_cycle(cycle)
            cycles_upserted += 1
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": True,
            "round_trips_considered": considered,
            "round_trips_upserted": upserted,
            "cycles_upserted": cycles_upserted,
            "positions_reconciled": positions_reconciled,
            "cycle_error": str(exc),
        }

    return {
        "ok": True,
        "account_id": acct,
        "round_trips_considered": considered,
        "round_trips_upserted": upserted,
        "cycles_upserted": cycles_upserted,
        "positions_reconciled": positions_reconciled,
    }


def persist_venue_deal(payload: Dict[str, Any], *, account_id: str = "",
                       source: str = "") -> bool:
    """Append a venue-neutral canonical deal row from observed fill data.

    This is deliberately lower-level than `persist_mt5_deal`: the caller supplies
    only fields the venue actually reported. Unobserved measurements (fee, swap,
    P&L, execution time) stay NULL instead of being defaulted to zero.

    `venue_deal_ref` is the idempotency anchor. Pass a real venue trade/execution
    id when the adapter exposes one. When it does not, the caller may pass a
    deterministic *derived* key and must label it as such via `source`; a derived
    key is an observation identity, never a claimed venue trade id. Refs without
    a stable identity are rejected so repeated reads cannot duplicate history.

    No lineage is invented here. Strategy/candidate/risk associations live on
    the linked order/position rows and are reconstructed through `venue_order_ref`
    and `venue_position_ref`.
    """
    try:
        from persistence.repositories_trades import TradeDealRepository

        row = dict(payload)
        acct = _s(account_id or row.get("account_id"))
        if not acct:
            return False
        venue_deal_ref = _s(row.get("venue_deal_ref"))
        if not venue_deal_ref:
            return False
        row["account_id"] = acct
        row["venue_deal_ref"] = venue_deal_ref
        row["venue"] = _s(row.get("venue"))
        row["source"] = _s(source or row.get("source"))
        if not row["venue"] or not row["source"]:
            return False
        row.setdefault("deal_id", f"{row['venue']}:{acct}:{venue_deal_ref}")
        TradeDealRepository().append_deal(row)
        return True
    except Exception as exc:  # noqa: BLE001 - never break execution
        log.debug(f"Venue deal persistence skipped for "
                  f"{payload.get('venue_deal_ref', '?')}: {exc}")
        return False


def persist_mt5_deal(deal: Any, *, account_id: str = "",
                     strategy_id: str = "",
                     server_utc_offset_seconds: Optional[float] = None,
                     offset_source: str = "") -> bool:
    """Append a canonical deal/fill row from an MT5 history deal object.

    Idempotent by `(account_id, venue_deal_ref)` when the venue deal id is
    available. Unknown/unobserved measurements are preserved as NULL.
    Best-effort lineage enrichment: if `strategy_id` is not provided, attempts to
    resolve it from an existing durable order sharing the venue order ref.

    `deal.time` is a server-local epoch (the broker clock, e.g. UTC+1 on
    FTTrading), while canonical `executed_at` is a UTC epoch like every
    other durable timestamp. The caller passes its measured
    server-minus-UTC offset (read from the broker's own tick clock)
    and the correction is applied here, at ingestion, so no consumer
    re-derives it. ``server_utc_offset_seconds=None`` means the offset
    could NOT be measured: ``executed_at`` then keeps the raw server
    epoch (the old numeric behaviour) but the row names it --
    ``executed_at_clock_source="venue_server_raw_offset_unmeasurable"``
    and ``offset_source="offset_unmeasurable"`` -- instead of the old
    silent 0.0 fallback that made contaminated rows indistinguishable
    from UTC rows (the +3600s contamination mechanism, 2026-12-23
    audit). A measured 0.0 is a real measurement and stays distinct.
    The raw venue epoch is always stored in ``venue_time_raw``.
    Rows already stored are not rewritten by re-ingestion
    (`append_deal` is idempotent and returns the existing row
    unchanged), so historical rows keep their stored value and their
    inverted close-reason label until separate backfill/relabelling
    decisions.
    """
    try:
        from persistence.repositories_trades import TradeDealRepository, TradeOrderRepository

        acct = _s(account_id)
        if not acct:
            return False

        deal_id_raw = getattr(deal, "ticket", None)
        if deal_id_raw is None:
            deal_id_raw = getattr(deal, "deal", None)
        venue_deal_ref = _s(deal_id_raw) if deal_id_raw is not None else ""
        if not venue_deal_ref:
            return False

        deal_type_raw = getattr(deal, "type", None)
        deal_type = -1 if deal_type_raw is None else int(deal_type_raw)
        entry_raw = getattr(deal, "entry", None)
        entry = -1 if entry_raw is None else int(entry_raw)
        # MT5: 0=BUY, 1=SELL for market deals; other types may represent balance ops.
        side = "buy" if deal_type == 0 else "sell" if deal_type == 1 else "unknown"
        if entry == 0:
            deal_kind = "entry"
        elif entry == 1:
            deal_kind = "exit"
        elif entry == 2:
            deal_kind = "inout"
        elif entry == 3:
            deal_kind = "out_by"
        elif deal_type in (2, 3, 4, 5, 6):  # balance/credit/charge/correction/bonus/commission
            deal_kind = "balance"
        else:
            deal_kind = "other"

        order_ref = getattr(deal, "order", None)
        # The MT5 API names the field `position_id`; `position` is kept as
        # a fallback for deal-shaped test doubles. Reading only `position`
        # silently dropped the position link on every real deal, which
        # starved the round-trip rebuild (it groups by venue_position_ref).
        position_ref = getattr(deal, "position_id", None)
        if position_ref is None:
            position_ref = getattr(deal, "position", None)
        venue_order_ref = _s(order_ref) if order_ref else ""
        venue_position_ref = _s(position_ref) if position_ref else ""
        raw_executed_at = _safe_float(getattr(deal, "time", None))
        if server_utc_offset_seconds is None:
            # Unmeasurable offset: keep the raw server epoch as the
            # stored value (numeric behaviour unchanged) and NAME it.
            executed_at = raw_executed_at
            executed_at_clock_source = (
                "venue_server_raw_offset_unmeasurable"
                if raw_executed_at is not None else None)
            stored_offset = None
            stored_offset_source = "offset_unmeasurable"
        else:
            executed_at = (
                raw_executed_at - float(server_utc_offset_seconds)
                if raw_executed_at is not None else None)
            executed_at_clock_source = (
                "venue_server_converted_utc"
                if raw_executed_at is not None else None)
            stored_offset = float(server_utc_offset_seconds)
            stored_offset_source = offset_source or "measured_tick"
        # The venue's own reason for the close (MT5 ENUM_DEAL_REASON):
        # 0 client, 1 mobile, 2 web, 3 expert, 4 SL, 5 TP, 6 SO,
        # 7 rollover, 8 vmargin, 9 split. Captured here -- label AND
        # raw code -- so the proof-of-fire reader can count stop-loss
        # hits from the venue's word, not from a close price near the
        # stop, and so a future map error is visible in the row.
        # None stays NULL: a deal with no reason is "unknown", never
        # a guessed reason; an unlisted code is "unknown_<n>".
        from operations.management_proof import (
            deal_close_reason, deal_close_reason_raw)

        close_reason = deal_close_reason(getattr(deal, "reason", None))
        close_reason_raw = deal_close_reason_raw(
            getattr(deal, "reason", None))
        pnl = _safe_float(getattr(deal, "profit", None))

        resolved_strategy = _s(strategy_id)
        if not resolved_strategy and venue_order_ref:
            try:
                # Best-effort lineage hint from a previously persisted order.
                for row in TradeOrderRepository().list_orders(acct, limit=500):
                    if _s(row.get("venue_order_ref")) == venue_order_ref:
                        resolved_strategy = _s(row.get("strategy_id"))
                        break
            except Exception:  # noqa: BLE001
                pass
        if not resolved_strategy and venue_position_ref:
            try:
                # Best-effort lineage hint from a previously persisted position.
                from persistence.repositories_trades import TradePositionRepository
                for prow in TradePositionRepository().list_positions(acct, limit=500):
                    if _s(prow.get("venue_position_ref")) == venue_position_ref:
                        resolved_strategy = _s(prow.get("strategy_id"))
                        if resolved_strategy:
                            break
            except Exception:  # noqa: BLE001
                pass

        payload: Dict[str, Any] = {
            "deal_id": f"mt5:{acct}:{venue_deal_ref}",
            "account_id": acct,
            "venue": "mt5",
            "venue_deal_ref": venue_deal_ref,
            "venue_order_ref": venue_order_ref or None,
            "venue_position_ref": venue_position_ref or None,
            "symbol": _s(getattr(deal, "symbol", "")),
            "side": side,
            "deal_kind": deal_kind,
            "close_reason": close_reason,
            "close_reason_raw": close_reason_raw,
            "qty": _safe_float(getattr(deal, "volume", None)),
            "price": _safe_float(getattr(deal, "price", None)),
            "fee": _safe_float(getattr(deal, "commission", None)),
            "swap": _safe_float(getattr(deal, "swap", None)),
            "pnl": pnl,
            "currency": _s(getattr(deal, "currency", "")) or "USD",
            "executed_at": executed_at,
            "venue_time_raw": raw_executed_at,
            "executed_at_clock_source": executed_at_clock_source,
            "server_utc_offset_seconds": stored_offset,
            "offset_source": stored_offset_source,
            "source": "mt5_history",
        }
        result = TradeDealRepository().append_deal(payload)
        # If a new deal was created and we resolved lineage context, ensure the
        # durable position (if any) carries strategy_id where missing.
        if result.get("created") and resolved_strategy and venue_position_ref:
            try:
                from persistence.repositories_trades import TradePositionRepository
                for prow in TradePositionRepository().list_positions(acct, limit=500):
                    if (_s(prow.get("venue_position_ref")) == venue_position_ref
                            and not _s(prow.get("strategy_id"))):
                        prow["strategy_id"] = resolved_strategy
                        TradePositionRepository().save_position(prow)
                        break
            except Exception:  # noqa: BLE001
                pass
        return True
    except Exception as exc:  # noqa: BLE001 - never break sync/learning
        log.debug(f"Deal persistence skipped for "
                  f"{getattr(deal, 'ticket', getattr(deal, 'deal', '?'))}: {exc}")
        return False
