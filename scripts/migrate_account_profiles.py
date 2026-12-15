"""Legacy account migration pass (MT5 entry unification step 3).

Tags pre-step-2 MT5 rows with the explicit ``unknown`` verification
state and completes any missing account profile / empty clearance
file. Dry-run by default: nothing is written until ``--apply``.
Existing profiles, adopted clearance entries and declared
verification states are never overwritten, and no account is
retroactively blocked (only ``stored_unverified`` blocks consent and
worker start).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply", action="store_true",
        help="write the migration (default: dry-run report only)")
    args = parser.parse_args(argv)

    from accounts.provisioning import migrate_legacy_accounts
    from persistence.repositories_accounts import (
        AccountRegistryRepository,
    )

    report = migrate_legacy_accounts(
        AccountRegistryRepository(), dry_run=not args.apply)
    print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
