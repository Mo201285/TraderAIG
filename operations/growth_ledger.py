"""Per-account growth ledger: measure compounding per account, per day.

Step 4 of the integration-design build order (design §4/§5/§6): the
loop's measurement joint. One durable row per account per UTC day --
equity, realised and unrealised P&L, trips, profit factor, drawdown
against the equity peak, and progress toward that account's growth
target (the 500% mandate: 6x the declared start equity, with
milestones at +50% / +100% / +200% / +350% / +500%) -- so growth is
measured per account instead of only per day, and so a future
account (manual or advisory) gets the same ledger shape as the two
December accounts.

Measurement and record-keeping only. No trading logic, no risk
limit, no guard threshold, no cap is changed here. Ledger writes are
fail-closed: `record_day` swallows persistence failures and logs
them, so a ledger write can never raise into the trading path; the
caller checks the returned bool when it needs to know.

Two kinds of "unknown" are kept apart, the way the baseline code
keeps them apart: a field the evidence does not establish is None
(and is listed in the row's `unknown` list), never a guessed zero.
A day with no closed trips is an honest empty day -- trips 0,
profit factor None -- not a measured zero. A sum over an empty
evidence set (no exit deals in the day) is a measured zero, because
the empty set is itself the evidence.

The three evidence-independent fields the design asks for
(independent signals, feed health, evaluator coverage) have no
counter to read yet, so they are recorded as unknown on every row
and their wiring is a named follow-up (design §4: "لا يتوفر حالياً
عداد") rather than a fabricated value. The ledger names its own
gaps instead of hiding them.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from operations.management_proof import previous_utc_day, utc_day_bounds

__all__ = [
    "GROWTH_TARGET_RATIO",
    "MILESTONES",
    "TRAILING_DD_BUDGET_PCT",
    "EXIT_DEAL_KINDS",
    "MONEY_EPSILON",
    "compute_day_ledger",
    "derive_position_realized_from_deals",
    "price_check_position_realized",
    "reconcile_position_realized",
    "settle_position_realized",
    "record_day",
    "fleet_day_summary",
    "render_markdown",
    "previous_utc_day",
    "utc_day_bounds",
]

logger = logging.getLogger(__name__)

# 500% means 6x the declared start equity. The milestones are the
# design §4 ladder, as ratios of start equity.
GROWTH_TARGET_RATIO = 6.0
MILESTONES: Tuple[Tuple[float, str], ...] = (
    (1.5, "+50%"),
    (2.0, "+100%"),
    (3.0, "+200%"),
    (4.5, "+350%"),
    (6.0, "+500%"),
)
# Owner trailing-drawdown budget (10% from the equity peak), the
# budget the ledger measures against. It is a label on the row, not
# a limit enforced here.
TRAILING_DD_BUDGET_PCT = 10.0
EXIT_DEAL_KINDS = ("exit", "out_by", "inout")
# Two-decimal money: values within half a cent agree.
MONEY_EPSILON = 0.005


def _opt_float(value: Any) -> Optional[float]:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _opt_int(value: Any) -> Optional[int]:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _in_window(ts: Any, day_start: float, day_end: float) -> bool:
    """True when a timestamp falls inside one UTC day, [start, end).

    A timestamp that is missing cannot be placed in a day and is
    excluded, never assigned to a day it may not belong to.
    """
    value = _opt_float(ts)
    return value is not None and float(day_start) <= value < float(day_end)


# ---------------------------------------------------------------------------
# The day's ledger row (pure: deals + round trips + equity in, row out)
# ---------------------------------------------------------------------------


def compute_day_ledger(
    account_id: str,
    day: str,
    *,
    deals: Iterable[Dict[str, Any]],
    round_trips: Iterable[Dict[str, Any]],
    day_start: float,
    day_end: float,
    start_equity: Optional[float] = None,
    equity_start: Optional[float] = None,
    equity_end: Optional[float] = None,
    equity_peak: Optional[float] = None,
    unrealised_pnl: Optional[float] = None,
    target_ratio: float = GROWTH_TARGET_RATIO,
    trailing_dd_budget_pct: float = TRAILING_DD_BUDGET_PCT,
    source: str = "growth_ledger",
) -> Dict[str, Any]:
    """Compute one account's ledger row for one UTC day.

    `deals` are durable deal dicts and `round_trips` durable round
    trips (any source); both are filtered to the day window by their
    own timestamps. Equity figures come from the caller (baseline
    for `start_equity` / `equity_peak`, the live open book for the
    day's start/end): the ledger never reads the live engine itself,
    so this function stays pure and testable.

    `unrealised_pnl` is the open book's unrealised P&L at the day's
    close; it cannot be derived from deals, so when the caller does
    not supply it the row records it as unknown rather than zero.
    """
    day_deals = [
        d for d in (deals or [])
        if _in_window(d.get("executed_at"), day_start, day_end)
        and str(d.get("deal_kind") or "") in EXIT_DEAL_KINDS
    ]
    realised: Optional[float]
    if not day_deals:
        # No exit deals in the day: nothing banked, a measured zero.
        realised = 0.0
    else:
        total = 0.0
        complete = True
        for deal in day_deals:
            pnl = _opt_float(deal.get("pnl"))
            fee = _opt_float(deal.get("fee"))
            swap = _opt_float(deal.get("swap"))
            if pnl is None or fee is None or swap is None:
                # A partial sum would be a guess.
                complete = False
                break
            total += pnl + fee + swap
        realised = round(total, 2) if complete else None

    day_trips = [
        t for t in (round_trips or [])
        if str(t.get("status") or "") == "closed"
        and _in_window(t.get("closed_at"), day_start, day_end)
    ]
    trips = len(day_trips)
    wins = losses = breakevens = 0
    gross_win = gross_loss = 0.0
    per_strategy: Dict[str, Dict[str, Any]] = {}
    for trip in day_trips:
        net = _opt_float(trip.get("net_pnl"))
        sid = str(trip.get("strategy_id") or "") or "unattributed"
        bucket = per_strategy.setdefault(sid, {
            "trips": 0, "wins": 0, "losses": 0, "breakevens": 0,
            "net_pnl": 0.0, "gross_win": 0.0, "gross_loss": 0.0,
        })
        bucket["trips"] += 1
        if net is None:
            # A closed trip with no net: counted, not scored.
            continue
        bucket["net_pnl"] = round(float(bucket["net_pnl"]) + net, 2)
        if net > MONEY_EPSILON:
            wins += 1
            bucket["wins"] += 1
            bucket["gross_win"] = round(float(bucket["gross_win"]) + net, 2)
            gross_win += net
        elif net < -MONEY_EPSILON:
            losses += 1
            bucket["losses"] += 1
            bucket["gross_loss"] = round(float(bucket["gross_loss"]) - net, 2)
            gross_loss += -net
        else:
            breakevens += 1
            bucket["breakevens"] += 1
    profit_factor = (
        round(gross_win / gross_loss, 4) if gross_loss > 0 else None)
    for bucket in per_strategy.values():
        gross_w = float(bucket.pop("gross_win"))
        gross_l = float(bucket.pop("gross_loss"))
        bucket["profit_factor"] = (
            round(gross_w / gross_l, 4) if gross_l > 0 else None)

    start = _opt_float(start_equity)
    end = _opt_float(equity_end)
    peak = _opt_float(equity_peak)
    trailing_dd = None
    if peak is not None and peak > 0 and end is not None:
        # Negative when equity sits above the peak: above water.
        trailing_dd = round((peak - end) / peak * 100, 2)
    static_dd = None
    if start is not None and start > 0 and end is not None:
        static_dd = round((start - end) / start * 100, 2)

    milestone_reached: Optional[str] = None
    milestone_next: Optional[str] = None
    target_progress: Optional[float] = None
    if start is not None and start > 0 and end is not None:
        ratio = end / start
        for threshold, label in MILESTONES:
            if ratio >= threshold:
                milestone_reached = label
            elif milestone_next is None:
                milestone_next = label
        denominator = (float(target_ratio) - 1.0) * start
        if denominator > 0:
            target_progress = round(
                min(100.0, max(0.0, (end - start) / denominator * 100)), 2)

    unknown: List[str] = []
    for name, value in (
        ("start_equity", start),
        ("equity_start", _opt_float(equity_start)),
        ("equity_end", end),
        ("equity_peak", peak),
        ("realised_pnl_day", realised),
        ("unrealised_pnl_day", _opt_float(unrealised_pnl)),
        # No counter to read yet (design §4): named, not fabricated.
        ("independent_signals", None),
        ("feed_health_pct", None),
        ("evaluator_coverage_pct", None),
    ):
        if value is None:
            unknown.append(name)

    return {
        "account_id": str(account_id or ""),
        "day": str(day or ""),
        "start_equity": start,
        "equity_start": _opt_float(equity_start),
        "equity_end": end,
        "equity_peak": peak,
        "realised_pnl_day": realised,
        "unrealised_pnl_day": _opt_float(unrealised_pnl),
        "trips": trips,
        "wins": wins,
        "losses": losses,
        "breakevens": breakevens,
        "profit_factor": profit_factor,
        "trailing_dd_pct": trailing_dd,
        "static_dd_pct": static_dd,
        "trailing_dd_budget_pct": float(trailing_dd_budget_pct),
        "target_ratio": float(target_ratio),
        "target_progress_pct": target_progress,
        "milestone_reached": milestone_reached,
        "milestone_next": milestone_next,
        "independent_signals": None,
        "feed_health_pct": None,
        "evaluator_coverage_pct": None,
        "per_strategy": per_strategy,
        "unknown": unknown,
        "source": str(source or "growth_ledger"),
    }


# ---------------------------------------------------------------------------
# 61489176 settlement: reconcile one position's realised PnL from deals
# ---------------------------------------------------------------------------


def derive_position_realized_from_deals(
    deals: Sequence[Dict[str, Any]],
) -> Tuple[Optional[float], List[str]]:
    """Sum of (pnl + fee + swap) over a position's exit deals.

    Returns (total, evidence_deal_ids). (None, ids-so-far) when the
    evidence is incomplete -- any exit deal missing pnl, fee or swap
    -- because a partial sum would be a guess. A position with no
    exit deals returns (0.0, []): nothing banked yet, which is a
    measured zero, not a guess.
    """
    total = 0.0
    evidence: List[str] = []
    for deal in deals or []:
        if str(deal.get("deal_kind") or "") not in EXIT_DEAL_KINDS:
            continue
        pnl = _opt_float(deal.get("pnl"))
        fee = _opt_float(deal.get("fee"))
        swap = _opt_float(deal.get("swap"))
        if pnl is None or fee is None or swap is None:
            return None, evidence
        total += pnl + fee + swap
        evidence.append(str(deal.get("deal_id") or ""))
    return round(total, 2), evidence


def _deal_qty(deal: Dict[str, Any]) -> Optional[float]:
    """Deal size: the durable table calls it `qty`, the MT5 shape
    `volume`. Both are read; a deal with neither cannot be priced."""
    return _opt_float(deal.get("qty")) or _opt_float(deal.get("volume"))


def _deal_side(deal: Dict[str, Any]) -> str:
    side = str(deal.get("side") or "").strip().lower()
    if side in ("buy", "long"):
        return "buy"
    if side in ("sell", "short"):
        return "sell"
    return ""


def price_check_position_realized(
    entry_deals: Sequence[Dict[str, Any]],
    exit_deals: Sequence[Dict[str, Any]],
    *,
    contract_size: float,
) -> Optional[Dict[str, Any]]:
    """Independent arithmetic check on the deal-pnl sum.

    Re-derives the realised total from entry/exit prices and volumes:
    (exit_price - entry_price) * exit_qty * contract_size for a long
    exit, the mirror for a short exit. Returns None when the check is
    not applicable -- no entry deal, no exit deal, more than one
    entry deal (the multi-entry shape cannot be priced against a
    single entry), or a deal whose side or size is missing.

    The check uses price arithmetic only: swap and commission are NOT
    in the expected figure, so a disagree verdict names the size of
    the gap rather than silently passing. `contract_size` is a
    required argument, never defaulted: the multiplier is a venue
    fact, and defaulting it would be guessing it.
    """
    entries = [d for d in (entry_deals or [])
               if str(d.get("deal_kind") or "") == "entry"]
    exits = [d for d in (exit_deals or [])
             if str(d.get("deal_kind") or "") in EXIT_DEAL_KINDS]
    if len(entries) != 1 or not exits:
        return None
    entry = entries[0]
    entry_price = _opt_float(entry.get("price"))
    if entry_price is None:
        return None
    expected = 0.0
    actual = 0.0
    for deal in exits:
        exit_price = _opt_float(deal.get("price"))
        qty = _deal_qty(deal)
        pnl = _opt_float(deal.get("pnl"))
        side = _deal_side(deal)
        if exit_price is None or qty is None or pnl is None or not side:
            return None
        if side == "sell":
            expected += (exit_price - entry_price) * qty * contract_size
        else:
            expected += (entry_price - exit_price) * qty * contract_size
        actual += pnl
    expected = round(expected, 2)
    actual = round(actual, 2)
    return {
        "expected": expected,
        "actual": actual,
        "agrees": abs(expected - actual) <= MONEY_EPSILON,
    }


def reconcile_position_realized(
    position_row: Dict[str, Any],
    deals: Sequence[Dict[str, Any]],
    *,
    contract_size: Optional[float] = None,
) -> Dict[str, Any]:
    """Compare one position's stored realised_pnl against its venue
    deals. Pure: nothing is written. The record says whether a
    settlement is needed and why, and a settlement is only ever
    needed when the evidence is complete.

    `contract_size`, when given, adds the independent price check;
    when omitted the record says the check did not run, it does not
    pretend it passed.
    """
    position_id = str(position_row.get("position_id") or "")
    stored = _opt_float(position_row.get("realized_pnl"))
    derived, evidence_ids = derive_position_realized_from_deals(deals)
    entry_deals = [d for d in (deals or [])
                   if str(d.get("deal_kind") or "") == "entry"]
    exit_deals = [d for d in (deals or [])
                  if str(d.get("deal_kind") or "") in EXIT_DEAL_KINDS]
    price_check = None
    if contract_size is not None:
        price_check = price_check_position_realized(
            entry_deals, exit_deals, contract_size=float(contract_size))
    base = {
        "position_id": position_id,
        "account_id": str(position_row.get("account_id") or ""),
        "symbol": str(position_row.get("symbol") or ""),
        "status": str(position_row.get("status") or ""),
        "stored_realized": stored,
        "derived_realized": derived,
        "delta": (round(derived - stored, 2)
                  if derived is not None and stored is not None else None),
        "evidence_deal_ids": evidence_ids,
        "evidence_complete": derived is not None,
        "price_check": price_check,
    }
    if derived is None:
        return {**base, "needs_settlement": False,
                "reason": "exit-deal evidence incomplete (a deal is "
                          "missing pnl, fee or swap) -- not settled"}
    if stored is not None and abs(derived - stored) <= MONEY_EPSILON:
        return {**base, "needs_settlement": False,
                "reason": "stored realized already matches the "
                          "exit-deal evidence"}
    return {**base, "needs_settlement": True,
            "reason": (f"stored realized {stored} disagrees with the "
                       f"venue exit deals ({derived}); settlement "
                       f"applies the deal evidence")}


def settle_position_realized(
    position_id: str,
    *,
    session: Any = None,
    dry_run: bool = True,
    contract_size: Optional[float] = None,
) -> Dict[str, Any]:
    """Reconcile one position's realised_pnl from its venue deals
    and, unless dry_run, write the derived value.

    The write is a read-modify-write through
    `TradePositionRepository.save_position` (the full stored row is
    passed back, so no other column is disturbed). A settle that
    finds no discrepancy is a no-op; a settle whose evidence is
    incomplete refuses. The in-memory state heals on the next MT5
    sync, which takes the max of durable and in-memory realized.
    Returns the reconcile record plus "applied".
    """
    from persistence.repositories_trades import (
        TradeDealRepository,
        TradePositionRepository,
    )

    positions = TradePositionRepository(session)
    row = positions.get_position(str(position_id or ""))
    if row is None:
        return {"position_id": str(position_id or ""), "account_id": "",
                "symbol": "", "status": "", "stored_realized": None,
                "derived_realized": None, "delta": None,
                "evidence_deal_ids": [], "evidence_complete": False,
                "price_check": None, "needs_settlement": False,
                "applied": False,
                "reason": "no durable position row for this ticket"}
    deals = TradeDealRepository(session).list_for_position(
        str(position_id or ""))
    record = reconcile_position_realized(
        row, deals, contract_size=contract_size)
    record["applied"] = False
    if dry_run or not record["needs_settlement"]:
        return record
    payload = dict(row)
    payload["realized_pnl"] = record["derived_realized"]
    positions.save_position(payload)
    record["applied"] = True
    return record


# ---------------------------------------------------------------------------
# Persistence (fail-closed) and fleet rollup
# ---------------------------------------------------------------------------


def record_day(row: Dict[str, Any], *, session: Any = None) -> bool:
    """Persist one computed ledger row. Fail-closed: a persistence
    failure is logged and returns False; it never raises into the
    trading path. Callers that need to know check the return."""
    try:
        from persistence.repositories import GrowthLedgerRepository

        GrowthLedgerRepository(session).save_day(row)
        return True
    except Exception:  # noqa: BLE001 - ledger writes never raise
        logger.exception(
            "growth ledger write failed for account %s day %s",
            row.get("account_id"), row.get("day"))
        return False


def fleet_day_summary(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Fleet rollup for one UTC day: sums across accounts, never a
    blend. Per-account rows stay separate; the fleet totals are the
    sum of the accounts (the AUM view), and the worst trailing
    drawdown is the worst of the accounts, not an average."""
    accounts = [r for r in (rows or []) if r.get("account_id")]

    def _sum(key: str) -> Optional[float]:
        values = [r[key] for r in accounts
                  if isinstance(r.get(key), (int, float))]
        return round(sum(values), 2) if values else None

    dds = [r["trailing_dd_pct"] for r in accounts
           if isinstance(r.get("trailing_dd_pct"), (int, float))]
    return {
        "day": accounts[0].get("day") if accounts else None,
        "accounts": len(accounts),
        "total_equity_end": _sum("equity_end"),
        "total_realised_pnl": _sum("realised_pnl_day"),
        "total_unrealised_pnl": _sum("unrealised_pnl_day"),
        "total_trips": sum(int(r.get("trips") or 0) for r in accounts),
        "worst_trailing_dd_pct": max(dds) if dds else None,
        "per_account": {
            r["account_id"]: {
                "equity_end": r.get("equity_end"),
                "realised_pnl_day": r.get("realised_pnl_day"),
                "trips": r.get("trips"),
                "profit_factor": r.get("profit_factor"),
                "trailing_dd_pct": r.get("trailing_dd_pct"),
                "target_progress_pct": r.get("target_progress_pct"),
                "milestone_reached": r.get("milestone_reached"),
            } for r in accounts
        },
    }


# ---------------------------------------------------------------------------
# Markdown rendering (the section the daily review pastes in)
# ---------------------------------------------------------------------------


def _money(value: Any) -> str:
    number = _opt_float(value)
    return f"{number:,.2f}" if number is not None else "—"


def _pct(value: Any) -> str:
    number = _opt_float(value)
    return f"{number:.2f}%" if number is not None else "—"


def _pf(value: Any) -> str:
    number = _opt_float(value)
    return f"{number:.2f}" if number is not None else "—"


def render_markdown(rows: Sequence[Dict[str, Any]], *, day: str,
                    fleet: Optional[Dict[str, Any]] = None) -> str:
    """Render the growth-ledger section for one day, in English (the
    daily review's language). An empty day renders an honest empty
    state, never a fabricated zero that looks like measured silence.
    """
    title = f"## Growth ledger — {day} (UTC)"
    lines = [title, ""]
    if not rows:
        lines.append("No ledger row recorded for this day — nothing "
                     "measured, not a measured zero.")
        return "\n".join(lines)
    lines.append("| Account | Equity start → end | Realised | "
                 "Unrealised | Trips (W/L) | PF | Trailing DD | "
                 "Target | Milestone |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for row in sorted(rows, key=lambda r: str(r.get("account_id") or "")):
        lines.append(
            f"| `{row.get('account_id')}` | "
            f"{_money(row.get('equity_start'))} → "
            f"{_money(row.get('equity_end'))} | "
            f"{_money(row.get('realised_pnl_day'))} | "
            f"{_money(row.get('unrealised_pnl_day'))} | "
            f"{row.get('trips', 0)} ({row.get('wins', 0)}/"
            f"{row.get('losses', 0)}) | "
            f"{_pf(row.get('profit_factor'))} | "
            f"{_pct(row.get('trailing_dd_pct'))} | "
            f"{_pct(row.get('target_progress_pct'))} | "
            f"{row.get('milestone_reached') or '—'} "
            f"(next: {row.get('milestone_next') or '—'}) |")
    lines.append("")
    for row in sorted(rows, key=lambda r: str(r.get("account_id") or "")):
        unknown = row.get("unknown") or []
        if unknown:
            lines.append(
                f"`{row.get('account_id')}` unmeasured: "
                + ", ".join(f"`{name}`" for name in unknown) + ".")
        per_strategy = row.get("per_strategy") or {}
        if per_strategy:
            lines.append(
                f"`{row.get('account_id')}` by strategy: "
                + "; ".join(
                    f"`{sid}` {b.get('trips', 0)} trips, "
                    f"net {_money(b.get('net_pnl'))}, "
                    f"PF {_pf(b.get('profit_factor'))}"
                    for sid, b in sorted(per_strategy.items())) + ".")
    if fleet is not None and fleet.get("accounts"):
        lines.append("")
        lines.append(
            f"Fleet ({fleet['accounts']} accounts): equity "
            f"{_money(fleet.get('total_equity_end'))}, realised "
            f"{_money(fleet.get('total_realised_pnl'))}, "
            f"{fleet.get('total_trips', 0)} trips, worst trailing DD "
            f"{_pct(fleet.get('worst_trailing_dd_pct'))}.")
    return "\n".join(lines)
