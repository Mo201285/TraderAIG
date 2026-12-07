"""One-time reclassification of registry rows stuck at instrument_type "unknown".

Rows registered before the 2026-11-27 classifier existed never got their
type re-derived (the lab run only registers *new* strategies), so the
24 XAUUSD and 25 BTCUSD candidate rows still read "unknown" -- which bars
them from paper/production even though the classifier reads them as
metal and crypto.

Usage (from the repo root, on the device -- it edits the live registry):

    python scripts/reclassify_registry.py --dry-run     # default: print only
    python scripts/reclassify_registry.py --apply       # backup + write

Dry-run never writes: the registry is loaded in-memory only. --apply
copies registry.json to registry.json.bak.<timestamp> first, then writes
the reclassified file. Running twice is a no-op the second time: typed
rows are never overwritten and unclassifiable rows stay "unknown".
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from research.strategy_lab.registry import StrategyRegistry  # noqa: E402

DEFAULT_REGISTRY = (
    ROOT / "research" / "strategy_lab" / "data" / "registry.json"
)


def reclassify(registry_path: Path, apply: bool = False) -> dict:
    """Re-derive instrument types for unknown rows; return the report.

    With apply=False nothing is written (the registry is loaded with
    its save path cleared). With apply=True the file is backed up
    first, then the reclassified registry is written.
    """
    registry_path = Path(registry_path)
    if not registry_path.exists():
        raise FileNotFoundError(f"registry not found: {registry_path}")
    reg = StrategyRegistry(str(registry_path))
    total = reg.load()
    unknown_before = sum(
        1 for e in reg.list()
        if str(e.instrument_type or "").strip().lower() in ("", "unknown")
    )
    backup = None
    if not apply:
        reg.path = None  # _save() is a no-op without a path: dry-run
    else:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        backup = registry_path.with_name(
            f"{registry_path.name}.bak.{stamp}")
        n = 0
        while backup.exists():
            n += 1
            backup = registry_path.with_name(
                f"{registry_path.name}.bak.{stamp}.{n}")
        shutil.copy2(registry_path, backup)
    changes = []
    for entry in reg.list():
        before = str(entry.instrument_type or "").strip().lower()
        if before not in ("", "unknown"):
            continue
        derived = reg.refresh_instrument_type(entry.strategy_id)
        if derived is not None:
            changes.append({
                "strategy_id": entry.strategy_id,
                "asset": entry.asset,
                "stage": entry.stage.value,
                "old": "unknown",
                "new": derived,
            })
    counts_after = Counter(
        str(e.instrument_type or "unknown") for e in reg.list())
    return {
        "registry": str(registry_path),
        "dry_run": not apply,
        "total": total,
        "unknown_before": unknown_before,
        "reclassified": changes,
        "counts_after": dict(sorted(counts_after.items())),
        "backup": str(backup) if backup is not None else None,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Reclassify registry rows stuck at instrument_type "
                    "'unknown' (one-time repair; default is dry-run).")
    parser.add_argument(
        "--registry", type=Path, default=DEFAULT_REGISTRY,
        help="path to registry.json (default: the lab data dir)")
    parser.add_argument(
        "--apply", action="store_true",
        help="back up registry.json and write the reclassified file")
    parser.add_argument(
        "--dry-run", action="store_true",
        help="print the planned changes without writing (the default)")
    args = parser.parse_args(argv)
    if args.dry_run and args.apply:
        parser.error("--dry-run and --apply contradict each other")
    try:
        report = reclassify(args.registry, apply=args.apply)
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    n = len(report["reclassified"])
    by_new = Counter(c["new"] for c in report["reclassified"])
    mode = "APPLY" if args.apply else "DRY-RUN"
    print(f"[{mode}] {report['registry']}: {report['total']} entries, "
          f"{report['unknown_before']} unknown before, {n} reclassified "
          f"({dict(by_new) if n else 'none'})")
    if args.apply:
        print(f"backup: {report['backup']}")
    print(f"counts after: {report['counts_after']}")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
