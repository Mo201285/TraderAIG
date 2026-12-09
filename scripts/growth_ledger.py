"""Per-account growth ledger: read, close, reconcile, settle.

Reads one UTC day of ledger rows and prints the growth-ledger
section the daily review (08:00 EET) pastes into its draft, or
closes the day (computes the row from durable deals / round trips /
baseline and records it), or reconciles / settles one position's
realised PnL from its venue deals.

Measurement only: no engine, no registry change, no decision. A
close-of-day write is an upsert of the same (account, day) row, so
re-running it rewrites the day's measurement instead of duplicating
it. Exit 0 on success (an empty day prints an honest empty state);
exit 2 when the store cannot be read or a requested write fails --
a failed read is never dressed up as a measured zero.

Usage (on the device, repo venv python):
    python scripts/growth_ledger.py [--date YYYY-MM-DD]
                                    [--account ID ...] [--format md|json]
                                    [--fleet] [--close-day]
                                    [--equity-start X] [--equity-end X]
                                    [--equity-peak X]
                                    [--reconcile POSITION_ID]
                                    [--settle POSITION_ID]
                                    [--contract-size X]
--date defaults to the previous UTC day, the day the morning review
covers. --account may repeat; with no --account all accounts are
read. --close-day computes the day's row(s) and records them;
--equity-start/--equity-end/--equity-peak supply the day's equity
figures (start equity and the peak come from the baseline when not
supplied; an equity figure not supplied anywhere is recorded as
unknown, never guessed). --reconcile prints one position's
reconcile record; --settle applies it (dry-run is the default for
everything else -- --settle is the only flag that writes a position
row). --contract-size enables the independent price check on a
reconcile/settle; without it the record says the check did not run.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # noqa: BLE001 - dotenv is a device convenience
    pass


def _opt_float(value):
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def main(argv=None) -> int:
    from operations.growth_ledger import (
        compute_day_ledger,
        fleet_day_summary,
        previous_utc_day,
        reconcile_position_realized,
        record_day,
        render_markdown,
        settle_position_realized,
        utc_day_bounds,
    )

    parser = argparse.ArgumentParser(
        description="Per-account growth ledger for one UTC day.")
    parser.add_argument("--date", default=None,
                        help="UTC day YYYY-MM-DD (default: previous UTC day)")
    parser.add_argument("--account", dest="accounts", action="append",
                        default=[], help="account id (repeatable; default: all)")
    parser.add_argument("--format", dest="fmt", choices=("md", "json"),
                        default="md", help="output format (default: md)")
    parser.add_argument("--fleet", action="store_true",
                        help="append the fleet rollup line")
    parser.add_argument("--close-day", action="store_true",
                        help="compute the day's row(s) and record them")
    parser.add_argument("--equity-start", type=float, default=None,
                        help="equity at the start of the day")
    parser.add_argument("--equity-end", type=float, default=None,
                        help="equity at the end of the day")
    parser.add_argument("--equity-peak", type=float, default=None,
                        help="equity peak (trailing-drawdown basis)")
    parser.add_argument("--reconcile", default=None, metavar="POSITION_ID",
                        help="print one position's reconcile record")
    parser.add_argument("--settle", default=None, metavar="POSITION_ID",
                        help="settle one position's realised PnL from its "
                             "venue deals (writes the position row)")
    parser.add_argument("--contract-size", type=float, default=None,
                        help="venue contract size for the price check")
    args = parser.parse_args(argv)

    try:
        from persistence.db import make_live_session, persistence_enabled
        from persistence.repositories import (
            ChallengeRepository,
            GrowthLedgerRepository,
        )
        from persistence.repositories_trades import (
            RoundTripRepository,
            TradeDealRepository,
            TradePositionRepository,
        )

        if not persistence_enabled():
            print("persistence is disabled (TRADERAIG_PERSIST=0); "
                  "nothing to read", file=sys.stderr)
            return 2
        session = make_live_session()
    except Exception as exc:  # noqa: BLE001 - a failed read is exit 2
        print(f"growth-ledger read failed: {type(exc).__name__}: {exc}",
              file=sys.stderr)
        return 2

    # --- position tools (they ignore --date) ------------------------------
    if args.reconcile or args.settle:
        position_id = args.reconcile or args.settle
        try:
            if args.settle:
                record = settle_position_realized(
                    position_id, session=session, dry_run=False,
                    contract_size=args.contract_size)
            else:
                row = TradePositionRepository(session).get_position(position_id)
                if row is None:
                    print(f"no durable position row for {position_id}",
                          file=sys.stderr)
                    return 2
                deals = TradeDealRepository(session).list_for_position(
                    position_id)
                record = reconcile_position_realized(
                    row, deals, contract_size=args.contract_size)
                record["applied"] = False
        except Exception as exc:  # noqa: BLE001 - a failed read is exit 2
            print(f"position reconcile failed: {type(exc).__name__}: {exc}",
                  file=sys.stderr)
            return 2
        finally:
            session.close()
        print(json.dumps(record, indent=2, default=str))
        return 0

    date_label = args.date or previous_utc_day()
    try:
        day_start, day_end = utc_day_bounds(date_label)
    except ValueError:
        print(f"bad --date {args.date!r}: expected YYYY-MM-DD",
              file=sys.stderr)
        return 2

    try:
        ledger_repo = GrowthLedgerRepository(session)
        if args.accounts:
            stored = []
            for account_id in args.accounts:
                row = ledger_repo.get_day(account_id, date_label)
                if row is not None:
                    stored.append(row)
        else:
            stored = ledger_repo.list_for_day(date_label)

        rows = list(stored)
        if args.close_day:
            baselines = {b.get("account_id"): b for b in
                         ChallengeRepository(session).load_baselines()}
            account_ids = list(args.accounts) or sorted(
                set(list(baselines) + [r["account_id"] for r in stored]))
            if not account_ids:
                print(f"no accounts known for {date_label} (no baseline, "
                      f"no stored row, no --account)", file=sys.stderr)
                return 2
            for account_id in account_ids:
                baseline = baselines.get(account_id) or {}
                deals = TradeDealRepository(session).list_exits(
                    day_start, day_end, account_id=account_id)
                trips = RoundTripRepository(session).list_round_trips(
                    account_id, closed_only=True,
                    period_start=day_start, period_end=day_end)
                row = compute_day_ledger(
                    account_id, date_label, deals=deals, round_trips=trips,
                    day_start=day_start, day_end=day_end,
                    start_equity=_opt_float(baseline.get("start_equity")),
                    equity_start=args.equity_start,
                    equity_end=args.equity_end,
                    equity_peak=(args.equity_peak if args.equity_peak is not None
                                 else _opt_float(baseline.get("equity_peak"))))
                if not record_day(row, session=session):
                    print(f"growth-ledger write failed for {account_id} "
                          f"{date_label}", file=sys.stderr)
                    return 2
                rows = [r for r in rows
                        if r.get("account_id") != account_id] + [row]
        elif not stored:
            # Nothing recorded yet: compute without writing, so the
            # review can see the day before it is closed.
            baselines = {b.get("account_id"): b for b in
                         ChallengeRepository(session).load_baselines()}
            account_ids = list(args.accounts) or sorted(
                set(list(baselines) + [r["account_id"] for r in stored]))
            for account_id in account_ids:
                baseline = baselines.get(account_id) or {}
                deals = TradeDealRepository(session).list_exits(
                    day_start, day_end, account_id=account_id)
                trips = RoundTripRepository(session).list_round_trips(
                    account_id, closed_only=True,
                    period_start=day_start, period_end=day_end)
                row = compute_day_ledger(
                    account_id, date_label, deals=deals, round_trips=trips,
                    day_start=day_start, day_end=day_end,
                    start_equity=_opt_float(baseline.get("start_equity")),
                    equity_start=args.equity_start,
                    equity_end=args.equity_end,
                    equity_peak=(args.equity_peak if args.equity_peak is not None
                                 else _opt_float(baseline.get("equity_peak"))))
                # A computed row with no trips and no exit deals is an
                # empty account-day: leave it out of the render rather
                # than showing a row of unknowns. A day with exits but
                # no closed trips (partials) still shows.
                if trips or deals:
                    rows.append(row)
    except Exception as exc:  # noqa: BLE001 - a failed read is exit 2
        print(f"growth-ledger read failed: {type(exc).__name__}: {exc}",
              file=sys.stderr)
        return 2
    finally:
        session.close()

    fleet = fleet_day_summary(rows) if (args.fleet and rows) else None
    if args.fmt == "json":
        print(json.dumps({"date": date_label, "rows": rows, "fleet": fleet},
                         indent=2, default=str))
    else:
        print(render_markdown(rows, day=date_label, fleet=fleet))
        if not stored and not args.close_day and rows:
            print("\n(Unrecorded: computed from deals, not yet closed. "
                  "Run with --close-day to record it.)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
