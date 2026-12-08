"""Daily proof-of-fire reader for the DSPy-role review.

Reads one UTC day of management proof events + exit deals from the
live store and prints the proof-of-fire section the daily review
(08:00 EET) pastes into its draft.

Measurement only: no writes, no engine, no registry change, no
decision. Exit 0 on success (an empty day prints an honest empty
state); exit 2 when the store cannot be read -- a failed read is
never dressed up as a measured zero.

Usage (on the device, repo venv python):
    python scripts/proof_of_fire.py [--date YYYY-MM-DD]
                                    [--account ID ...] [--format md|json]
--date defaults to the previous UTC day, the day the morning review
covers. --account may repeat; with no --account all accounts are read.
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


def main(argv=None) -> int:
    from operations.management_proof import (
        aggregate_day,
        previous_utc_day,
        render_markdown,
        utc_day_bounds,
    )

    parser = argparse.ArgumentParser(
        description="Proof-of-fire counters for one UTC day.")
    parser.add_argument("--date", default=None,
                        help="UTC day YYYY-MM-DD (default: previous UTC day)")
    parser.add_argument("--account", dest="accounts", action="append",
                        default=[], help="account id (repeatable; default: all)")
    parser.add_argument("--format", dest="fmt", choices=("md", "json"),
                        default="md", help="output format (default: md)")
    args = parser.parse_args(argv)

    date_label = args.date or previous_utc_day()
    try:
        day_start, day_end = utc_day_bounds(date_label)
    except ValueError:
        print(f"bad --date {args.date!r}: expected YYYY-MM-DD",
              file=sys.stderr)
        return 2

    try:
        from persistence.db import make_live_session, persistence_enabled
        from persistence.repositories import ManagementProofRepository
        from persistence.repositories_trades import TradeDealRepository

        if not persistence_enabled():
            print("persistence is disabled (TRADERAIG_PERSIST=0); "
                  "nothing to read", file=sys.stderr)
            return 2
        session = make_live_session()
        try:
            events: list = []
            deals: list = []
            accounts = list(args.accounts)
            if accounts:
                for account_id in accounts:
                    events.extend(
                        ManagementProofRepository(session).list_for_day(
                            day_start, day_end, account_id=account_id))
                    deals.extend(
                        TradeDealRepository(session).list_exits(
                            day_start, day_end, account_id=account_id))
            else:
                events = ManagementProofRepository(session).list_for_day(
                    day_start, day_end)
                deals = TradeDealRepository(session).list_exits(
                    day_start, day_end)
        finally:
            session.close()
    except Exception as exc:  # noqa: BLE001 - a failed read is exit 2
        print(f"proof-of-fire read failed: {type(exc).__name__}: {exc}",
              file=sys.stderr)
        return 2

    agg = aggregate_day(events, deals, day_start=day_start, day_end=day_end)
    account_label = ", ".join(args.accounts) if args.accounts else ""
    if args.fmt == "json":
        print(json.dumps({"date": date_label, "accounts": account_label,
                          "counters": agg}, indent=2, default=str))
    else:
        print(render_markdown(agg, date_label=date_label,
                              account_label=account_label))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
