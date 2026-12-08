"""Revalidate the December BTCUSD strategies on venue M15 bars (step 6).

Why: the December engines signal on BTCUSD M15 bars that come from the
cloud (Twelve Data/Binance), NOT the venue. On Dec 5 the venue sat
+1,596.79 (+3.65%) above Twelve Data on average, and the venue day was
-2.61% against Twelve Data's -5.32%: two different price series. The
charter forbids any strategy trading live on Twelve Data candles until
revalidated on venue bars through governance. This script produces that
revalidation evidence: the same lab gates, run on the same M15 bars the
engine signals on, once on venue bars and once on cloud bars, side by
side. It NEVER flips the live switch -- the cutover is a governance
decision, recorded separately.

Method
------
fetch:
  * venue leg -- BTCUSD M15 from the December workers' /worker/candles
    (primary :8100, cross-check :8101), count=3000, with warming retries.
  * cloud leg -- BTCUSD M15 from CloudFeed (Twelve Data), same count.
  * both legs are trimmed to the same newest N bars. Venue bar times are
    MT5 server-local, cloud bar times are UTC, so the legs are aligned by
    an explicit offset search ({0, +7200, -7200} seconds); the chosen
    offset and the matched fraction are recorded in the manifest, never
    assumed. Divergence is measured on the time-aligned pairs.
  * venue bars are written to CSV with UTC-aligned timestamps so the lab
    sees true UTC times (the charter's UTC-fixed rule).
evaluate:
  * the lab runs once per leg: ``strategy_lab_run.py --source csv
    --csv-path <leg> --assets btcusd --output-dir out-<leg>
    --generation-guard --timeframe M15``. The generation guard is
    mandatory: without it the run folds the live MT5 ledger into the
    output registry, which would contaminate venue evidence with MT5
    executions. The output registries are disposable per-leg dirs.
merge:
  * reads both legs' results.json and builds one verdict row per
    strategy: the lab's 7 gates on venue bars vs on cloud bars, whether
    the pass/fail agrees, and the divergence that explains any split.

Exit codes: 0 = the step ran and its artefacts are written; 2 = the step
failed (a leg could not be fetched, a lab run failed, a results file is
missing). A failed fetch never writes a partial manifest.
"""
from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SYMBOL = "BTCUSD"
ASSET = "btcusd"
TIMEFRAME = "M15"
BAR_SECONDS = 900
COUNT = 3000
WORKER_PORTS = (8100, 8101)
RUN_NAME = "revalidate-venue-btcusd-2026-12-08"
# Read-only: CloudFeed credentials live in the live checkout's .env (the
# worktree has none). This mirrors the Dec 6 probe script; nothing is
# written to the live checkout.
LIVE_ENV = Path(r"C:\projac\TraderAIG\.env")
# Dec 5 reference (venue minus Twelve Data), for the merge's comparison.
DEC5_REFERENCE = {
    "venue_minus_td_mean_usd": 1596.79,
    "venue_minus_td_mean_pct": 0.0365,
    "venue_day_return": -0.0261,
    "td_day_return": -0.0532,
}


def _utc_now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _get(url: str, timeout: int = 120):
    """GET a JSON document; returns (http_status, body_dict)."""
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001 - a non-JSON error page is still a failure
            body = {"error": f"HTTP {exc.code}"}
        return exc.code, body
    except Exception as exc:  # noqa: BLE001 - unreachable worker is a fetch failure
        return None, {"error": str(exc)}


def fetch_worker_candles(port: int, symbol: str, timeframe: str, count: int,
                         retries: int = 12, wait_s: int = 15):
    """Venue bars from one December worker, with warming retries.

    Returns (rows, meta). Rows are the worker's candle dicts, oldest
    first. A cold cache answers 503 'warming' and then serves on retry.
    """
    url = (f"http://127.0.0.1:{port}/worker/candles?symbol={symbol}"
           f"&timeframe={timeframe}&count={count}")
    last_error = "no attempt made"
    for attempt in range(1, retries + 1):
        status, body = _get(url)
        if status == 200 and body.get("ok") is True:
            rows = sorted(body.get("candles") or [],
                          key=lambda r: float(r.get("time") or 0.0))
            meta = {
                "port": port, "rows": len(rows),
                "limited": bool(body.get("limited")),
                "cached": bool(body.get("cached")),
                "first_time": rows[0]["time"] if rows else None,
                "last_time": rows[-1]["time"] if rows else None,
                "first_close": rows[0]["close"] if rows else None,
                "last_close": rows[-1]["close"] if rows else None,
                "attempts": attempt,
            }
            return rows, meta
        last_error = (f"HTTP {status}: "
                      f"{str(body.get('error') or body)[:200]}")
        print(f"  worker :{port} attempt {attempt}/{retries}: {last_error}",
              flush=True)
        if attempt < retries:
            time.sleep(wait_s)
    raise RuntimeError(
        f"worker :{port} /worker/candles never answered ok: {last_error}")


def fetch_cloud_candles(symbol: str, timeframe: str, count: int):
    """Cloud (Twelve Data) bars through CloudFeed. Returns (rows, meta)."""
    from dotenv import load_dotenv

    load_dotenv(str(LIVE_ENV))
    from operations.cloud_feed import CloudFeed

    bars = CloudFeed()(symbol, timeframe, count)
    rows = [{"time": float(b.time), "open": float(b.open),
             "high": float(b.high), "low": float(b.low),
             "close": float(b.close), "volume": float(b.volume or 0.0),
             "tick_volume": 0.0}
            for b in (bars or [])]
    rows.sort(key=lambda r: r["time"])
    meta = {
        "rows": len(rows),
        "first_time": rows[0]["time"] if rows else None,
        "last_time": rows[-1]["time"] if rows else None,
        "first_close": rows[0]["close"] if rows else None,
        "last_close": rows[-1]["close"] if rows else None,
    }
    return rows, meta


def align_legs(venue_rows, cloud_rows, offsets=(0, 7200, -7200)):
    """Align two legs by bar time, searching the clock offset explicitly.

    Venue bar times are MT5 server-local; cloud bar times are UTC. The
    offset is DETECTED (the offset with the most time-matched pairs wins)
    and returned, never assumed. Returns (offset, pairs) where pairs is a
    list of (venue_row, cloud_row) sharing one aligned bar time.
    """
    cloud_by_time = {float(r["time"]): r for r in cloud_rows}
    best = (None, [])
    for offset in offsets:
        pairs = [(v, cloud_by_time[float(v["time"]) - offset])
                 for v in venue_rows
                 if float(v["time"]) - offset in cloud_by_time]
        if len(pairs) > len(best[1]):
            best = (offset, pairs)
    return best


def divergence_stats(pairs):
    """Venue-minus-cloud close divergence on time-aligned pairs."""
    if not pairs:
        return {"pairs": 0, "mean_usd": None, "mean_pct": None,
                "mean_abs_usd": None, "mean_abs_pct": None,
                "max_abs_usd": None, "max_abs_pct": None}
    diffs = [float(v["close"]) - float(c["close"]) for v, c in pairs]
    pcts = [d / float(c["close"]) for d, (_, c) in zip(diffs, pairs)
            if float(c["close"])]
    abs_diffs = [abs(d) for d in diffs]
    abs_pcts = [abs(p) for p in pcts]
    return {
        "pairs": len(pairs),
        "mean_usd": round(sum(diffs) / len(diffs), 2),
        "mean_pct": round(sum(pcts) / len(pcts), 6) if pcts else None,
        "mean_abs_usd": round(sum(abs_diffs) / len(abs_diffs), 2),
        "mean_abs_pct": round(sum(abs_pcts) / len(abs_pcts), 6)
        if abs_pcts else None,
        "max_abs_usd": round(max(abs_diffs), 2),
        "max_abs_pct": round(max(abs_pcts), 6) if abs_pcts else None,
    }


def write_csv(path: Path, rows, utc_offset: float = 0.0) -> Path:
    """Write lab CSV: timestamp (UTC seconds), o/h/l/c, volume, tick_volume.

    Venue bars are written with UTC-aligned timestamps (their MT5 time
    minus the detected offset); cloud bars are already UTC (offset 0).
    The lab's volume column carries no traded volume on these bars, so
    venue volume is 0 and tick_volume carries the MT5 tick count (the
    same mapping the venue retests use); cloud volume is Twelve Data's.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["timestamp", "open", "high", "low", "close",
                    "volume", "tick_volume"])
        for r in rows:
            w.writerow([float(r["time"]) - float(utc_offset),
                        r["open"], r["high"], r["low"], r["close"],
                        r.get("volume", 0) or 0,
                        r.get("tick_volume", 0) or 0])
    return path


def lab_command(venv_py, lab_script, csv_path, out_dir):
    """The exact lab invocation for one leg. Pure, so tests can assert the
    generation guard and the M15 timeframe without running it."""
    return [str(venv_py), str(lab_script),
            "--source", "csv", "--csv-path", str(csv_path),
            "--assets", ASSET, "--output-dir", str(out_dir),
            "--generation-guard", "--timeframe", TIMEFRAME, "--quiet"]


def run_lab(venv_py, lab_script, csv_path, out_dir):
    cmd = lab_command(venv_py, lab_script, csv_path, out_dir)
    print("running:", " ".join(cmd), flush=True)
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
    if res.returncode != 0:
        raise RuntimeError(
            f"lab run failed for {csv_path} (exit {res.returncode}):\n"
            f"{(res.stdout or '')[-2000:]}\n{(res.stderr or '')[-2000:]}")
    print(f"  lab ok: {out_dir}", flush=True)


def cmd_fetch(args) -> int:
    run_dir = Path(args.run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    print(f"fetch: {SYMBOL} {TIMEFRAME} count={args.count}", flush=True)

    print("  venue leg: worker :8100 ...", flush=True)
    venue_rows, venue_meta = fetch_worker_candles(
        args.venue_port, SYMBOL, TIMEFRAME, args.count)
    print(f"  venue leg: {venue_meta['rows']} bars "
          f"{venue_meta['first_time']}..{venue_meta['last_time']}", flush=True)

    print("  venue cross-check: worker :8101 ...", flush=True)
    x_rows, x_meta = fetch_worker_candles(
        8101 if args.venue_port == 8100 else 8100,
        SYMBOL, TIMEFRAME, args.count)
    print(f"  venue cross-check: {x_meta['rows']} bars", flush=True)

    print("  cloud leg: CloudFeed ...", flush=True)
    cloud_rows, cloud_meta = fetch_cloud_candles(SYMBOL, TIMEFRAME, args.count)
    print(f"  cloud leg: {cloud_meta['rows']} bars "
          f"{cloud_meta['first_time']}..{cloud_meta['last_time']}", flush=True)

    if not venue_rows or not cloud_rows:
        raise RuntimeError("a leg came back empty; refusing a partial fetch")
    n = min(len(venue_rows), len(cloud_rows))
    venue_rows = venue_rows[-n:]
    cloud_rows = cloud_rows[-n:]
    x_rows = x_rows[-min(len(x_rows), n):]

    offset, pairs = align_legs(venue_rows, cloud_rows)
    if offset is None or len(pairs) < 0.9 * n:
        raise RuntimeError(
            f"legs do not align: best offset {offset} matched "
            f"{len(pairs)}/{n} bars; refusing a misaligned revalidation")
    div = divergence_stats(pairs)
    _, x_pairs = align_legs(venue_rows, x_rows, offsets=(0,))
    x_div = divergence_stats(x_pairs)
    print(f"  aligned offset: {offset}s, matched {len(pairs)}/{n}", flush=True)
    print(f"  venue-cloud divergence: mean {div['mean_usd']} USD "
          f"({div['mean_pct']:.4%}), mean abs {div['mean_abs_usd']} USD, "
          f"max abs {div['max_abs_usd']} USD", flush=True)
    print(f"  venue cross-check (:8100 vs :8101): {len(x_pairs)} pairs, "
          f"mean abs {x_div['mean_abs_usd']} USD", flush=True)

    venue_csv = write_csv(run_dir / "venue_btcusd_m15.csv", venue_rows,
                          utc_offset=offset)
    x_csv = write_csv(run_dir / "venue_xcheck_btcusd_m15.csv", x_rows,
                      utc_offset=offset)
    cloud_csv = write_csv(run_dir / "cloud_btcusd_m15.csv", cloud_rows,
                          utc_offset=0.0)
    manifest = {
        "run": RUN_NAME,
        "fetched_at": _utc_now_iso(),
        "symbol": SYMBOL, "timeframe": TIMEFRAME,
        "count_requested": args.count, "count_aligned": n,
        "venue": {**venue_meta, "csv": str(venue_csv)},
        "venue_cross_check": {**x_meta, "csv": str(x_csv),
                              "aligned_pairs": len(x_pairs),
                              "divergence_vs_primary": x_div},
        "cloud": {**cloud_meta, "csv": str(cloud_csv)},
        "alignment": {"offset_seconds": offset,
                      "matched_pairs": len(pairs),
                      "matched_fraction": round(len(pairs) / n, 4)},
        "divergence_venue_minus_cloud": div,
        "dec5_reference": DEC5_REFERENCE,
    }
    manifest_path = run_dir / "fetch_manifest.json"
    with open(manifest_path, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, ensure_ascii=False)
    print(f"fetch ok: manifest {manifest_path}", flush=True)
    return 0


def _load_results(out_dir: Path):
    path = Path(out_dir) / "results.json"
    if not path.exists():
        raise RuntimeError(f"lab results missing: {path} (run evaluate first)")
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def cmd_evaluate(args) -> int:
    run_dir = Path(args.run_dir)
    lab_script = ROOT / "scripts" / "strategy_lab_run.py"
    venv_py = Path(args.venv_python or sys.executable)
    for leg in ("venue", "cloud"):
        csv_path = run_dir / f"{leg}_btcusd_m15.csv"
        if not csv_path.exists():
            raise RuntimeError(f"missing {csv_path} (run fetch first)")
        print(f"evaluate: {leg} leg ...", flush=True)
        run_lab(venv_py, lab_script, csv_path, run_dir / f"out-{leg}")
    print("evaluate ok", flush=True)
    return 0


def cmd_merge(args) -> int:
    run_dir = Path(args.run_dir)
    manifest_path = run_dir / "fetch_manifest.json"
    if not manifest_path.exists():
        raise RuntimeError(f"missing {manifest_path} (run fetch first)")
    with open(manifest_path, encoding="utf-8") as fh:
        manifest = json.load(fh)
    venue = _load_results(run_dir / "out-venue")
    cloud = _load_results(run_dir / "out-cloud")
    venue_reports = {r["strategy_id"]: r
                     for r in venue.get("validation_reports", [])}
    cloud_reports = {r["strategy_id"]: r
                     for r in cloud.get("validation_reports", [])}
    rows = []
    for sid in sorted(set(venue_reports) | set(cloud_reports)):
        v = venue_reports.get(sid)
        c = cloud_reports.get(sid)

        def leg(report):
            if report is None:
                return None
            return {
                "samples": report.get("samples"),
                "win_rate": report.get("win_rate"),
                "expected_value": report.get("expected_value"),
                "profit_factor": report.get("profit_factor"),
                "oos_ev": report.get("oos_ev"),
                "walkforward": (f"{report.get('walkforward_wins')}/"
                                f"{report.get('walkforward_folds')}"),
                "survival": report.get("monte_carlo_survival"),
                "max_drawdown": report.get("max_drawdown"),
                "gates": report.get("gates") or {},
                "passed": bool(report.get("passed")),
            }

        v_leg, c_leg = leg(v), leg(c)
        agrees = (None if v_leg is None or c_leg is None
                  else v_leg["passed"] == c_leg["passed"])
        rows.append({
            "strategy_id": sid,
            "venue": v_leg, "cloud": c_leg,
            "pass_agrees": agrees,
            "venue_passes": (v_leg or {}).get("passed"),
            "cloud_passes": (c_leg or {}).get("passed"),
        })
    venue_pass = sum(1 for r in rows if r["venue_passes"])
    cloud_pass = sum(1 for r in rows if r["cloud_passes"])
    both_pass = sum(1 for r in rows
                    if r["venue_passes"] and r["cloud_passes"])
    disagree = [r["strategy_id"] for r in rows
                if r["pass_agrees"] is False]
    verdict = {
        "run": RUN_NAME,
        "merged_at": _utc_now_iso(),
        "symbol": SYMBOL, "timeframe": TIMEFRAME,
        "count_aligned": manifest.get("count_aligned"),
        "alignment": manifest.get("alignment"),
        "divergence_venue_minus_cloud":
            manifest.get("divergence_venue_minus_cloud"),
        "dec5_reference": DEC5_REFERENCE,
        "venue_leg": {
            "bars": venue.get("assets", {}).get(ASSET, {}).get("bar_count"),
            "run_id": venue.get("run_id"),
            "timeframe": venue.get("timeframe"),
        },
        "cloud_leg": {
            "bars": cloud.get("assets", {}).get(ASSET, {}).get("bar_count"),
            "run_id": cloud.get("run_id"),
            "timeframe": cloud.get("timeframe"),
        },
        "summary": {
            "strategies_compared": len(rows),
            "venue_passes_all_gates": venue_pass,
            "cloud_passes_all_gates": cloud_pass,
            "pass_on_both_legs": both_pass,
            "pass_disagreements": disagree,
        },
        "rows": rows,
    }
    verdict_path = run_dir / "revalidate_venue_btcusd_dec8.json"
    with open(verdict_path, "w", encoding="utf-8") as fh:
        json.dump(verdict, fh, indent=2, ensure_ascii=False)
    print(f"merge ok: {verdict_path}", flush=True)
    print(f"  strategies compared: {len(rows)}", flush=True)
    print(f"  venue passes all gates: {venue_pass} | "
          f"cloud passes all gates: {cloud_pass} | both: {both_pass}", flush=True)
    if disagree:
        print(f"  pass disagreements ({len(disagree)}): "
              f"{', '.join(disagree)}", flush=True)
    else:
        print("  pass/fail agrees on every strategy", flush=True)
    def _num(leg, key, spec):
        # A report value can be null (a leg with no trades for that
        # variant); render it instead of crashing the summary.
        value = None if leg is None else leg.get(key)
        return "n/a" if value is None else format(value, spec)

    for r in rows:
        v, c = r["venue"], r["cloud"]
        print(f"  {str(r['strategy_id']):44s} venue="
              f"{'PASS' if r['venue_passes'] else 'fail'}"
              f" (n={None if v is None else v['samples']}, "
              f"EV {_num(v, 'expected_value', '+.3f')}, "
              f"PF {_num(v, 'profit_factor', '.2f')})"
              f" cloud={'PASS' if r['cloud_passes'] else 'fail'}"
              f" (n={None if c is None else c['samples']}, "
              f"EV {_num(c, 'expected_value', '+.3f')}, "
              f"PF {_num(c, 'profit_factor', '.2f')})",
              flush=True)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=["fetch", "evaluate", "merge", "all"],
                    help="fetch legs, evaluate both legs in the lab, "
                    "merge the verdicts, or run all three in order")
    ap.add_argument("--run-dir", type=Path,
                    default=ROOT / "hidden_files" / RUN_NAME,
                    help="directory for CSVs, manifests and verdicts "
                    "(default: repo hidden_files/<run>)")
    ap.add_argument("--count", type=int, default=COUNT,
                    help="bars per leg (default 3000)")
    ap.add_argument("--venue-port", type=int, default=WORKER_PORTS[0],
                    help="primary December worker port (default 8100; "
                    "the other worker is always the cross-check)")
    ap.add_argument("--venv-python", type=str, default=None,
                    help="python for the lab subprocess "
                    "(default: this interpreter)")
    args = ap.parse_args(argv)
    steps = {"fetch": [cmd_fetch], "evaluate": [cmd_evaluate],
             "merge": [cmd_merge],
             "all": [cmd_fetch, cmd_evaluate, cmd_merge]}[args.step]
    for step in steps:
        rc = step(args)
        if rc:
            return rc
    return 0


if __name__ == "__main__":
    sys.exit(main())
