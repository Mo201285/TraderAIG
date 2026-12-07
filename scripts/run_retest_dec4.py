"""Full-registry fresh-MT5 retest (Dec 1 -> now window) -- ML evidence cycle.

Charter road step 3: expand the ranker's out-of-sample window. The Dec 3
retest covered 4 strategies on 2 assets (1 passed / 3 failed) -- a 4-row
OOS window in which AUC 1.0 happens by chance 25% of the time. This cycle
re-tests EVERY registry strategy (84 entries, 5 assets) on the longer
Dec 1 -> now MT5 window, same protocol as Dec 3 (same worker /candles
feed, same lab pipeline, same 7 gates, disposable output dirs, canonical
registry untouched, no stage changes -- research only).

Window (MT5-stamped times; MT5 bar stamps run +60 min vs true UTC):
  validation window: 2026-11-26 22:11 -> 2026-12-01 00:39 (newest 3000 bars)
  retest window:     2026-12-01 00:39 -> run time (newest N bars)
  N = minutes since validation end, computed at run time (~5500 at Dec 4
  ~21:30 EET), CAPPED at 5000 -- the worker /candles endpoint refuses
  count > 5000 (400). The fetched window is therefore the newest 5000
  bars (~Dec 1 08:40 -> run time), still disjoint from the validation
  window and longer than Dec 3's 3587 bars.

Protocol notes (why this is a NEW window, not an extension of Dec 3):
  * The Dec 3 window (Dec 1 -> Dec 3 12:26) is CONTAINED in this window,
    so the two verdicts for one strategy are not independent evidence.
    The OOS test set takes the LATEST verdict per strategy: this cycle's
    verdicts supersede the Dec 3 ones for the strategies they cover
    (all of them -- the Dec 3 file is kept as the historical record and
    is never overwritten by this script).
  * The train labels are still the Nov 30 validations, so the
    train/test split stays strictly time-ordered.

Mechanism (proven Dec 3): a standalone lab process CANNOT initialize MT5
while the backend holds the terminal lock, so candles come from the live
worker HTTP /candles endpoint (port 8101, M1, fresh) -> CSV -> the lab's
--source csv path. Per-asset fetch/lab failures are recorded and the cycle
continues with the other assets; a failed asset is reported, never faked.

Outputs (operator paths; the branch holds this script as the record):
  C:\\Users\\Administrator\\retest_mt5_dec4.json  (verdicts, all strategies)
  C:\\Users\\Administrator\\retest-dec4\\<asset>_m1.csv
  C:\\Users\\Administrator\\retest-dec4\\out-<asset>\\results.json

Usage (on the device, any shell as Administrator):
  C:\\projac\\TraderAIG\\.venv\\Scripts\\python.exe C:\\Users\\Administrator\\run_retest_dec4.py [--dry-run]
  --dry-run prints the window math only.
"""
from __future__ import annotations

import csv
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

REPO = Path(r"C:\projac\TraderAIG")
HOME = Path(r"C:\Users\Administrator")
RUN_DIR = HOME / "retest-dec4"
WORKER = "http://127.0.0.1:8101/candles"
VENV_PY = REPO / ".venv" / "Scripts" / "python.exe"

# Validation window end, MT5-stamped epoch (2026-12-01 00:39 UTC-stamped).
VALIDATION_END = 1796085540
VALIDATION_RUN = "run_1796077996"
# MT5 bar stamps run +60 min vs true UTC (verified Dec 1).
STAMP_OFFSET = 3600
# Worker /candles cap (scripts/account_worker.py: candles() refuses
# count > 5000 with 400). The window is the newest MAX_BARS bars.
MIN_BARS = 2100
MAX_BARS = 5000


def stamped_now() -> float:
    return time.time() + STAMP_OFFSET


def fmt(epoch: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime(epoch))


def fetch(symbol: str, count: int) -> list:
    url = f"{WORKER}?symbol={symbol}&timeframe=M1&count={count}"
    with urllib.request.urlopen(url, timeout=180) as resp:
        data = json.loads(resp.read().decode())
    candles = data["candles"]
    if len(candles) != count:
        raise RuntimeError(f"{symbol}: worker returned {len(candles)} bars, "
                           f"expected {count}")
    return candles


def write_csv(symbol: str, candles: list) -> Path:
    path = RUN_DIR / f"{symbol.lower()}_m1.csv"
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["timestamp", "open", "high", "low", "close",
                    "volume", "tick_volume"])
        for c in candles:
            w.writerow([c["time"], c["open"], c["high"], c["low"],
                        c["close"], c.get("volume", 0),
                        c.get("tick_volume", 0)])
    return path


def run_lab(asset: str, csv_path: Path) -> Path:
    out_dir = RUN_DIR / f"out-{asset}"
    cmd = [str(VENV_PY), str(REPO / "scripts" / "strategy_lab_run.py"),
           "--source", "csv", "--csv-path", str(csv_path),
           "--assets", asset, "--output-dir", str(out_dir), "--quiet"]
    print("running:", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=str(REPO), check=True)
    return out_dir


def core_ok(report: dict) -> bool:
    gates = report.get("gates", {})
    return bool(gates.get("positive_ev") and gates.get("profit_factor"))


def main(argv=None) -> int:
    args = set(argv or sys.argv[1:])
    dry = "--dry-run" in args
    now = stamped_now()
    count = int((now - VALIDATION_END) / 60)
    span_days = (now - VALIDATION_END) / 86400
    print(f"validation end (stamped): {fmt(VALIDATION_END)}")
    print(f"now (stamped):             {fmt(now)}")
    print(f"retest window bars:        {count}  ({span_days:.2f} days)")
    if count > MAX_BARS:
        print(f"window {count} bars exceeds the worker /candles cap "
              f"({MAX_BARS}); fetching the newest {MAX_BARS} bars")
        count = MAX_BARS
    if count < MIN_BARS and not dry:
        print(f"window under {MIN_BARS} bars -- refusing. "
              f"Run later for a longer window.")
        return 2
    if dry:
        return 0

    RUN_DIR.mkdir(parents=True, exist_ok=True)
    canon_path = REPO / "research" / "strategy_lab" / "data" / "registry.json"
    canonical = {}
    assets = []
    try:
        entries = json.loads(canon_path.read_text(encoding="utf-8"))
        canonical = {e["strategy_id"]: e.get("variant_hash")
                     for e in entries if isinstance(e, dict)}
        assets = sorted({str(e.get("asset", "")).strip().lower()
                         for e in entries if e.get("asset")})
    except Exception as exc:  # noqa: BLE001 - hash check is best-effort
        print(f"canonical registry unreadable ({exc}); "
              "variant_hash_match will be null, asset list empty")
    print(f"assets from canonical registry: {assets}")
    if not assets:
        print("refusing: no assets found in the canonical registry")
        return 2

    results = {}
    windows = {}
    errors = {}
    for asset in assets:
        symbol = asset.upper()
        try:
            candles = fetch(symbol, count)
        except Exception as exc:  # noqa: BLE001 - per-asset failure
            errors[symbol] = f"fetch failed: {exc}"
            print(f"{symbol}: FETCH FAILED ({exc}); continuing", flush=True)
            continue
        csv_path = write_csv(asset, candles)
        first, last = candles[0]["time"], candles[-1]["time"]
        print(f"{symbol}: {len(candles)} bars "
              f"{fmt(first)} -> {fmt(last)}", flush=True)
        try:
            out_dir = run_lab(asset, csv_path)
        except Exception as exc:  # noqa: BLE001 - per-asset failure
            errors[symbol] = f"lab run failed: {exc}"
            print(f"{symbol}: LAB FAILED ({exc}); continuing", flush=True)
            continue
        reports = json.loads(
            (out_dir / "results.json").read_text(encoding="utf-8")
        )["validation_reports"]
        by_id = {r["strategy_id"]: r for r in reports}
        windows[symbol] = {
            "fetched": len(candles),
            "fetched_range_utc": f"{fmt(first)} -> {fmt(last)}",
            "validation_window_utc":
                "2026-11-26 22:11 -> 2026-12-01 00:39",
            "validation_window_bars": 3000,
            "rehearsal_bars": len(candles),
            "rehearsal_range_utc": f"{fmt(first)} -> {fmt(last)}",
            "rehearsal_span_days": round(span_days, 2),
            "disjoint_from_validation": first >= VALIDATION_END,
            "strategies_reported": len(by_id),
        }
        try:
            out_reg = json.loads(
                (out_dir / "registry.json").read_text(encoding="utf-8"))
            out_hashes = {e.get("strategy_id"): e.get("variant_hash")
                          for e in out_reg}
        except Exception:  # noqa: BLE001
            out_hashes = {}
        for sid, rep in sorted(by_id.items()):
            wf = rep.get("walkforward_wins", 0)
            folds = rep.get("walkforward_folds", 0)
            match = None
            if sid in canonical:
                out_hash = out_hashes.get(sid)
                match = (out_hash == canonical[sid]
                         if out_hash is not None else None)
            results[sid] = {
                "strategy_id": sid,
                "asset": symbol,
                "variant_hash_match": match,
                "bars": len(candles),
                "trades": rep.get("samples"),
                "win_rate": rep.get("win_rate"),
                "expected_value": rep.get("expected_value"),
                "profit_factor": rep.get("profit_factor"),
                "max_drawdown": rep.get("max_drawdown"),
                "oos_ev": rep.get("oos_ev"),
                "walkforward": f"{wf}/{folds}",
                "monte_carlo_survival": rep.get("monte_carlo_survival"),
                "gates": rep.get("gates"),
                "passed": rep.get("passed"),
                "core_ok": core_ok(rep),
                "ok": core_ok(rep),
                "reason": ("core gates pass on fresh MT5 window"
                           if core_ok(rep) else
                           "core gates fail on fresh MT5 window"),
            }

    passed = sum(1 for r in results.values() if r.get("passed"))
    summary = {
        "run": "retest_mt5_dec4",
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time())),
        "validation_run": VALIDATION_RUN,
        "validation_run_end_utc": "2026-12-01 00:39",
        "source": "mt5 terminal (worker /candles, same feed as validation)",
        "supersedes": "retest_mt5_dec3.json (same strategies, contained "
                      "window -- latest verdict per strategy wins; the "
                      "Dec 3 file is kept untouched as the record)",
        "results": results,
        "windows": windows,
        "errors": errors,
        "strategies_reported": len(results),
        "passed": passed,
        "ran": True,
    }
    out_path = HOME / "retest_mt5_dec4.json"
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\nwrote {out_path}")
    print(f"strategies reported: {len(results)}, passed: {passed}")
    if errors:
        print(f"errors: {errors}")
    for sid, r in sorted(results.items()):
        print(f"  {sid}: trades={r['trades']} EV={r['expected_value']} "
              f"PF={r['profit_factor']} passed={r['passed']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
