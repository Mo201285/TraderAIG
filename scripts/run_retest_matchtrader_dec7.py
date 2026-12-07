"""Match-Trader venue retest for the FundingPips December 2026 competition.

Re-evaluates the lab's strategy families on Match-Trader M1 venue bars
(account 101377873), reusing the Dec 3/5 retest protocol: venue bars
-> per-asset CSV -> strategy_lab_run.py --source csv --generation-guard
-> merge_retest_verdicts.py -> retest_matchtrader_dec7.json.

Two machines, by construction:
  * fetch runs on the operator VM, where the stored Match-Trader
    connector lives (mt.py / mcp_client.py). The bars are read-only
    GETs through the stored credential; no token ever appears here.
  * evaluate + merge run on the Windows device, where the repo and the
    live registry live. Copy the fetched CSVs (and the manifest) to the
    run dir on the device first.

Subcommands:
  fetch     fetch M1 bars for the assets, write CSVs + fetch_manifest.json
  evaluate  run the lab per asset from the CSVs (primary cost_r=0, then
            the spread-derived sensitivity run when a median SL distance
            is available from the primary observations)
  merge     build retest_matchtrader_dec7.json from the per-asset results

No phase writes the live registry: the lab runs write only to their
disposable out-<asset>/ dirs, the merge writes only the verdicts file,
and the canonical registry is read (for variant_hash_match) and never
opened for writing.

Usage (VM, fetch):
  python3 scripts/run_retest_matchtrader_dec7.py fetch --run-dir /tmp/retest-matchtrader-dec7
Usage (device, evaluate + merge):
  C:\\projac\\TraderAIG\\.venv\\Scripts\\python.exe scripts\\run_retest_matchtrader_dec7.py evaluate --run-dir C:\\Users\\Administrator\\retest-matchtrader-dec7
  C:\\projac\\TraderAIG\\.venv\\Scripts\\python.exe scripts\\run_retest_matchtrader_dec7.py merge --run-dir C:\\Users\\Administrator\\retest-matchtrader-dec7
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

#: The 8 lab assets that both have registry entries and exist on
#: Match-Trader (design §2.2). SOLUSD/BNBUSD are absent from the venue.
ASSETS = ["audusd", "btcusd", "eurusd", "nzdusd",
          "usdcad", "usdsek", "xauusd", "xrpusd"]
#: End of the validation window, 2026-12-01 00:39 UTC (epoch ms).
#: The retest window starts here, so every verdict is OOS by construction.
VALIDATION_END_MS = 1796085540000
VALIDATION_END_STR = "2026-12-01 00:39"
VALIDATION_RUN = "run_1796077996"
VALIDATION_WINDOW_STR = "2026-11-26 22:11 -> 2026-12-01 00:39"
PAGE_LIMIT = 750
PACE_S = 0.15
MIN_BARS = 200  # MIN_SPLIT_BARS in market_spec.py
RATE_LIMIT_WAIT_S = 60
ACCOUNT = "101377873"
VENUE = "match-trader"
RUN_NAME = "retest_matchtrader_dec7"
GATE_KEYS = ("sample_size", "positive_ev", "profit_factor", "oos_pass",
             "walkforward", "drawdown", "survivability")
CLEARED_STATUSES = ("active", "revoked")


class FetchError(RuntimeError):
    """A fetch step failed; the asset is recorded, never invented."""


class RateLimited(RuntimeError):
    """The Trader API answered 429; the caller waits, then resumes once."""


def _fmt(epoch_s: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime(epoch_s))


def _fmt_range(first_ms: int, last_ms: int) -> str:
    return f"{_fmt(first_ms / 1000)} -> {_fmt(last_ms / 1000)}"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# Transport: mt.py (REST) and mcp_client.py (read-only MCP), both subprocesses
# ---------------------------------------------------------------------------

def _run_json(cmd, timeout=120):
    try:
        out = subprocess.run(cmd, capture_output=True, text=True,
                             timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise FetchError(f"{' '.join(cmd)} timed out: {exc}") from exc
    if out.returncode != 0:
        raise FetchError(
            f"{' '.join(cmd)} exited {out.returncode}: {out.stderr[:300]}")
    try:
        return json.loads(out.stdout)
    except ValueError as exc:
        raise FetchError(
            f"{' '.join(cmd)} printed non-JSON: {out.stdout[:200]}") from exc


def mt_candles(mt_py, symbol, interval="M1", limit=PAGE_LIMIT,
               to_ms=None, from_ms=None):
    """One GET /v1/candles page through mt.py. Returns the bar list."""
    cmd = [sys.executable, str(mt_py), "candles", "--symbol", symbol,
           "--interval", interval, "--limit", str(limit)]
    if to_ms is not None:
        cmd += ["--to-ms", str(to_ms)]
    if from_ms is not None:
        cmd += ["--from-ms", str(from_ms)]
    payload = _run_json(cmd)
    status = payload.get("http_status")
    body = payload.get("body") or {}
    if status == 429:
        raise RateLimited(f"{symbol}: 429 from the Trader API")
    if status != 200:
        raise FetchError(
            f"{symbol}: Trader API HTTP {status}: {str(body)[:300]}")
    return body.get("candles") or []


def mt_json(mt_py, *args):
    """One mt.py read (symbols, quotes, ...); returns the response body."""
    payload = _run_json([sys.executable, str(mt_py)] + [str(a) for a in args])
    if payload.get("http_status") != 200:
        raise FetchError(
            f"mt.py {' '.join(args)} -> HTTP {payload.get('http_status')}: "
            f"{str(payload.get('body'))[:300]}")
    return payload["body"]


def fetch_quotes(mt_py, symbols):
    """Live bid/ask snapshot per symbol (the spread source for cost_r)."""
    body = mt_json(mt_py, "quotes", "--symbols", ",".join(symbols))
    out = {}
    for q in body.get("quotes") or []:
        out[q["symbol"]] = {
            "bid": float(q["bid"]), "ask": float(q["ask"]),
            "timestamp": q.get("timestamp"),
        }
    return out


def fetch_symbols(mt_py):
    """The venue symbol map (sizeOfOnePoint, volumeMin, ...)."""
    body = mt_json(mt_py, "symbols")
    return {s["symbol"]: s for s in body.get("symbols") or []}


def fetch_portfolio(mcp_py):
    """Account confirmation through the read-only MCP server."""
    import os
    import tempfile
    fd, args_path = tempfile.mkstemp(suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("{}")
        cmd = [sys.executable, str(mcp_py), "call-tool",
               "--name", "get_portfolio_state",
               "--arguments-file", args_path]
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if out.returncode != 0:
            raise FetchError(
                f"mcp_client get_portfolio_state exited {out.returncode}: "
                f"{out.stderr[:300]}")
        result = json.loads(out.stdout)
        if result.get("isError"):
            raise FetchError(f"get_portfolio_state isError: {result}")
        return result.get("structuredContent") or {}
    finally:
        os.unlink(args_path)


# ---------------------------------------------------------------------------
# Pagination (design §3.3): newest page first, then to = oldest - 1ms.
# `to` is inclusive, so the 1ms step is what keeps a bar from repeating.
# ---------------------------------------------------------------------------

def fetch_asset(symbol, from_ms, transport, pace_s=PACE_S, progress=None):
    """Fetch one asset's M1 bars from `from_ms` to now.

    `transport(to_ms)` returns one page (newest first); `to_ms=None`
    asks for the newest page. Returns a dict with the bars (ascending,
    deduplicated by timestamp, trimmed to >= from_ms), the page count,
    and how many times the API rate-limited the fetch.
    """
    bars = {}
    pages = 0
    rate_limits = 0
    to_ms = None
    while True:
        try:
            page = transport(to_ms)
        except RateLimited:
            rate_limits += 1
            if rate_limits > 1:
                raise
            if progress:
                progress(f"  {symbol}: 429, waiting {RATE_LIMIT_WAIT_S}s "
                         "then resuming once")
            time.sleep(RATE_LIMIT_WAIT_S)
            continue
        if not page:
            break
        pages += 1
        before = len(bars)
        for b in page:
            bars[int(b["timestamp"])] = b
        if len(bars) == before:
            # The page added nothing new: pagination stalled. Stop
            # instead of looping on the same window forever.
            break
        oldest = min(bars)
        if oldest <= from_ms:
            break
        to_ms = oldest - 1
        if pace_s:
            time.sleep(pace_s)
    ordered = [bars[ts] for ts in sorted(bars) if ts >= from_ms]
    return {
        "symbol": symbol,
        "bars": ordered,
        "pages": pages,
        "rate_limits": rate_limits,
        "first_ts": ordered[0]["timestamp"] if ordered else None,
        "last_ts": ordered[-1]["timestamp"] if ordered else None,
    }


def write_csv(symbol, bars, path):
    """Write venue bars as the CSV the lab's --source csv consumes.

    Mapping (design §3.4): timestamp ms -> seconds (true UTC, no
    offset), tickCount -> tick_volume, volume = 0 (no traded volume
    exists on these bars).
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["timestamp", "open", "high", "low", "close",
                    "volume", "tick_volume"])
        for b in bars:
            w.writerow([b["timestamp"] / 1000.0, b["open"], b["high"],
                        b["low"], b["close"], 0, b.get("tickCount", 0)])
    return path


# ---------------------------------------------------------------------------
# Lab invocation (device): --source csv --generation-guard, nothing else.
# The generation guard is mandatory here: without it the run folds the
# live MT5 ledger into the output registry, which would contaminate
# Match-Trader evidence with MT5 executions (design §4.1).
# ---------------------------------------------------------------------------

def lab_command(venv_py, lab_script, asset, csv_path, out_dir, cost_r=0.0):
    """The exact lab invocation for one asset. Kept as a pure function
    so tests can assert the guard and the cost flag without running it."""
    cmd = [str(venv_py), str(lab_script),
           "--source", "csv", "--csv-path", str(csv_path),
           "--assets", asset, "--output-dir", str(out_dir),
           "--generation-guard", "--quiet"]
    if cost_r:
        cmd += ["--cost-r", repr(float(cost_r))]
    return cmd


def run_lab(venv_py, lab_script, asset, csv_path, out_dir, cost_r=0.0):
    cmd = lab_command(venv_py, lab_script, asset, csv_path, out_dir, cost_r)
    print("running:", " ".join(cmd), flush=True)
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
    if res.returncode != 0:
        raise RuntimeError(
            f"lab run for {asset} failed ({res.returncode}): "
            f"{(res.stdout + res.stderr)[-2000:]}")
    return Path(out_dir)


def median_sl_dist(obs_path):
    """Median SL distance (price units) over an observations jsonl.

    The runner flattens each trade's original SL distance into the
    `sl_dist` field (see research/strategy_lab/runner.py); without it
    the distance is not recoverable from the exported observations
    (only entry/exit prices and R-normalised MAE/MFE survive). Returns
    None when no trade carries a positive distance.
    """
    values = []
    try:
        with open(obs_path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                v = d.get("sl_dist")
                if isinstance(v, (int, float)) and v > 0:
                    values.append(float(v))
    except OSError:
        return None
    if not values:
        return None
    return statistics.median(values)


def load_canonical_hashes(path):
    """Read-only read of the live registry for variant_hash_match.

    The file is opened read-only and never written; an unreadable
    registry degrades to match=None for every strategy (best effort,
    as in the Dec 5 script).
    """
    try:
        entries = json.loads(Path(path).read_text(encoding="utf-8"))
        return {e["strategy_id"]: e.get("variant_hash")
                for e in entries if isinstance(e, dict)}
    except Exception as exc:  # noqa: BLE001 - best effort, as Dec 5
        print(f"canonical registry unreadable ({exc}); "
              "variant_hash_match will be null")
        return {}


def _out_hashes(out_dir):
    try:
        entries = json.loads(
            (Path(out_dir) / "registry.json").read_text(encoding="utf-8"))
        return {e.get("strategy_id"): e.get("variant_hash") for e in entries}
    except Exception:  # noqa: BLE001 - best effort, as Dec 5
        return {}


def core_ok(report):
    gates = report.get("gates", {})
    return bool(gates.get("positive_ev") and gates.get("profit_factor"))


def build_asset_results(symbol, reports, canonical, out_dir, bars):
    """Verdict rows for one asset, in the Dec 5 summary shape."""
    out_hashes = _out_hashes(out_dir)
    by_id = {r["strategy_id"]: r for r in reports}
    results = {}
    for sid, rep in sorted(by_id.items()):
        gates = rep.get("gates") or {}
        missing = [k for k in GATE_KEYS if k not in gates]
        if missing:
            raise RuntimeError(f"{sid}: gates missing keys {missing}")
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
            "bars": bars,
            "trades": rep.get("samples"),
            "win_rate": rep.get("win_rate"),
            "expected_value": rep.get("expected_value"),
            "profit_factor": rep.get("profit_factor"),
            "max_drawdown": rep.get("max_drawdown"),
            "oos_ev": rep.get("oos_ev"),
            "walkforward": f"{wf}/{folds}",
            "monte_carlo_survival": rep.get("monte_carlo_survival"),
            "gates": gates,
            "passed": rep.get("passed"),
            "core_ok": core_ok(rep),
            "ok": core_ok(rep),
            "reason": ("core gates pass on Match-Trader venue bars"
                       if core_ok(rep) else
                       "core gates fail on Match-Trader venue bars"),
            "sensitivity": None,
        }
    return results


def attach_sensitivity(results, sens_reports, cost_r):
    """Attach the cost_r sensitivity outcome to the primary verdicts.

    Clearance for recommendation needs the core gates (EV>0, PF>1) in
    BOTH runs (design §10 fork A). The primary `passed` field is
    untouched: the sensitivity is an additional check, not a new gate.
    """
    by_id = {r["strategy_id"]: r for r in sens_reports}
    for sid, row in results.items():
        rep = by_id.get(sid)
        if rep is None:
            row["sensitivity"] = {"cost_r": cost_r, "core_ok": False,
                                  "expected_value": None,
                                  "profit_factor": None,
                                  "missing": True}
            continue
        row["sensitivity"] = {
            "cost_r": cost_r,
            "core_ok": core_ok(rep),
            "expected_value": rep.get("expected_value"),
            "profit_factor": rep.get("profit_factor"),
        }


# ---------------------------------------------------------------------------
# Cleared-for-recommendation file (design §6.4/§7.2): a governance record
# outside the registry. The file starts empty and stays empty until the
# first clearance decision; an empty file means "no entry recommendations".
# ---------------------------------------------------------------------------

def validate_cleared(data):
    """Validate a cleared_strategies.json document; returns problems."""
    problems = []
    if not isinstance(data, dict):
        return ["document is not an object"]
    if data.get("account") != ACCOUNT:
        problems.append(
            f"account is {data.get('account')!r}, expected {ACCOUNT!r}")
    if data.get("venue") != VENUE:
        problems.append(
            f"venue is {data.get('venue')!r}, expected {VENUE!r}")
    cleared = data.get("cleared")
    if not isinstance(cleared, list):
        problems.append("'cleared' is not a list")
        return problems
    for i, entry in enumerate(cleared):
        for key in ("strategy_id", "asset", "family", "venue", "status",
                    "cleared_at", "cleared_by", "evidence"):
            if key not in entry:
                problems.append(f"cleared[{i}] missing {key!r}")
        if entry.get("status") not in CLEARED_STATUSES:
            problems.append(
                f"cleared[{i}] status {entry.get('status')!r} is not "
                f"one of {CLEARED_STATUSES}")
        if entry.get("venue") != VENUE:
            problems.append(f"cleared[{i}] venue is not {VENUE!r}")
    return problems


def load_cleared(path):
    """Load a cleared_strategies.json file; a missing file means empty."""
    path = Path(path)
    if not path.exists():
        return {"account": ACCOUNT, "venue": VENUE, "cleared": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    problems = validate_cleared(data)
    if problems:
        raise ValueError(f"cleared file {path} is invalid: {problems}")
    return data


def empty_cleared():
    """The cleared file as it starts: empty, and the watch reads the
    emptiness as 'no entry recommendations'."""
    return {"account": ACCOUNT, "venue": VENUE,
            "updated_at": _utc_now_iso(), "cleared": []}


# ---------------------------------------------------------------------------
# Phases
# ---------------------------------------------------------------------------

def _default_run_dir():
    return Path.home() / "retest-matchtrader-dec7"


def _default_mt_py():
    return (Path.home() / "workspace" / "custom-connectors"
            / "custom.match-trader" / "bin" / "mt.py")


def _default_mcp_py():
    return (Path.home() / "workspace" / "custom-connectors"
            / "custom.match-trader" / "bin" / "mcp_client.py")


def _assets(args):
    if args.assets:
        wanted = [a.strip().lower() for a in args.assets.split(",") if a.strip()]
        unknown = [a for a in wanted if a not in ASSETS]
        if unknown:
            raise ValueError(f"unknown assets: {unknown}; eligible: {ASSETS}")
        return wanted
    return list(ASSETS)


def cmd_fetch(args):
    """Fetch M1 venue bars + spread snapshots; write CSVs + manifest."""
    mt_py = Path(args.mt_py)
    if not mt_py.exists():
        raise SystemExit(
            f"mt.py not found at {mt_py}: the fetch runs on the operator "
            "VM, where the stored Match-Trader connector lives. Copy the "
            "CSVs to the run dir on the device and use evaluate + merge.")
    run_dir = Path(args.run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    assets = _assets(args)
    print(f"validation end: {VALIDATION_END_STR} UTC "
          f"({VALIDATION_END_MS} ms)")
    print(f"fetching {len(assets)} assets, M1, limit {PAGE_LIMIT}/page")

    portfolio = {}
    try:
        portfolio = fetch_portfolio(Path(args.mcp_py))
        summary = portfolio.get("summary") or {}
        print(f"account confirmed: balance {summary.get('balance')}, "
              f"equity {summary.get('equity')}")
    except Exception as exc:  # noqa: BLE001 - confirmation is best effort
        print(f"portfolio confirmation skipped ({exc})")

    symbols = {}
    try:
        symbols = fetch_symbols(mt_py)
    except Exception as exc:  # noqa: BLE001 - snapshot is best effort
        print(f"symbol map unreadable ({exc}); sizeOfOnePoint/volumeMin "
              "will be null in the manifest")
    quotes = {}
    try:
        quotes = fetch_quotes(mt_py, [a.upper() for a in assets])
    except Exception as exc:  # noqa: BLE001 - snapshot is best effort
        print(f"quote snapshot unreadable ({exc})")

    manifest_assets = {}
    errors = {}
    for asset in assets:
        symbol = asset.upper()
        try:
            def transport(to_ms, s=symbol):
                return mt_candles(mt_py, s, to_ms=to_ms)
            if args.dry_run:
                page = transport(None)
                print(f"{symbol}: dry-run first page: {len(page)} bars, "
                      f"oldest {page[0]['timestamp'] if page else None}, "
                      f"newest {page[-1]['timestamp'] if page else None}")
                continue
            fetched = fetch_asset(
                symbol, VALIDATION_END_MS, transport,
                progress=lambda m: print(m, flush=True))
        except (FetchError, RateLimited) as exc:
            errors[symbol] = f"fetch failed: {exc}"
            print(f"{symbol}: FETCH FAILED ({exc}); continuing", flush=True)
            continue
        bars = fetched["bars"]
        if len(bars) < MIN_BARS:
            errors[symbol] = (f"only {len(bars)} bars fetched "
                              f"(minimum {MIN_BARS}); skipped loudly")
            print(f"{symbol}: {errors[symbol]}", flush=True)
            continue
        write_csv(asset, bars, run_dir / f"{asset}_m1.csv")
        first, last = bars[0]["timestamp"], bars[-1]["timestamp"]
        span_min = (last - first) / 60000.0
        spec = symbols.get(symbol) or {}
        quote = quotes.get(symbol) or {}
        spread = None
        if quote.get("bid") is not None and quote.get("ask") is not None:
            spread = quote["ask"] - quote["bid"]
        manifest_assets[symbol] = {
            "fetched": len(bars),
            "fetched_range_utc": _fmt_range(first, last),
            "pages": fetched["pages"],
            "rate_limits": fetched["rate_limits"],
            "gap_minutes": round(span_min - len(bars), 1),
            "spread_snapshot": {
                "bid": quote.get("bid"), "ask": quote.get("ask"),
                "at": _utc_now_iso(),
            },
            "spread": spread,
            "volume_min": spec.get("volumeMin"),
            "size_of_one_point": spec.get("sizeOfOnePoint"),
        }
        print(f"{symbol}: {len(bars)} bars "
              f"{_fmt_range(first, last)} "
              f"({fetched['pages']} pages, "
              f"{fetched['rate_limits']} rate-limits)", flush=True)

    if args.dry_run:
        return 0
    manifest = {
        "run": RUN_NAME,
        "fetched_at": _utc_now_iso(),
        "account": ACCOUNT,
        "venue": VENUE,
        "source": "match-trader venue bars (GET /v1/candles, read-only token)",
        "validation_end_utc": VALIDATION_END_STR,
        "validation_end_ms": VALIDATION_END_MS,
        "portfolio": portfolio.get("summary") or {},
        "assets": manifest_assets,
        "errors": errors,
    }
    (run_dir / "fetch_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nmanifest written to {run_dir / 'fetch_manifest.json'}")
    print(f"assets fetched: {len(manifest_assets)}, "
          f"errors: {len(errors)}")
    if errors:
        print(f"errors: {errors}")
    return 0


def cmd_evaluate(args):
    """Run the lab per asset (primary + sensitivity) from the CSVs."""
    run_dir = Path(args.run_dir)
    manifest_path = run_dir / "fetch_manifest.json"
    if not manifest_path.exists():
        raise SystemExit(
            f"no manifest at {manifest_path}: run fetch first (on the "
            "operator VM) and copy the CSVs + manifest to this run dir.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    venv_py = Path(args.venv_py)
    lab_script = Path(__file__).resolve().parent / "strategy_lab_run.py"
    if not lab_script.exists():
        raise SystemExit(
            f"lab script not found at {lab_script}: evaluate runs from "
            "the repo checkout on the device.")
    assets = _assets(args)
    sensitivity = {}
    errors = {}
    for asset in assets:
        symbol = asset.upper()
        csv_path = run_dir / f"{asset}_m1.csv"
        if not csv_path.exists():
            errors[symbol] = f"no CSV at {csv_path}; fetch it first"
            print(f"{symbol}: {errors[symbol]}", flush=True)
            continue
        out_dir = run_dir / f"out-{asset}"
        try:
            run_lab(venv_py, lab_script, asset, csv_path, out_dir)
        except Exception as exc:  # noqa: BLE001 - per-asset failure
            errors[symbol] = f"lab run failed: {exc}"
            print(f"{symbol}: LAB FAILED ({exc}); continuing", flush=True)
            continue
        reports_path = out_dir / "results.json"
        try:
            n_reports = len(json.loads(
                reports_path.read_text(encoding="utf-8")
            )["validation_reports"])
        except Exception:  # noqa: BLE001 - count is informational
            n_reports = -1
        print(f"{symbol}: primary run done, {n_reports} reports",
              flush=True)
        med = median_sl_dist(out_dir / f"observations_{asset}.jsonl")
        spread = (manifest.get("assets", {}).get(symbol) or {}).get("spread")
        if med is None or med <= 0:
            sensitivity[symbol] = {
                "status": "dropped",
                "reason": "no positive SL distance in the primary "
                          "observations (sl_dist absent or zero)",
            }
            print(f"{symbol}: sensitivity DROPPED (no SL distance)",
                  flush=True)
            continue
        if spread is None:
            sensitivity[symbol] = {
                "status": "dropped",
                "reason": "no spread snapshot for this symbol",
            }
            print(f"{symbol}: sensitivity DROPPED (no spread snapshot)",
                  flush=True)
            continue
        cost_r = spread / med
        sens_dir = run_dir / f"out-{asset}-sens"
        try:
            run_lab(venv_py, lab_script, asset, csv_path, sens_dir,
                    cost_r=cost_r)
        except Exception as exc:  # noqa: BLE001 - per-asset failure
            sensitivity[symbol] = {
                "status": "dropped",
                "reason": f"sensitivity lab run failed: {exc}",
            }
            print(f"{symbol}: SENSITIVITY FAILED ({exc}); continuing",
                  flush=True)
            continue
        sensitivity[symbol] = {
            "status": "ran",
            "cost_r": cost_r,
            "median_sl_dist": med,
            "spread": spread,
        }
        print(f"{symbol}: sensitivity run done (cost_r={cost_r:.6f}, "
              f"median SL {med:g}, spread {spread:g})", flush=True)
    (run_dir / "sensitivity.json").write_text(
        json.dumps({"sensitivity": sensitivity, "errors": errors},
                   indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nsensitivity record written to {run_dir / 'sensitivity.json'}")
    return 0


def cmd_merge(args):
    """Compose retest_matchtrader_dec7.json from the per-asset results."""
    run_dir = Path(args.run_dir)
    manifest_path = run_dir / "fetch_manifest.json"
    if not manifest_path.exists():
        raise SystemExit(f"no manifest at {manifest_path}: run fetch first.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    sens_path = run_dir / "sensitivity.json"
    sensitivity = {}
    if sens_path.exists():
        sensitivity = json.loads(sens_path.read_text(encoding="utf-8")
                                 ).get("sensitivity", {})
    canonical = load_canonical_hashes(args.canonical_registry)
    venv_py = Path(args.venv_py)
    merge_script = Path(__file__).resolve().parent / "merge_retest_verdicts.py"
    if not merge_script.exists():
        raise SystemExit(
            f"merge script not found at {merge_script}: merge runs from "
            "the repo checkout on the device.")

    results = {}
    windows = {}
    errors = dict(manifest.get("errors") or {})
    for symbol, info in manifest.get("assets", {}).items():
        asset = symbol.lower()
        out_dir = run_dir / f"out-{asset}"
        results_path = out_dir / "results.json"
        if not results_path.exists():
            errors[symbol] = "no results.json (lab run missing or failed)"
            continue
        try:
            reports = json.loads(
                results_path.read_text(encoding="utf-8")
            )["validation_reports"]
            rows = build_asset_results(symbol, reports, canonical,
                                       out_dir, info["fetched"])
        except Exception as exc:  # noqa: BLE001 - per-asset failure
            errors[symbol] = f"verdict build failed: {exc}"
            print(f"{symbol}: VERDICTS FAILED ({exc}); continuing",
                  flush=True)
            continue
        sens = sensitivity.get(symbol) or {}
        if sens.get("status") == "ran":
            sens_path_reports = run_dir / f"out-{asset}-sens" / "results.json"
            try:
                sens_reports = json.loads(
                    sens_path_reports.read_text(encoding="utf-8")
                )["validation_reports"]
                attach_sensitivity(rows, sens_reports, sens["cost_r"])
            except Exception as exc:  # noqa: BLE001 - best effort
                print(f"{symbol}: sensitivity attach failed ({exc}); "
                      "primary verdicts stand", flush=True)
                sens = {"status": "dropped",
                        "reason": f"sensitivity attach failed: {exc}"}
        results.update(rows)
        span_min = 0.0
        first, last = info["fetched_range_utc"].split(" -> ")
        span_min = (datetime.strptime(last, "%Y-%m-%d %H:%M")
                    - datetime.strptime(first, "%Y-%m-%d %H:%M")
                    ).total_seconds() / 60.0
        windows[symbol] = {
            "fetched": info["fetched"],
            "fetched_range_utc": info["fetched_range_utc"],
            "validation_window_utc": VALIDATION_WINDOW_STR,
            "validation_window_bars": 3000,
            "rehearsal_bars": info["fetched"],
            "rehearsal_span_days": round(span_min / 1440.0, 2),
            "disjoint_from_validation": True,
            "strategies_reported": len(rows),
            "venue": VENUE,
            "interval": "M1",
            "gap_minutes": info.get("gap_minutes"),
            "cost_r": 0.0,
            "spread_snapshot": info.get("spread_snapshot"),
            "volume_min": info.get("volume_min"),
            "size_of_one_point": info.get("size_of_one_point"),
            "sensitivity": sens,
        }

    raw = {
        "run": RUN_NAME,
        "at": _utc_now_iso(),
        "source": "match-trader venue bars (GET /v1/candles, read-only token)",
        "venue": VENUE,
        "account": ACCOUNT,
        "validation_run": VALIDATION_RUN,
        "validation_run_end_utc": VALIDATION_END_STR,
        "results": results,
        "windows": windows,
        "errors": errors,
        "strategies_reported": len(results),
        "passed": sum(1 for r in results.values() if r.get("passed")),
        "ran": True,
    }
    raw_path = run_dir / "retest_matchtrader_dec7_raw.json"
    raw_path.write_text(json.dumps(raw, indent=2, ensure_ascii=False),
                        encoding="utf-8")
    merged_path = run_dir / "retest_matchtrader_dec7_merged.json"
    cmd = [str(venv_py), str(merge_script), "--inputs", str(raw_path),
           "--validation-end", VALIDATION_END_STR,
           "--output", str(merged_path)]
    print("running:", " ".join(cmd), flush=True)
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    print(res.stdout, end="")
    if res.returncode != 0:
        raise SystemExit(f"merge failed ({res.returncode}): {res.stderr}")
    merged = json.loads(merged_path.read_text(encoding="utf-8"))
    per_asset = (merged.get("merge") or {}).get("per_asset") or {}
    merged_counts = {}
    for sid, row in merged.get("results", {}).items():
        key = str(row.get("asset") or "").strip().upper()
        merged_counts[key] = merged_counts.get(key, 0) + 1
    for symbol, win in windows.items():
        rec = per_asset.get(symbol) or {}
        win["merge_decision"] = rec.get("decision")
        win["overlap_fraction"] = rec.get("overlap_fraction")
        win["strategies_reported"] = merged_counts.get(symbol, 0)
    final = {
        "run": RUN_NAME,
        "at": raw["at"],
        "source": raw["source"],
        "venue": VENUE,
        "account": ACCOUNT,
        "validation_run": VALIDATION_RUN,
        "validation_run_end_utc": VALIDATION_END_STR,
        "results": merged.get("results", {}),
        "windows": windows,
        "errors": errors,
        "strategies_reported": merged.get("merge", {}).get("strategies", 0),
        "passed": merged.get("merge", {}).get("passed", 0),
        "ran": True,
        "merge": merged.get("merge", {}),
    }
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(final, indent=2, ensure_ascii=False),
                        encoding="utf-8")
    print(f"\nwrote {out_path}")
    print(f"strategies reported: {final['strategies_reported']}, "
          f"passed: {final['passed']}")
    if errors:
        print(f"errors: {errors}")
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="fetch venue bars + snapshots")
    f.add_argument("--run-dir", type=Path, default=_default_run_dir())
    f.add_argument("--assets", type=str, default=None,
                   help="comma-separated subset (default: all 8 eligible)")
    f.add_argument("--mt-py", type=Path, default=_default_mt_py())
    f.add_argument("--mcp-py", type=Path, default=_default_mcp_py())
    f.add_argument("--dry-run", action="store_true",
                   help="first page per asset only; no CSVs, no manifest")
    e = sub.add_parser("evaluate", help="run the lab per asset")
    e.add_argument("--run-dir", type=Path, default=_default_run_dir())
    e.add_argument("--assets", type=str, default=None)
    e.add_argument("--venv-py", type=Path,
                   default=Path(r"C:\projac\TraderAIG\.venv\Scripts\python.exe"))
    m = sub.add_parser("merge", help="compose the verdicts file")
    m.add_argument("--run-dir", type=Path, default=_default_run_dir())
    m.add_argument("--output", type=Path,
                   default=Path.home() / "retest_matchtrader_dec7.json")
    m.add_argument("--venv-py", type=Path,
                   default=Path(r"C:\projac\TraderAIG\.venv\Scripts\python.exe"))
    m.add_argument("--canonical-registry", type=Path, default=Path(
        r"C:\projac\TraderAIG\research\strategy_lab\data\registry.json"))
    args = ap.parse_args(argv)
    if args.cmd == "fetch":
        return cmd_fetch(args)
    if args.cmd == "evaluate":
        return cmd_evaluate(args)
    return cmd_merge(args)


if __name__ == "__main__":
    raise SystemExit(main())
