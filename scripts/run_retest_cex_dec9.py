"""CEX venue retest for OKX spot (btcusdt/ethusdt), Dec 2026.

Re-evaluates the lab's strategy families on OKX M1 venue bars
(public history-candles, no keys, no account, no terminal),
reusing the Dec 3/5 retest protocol and the FundedNext /
Match-Trader / Wednesday retest shape: venue bars -> per-asset CSV
-> strategy_lab_run.py --source csv --venue cex --generation-guard
-> merge_retest_verdicts.py -> retest_cex_dec9.json -> report
(clearance-evidence.md).

CLEARANCE HERE means the CEX evaluator (step m10) may RECOMMEND
entry for the strategy on OKX spot -- not engine execution, and
not live trading. There is no live consent on CEX, no auto
execution on CEX, and the okx-demo profile still lacks its
credentials_ref and cleared file. Nothing in this script trades,
grants consent, or arms anything: it produces verdicts and a draft
evidence bundle; clearance adoption is the user's tap alone.

The bar source is OKX public history-candles on this device
(no keys: the endpoint is public; the venue is built in TESTNET
mode exactly as the lab autogen's CEX leg builds it, and only the
public market-data methods are ever called -- no balances, no
orders, no account endpoints). OKX stamps are true UTC, so the
stamp offset is 0 by the venue's own contract (design §8.3), not
measured from a terminal clock.

UNIVERSE: the live registry holds NO CEX entries yet (cycle 2 of
the lab autogen, Sun Dec 13 05:00 EET, is the first cycle that
generates btcusdt/ethusdt variants into it), so the universe
cannot be derived as registry ∩ offered. It is derived as the
CEX lab-leg table (research/strategy_lab/contracts.py,
CEX_ASSET_TO_INST -- the single table the autogen and the m8
bind both read) ∩ the instruments OKX lists on its public SPOT
endpoint. The registry is still read, read-only, for
variant_hash_match and stage -- both degrade to null/absent until
cycle 2 lands, and that is recorded, never assumed. A lab-leg
asset OKX does not list is recorded "not offered", never
evaluated, never recorded as a failure.

FAIL-CLOSED, with named reasons and non-zero exits:
  2  config_not_cex         config names a venue other than cex
  2  config_not_okx         config names a broker/exchange other
                             than okx
  2  config_missing         config file missing or unreadable
  2  config_malformed       config is not a valid run config
  2  discovery_failed       OKX instrument list came back empty
  2  no_manifest            evaluate/merge/report run before fetch
  3  no_venue_bars          no asset yielded venue bars at all
Venue evidence comes ONLY from OKX public history-candles. The
script never falls back to cloud bars (Twelve Data) as venue
evidence: there is no cloud import, no --source flag, and no code
path that loads anything but OKX history-candles. Taker fees are
NOT in the sensitivity cost (the OKX fee-tier source is still
undocumented -- m10 note §6.4): the sensitivity is the spread
cost only, exactly as in the other legs, and the bundle says so.

Scope: CEX spot only (OKX first, spot first -- design §8).
Perpetuals are out of scope by construction: the discovery
endpoint is instType=SPOT and the CEX_ASSET_TO_INST table holds
spot instruments only.

Subcommands (all on the device, repo venv python):
  fetch     config check + OKX discovery + universe + M1 bars
            -> CSVs + manifest (refuses cleanly, no keys needed)
  evaluate  run the lab per asset from the CSVs (primary cost_r=0,
            then the spread-derived sensitivity run when a median SL
            distance is available from the primary observations)
  merge     build retest_cex_dec9.json from the per-asset results
            (+ clearance recommendation per strategy)
  report    render clearance-evidence.md from the merged verdicts
            (same shape as the FundedNext clearance-evidence.md)

No phase writes the live registry: the lab runs write only to
their disposable out-<asset>/ dirs (with --generation-guard and
--venue cex), the merge writes only the verdicts file, the report
writes only the evidence bundle, and the canonical registry is
read (for variant_hash_match and stage) and never opened for
writing.

Usage (device):
  C:\\projac\\TraderAIG\\.venv\\Scripts\\python.exe scripts\\run_retest_cex_dec9.py fetch --run-dir C:\\Users\\Administrator\\retest-cex-dec9
  C:\\projac\\TraderAIG\\.venv\\Scripts\\python.exe scripts\\run_retest_cex_dec9.py evaluate --run-dir C:\\Users\\Administrator\\retest-cex-dec9
  C:\\projac\\TraderAIG\\.venv\\Scripts\\python.exe scripts\\run_retest_cex_dec9.py merge --run-dir C:\\Users\\Administrator\\retest-cex-dec9
  C:\\projac\\TraderAIG\\.venv\\Scripts\\python.exe scripts\\run_retest_cex_dec9.py report --run-dir C:\\Users\\Administrator\\retest-cex-dec9 --verdicts C:\\Users\\Administrator\\retest_cex_dec9.json --output <evidence path>
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

#: The repo root (parent of scripts/) -- for the contracts import.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

#: Retest window start, 2026-12-01 00:00 UTC (competition month start).
#: Same window as the FundedNext / Wednesday retests: the window
#: starts 39 minutes before the validation end, an overlap of ~0.3%
#: of an ~8.5-day window -- inside the merge rule's 5%.
WINDOW_START = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
WINDOW_START_EPOCH = int(WINDOW_START.timestamp())
#: End of the validation window, 2026-12-01 00:39 UTC (epoch s).
VALIDATION_END_S = 1796085540
VALIDATION_END_STR = "2026-12-01 00:39"
VALIDATION_RUN = "run_1796077996"
VALIDATION_WINDOW_STR = "2026-11-26 22:11 -> 2026-12-01 00:39"
MIN_BARS = 200  # MIN_SPLIT_BARS in market_spec.py
#: OKX history-candles page size (venue clamps 1..300) and pacing.
#: 20 requests / 2 s is the documented history-candles limit; 0.15 s
#: between pages is ~6.7 req/s, inside it.
OKX_PAGE_SIZE = 300
OKX_PAGE_PACING_S = 0.15
#: Hard cap on pages per asset: a venue that never converges is a
#: refusal, not an infinite loop.
OKX_MAX_PAGES = 200
#: OKX stamps are true UTC (design §8.3, m10 note): the offset is 0
#: by the venue's own contract, never measured from a terminal clock.
STAMP_OFFSET_S = 0
VENUE = "cex"
BROKER = "okx"
EXCHANGE = "okx"
RUN_NAME = "retest_cex_dec9"
GATE_KEYS = ("sample_size", "positive_ev", "profit_factor", "oos_pass",
             "walkforward", "drawdown", "survivability")
CLEARED_STATUSES = ("active", "revoked")
#: Clean-clear threshold: sensitivity EV must reach +0.05R (FundedNext
#: evidence-bundle §3 rule). Below it, a surviving edge is
#: "clear_with_conditions" (thin margin), never "clear".
CLEAN_CLEAR_SENS_EV = 0.05
#: Default cross-venue advisory file (best effort; missing ->
#: "not_tested" for every strategy). The MT5 BTCUSD leg covers a
#: different venue and different strategy_ids; it is advisory only
#: and never governs a CEX recommendation.
DEFAULT_CROSS_LEG = Path.home() / "retest_mt5_dec5_merged.json"

#: Exit codes for the fail-closed contract (see the module docstring).
EXIT_OK = 0
EXIT_REFUSED = 2
EXIT_NO_BARS = 3


class ConfigError(RuntimeError):
    """The run config is incomplete or invalid; refuse before acting."""

    def __init__(self, code: str, detail: str):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


class FetchError(RuntimeError):
    """A venue fetch failed; refuse with a named reason."""


class RegistryError(RuntimeError):
    """The live registry cannot be read (fetch-time, best effort)."""


def _refused(code: str, detail: str) -> int:
    print(f"REFUSED: {code}: {detail}", flush=True)
    return EXIT_REFUSED


def _fmt(epoch_s: float) -> str:
    return datetime.fromtimestamp(epoch_s, tz=timezone.utc).strftime(
        "%Y-%m-%d %H:%M")


def _fmt_range(first_s: float, last_s: float) -> str:
    return f"{_fmt(first_s)} -> {_fmt(last_s)}"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_okx_venue():
    """Build the public OKX venue exactly as the lab autogen does.

    TESTNET mode with no keys: the public market-data methods need
    none, and no authenticated method is ever called from this
    script. The import is local so tests can inject a fake venue.
    """
    from execution.cex.venues import OKXVenue

    return OKXVenue(mode=OKXVenue.TESTNET)


def default_config_path() -> Path:
    return Path(__file__).resolve().parent / "cex_retest_config.json"


def load_config(path: Path | None = None) -> dict:
    """Load and validate the CEX retest config.

    The config names the venue, broker, exchange, window start, and
    run name -- and nothing else that matters: there is no account,
    no terminal, and no credential anywhere in this retest.
    """
    path = Path(path) if path is not None else default_config_path()
    if not path.exists():
        raise ConfigError(
            "config_missing", f"config file not found at {path}")
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - malformed JSON is a refusal
        raise ConfigError(
            "config_malformed", f"config at {path} is not valid JSON: {exc}"
        ) from exc
    if not isinstance(cfg, dict):
        raise ConfigError("config_malformed", "config is not an object")
    if cfg.get("venue") != VENUE:
        raise ConfigError(
            "config_not_cex",
            f"venue is {cfg.get('venue')!r}, expected {VENUE!r}")
    if cfg.get("broker") != BROKER:
        raise ConfigError(
            "config_not_okx",
            f"broker is {cfg.get('broker')!r}, expected {BROKER!r}")
    if cfg.get("exchange") != EXCHANGE:
        raise ConfigError(
            "config_not_okx",
            f"exchange is {cfg.get('exchange')!r}, expected {EXCHANGE!r}")
    window_start = cfg.get("window_start")
    if not isinstance(window_start, str):
        raise ConfigError(
            "config_malformed", "window_start must be 'YYYY-MM-DD HH:MM'")
    try:
        datetime.strptime(window_start, "%Y-%m-%d %H:%M")
    except ValueError as exc:
        raise ConfigError(
            "config_malformed",
            f"window_start {window_start!r} is not 'YYYY-MM-DD HH:MM'"
        ) from exc
    if not isinstance(cfg.get("run_name"), str) or not cfg.get("run_name"):
        raise ConfigError(
            "config_malformed", "run_name must be a non-empty string")
    return cfg

# ---------------------------------------------------------------------------
# Registry (read-only, best effort) and universe derivation.
#
# The registry holds NO CEX entries yet (cycle 2, Dec 13, generates
# them), so it cannot gate the universe: the universe is the CEX
# lab-leg table ∩ the instruments OKX lists. The registry's only
# roles here are variant_hash_match and stage lookup, both of which
# degrade to null/absent until cycle 2 lands -- recorded, never
# assumed. An unreadable registry therefore warns, it does not
# refuse the fetch.
# ---------------------------------------------------------------------------

def load_registry_assets(path) -> set:
    """Registry assets, lowercased (best effort: unreadable -> empty).

    Kept for the manifest record only: the universe does not depend
    on it (see the section header). Returns the set of asset names
    the registry holds, whatever their venue.
    """
    try:
        entries = json.loads(Path(path).read_text(encoding="utf-8"))
        return {str(e.get("asset", "")).strip().lower()
                for e in entries if isinstance(e, dict)}
    except Exception:  # noqa: BLE001 - best effort, recorded upstream
        return set()


def load_registry_stages(path) -> dict:
    """strategy_id -> stage, best effort (unreadable -> {})."""
    try:
        entries = json.loads(Path(path).read_text(encoding="utf-8"))
        return {str(e.get("strategy_id")): e.get("stage")
                for e in entries
                if isinstance(e, dict) and e.get("strategy_id")}
    except Exception:  # noqa: BLE001 - best effort
        return {}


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


def lab_leg_assets() -> list:
    """CEX lab-leg assets, from the single CEX_ASSET_TO_INST table.

    The same table the lab autogen and the m8 bind read; no
    hardcoded asset list anywhere in this script.
    """
    from research.strategy_lab.contracts import CEX_ASSET_TO_INST

    return sorted(str(a).strip().lower()
                  for a in CEX_ASSET_TO_INST.keys())


def derive_universe(venue, registry_path) -> dict:
    """Derive the retest universe: lab-leg table ∩ OKX discovery.

    ``venue`` is the OKX venue (injected so tests can fake it).
    Returns the universe plus the loud record of what was left out
    and why. Raises FetchError when OKX lists nothing at all.
    """
    from research.strategy_lab.contracts import CEX_ASSET_TO_INST

    table = {str(a).strip().lower(): str(i)
             for a, i in CEX_ASSET_TO_INST.items()}
    instruments = venue.fetch_instruments()
    discovered = {str(row.get("instId"))
                  for row in (instruments or [])
                  if isinstance(row, dict) and row.get("instId")}
    if not discovered:
        raise FetchError(
            "discovery_failed: OKX instrument list came back empty")
    universe = [a for a in sorted(table) if table[a] in discovered]
    not_offered = [a for a in sorted(table) if table[a] not in discovered]
    table_values = set(table.values())
    registry_assets = load_registry_assets(registry_path)
    registry_cex = sorted(a for a in registry_assets if a in table)
    return {
        "universe": universe,
        "lab_leg_assets": sorted(table),
        "not_offered": not_offered,
        "discovered_instruments": len(discovered),
        "offered_not_in_lab_leg": len(discovered - table_values),
        "registry_assets": len(registry_assets),
        "registry_cex_entries": registry_cex,
        "registry_note": (
            "the live registry holds no CEX entries yet (cycle 2, "
            "Dec 13, generates them); variant_hash_match is null "
            "for every strategy until then"
            if not registry_cex else
            f"{len(registry_cex)} CEX assets present in the registry"),
    }


# ---------------------------------------------------------------------------
# OKX fetch: public history-candles, windowed, paged backward.
# ---------------------------------------------------------------------------

def _bar_time(bar):
    """Bar timestamp in seconds, from a Candle object or a dict."""
    if isinstance(bar, dict):
        return float(bar.get("time", 0))
    return float(bar.time)


def _bar_field(bar, name, default=0):
    """One bar field from a dict (tests) or a Candle object (venue)."""
    if isinstance(bar, dict):
        value = bar.get(name, default)
        return value if value is not None else default
    try:
        value = getattr(bar, name)
    except AttributeError:
        return default
    return value if value is not None else default


def fetch_asset_okx(venue, inst_id: str, from_utc: datetime,
                    to_utc: datetime,
                    page_size: int = OKX_PAGE_SIZE,
                    pacing_s: float = OKX_PAGE_PACING_S,
                    sleep=time.sleep):
    """Fetch one asset's M1 bars from OKX history-candles.

    Pages ``after`` = the oldest timestamp seen so far -- OKX's
    ``after`` walks BACKWARD in time -- until the oldest fetched bar
    reaches the window start, a page comes back short, or the venue
    returns nothing. Bars are de-duplicated by timestamp, sorted
    oldest first, and trimmed to [from_utc, to_utc]. OKX stamps are
    true UTC: no offset is applied anywhere. The forming bar (the
    current minute) is kept, exactly as in the MT5 legs -- the lab
    consumes the window as fetched.
    Returns a dict with the bars (ascending UTC), the page count, and
    the first/last UTC timestamps.
    """
    from_s = int(from_utc.timestamp())
    to_s = int(to_utc.timestamp())
    bars = {}
    pages = 0
    before_ms = None
    while True:
        page = venue.fetch_history_candles(inst_id, "M1", page_size,
                                           before_ms=before_ms)
        pages += 1
        if not page:
            break
        for bar in page:
            ts = int(_bar_time(bar))
            if from_s <= ts <= to_s:
                bars[ts] = bar
        oldest = min(int(_bar_time(b)) for b in page)
        if oldest <= from_s:
            break
        if len(page) < page_size:
            break
        if pages >= OKX_MAX_PAGES:
            raise FetchError(
                f"paging did not converge for {inst_id} after "
                f"{pages} pages (oldest {oldest}, window start "
                f"{from_s}); refusing rather than looping")
        before_ms = oldest * 1000
        sleep(pacing_s)
    ordered = [bars[ts] for ts in sorted(bars)]
    return {
        "inst_id": inst_id,
        "bars": ordered,
        "pages": pages,
        "first_ts": int(_bar_time(ordered[0])) if ordered else None,
        "last_ts": int(_bar_time(ordered[-1])) if ordered else None,
    }


def verify_bars(bars, from_s: int, to_s: int, now_s: float):
    """Check a fetched bar list: strictly increasing UTC stamps, no
    bar more than 300s in the future, all inside the window.
    Returns a list of problems (empty when clean)."""
    problems = []
    prev = None
    for row in bars:
        ts = int(row["time"])
        if prev is not None and ts <= prev:
            problems.append(f"non-increasing stamp at {ts} (prev {prev})")
        if ts > int(now_s) + 300:
            problems.append(f"future bar at {ts} (> now+300s)")
        if ts < from_s or ts > to_s:
            problems.append(f"bar at {ts} outside the window")
        prev = ts
    return problems


def write_csv(symbol, bars, path):
    """Write OKX bars as the CSV the lab's --source csv consumes.

    Mapping: OKX ``time`` is already true UTC seconds (offset 0);
    tick_volume is 0.0 from the venue's _mk_candles (OKX serves no
    tick counts) -- the same shape the lab autogen's CEX leg writes.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["timestamp", "open", "high", "low", "close",
                    "volume", "tick_volume"])
        for row in bars:
            w.writerow([int(_bar_time(row)),
                        float(_bar_field(row, "open")),
                        float(_bar_field(row, "high")),
                        float(_bar_field(row, "low")),
                        float(_bar_field(row, "close")),
                        float(_bar_field(row, "volume", 0) or 0),
                        float(_bar_field(row, "tick_volume", 0) or 0)])
    return path


def spread_snapshot(venue, inst_id: str):
    """Live spread snapshot from the OKX public ticker.

    Returns {"spread", "bid", "ask", "mid", "at_utc"} or
    {"spread": None, "error": ...} when the book is crossed,
    non-positive, or unreadable. A None spread drops the
    sensitivity run for that asset loudly (never a guessed cost).
    """
    try:
        tick = venue.fetch_ticker(inst_id)
    except Exception as exc:  # noqa: BLE001 - ticker failure is a drop
        return {"spread": None, "error": f"ticker failed: {exc}"}
    if not isinstance(tick, dict) or not tick.get("ok"):
        return {"spread": None,
                "error": (tick or {}).get("error", "ticker not ok")
                if isinstance(tick, dict) else "ticker unreadable"}
    try:
        bid = float(tick["bid"])
        ask = float(tick["ask"])
    except (KeyError, TypeError, ValueError) as exc:
        return {"spread": None, "error": f"ticker unparsable: {exc}"}
    if ask <= bid or ask <= 0 or bid <= 0:
        return {"spread": None,
                "error": f"crossed or non-positive book (bid {bid}, "
                         f"ask {ask})"}
    return {"spread": ask - bid, "bid": bid, "ask": ask,
            "mid": (bid + ask) / 2.0, "at_utc": _utc_now_iso()}

# ---------------------------------------------------------------------------
# Lab invocation (device): --source csv --venue cex --generation-guard.
# The generation guard is mandatory here: without it the run folds
# the live MT5 ledger into the output registry, which would
# contaminate CEX evidence with December executions (FundedNext
# §4.1). --venue cex is equally mandatory: the lab refuses a USDT
# asset under venue mt5 ("asset BTCUSDT belongs to venue cex").
# ---------------------------------------------------------------------------

def lab_command(venv_py, lab_script, asset, csv_path, out_dir, cost_r=0.0):
    """The exact lab invocation for one asset. Kept as a pure function
    so tests can assert the venue, the guard, and the cost flag
    without running it."""
    cmd = [str(venv_py), str(lab_script),
           "--source", "csv", "--csv-path", str(csv_path),
           "--assets", asset, "--output-dir", str(out_dir),
           "--venue", "cex",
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
    `sl_dist` field; without it the distance is not recoverable from
    the exported observations (only entry/exit prices and R-normalised
    MAE/MFE survive). Returns None when no trade carries a positive
    distance.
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


_OOS_VALUES = {"oos", "out_of_sample", True}


def oos_trade_count(obs_path, strategy_id, oos_ev):
    """Number of OOS trades for one strategy in an observations jsonl,
    verified.

    Counts lines for THIS strategy whose `oos_split` marks
    OUT_OF_SAMPLE and averages their `r_multiple` (the lab's R field;
    older files used `r`); the count is returned ONLY when that mean
    matches `oos_ev` -- the verdict file records oos_ev (a mean, per
    research/strategy_lab/validation.py) but not the OOS trade count
    (FundedNext evidence §2.2). A mismatch, a missing file, or a
    missing oos_ev returns None ("not documented"), never a guessed
    count.

    Three traps this pins down: `oos_split` serialises as the strings
    "is"/"oos", so a truthy test counts in-sample rows too; the
    verification compares a MEAN, not a sum, against oos_ev; and the
    observations file holds EVERY strategy for the asset, so rows must
    be filtered by strategy_id -- unfiltered, the count is the whole
    file's OOS total (3,272 for BTCUSDT here) and the mean is the
    file-global mean, which can coincidentally "verify" the wrong
    strategy.
    """
    if oos_ev is None:
        return None
    count = 0
    total = 0.0
    try:
        with open(obs_path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if d.get("strategy_id") != strategy_id:
                    continue
                if d.get("oos_split") not in _OOS_VALUES:
                    continue
                r = d.get("r_multiple", d.get("r"))
                if not isinstance(r, (int, float)):
                    return None
                count += 1
                total += float(r)
    except OSError:
        return None
    if count == 0:
        return None
    if abs(total / count - float(oos_ev)) > 0.001:
        return None
    return count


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
            "reason": ("core gates pass on OKX venue bars"
                       if core_ok(rep) else
                       "core gates fail on OKX venue bars"),
            "sensitivity": None,
            "recommendation": None,
            "recommendation_reason": None,
            "cross_leg": "not_tested",
        }
    return results


def attach_sensitivity(results, sens_reports, cost_r):
    """Attach the cost_r sensitivity outcome to the primary verdicts.

    Clearance needs the core gates (EV>0, PF>1) in BOTH runs
    (FundedNext §10 fork A). The primary `passed` field is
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


def _family_version_key(strategy_id: str) -> str:
    """"asset:family:version" -> "family:version" (cross-leg key)."""
    parts = str(strategy_id).split(":")
    return ":".join(parts[1:]) if len(parts) >= 3 else str(strategy_id)


def load_cross_leg(path):
    """family:version -> "pass"/"fail" from the MT5-leg merged verdicts.

    Best effort: a missing or unreadable file means every strategy
    is "not_tested" (recorded, never assumed). The MT5 leg is the
    ForTraders MT5 retest (retest_mt5_dec5_merged.json): a DIFFERENT
    venue with different strategy_ids, so the match is by
    family+version only, and the verdict is ADVISORY -- it never
    governs a CEX recommendation (see recommend()).
    """
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - best effort
        return {}
    out = {}
    for sid, row in (data.get("results") or {}).items():
        if isinstance(row, dict):
            out[_family_version_key(sid)] = (
                "pass" if row.get("passed") else "fail")
    return out


def recommend(row):
    """Clearance recommendation for one CEX verdict row.

    The rule is the FundedNext evidence-bundle §3 rule, applied
    mechanically (governance still decides; this is a proposal) --
    with one deliberate difference: the cross-venue leg NEVER
    demotes. The MT5 BTCUSD leg is a different venue (MT5 CFD
    BTCUSD vs OKX spot BTC-USDT); its verdict is recorded in
    ``cross_leg`` as advisory context only. The governing verdict
    is this OKX leg alone:
      "clear"                  passed, sensitivity core holds, and
                               sensitivity EV >= +0.05R;
      "clear_with_conditions"  passed and sensitivity core holds, but
                               the sensitivity margin is thin
                               (< +0.05R);
      "reject"                 any gate fails, or the sensitivity core
                               fails, or the sensitivity EV is missing.
    Returns (recommendation, reason).
    """
    if not row.get("passed"):
        return ("reject", "fails one or more of the seven gates")
    sens = row.get("sensitivity") or {}
    if not sens.get("core_ok"):
        return ("reject",
                "sensitivity core gates fail (EV>0 and PF>1 not both "
                "held after spread cost)")
    sens_ev = sens.get("expected_value")
    if sens_ev is None:
        return ("reject", "sensitivity EV missing")
    if float(sens_ev) >= CLEAN_CLEAR_SENS_EV:
        return ("clear",
                "sensitivity EV >= +0.05R on OKX venue bars")
    return ("clear_with_conditions",
            "thin sensitivity margin (sensitivity EV < +0.05R)")


# ---------------------------------------------------------------------------
# Cleared-for-recommendation file (FundedNext §6.4/§7.2 shape, CEX
# variant): a governance record outside the registry. The file starts
# as an empty DRAFT (account null, draft true) and stays empty until
# the first clearance decision; an empty file means "no evaluator
# recommendation". Adoption is the user's tap. CEX has no MT5
# server; the file carries exchange "okx" and server null.
# ---------------------------------------------------------------------------

def validate_cleared(data, venue=VENUE, broker=BROKER, exchange=EXCHANGE):
    """Validate a cleared_strategies.json document; returns problems.

    A draft (draft true, cleared [], account null) is valid: it is the
    pre-adoption state. Anything else must name the venue, broker,
    and exchange, with a non-null account (the CEX profile name).
    """
    problems = []
    if not isinstance(data, dict):
        return ["document is not an object"]
    if data.get("draft") is True:
        if data.get("cleared") not in ([], None):
            problems.append("draft file must have an empty 'cleared'")
        if data.get("account") is not None:
            problems.append("draft file must have account null")
        return problems
    if data.get("account") is None:
        problems.append("account is null, expected a CEX profile name")
    if data.get("venue") != venue:
        problems.append(
            f"venue is {data.get('venue')!r}, expected {venue!r}")
    if data.get("broker") != broker:
        problems.append(
            f"broker is {data.get('broker')!r}, expected {broker!r}")
    if data.get("exchange") != exchange:
        problems.append(
            f"exchange is {data.get('exchange')!r}, expected {exchange!r}")
    cleared = data.get("cleared")
    if not isinstance(cleared, list):
        problems.append("'cleared' is not a list")
        return problems
    for i, entry in enumerate(cleared):
        for key in ("strategy_id", "asset", "family", "venue", "broker",
                    "exchange", "status", "cleared_at", "cleared_by",
                    "evidence"):
            if key not in entry:
                problems.append(f"cleared[{i}] missing {key!r}")
        if entry.get("status") not in CLEARED_STATUSES:
            problems.append(
                f"cleared[{i}] status {entry.get('status')!r} is not "
                f"one of {CLEARED_STATUSES}")
        if entry.get("venue") != venue:
            problems.append(f"cleared[{i}] venue is not {venue!r}")
        if entry.get("broker") != broker:
            problems.append(f"cleared[{i}] broker is not {broker!r}")
        if entry.get("exchange") != exchange:
            problems.append(f"cleared[{i}] exchange is not {exchange!r}")
    return problems


def load_cleared(path, venue=VENUE, broker=BROKER, exchange=EXCHANGE):
    """Load a cleared_strategies.json file; a missing file means the
    empty draft."""
    path = Path(path)
    if not path.exists():
        return empty_cleared()
    data = json.loads(path.read_text(encoding="utf-8"))
    problems = validate_cleared(data, venue, broker, exchange)
    if problems:
        raise ValueError(f"cleared file {path} is invalid: {problems}")
    return data


def empty_cleared():
    """The cleared file as it starts: an empty DRAFT.

    The draft carries account None (filled at adoption, with the CEX
    profile name) and draft True; the evaluator reads the emptiness
    as "no recommendation".
    """
    return {"account": None, "venue": VENUE, "broker": BROKER,
            "exchange": EXCHANGE, "server": None, "draft": True,
            "updated_at": _utc_now_iso(), "cleared": []}

# ---------------------------------------------------------------------------
# Phases
# ---------------------------------------------------------------------------

def _default_run_dir(cfg):
    if cfg and cfg.get("run_dir"):
        return Path(cfg["run_dir"])
    return Path.home() / "retest-cex-dec9"


def _eligible_assets(args, eligible):
    if args.assets:
        wanted = [a.strip().lower() for a in args.assets.split(",")
                  if a.strip()]
        unknown = [a for a in wanted if a not in eligible]
        if unknown:
            raise ValueError(
                f"unknown assets: {unknown}; eligible: {eligible}")
        return wanted
    return list(eligible)


def _resolve_config(args):
    """Load the run config or print the refusal and return None."""
    try:
        return load_config(args.config)
    except ConfigError as exc:
        print(f"REFUSED: {exc.code}: {exc.detail}", flush=True)
        return None


def cmd_fetch(args):
    """Config check + OKX discovery + universe + M1 bars.

    Refuses cleanly (exit 2) with a named reason when the config is
    not a CEX/OKX config or discovery fails; exit 3 with
    no_venue_bars when no asset yields venue bars. No keys, no
    account, no terminal anywhere in this phase.
    """
    cfg = _resolve_config(args)
    if cfg is None:
        return EXIT_REFUSED
    run_dir = Path(args.run_dir) if args.run_dir else _default_run_dir(cfg)
    run_dir.mkdir(parents=True, exist_ok=True)
    now_utc = datetime.now(timezone.utc)
    window_start = datetime.strptime(
        cfg["window_start"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
    print(f"venue: {cfg['venue']} / {cfg['broker']} / {cfg['exchange']} "
          "(OKX public history-candles, no keys, read-only)")
    print(f"validation end: {VALIDATION_END_STR} UTC")
    print(f"window start: {window_start.strftime('%Y-%m-%d %H:%M')} UTC")
    print(f"stamp offset: {STAMP_OFFSET_S}s (OKX stamps are true UTC)")
    venue = _load_okx_venue()
    try:
        universe_info = derive_universe(venue, args.canonical_registry)
    except FetchError as exc:
        print(f"REFUSED: {exc}", flush=True)
        return EXIT_REFUSED
    universe = universe_info["universe"]
    print(f"lab-leg assets: {universe_info['lab_leg_assets']}")
    print(f"OKX SPOT instruments discovered: "
          f"{universe_info['discovered_instruments']}")
    print(f"universe derived: {len(universe)} assets "
          f"({', '.join(a.upper() for a in universe) or 'none'})")
    print(f"lab-leg assets not listed on OKX: "
          f"{universe_info['not_offered']}")
    print(f"discovered instruments with no lab-leg entry: "
          f"{universe_info['offered_not_in_lab_leg']}")
    print(f"registry: {universe_info['registry_note']}")
    if not universe:
        print("REFUSED: no_venue_bars: the derived universe is empty "
              "(no lab-leg asset is listed on OKX SPOT)", flush=True)
        return EXIT_NO_BARS
    try:
        assets = _eligible_assets(args, universe)
    except ValueError as exc:
        print(f"REFUSED: unknown_asset: {exc}", flush=True)
        return EXIT_REFUSED
    from research.strategy_lab.contracts import CEX_ASSET_TO_INST
    manifest_assets = {}
    errors = {}
    out_of_scope = {}
    for asset in universe_info["not_offered"]:
        out_of_scope[asset] = (
            "lab-leg asset not listed on OKX SPOT; never selected, "
            "never retried, never recorded as a failure")
    if args.dry_run:
        print("dry run: discovery + universe only; fetched no bars")
        return EXIT_OK
    for asset in assets:
        inst_id = CEX_ASSET_TO_INST[asset]
        try:
            fetched = fetch_asset_okx(venue, inst_id, window_start,
                                      now_utc)
        except Exception as exc:  # noqa: BLE001 - per-asset failure
            errors[asset.upper()] = f"fetch failed: {exc}"
            print(f"{asset.upper()}: FETCH FAILED ({exc}); continuing",
                  flush=True)
            continue
        bars = fetched["bars"]
        problems = verify_bars(
            [{"time": _bar_time(b)} for b in bars],
            int(window_start.timestamp()), int(now_utc.timestamp()),
            time.time())
        if problems:
            errors[asset.upper()] = (
                f"bar verification failed: {problems[:3]}")
            print(f"{asset.upper()}: {errors[asset.upper()]}", flush=True)
            continue
        if len(bars) < MIN_BARS:
            errors[asset.upper()] = (f"only {len(bars)} bars fetched "
                                     f"(minimum {MIN_BARS}); skipped loudly")
            print(f"{asset.upper()}: {errors[asset.upper()]}", flush=True)
            continue
        snap = spread_snapshot(venue, inst_id)
        write_csv(asset, bars, run_dir / f"{asset}_m1.csv")
        first, last = fetched["first_ts"], fetched["last_ts"]
        span_min = (last - first) / 60.0
        last_age_s = round(time.time() - last, 1)
        manifest_assets[asset.upper()] = {
            "fetched": len(bars),
            "fetched_range_utc": _fmt_range(first, last),
            "reached_window_start":
                first <= int(window_start.timestamp()) + 60,
            "first_bar_utc": _fmt(first),
            "days": (last - first) / 86400.0,
            "pages": fetched["pages"],
            "stamp_offset_seconds": STAMP_OFFSET_S,
            "last_bar_age_s": last_age_s,
            "gap_minutes": round(span_min - len(bars), 1),
            "spread_snapshot": snap,
            "spread": snap.get("spread"),
            "inst_id": inst_id,
        }
        print(f"{asset.upper()}: {len(bars)} bars "
              f"{_fmt_range(first, last)} "
              f"({fetched['pages']} pages, last bar {last_age_s}s old, "
              f"spread {snap.get('spread')})", flush=True)
    if not manifest_assets:
        print("REFUSED: no_venue_bars: no asset yielded venue bars "
              f"(errors: {errors})", flush=True)
        return EXIT_NO_BARS
    manifest = {
        "run": cfg["run_name"],
        "fetched_at": _utc_now_iso(),
        "venue": cfg["venue"],
        "broker": cfg["broker"],
        "exchange": cfg["exchange"],
        "server": None,
        "source": "OKX public history-candles (no keys, read-only)",
        "window_start_utc": window_start.strftime("%Y-%m-%d %H:%M"),
        "validation_end_utc": VALIDATION_END_STR,
        "validation_end_s": VALIDATION_END_S,
        "stamp_offset_seconds": STAMP_OFFSET_S,
        "universe": universe_info,
        "assets": manifest_assets,
        "errors": errors,
        "out_of_scope": out_of_scope,
    }
    (run_dir / "fetch_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nmanifest written to {run_dir / 'fetch_manifest.json'}")
    print(f"assets fetched: {len(manifest_assets)}, "
          f"errors: {len(errors)}")
    if errors:
        print(f"errors: {errors}")
    return EXIT_OK


def cmd_evaluate(args):
    """Run the lab per asset (primary + sensitivity) from the CSVs."""
    run_dir = Path(args.run_dir) if args.run_dir else _default_run_dir(None)
    manifest_path = run_dir / "fetch_manifest.json"
    if not manifest_path.exists():
        print(f"REFUSED: no_manifest: no manifest at {manifest_path}: "
              "run fetch first.", flush=True)
        return EXIT_REFUSED
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    venv_py = Path(args.venv_py)
    lab_script = Path(__file__).resolve().parent / "strategy_lab_run.py"
    if not lab_script.exists():
        print(f"REFUSED: lab_missing: lab script not found at "
              f"{lab_script}: evaluate runs from the repo checkout "
              "on the device.", flush=True)
        return EXIT_REFUSED
    universe = [a for a in
                (manifest.get("universe") or {}).get("universe", [])]
    try:
        assets = _eligible_assets(args, universe)
    except ValueError as exc:
        print(f"REFUSED: unknown_asset: {exc}", flush=True)
        return EXIT_REFUSED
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
    return EXIT_OK


def cmd_merge(args):
    """Compose retest_cex_dec9.json from the per-asset results."""
    run_dir = Path(args.run_dir) if args.run_dir else _default_run_dir(None)
    manifest_path = run_dir / "fetch_manifest.json"
    if not manifest_path.exists():
        print(f"REFUSED: no_manifest: no manifest at {manifest_path}: "
              "run fetch first.", flush=True)
        return EXIT_REFUSED
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    sens_path = run_dir / "sensitivity.json"
    sensitivity = {}
    if sens_path.exists():
        sensitivity = json.loads(sens_path.read_text(encoding="utf-8")
                                 ).get("sensitivity", {})
    canonical = load_canonical_hashes(args.canonical_registry)
    cross_leg = load_cross_leg(args.cross_leg)
    venv_py = Path(args.venv_py)
    merge_script = Path(__file__).resolve().parent / "merge_retest_verdicts.py"
    if not merge_script.exists():
        print(f"REFUSED: merge_missing: merge script not found at "
              f"{merge_script}: merge runs from the repo checkout "
              "on the device.", flush=True)
        return EXIT_REFUSED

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
        for sid, row in rows.items():
            row["cross_leg"] = cross_leg.get(
                _family_version_key(sid), "not_tested")
            rec, reason = recommend(row)
            row["recommendation"] = rec
            row["recommendation_reason"] = reason
        results.update(rows)
        first, last = info["fetched_range_utc"].split(" -> ")
        span_min = (datetime.strptime(last, "%Y-%m-%d %H:%M")
                    - datetime.strptime(first, "%Y-%m-%d %H:%M")
                    ).total_seconds() / 60.0
        val_end = datetime.strptime(VALIDATION_END_STR, "%Y-%m-%d %H:%M")
        start_dt = datetime.strptime(first, "%Y-%m-%d %H:%M")
        overlap_min = max(0.0, (val_end - start_dt).total_seconds() / 60.0)
        windows[symbol] = {
            "fetched": info["fetched"],
            "fetched_range_utc": info["fetched_range_utc"],
            "reached_window_start": info.get("reached_window_start"),
            "first_bar_utc": info.get("first_bar_utc"),
            "validation_window_utc": VALIDATION_WINDOW_STR,
            "validation_window_bars": 3000,
            "rehearsal_bars": info["fetched"],
            "rehearsal_span_days": round(span_min / 1440.0, 2),
            "disjoint_from_validation": overlap_min == 0,
            "overlap_minutes": overlap_min,
            "strategies_reported": len(rows),
            "venue": manifest.get("venue"),
            "broker": manifest.get("broker"),
            "exchange": manifest.get("exchange"),
            "inst_id": info.get("inst_id"),
            "stamp_offset_seconds": info.get("stamp_offset_seconds"),
            "gap_minutes": info.get("gap_minutes"),
            "cost_r": 0.0,
            "spread_snapshot": info.get("spread_snapshot"),
            "volume_min": info.get("volume_min"),
            "contract_size": info.get("contract_size"),
            "sensitivity": sens,
        }

    run_name = manifest.get("run", RUN_NAME)
    raw = {
        "run": run_name,
        "at": _utc_now_iso(),
        "source": manifest.get("source"),
        "venue": manifest.get("venue"),
        "broker": manifest.get("broker"),
        "exchange": manifest.get("exchange"),
        "server": manifest.get("server"),
        "scope": "cex-spot",
        "validation_run": VALIDATION_RUN,
        "validation_run_end_utc": VALIDATION_END_STR,
        "results": results,
        "windows": windows,
        "errors": errors,
        "strategies_reported": len(results),
        "passed": sum(1 for r in results.values() if r.get("passed")),
        "ran": True,
    }
    raw_path = run_dir / f"{run_name}_raw.json"
    raw_path.write_text(json.dumps(raw, indent=2, ensure_ascii=False),
                        encoding="utf-8")
    merged_path = run_dir / f"{run_name}_merged.json"
    cmd = [str(venv_py), str(merge_script), "--inputs", str(raw_path),
           "--validation-end", VALIDATION_END_STR,
           "--output", str(merged_path)]
    print("running:", " ".join(cmd), flush=True)
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    print(res.stdout, end="")
    if res.returncode != 0:
        print(f"REFUSED: merge_failed: merge failed ({res.returncode}): "
              f"{res.stderr}", flush=True)
        return EXIT_REFUSED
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
        "run": run_name,
        "at": raw["at"],
        "source": raw["source"],
        "venue": manifest.get("venue"),
        "broker": manifest.get("broker"),
        "exchange": manifest.get("exchange"),
        "server": manifest.get("server"),
        "scope": "cex-spot",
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
    out_path = Path(args.output) if args.output else (
        Path.home() / f"{run_name}.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(final, indent=2, ensure_ascii=False),
                        encoding="utf-8")
    print(f"\nwrote {out_path}")
    print(f"strategies reported: {final['strategies_reported']}, "
          f"passed: {final['passed']}")
    if errors:
        print(f"errors: {errors}")
    return EXIT_OK

# ---------------------------------------------------------------------------
# Report: the clearance-evidence bundle, in the FundedNext
# clearance-evidence.md shape. What changes from the FundedNext
# version: the venue is OKX spot; the consequence of a clear is
# that the CEX evaluator (m10) may RECOMMEND the strategy -- not
# engine execution, not live trading; the register is empty until
# the user's adoption tap; the cleared file DRAFT is referenced,
# not written here; the cross-venue MT5 leg is advisory only.
# ---------------------------------------------------------------------------

def _f(v, ndigits=4):
    return "n/a" if v is None else f"{v:.{ndigits}f}"


def _fmt_cost(cost_r):
    return f"cost_r={cost_r:.6f}" if cost_r is not None else "cost_r n/a"


def _stage(stage_map, sid):
    stage = stage_map.get(sid) if stage_map else None
    return f" ({stage})" if stage else ""


def _report_recommendation_table(merged):
    rows = merged.get("results") or {}
    lines = [
        "| Strategy | Trades | EV | PF | Sens EV | Sens PF | Cost | "
        "OOS EV | WF | Survival | Rec |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    ordered = sorted(
        rows.values(),
        key=lambda r: (r.get("recommendation") != "clear",
                       r.get("recommendation") != "clear_with_conditions",
                       r.get("expected_value") or 0), reverse=True)
    for r in ordered:
        sens = r.get("sensitivity") or {}
        lines.append(
            f"| {r.get('strategy_id')} | {r.get('trades')} | "
            f"{_f(r.get('expected_value'))} | {_f(r.get('profit_factor'))} | "
            f"{_f(sens.get('expected_value'))} | "
            f"{_f(sens.get('profit_factor'))} | "
            f"{_f(sens.get('cost_r'), 6) if sens.get('cost_r') is not None else 'n/a'} | "
            f"{_f(r.get('oos_ev'))} | {r.get('walkforward')} | "
            f"{_f(r.get('monte_carlo_survival'), 3)} | "
            f"{r.get('recommendation')} |")
    return "\n".join(lines)


def _sensitivity_rows(merged, stage_map):
    lines = [
        "| Strategy | EV | PF | Sens EV | Sens PF | cost_r | Outcome |",
        "|---|---|---|---|---|---|---|",
    ]
    for sid, r in sorted((merged.get("results") or {}).items()):
        sens = r.get("sensitivity") or {}
        if sens.get("missing"):
            continue
        if r.get("core_ok") and sens.get("core_ok"):
            verdict = ("survives" if sens.get("expected_value") is not None
                       and float(sens["expected_value"]) >= 0
                       else "fails")
        else:
            verdict = "fails"
        lines.append(
            f"| {sid}{_stage(stage_map, sid)} | "
            f"{_f(r.get('expected_value'))} | "
            f"{_f(r.get('profit_factor'))} | "
            f"{_f(sens.get('expected_value'))} | "
            f"{_f(sens.get('profit_factor'))} | "
            f"{_fmt_cost(sens.get('cost_r'))} | {verdict} |")
    return "\n".join(lines) if lines else "_No sensitivity data._"


def _oos_table(merged, run_dir, stage_map):
    lines = []
    for sid, r in sorted((merged.get("results") or {}).items()):
        asset = str(r.get("asset") or "").lower()
        obs_path = Path(run_dir) / f"out-{asset}" / f"observations_{asset}.jsonl"
        count = oos_trade_count(obs_path, sid, r.get("oos_ev"))
        if count is None:
            continue
        lines.append(
            f"| {sid}{_stage(stage_map, sid)} | {count} | "
            f"{_f(r.get('oos_ev'))} |")
    return "\n".join(lines) if lines else (
        "_No OOS trade count could be verified against oos_ev; the "
        "verdict file records oos_ev but not the OOS trade count "
        "(same limitation as the FundedNext and Match-Trader "
        "bundles)._")


def _cross_leg_table(merged, stage_map):
    lines = []
    for sid, r in sorted((merged.get("results") or {}).items()):
        leg = r.get("cross_leg", "not_tested")
        if leg == "not_tested":
            continue
        lines.append(
            f"| {sid}{_stage(stage_map, sid)} | "
            f"{_family_version_key(sid)} | {leg} |")
    if not lines:
        return ("_No strategy in this retest has a same-family/version "
                "verdict on the MT5 BTCUSD leg -- every cross-leg entry "
                "is \"not_tested\"._")
    return "\n".join(lines)


def render_evidence(merged, stage_map, run_dir):
    """Render clearance-evidence.md from the merged verdicts JSON."""
    results = merged.get("results") or {}
    windows = merged.get("windows") or {}
    errors = merged.get("errors") or {}
    n_reported = merged.get("strategies_reported", 0)
    n_passed = merged.get("passed", 0)
    cleared = [r for r in results.values()
               if r.get("recommendation") == "clear"]
    conditioned = [r for r in results.values()
                   if r.get("recommendation") == "clear_with_conditions"]
    rejected = [r for r in results.values()
                if r.get("recommendation") == "reject"]

    def section_asset_table():
        lines = [
            "| Asset | Strategies | Passed | Verdict file asset | "
            "Window (UTC) | Bars | Span | Stamp offset | Merge |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for symbol, win in sorted(windows.items()):
            rows = [r for r in results.values()
                    if str(r.get("asset") or "").upper() == symbol]
            passed = sum(1 for r in rows if r.get("passed"))
            merge = win.get("merge_decision") or "not merged"
            if merge == "accepted" and win.get("overlap_fraction") is not None:
                merge = (f"accepted (overlap "
                         f"{win['overlap_fraction'] * 100:.1f}%)")
            elif win.get("disjoint_from_validation"):
                merge = "disjoint from validation"
            lines.append(
                f"| {symbol} | {len(rows)} | {passed} | "
                f"{win.get('strategies_reported', len(rows))} | "
                f"{win.get('fetched_range_utc', 'n/a')} | "
                f"{win.get('fetched', 'n/a')} | "
                f"{win.get('rehearsal_span_days', 'n/a')}d | "
                f"{win.get('stamp_offset_seconds', 'n/a')}s | {merge} |")
        return "\n".join(lines)

    def section_gate_rows():
        lines = [
            "| Strategy | Trades | EV | PF | OOS EV | WF | Survival | "
            "DD | Passed | Rec |",
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
        ordered = sorted(results.values(),
                         key=lambda r: (r.get("passed") is not True,
                                        r.get("expected_value") or 0),
                         reverse=True)
        for r in ordered:
            lines.append(
                f"| {r.get('strategy_id')}{_stage(stage_map, r.get('strategy_id'))} | "
                f"{r.get('trades')} | {_f(r.get('expected_value'))} | "
                f"{_f(r.get('profit_factor'))} | {_f(r.get('oos_ev'))} | "
                f"{r.get('walkforward')} | "
                f"{_f(r.get('monte_carlo_survival'), 3)} | "
                f"{_f(r.get('max_drawdown'), 2)} | "
                f"{'YES' if r.get('passed') else 'NO'} | "
                f"{r.get('recommendation')} |")
        return "\n".join(lines)

    def section_failure_reasons():
        lines = [
            "| Strategy | Failed gates | EV | OOS EV | WF | Survival |",
            "|---|---|---|---|---|---|",
        ]
        for r in sorted(results.values(),
                        key=lambda x: x.get("strategy_id")):
            if r.get("passed"):
                continue
            gates = r.get("gates") or {}
            failed = [k for k, v in gates.items() if v is False]
            lines.append(
                f"| {r.get('strategy_id')}{_stage(stage_map, r.get('strategy_id'))} | "
                f"{', '.join(failed) if failed else '—'} | "
                f"{_f(r.get('expected_value'))} | "
                f"{_f(r.get('oos_ev'))} | {r.get('walkforward')} | "
                f"{_f(r.get('monte_carlo_survival'), 3)} |")
        return ("\n".join(lines) if lines else
                "_No failures: every reported strategy passed._")

    def section_registrations():
        lines = []
        for r in sorted(results.values(),
                        key=lambda x: x.get("strategy_id")):
            sens = r.get("sensitivity") or {}
            if not r.get("passed") and not sens.get("core_ok"):
                continue
            if not r.get("passed"):
                continue
            lines.append(
                f"- {r.get('strategy_id')}{_stage(stage_map, r.get('strategy_id'))}: "
                f"{r.get('recommendation')} — {r.get('recommendation_reason')}")
        return "\n".join(lines) if lines else (
            "_No strategy is recommended for clearance._")

    run = merged.get("run", RUN_NAME)
    src = merged.get("source", "OKX public history-candles")
    doc = f"""# Clearance evidence — CEX venue retest (OKX spot, btcusdt/ethusdt)

Venue: {merged.get('venue') or 'cex'} / {merged.get('broker') or 'okx'} / exchange {merged.get('exchange') or 'okx'} (OKX public history-candles, no keys, read-only).
Run: {run} (merged {merged.get('at') or 'n/a'}). Source: {src}.
Scope: {merged.get('scope') or 'cex-spot'} — OKX spot only (OKX first, spot first, design §8); perpetuals are out of scope by construction.
Validation run: {merged.get('validation_run') or VALIDATION_RUN} (end {merged.get('validation_run_end_utc') or VALIDATION_END_STR} UTC).

**Consequence of a clear:** a "clear" here means the CEX evaluator (step m10) may RECOMMEND entry for the strategy on OKX spot -- not engine execution, not live trading. There is no live consent on CEX, no auto execution on CEX, and the okx-demo profile still lacks its credentials_ref and cleared file. Nothing in this bundle trades, grants consent, or arms anything: clearance adoption is the user's tap alone, and execution remains advisory/manual until live consent and a separate decision.

## 1. What was retested

{section_asset_table()}

Universe: the CEX lab-leg table (`CEX_ASSET_TO_INST`) ∩ the instruments OKX lists on its public SPOT endpoint. The live registry holds no CEX entries yet (cycle 2 of the lab autogen, Sun Dec 13 05:00 EET, is the first cycle that generates them), so `variant_hash_match` is null for every strategy in this retest -- recorded, never assumed -- and no registry stage is shown for any CEX strategy.

## 2. The seven gates

Same seven gates as the Dec 3/5 MT5 leg, the Match-Trader leg, the FundedNext leg and the Wednesday leg: sample_size ≥ 20 trades; positive EV > 0.0R; profit factor > 1.0; OOS pass ≥ 8 trades and EV > 0; walk-forward ≥ 2 folds with winners > half; drawdown ≤ the governed cap (12.0R); Monte Carlo survivability ≥ 0.6. `passed` requires all seven, with oos_ev present. The lab invocation is identical in every leg (`--source csv --csv-path <csv> --assets <asset> --output-dir out-<asset> --venue cex --generation-guard --quiet [--cost-r X]`).

{section_gate_rows()}

## 3. Sensitivity (cost_r = spread / median SL distance)

The primary run is cost_r=0. The sensitivity run re-evaluates with cost_r = spread / median SL distance, where the spread is the OKX public ticker's live spread (ask - bid) and the median SL distance is the median of the `sl_dist` values in the primary observations. Clearance needs the core gates (EV>0, PF>1) in BOTH runs. A clean clear also needs sensitivity EV ≥ +0.05R; below that, a surviving edge is "clear_with_conditions" (thin margin), never "clear". Taker fees are NOT in this cost: the OKX fee-tier source is still undocumented (m10 note §6.4), so the sensitivity is the spread cost only, exactly as in the other legs.

{_sensitivity_rows(merged, stage_map)}

## 4. Recommendation

**Clear: {len(cleared)}** — {", ".join(sorted(r.get('strategy_id') for r in cleared)) if cleared else "none"}.
**Clear with conditions: {len(conditioned)}** — {", ".join(sorted(r.get('strategy_id') for r in conditioned)) if conditioned else "none"}.
**Reject: {len(rejected)}**.

{_report_recommendation_table(merged)}

### The register (proposal)

{section_registrations()}

### The cleared file (draft)

The cleared file is a governance record outside the registry, per-venue, never merged across venues. The draft at `files/cex-venue-retest/cleared_strategies.json` is EMPTY (`draft: true`, `account: null`) until the user's adoption tap: an empty file means "no evaluator recommendation". Adoption fills the account (the CEX profile name) and the cleared entries; only the user's tap writes it.

### Cross-venue advisory (MT5 BTCUSD leg -- never governing)

The MT5 BTCUSD leg (ForTraders MT5 bars, `retest_mt5_dec5_merged.json`) covers a different venue and different strategy_ids, so its verdicts are matched here by family+version only, and they NEVER demote or promote a CEX recommendation -- the governing verdict is this OKX leg alone. A "fail" here is context, not a veto.

| Strategy | Family:version | MT5 leg |
|---|---|---|
{_cross_leg_table(merged, stage_map)}

## 5. Failures

{section_failure_reasons()}

## 6. OOS trade counts (verified)

| Strategy | OOS trades | OOS EV |
|---|---|---|
{_oos_table(merged, run_dir, stage_map)}

## 7. Hashes and file layout

- Verdict file: `{run}.json` (sha256 `{_file_sha(Path(run_dir) / f'{run}_merged.json') if (Path(run_dir) / f'{run}_merged.json').exists() else 'n/a'}` — computed at report time from the merged file in the run dir).
- Per-asset raw verdicts: `out-<asset>/results.json` in the run dir.
- The canonical registry is read-only for variant_hash_match; it is never written by this retest.

## 8. What this evidence does NOT say

- It does not prove the CEX engine will behave the same as the lab replay (the step-6 finding: lab replay vs live engine disagree on ICT trigger frequency — lab gives v3 1 venue trade over 31 days, yet live December traded 122 trips on M1 cloud bars Dec 3–7). Resolve before any cutover decision.
- It does not cover any asset OKX did not list, any asset outside the lab-leg table, or any strategy outside the lab matrix.
- It does not include taker fees in the sensitivity cost (fee tier undocumented); a strategy that survives the spread cost may still fail a fee-inclusive net EV -- the m10 evaluator refuses `FEES_UNKNOWN` rather than guessing.
- It does not grant consent, arm the engine, or authorise a trade. Recommendation still needs the cleared file, the okx-demo credentials_ref, and live consent -- all user taps.

## 9. Errors

{json.dumps(errors, indent=2, ensure_ascii=False) if errors else "_No fetch/merge errors._"}

## 10. Counters

- Strategies reported: {n_reported}
- Passed all seven gates: {n_passed}
- Recommended clear: {len(cleared)}
- Recommended clear with conditions: {len(conditioned)}
- Recommended reject: {len(rejected)}
"""
    return doc


def _file_sha(path):
    h = hashlib.sha256()
    h.update(Path(path).read_bytes())
    return h.hexdigest()


def cmd_report(args):
    """Render clearance-evidence.md from the merged verdicts JSON."""
    run_dir = Path(args.run_dir) if args.run_dir else _default_run_dir(None)
    merged_path = Path(args.verdicts)
    if not merged_path.exists():
        print(f"REFUSED: no_verdicts: verdicts file not found at "
              f"{merged_path}: run fetch, evaluate and merge first.",
              flush=True)
        return EXIT_REFUSED
    try:
        merged = json.loads(merged_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - report is best effort
        print(f"REFUSED: verdicts_unreadable: {exc}", flush=True)
        return EXIT_REFUSED
    stage_map = load_registry_stages(args.canonical_registry)
    evidence = render_evidence(merged, stage_map, run_dir)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(evidence, encoding="utf-8")
    print(f"wrote {out} ({len(evidence.splitlines())} lines)")
    return EXIT_OK


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser():
    p = argparse.ArgumentParser(
        prog="run_retest_cex_dec9.py",
        description="CEX venue retest (OKX spot, btcusdt/ethusdt)")
    p.add_argument("--config",
                   default=str(default_config_path()),
                   help="path to cex_retest_config.json")
    p.add_argument("--run-dir",
                   help="run dir (default: from the config, else "
                        "~/retest-cex-dec9)")
    p.add_argument("--canonical-registry",
                   default=r"C:\projac\TraderAIG\research\strategy_lab"
                           r"\data\registry.json",
                   help="path to the live registry.json (read-only)")
    p.add_argument("--venv-py",
                   default=r"C:\projac\TraderAIG\.venv\Scripts\python.exe",
                   help="repo venv python (device)")
    sub = p.add_subparsers(dest="command", required=True)

    f = sub.add_parser("fetch", help="fetch M1 venue bars from OKX "
                                     "public history-candles")
    f.add_argument("--run-dir", default=argparse.SUPPRESS,
                   help="run dir (also accepted before the subcommand)")
    f.add_argument("--assets",
                   help="comma-separated lowercase assets to fetch "
                        "(default: the derived universe)")
    f.add_argument("--dry-run", action="store_true",
                   help="config check + OKX discovery + universe only; "
                        "fetch no bars")

    e = sub.add_parser("evaluate", help="run the lab per asset "
                                        "(primary + sensitivity)")
    e.add_argument("--run-dir", default=argparse.SUPPRESS,
                   help="run dir (also accepted before the subcommand)")
    e.add_argument("--assets",
                   help="comma-separated lowercase assets to evaluate "
                        "(default: the derived universe)")

    m = sub.add_parser("merge", help="compose the merged verdicts file")
    m.add_argument("--run-dir", default=argparse.SUPPRESS,
                   help="run dir (also accepted before the subcommand)")
    m.add_argument("--output",
                   help="where to write the merged verdicts "
                        "(default: ~/<run>.json)")
    m.add_argument("--cross-leg",
                   default=str(DEFAULT_CROSS_LEG),
                   help="MT5-leg merged verdicts file, advisory only "
                        "(best effort; missing means not_tested)")

    r = sub.add_parser("report", help="render clearance-evidence.md")
    r.add_argument("--run-dir", default=argparse.SUPPRESS,
                   help="run dir (also accepted before the subcommand)")
    r.add_argument("--verdicts", required=True,
                   help="merged verdicts JSON file")
    r.add_argument("--output", required=True,
                   help="where to write clearance-evidence.md")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.command == "fetch":
        return cmd_fetch(args)
    if args.command == "evaluate":
        return cmd_evaluate(args)
    if args.command == "merge":
        return cmd_merge(args)
    if args.command == "report":
        return cmd_report(args)
    raise AssertionError(f"unknown command {args.command!r}")


if __name__ == "__main__":
    raise SystemExit(main())
