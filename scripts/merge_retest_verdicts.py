"""Merge retest verdict files into one time-ordered OOS test set.

Each retest cycle writes one file (``retest_mt5_dec3.json``,
``retest_mt5_dec4.json``) whose per-asset windows differ: the worker
serves only the history its terminal holds, so EURUSD can come back
from 2024, USDCAD can stop on Dec 3, and NZDUSD can start a few hours
before the validation end. A verdict is OOS evidence only when its
window is (mostly) AFTER the validation window, so every asset window
is qualified before its verdicts are accepted:

- the window starts at or after the validation end -> qualifies;
- the window starts before the validation end but the overlap is under
  ``MAX_OVERLAP_FRACTION`` (5%) of the window span -> qualifies (the
  Dec 3 precedent: 16/3587 bars, 0.45%);
- the window ends before the validation end (a stale or ancient feed)
  or the overlap is 5% or more -> rejected. The merge then falls back
  to an older cycle's verdict for that asset when one qualifies;
  otherwise the asset gets no test rows at all.

Newest qualifying verdict wins per strategy. The output has the same
``{"results": ...}`` shape a retest file has, so
``scripts/train_ranker.py`` takes it unchanged as ``--retest``, plus a
``"merge"`` block recording per-asset provenance and every rejection:
nothing is silently dropped, and a rejected window is a feed fact (the
terminal is not receiving that symbol's ticks), not a verdict.
"""

from __future__ import annotations

import argparse
import datetime
import json
from pathlib import Path

#: A retest window may start a little before the validation end (the
#: terminal's newest N bars can reach back past it) as long as the
#: overlap is a small fraction of the window. 5% keeps the Dec 3
#: precedent (0.45%) and the Dec 4 NZDUSD window (3.2%) while rejecting
#: the Dec 4 USDCAD window (28%).
MAX_OVERLAP_FRACTION = 0.05

#: Validation end, UTC -- the end of ``validation_window_utc`` in the
#: retest files ("2026-11-26 22:11 -> 2026-12-01 00:39"), the same
#: frame the retest windows record ``fetched_range_utc`` in. The value
#: below MUST match that window end; a one-hour slip silently re-times
#: every overlap fraction.
DEFAULT_VALIDATION_END = "2026-12-01 00:39"


def _parse_dt(text: str) -> datetime.datetime:
    return datetime.datetime.strptime(text.strip(), "%Y-%m-%d %H:%M")


def _parse_range(text: str) -> tuple[datetime.datetime, datetime.datetime]:
    start, end = text.split("->")
    return _parse_dt(start), _parse_dt(end)


def qualify_window(window: dict, validation_end: datetime.datetime,
                   max_overlap: float = MAX_OVERLAP_FRACTION
                   ) -> tuple[str, float, str]:
    """Qualify one asset window against the validation end.

    Returns ``(decision, overlap_fraction, reason)`` where decision is
    ``"accepted"`` or ``"rejected"``. The overlap fraction is the share
    of the window's span that lies before the validation end.
    """
    raw = (window.get("fetched_range_utc")
           or window.get("rehearsal_range_utc") or "")
    if not raw:
        return "rejected", 1.0, "no fetched range recorded for the window"
    start, end = _parse_range(raw)
    if end <= validation_end:
        return ("rejected", 1.0,
                f"window ends {end:%Y-%m-%d %H:%M}, before the validation "
                f"end {validation_end:%Y-%m-%d %H:%M} (stale or ancient "
                "feed, not a retest of this cycle)")
    span_min = (end - start).total_seconds() / 60.0
    if span_min <= 0:
        return "rejected", 1.0, "window has no positive span"
    overlap_min = max(
        0.0, (validation_end - start).total_seconds() / 60.0)
    fraction = overlap_min / span_min
    if fraction >= max_overlap:
        return ("rejected", round(fraction, 4),
                f"window overlaps the validation window by "
                f"{overlap_min:.0f}/{span_min:.0f} minutes "
                f"({fraction:.1%}), at or over the {max_overlap:.0%} limit")
    return ("accepted", round(fraction, 4),
            "window starts at or after the validation end"
            if overlap_min == 0 else
            f"window overlaps the validation window by "
            f"{overlap_min:.0f}/{span_min:.0f} minutes ({fraction:.1%}), "
            f"under the {max_overlap:.0%} limit")


def merge_retest_files(inputs: list[str | Path],
                       validation_end: str = DEFAULT_VALIDATION_END
                       ) -> dict:
    """Merge retest files (chronological order) into one verdict set.

    Per asset, the newest QUALIFYING window wins; a rejected window
    leaves the older cycle's verdicts in place. Strategies whose asset
    never qualifies in any file get no row.
    """
    end = _parse_dt(validation_end)
    chosen: dict[str, dict] = {}
    per_asset: dict[str, dict] = {}
    for path in inputs:
        path = Path(path)
        raw = json.loads(path.read_text(encoding="utf-8"))
        results = raw.get("results") or {}
        windows = raw.get("windows") or {}
        for asset, window in windows.items():
            key = str(asset).strip().upper()
            decision, fraction, reason = qualify_window(window, end)
            record = {
                "source": path.name,
                "window": (window.get("fetched_range_utc")
                           or window.get("rehearsal_range_utc") or ""),
                "overlap_fraction": fraction,
                "decision": decision,
                "reason": reason,
            }
            if decision != "accepted":
                record["strategies"] = 0
                existing = per_asset.get(key)
                if existing is not None and existing["decision"] == "accepted":
                    # Newest window rejected; the older qualifying
                    # verdicts stand, and the rejection stays on the
                    # record so the fallback is visible, not silent.
                    existing.setdefault("rejected_newer", []).append(record)
                else:
                    per_asset[key] = record
                continue
            picked = 0
            for strategy_id, verdict in results.items():
                if not isinstance(verdict, dict) or "passed" not in verdict:
                    continue
                if str(verdict.get("asset") or "").strip().upper() != key:
                    continue
                merged = dict(verdict)
                merged["merge_source"] = path.name
                merged["merge_window"] = record["window"]
                chosen[strategy_id] = merged
                picked += 1
            record["strategies"] = picked
            per_asset[key] = record
    merged = {
        "results": chosen,
        "windows": {asset: {"fetched_range_utc": rec["window"],
                            "source": rec["source"],
                            "overlap_fraction": rec["overlap_fraction"],
                            "decision": rec["decision"]}
                    for asset, rec in per_asset.items()},
        "merge": {
            "validation_end": validation_end,
            "max_overlap_fraction": MAX_OVERLAP_FRACTION,
            "inputs": [Path(p).name for p in inputs],
            "per_asset": per_asset,
            "strategies": len(chosen),
            "passed": sum(1 for v in chosen.values()
                          if v.get("passed")),
        },
    }
    return merged


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Merge retest verdict files into one time-ordered "
                    "OOS test set (see module docstring for the "
                    "window-qualification rule).")
    parser.add_argument("--inputs", nargs="+", required=True,
                        help="retest JSON files in chronological order "
                             "(oldest first)")
    parser.add_argument("--validation-end", default=DEFAULT_VALIDATION_END,
                        help="validation end, UTC "
                             "(default: %(default)s)")
    parser.add_argument("--output", required=True,
                        help="merged verdict JSON to write")
    args = parser.parse_args(argv)
    merged = merge_retest_files(args.inputs, args.validation_end)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(merged, indent=2, ensure_ascii=False),
                   encoding="utf-8")
    for asset, rec in merged["merge"]["per_asset"].items():
        print(f"{asset}: {rec['decision']} ({rec['reason']}) "
              f"[{rec['strategies']} strategies, source {rec['source']}]")
    print(f"merged: {merged['merge']['strategies']} strategies, "
          f"{merged['merge']['passed']} passed -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
