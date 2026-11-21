from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from .config import ConfigError, load_config
from .parser import ParseError
from .service import collect_and_store, provision
from .store import AffiliateStore


DEFAULT_CONFIG = Path(__file__).with_name("config.example.toml")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m ft_affiliate")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    commands = parser.add_subparsers(dest="command", required=True)
    collect = commands.add_parser("collect", help="read visible affiliate data from an open Chrome tab")
    collect.add_argument("--config", type=Path, default=argparse.SUPPRESS)
    claim = commands.add_parser("claim", help="map a ForTraders Customer ID to a TraderAIG user")
    claim.add_argument("--config", type=Path, default=argparse.SUPPRESS)
    claim.add_argument("--customer-id", required=True)
    claim.add_argument("--ref", required=True, dest="trader_user_id")
    provisioner = commands.add_parser("provision", help="preview or deliver eligible entitlements")
    provisioner.add_argument("--config", type=Path, default=argparse.SUPPRESS)
    modes = provisioner.add_mutually_exclusive_group()
    modes.add_argument("--dry-run", action="store_true")
    modes.add_argument("--apply", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        config = load_config(args.config)
        store = AffiliateStore(config.database_path)
        if args.command == "collect":
            snapshot_id, count = collect_and_store(config, store)
            print(f"Collection saved: {count} commission row(s), snapshot {snapshot_id}.")
            return 0
        if args.command == "claim":
            customer_id = args.customer_id.strip()
            trader_user_id = args.trader_user_id.strip()
            if (
                not customer_id
                or not trader_user_id
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", customer_id)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,199}", trader_user_id)
            ):
                print("Customer ID and TraderAIG reference must be non-empty local identifiers.")
                return 2
            store.claim_customer(customer_id, trader_user_id)
            print("Customer mapping saved.")
            return 0
        result = provision(
            config,
            store,
            apply=args.apply,
            force_dry_run=args.dry_run,
        )
        mode = "apply" if args.apply and not args.dry_run else "dry-run"
        print(
            f"{mode}: eligible={result.eligible} queued={result.created} "
            f"attempted={result.attempted} delivered={result.delivered} "
            f"failed={result.failed} unmatched={result.skipped}."
        )
        if args.apply and (config.dry_run or not config.enabled):
            print("Delivery is gated: set enabled=true and dry_run=false in local config.")
        return 0
    except (ConfigError, ParseError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        message = str(exc) if exc.__class__.__module__.startswith("ft_affiliate") else "operation failed"
        print(f"Error: {message}", file=sys.stderr)
        return 1
