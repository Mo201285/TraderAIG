"""Wednesday venue retest for the Wednesday Clash, 9 Dec 2026.

Re-evaluates the lab's strategy families on Wednesday M1 venue bars
(ForTraders, server FTTrading-Server), reusing the Dec 3/5 retest
protocol and the FundedNext / Match-Trader retest shape: venue bars
-> per-asset CSV -> strategy_lab_run.py --source csv --generation-guard
-> merge_retest_verdicts.py -> retest_wednesday_dec9.json -> report
(clearance-evidence.md).

AUTO EXECUTION: the user chose engine execution for Wednesday
(2026-12-08 ~13:28 EET, against the manual recommendation). Clearance
here therefore means the ENGINE may execute the strategy on the
Wednesday account -- not an evaluator recommendation. Nothing in this
script trades, grants consent, or arms anything: it produces verdicts
and a draft evidence bundle; clearance, the profile update to auto,
live consent, the Algo toggle, and the third-worker capacity decision
are all separate user taps.

The bar source is the Wednesday terminal on this device
(mt5-wed<login>), attached AFTER the Hub login, the site-form
registration, the terminal copy, the one-time manual login, and
--apply (checklist steps 1-5). The attach is PATH-ONLY
(mt5.initialize(path=...)): no login, no password, no server argument
is ever passed, and no credential is requested, handled, or stored.
The fetch is read-only (copy_rates + symbol_select + symbols_get):
no orders, no position changes, no account writes.

DYNAMIC ACCOUNT (FundedNext evaluator pattern): the account, server,
broker, venue, and terminal path come from
scripts/wednesday_retest_config.json, never from hardcoded values.
The config ships with NO account (active_account null): the script
refuses before touching any terminal until the login + terminal path
are filled on the day. Symbols are DISCOVERED from the terminal at
runtime (symbols_get), never stored; the universe is derived as
registry assets ∩ offered symbols ∩ the configured scope class
(default "forex", from the versioned pairs provider
operations/pairs.yaml) -- never a hardcoded asset list.

FAIL-CLOSED, with named reasons and non-zero exits:
  2  no_login_configured   config has no active account
  2  account_not_configured active account has no entry
  2  terminal_path_missing  account entry has no terminal_path
  2  terminal_not_found     terminal_path does not exist on disk
  2  terminal_not_attached  mt5.initialize(path=...) failed
  2  wrong_account          terminal is logged in as another account
  2  registry_unreadable    the live registry cannot be read
  2  pairs_provider_empty   the pairs provider returns no class pairs
  2  no_manifest            evaluate/merge/report run before fetch
  3  no_venue_bars          no asset yielded venue bars at all
Venue evidence comes ONLY from the Wednesday terminal. The script
never falls back to cloud bars (Twelve Data) as venue evidence: there
is no cloud import, no --source flag, and no code path that loads
anything but terminal copy_rates.

Scope (user direction 2026-12-08 ~13:06 EET): Wednesday trades the
currently available FOREX pairs. Default scope "forex" therefore
evaluates registry Forex assets offered by the terminal; crypto,
metals, and indices are recorded out of scope, never evaluated, never
recorded as failures. Scope "all" (config) evaluates every derived
asset -- a governance choice, not a default.

Subcommands (all on the device, repo venv python):
  fetch     config check + availability + stamp offset + M1 bars
            -> CSVs + manifest (refuses cleanly with no terminal)
  evaluate  run the lab per asset from the CSVs (primary cost_r=0,
            then the spread-derived sensitivity run when a median SL
            distance is available from the primary observations)
  merge     build retest_wednesday_dec9.json from the per-asset
            results (+ clearance recommendation per strategy)
  report    render clearance-evidence.md from the merged verdicts
            (same shape as the FundedNext clearance-evidence.md)

No phase writes the live registry: the lab runs write only to their
disposable out-<asset>/ dirs, the merge writes only the verdicts file,
the report writes only the evidence bundle, and the canonical
registry is read (for variant_hash_match and universe derivation)
and never opened for writing.

Usage (device, after the terminal is attached + manually logged in):
  C:\\projac\\TraderAIG\\.venv\\Scripts\\python.exe scripts\\run_retest_wednesday_dec9.py fetch --run-dir C:\\Users\\Administrator\\retest-wednesday-dec9
  C:\\projac\\TraderAIG\\.venv\\Scripts\\python.exe scripts\\run_retest_wednesday_dec9.py evaluate --run-dir C:\\Users\\Administrator\\retest-wednesday-dec9
  C:\\projac\\TraderAIG\\.venv\\Scripts\\python.exe scripts\\run_retest_wednesday_dec9.py merge --run-dir C:\\Users\\Administrator\\retest-wednesday-dec9
  C:\\projac\\TraderAIG\\.venv\\Scripts\\python.exe scripts\\run_retest_wednesday_dec9.py report --run-dir C:\\Users\\Administrator\\retest-wednesday-dec9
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
from datetime import datetime, timedelta, timezone
from pathlib import Path

#: The repo root (parent of scripts/) -- for the pairs provider import.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

#: Retest window start, 2026-12-01 00:00 UTC (competition month start).
#: Same window as the FundedNext retest: the window starts 39 minutes
#: before the validation end, an overlap of ~0.45% of a ~8-day window --
#: inside the merge rule's 5%.
WINDOW_START = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
WINDOW_START_EPOCH = int(WINDOW_START.timestamp())
#: End of the validation window, 2026-12-01 00:39 UTC (epoch s).
VALIDATION_END_S = 1796085540
VALIDATION_END_STR = "2026-12-01 00:39"
VALIDATION_RUN = "run_1796077996"
VALIDATION_WINDOW_STR = "2026-11-26 22:11 -> 2026-12-01 00:39"
MIN_BARS = 200  # MIN_SPLIT_BARS in market_spec.py
WARMUP_TRIES = 3
WARMUP_WAIT_S = 30
FIRST_DAY_MIN_BARS = 1200  # a full Monday holds ~1440 M1 bars; fewer
# means the cold history cache has not finished downloading (§3.2 of the
# FundedNext design). The Wednesday terminal is a FRESH copy: its cache
# is cold by construction, so this retry matters more here than there.
FIRST_DAY_WAIT_S = 60
GATE_KEYS = ("sample_size", "positive_ev", "profit_factor", "oos_pass",
             "walkforward", "drawdown", "survivability")
CLEARED_STATUSES = ("active", "revoked")
#: Clean-clear threshold: sensitivity EV must reach +0.05R (FundedNext
#: evidence-bundle §3 rule). Below it, a surviving edge is
#: "clear_with_conditions" (thin margin), never "clear".
CLEAN_CLEAR_SENS_EV = 0.05
#: Default MT5-leg verdict file (best effort; missing -> "not_tested").
DEFAULT_MT5_LEG = Path.home() / "retest_mt5_dec5_merged.json"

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
    """A fetch step failed; the asset is recorded, never invented."""


class RegistryError(RuntimeError):
    """The live registry cannot be read; no universe can be derived."""


class PairsProviderError(RuntimeError):
    """The pairs provider returned no usable class pairs."""


def _refused(code: str, detail: str) -> int:
    print(f"REFUSED: {code}: {detail}", flush=True)
    return EXIT_REFUSED


def _fmt(epoch_s: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime(epoch_s))


def _fmt_range(first_s: float, last_s: float) -> str:
    return f"{_fmt(first_s)} -> {_fmt(last_s)}"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_mt5():
    """Import MetaTrader5 lazily: the module is importable only on
    Windows with a terminal installed, and this script's tests run
    against a fake mt5 module instead."""
    import MetaTrader5 as mt5

    return mt5


# ---------------------------------------------------------------------------
# Config: dynamic account (FundedNext evaluator pattern). The config ships
# with NO account; every consumer refuses until one is filled on the day.
# ---------------------------------------------------------------------------

def default_config_path() -> Path:
    return Path(__file__).resolve().parent / "wednesday_retest_config.json"


def load_config(path: Path | None = None) -> dict:
    """Load and resolve the Wednesday retest config.

    Returns the resolved run identity: account (login), server, broker,
    venue, terminal_path, scope, window_start, run_name, run_dir.
    Raises ConfigError with a named code when the account is not yet
    configured -- before any terminal is touched.
    """
    cfg_path = Path(path) if path is not None else default_config_path()
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError("config_missing",
                          f"config file not found at {cfg_path}")
    except (ValueError, OSError) as exc:
        raise ConfigError("config_unreadable",
                          f"config file at {cfg_path} unreadable: {exc}")
    if not isinstance(cfg, dict):
        raise ConfigError("config_unreadable", "config is not an object")
    login = cfg.get("active_account")
    if not login or not str(login).strip():
        raise ConfigError(
            "no_login_configured",
            "config has no active_account: fill the Wednesday login "
            "from the Hub on the day (active_account + accounts entry)")
    login = str(login).strip()
    accounts = cfg.get("accounts") or {}
    entry = accounts.get(login)
    if not isinstance(entry, dict):
        raise ConfigError(
            "account_not_configured",
            f"active_account {login!r} has no entry in accounts: add "
            "it with terminal_path on the day")
    terminal_path = entry.get("terminal_path")
    if not terminal_path or not str(terminal_path).strip():
        raise ConfigError(
            "terminal_path_missing",
            f"account {login!r} has no terminal_path: fill it on the "
            "day (C:\\projac\\TraderAIG\\mt5-wed<login>\\terminal64.exe)")
    server = str(entry.get("server") or cfg.get("server") or "").strip()
    broker = str(entry.get("broker") or cfg.get("broker") or "").strip()
    venue = str(entry.get("venue") or cfg.get("venue") or "mt5").strip()
    if not server:
        raise ConfigError("server_missing",
                          "no server in the account entry or the config")
    if not broker:
        raise ConfigError("broker_missing",
                          "no broker in the account entry or the config")
    scope = str(cfg.get("scope") or "forex").strip().lower()
    if scope not in ("forex", "all"):
        raise ConfigError("scope_unknown",
                          f"scope {scope!r} is not 'forex' or 'all'")
    window_start = str(cfg.get("window_start") or "2026-12-01 00:00")
    run_name = str(cfg.get("run_name") or "retest_wednesday_dec9")
    run_dir = cfg.get("run_dir")
    return {
        "login": login,
        "server": server,
        "broker": broker,
        "venue": venue,
        "terminal_path": str(terminal_path).strip(),
        "scope": scope,
        "window_start": window_start,
        "run_name": run_name,
        "run_dir": str(run_dir).strip() if run_dir else None,
        "config_path": str(cfg_path),
    }


# ---------------------------------------------------------------------------
# Universe derivation: registry assets ∩ terminal-offered symbols ∩ the
# configured scope class (default forex, from the versioned pairs
# provider). No hardcoded asset list anywhere in this script.
# ---------------------------------------------------------------------------

def load_registry_assets(path) -> set:
    """Assets (lowercase) with entries in the live registry.

    The registry file is a JSON list of entries with strategy_id
    "<asset>:<family>:v<i>". Read-only; an unreadable file refuses
    (no universe can be derived without it).
    """
    try:
        entries = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RegistryError(
            f"registry_unreadable: cannot read {path}: {exc}")
    assets = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        sid = str(entry.get("strategy_id") or "")
        if ":" in sid:
            assets.add(sid.split(":")[0].strip().lower())
    if not assets:
        raise RegistryError(
            f"registry_unreadable: no strategy assets in {path}")
    return assets


def load_registry_stages(path) -> dict:
    """strategy_id -> registry stage (best effort; {} when unreadable)."""
    try:
        entries = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - best effort, as Dec 5
        return {}
    return {str(e.get("strategy_id")): str(e.get("stage") or "")
            for e in entries if isinstance(e, dict)}


def scope_symbols(scope: str, pairs_path=None) -> set:
    """Uppercase symbols of one pairs-provider class.

    Scope "all" means no class filter (empty set = no filter). Any
    other scope reads the class from the versioned pairs provider;
    an empty class refuses -- the provider is fail-closed, and so is
    this script.
    """
    if scope == "all":
        return set()
    try:
        from operations.pairs_provider import pairs_by_class
    except Exception as exc:  # noqa: BLE001 - import must not guess
        raise PairsProviderError(
            f"pairs_provider_unavailable: cannot import the pairs "
            f"provider: {exc}")
    symbols = pairs_by_class(scope, pairs_path)
    if not symbols:
        raise PairsProviderError(
            f"pairs_provider_empty: class {scope!r} has no pairs "
            "(missing or malformed pairs.yaml?)")
    return {str(s).strip().upper() for s in symbols}


def derive_universe(mt5, registry_assets: set, scope: str,
                    pairs_path=None) -> dict:
    """Derive the retest universe from the terminal's offered symbols.

    Returns the universe (sorted lowercase assets) plus the three side
    sets, all uppercase: registry assets the terminal does not offer,
    offered symbols with no registry entries, and registry+offered
    assets excluded by the scope class.
    """
    offered_raw = mt5.symbols_get() or []
    offered = set()
    for item in offered_raw:
        name = getattr(item, "name", item)
        if name:
            offered.add(str(name).strip().upper())
    scope_class = scope_symbols(scope, pairs_path)
    registry_upper = {a.strip().upper() for a in registry_assets}
    in_scope = registry_upper & offered
    excluded = set()
    if scope_class:
        excluded = in_scope - scope_class
        in_scope = in_scope & scope_class
    return {
        "universe": sorted(a.lower() for a in in_scope),
        "offered": sorted(offered),
        "registry_not_offered": sorted(registry_upper - offered),
        "offered_not_in_registry": sorted(offered - registry_upper),
        "excluded_by_scope": sorted(excluded),
        "scope": scope,
    }


# ---------------------------------------------------------------------------
# Terminal attach: path-only, login-checked, read-only by construction.
# ---------------------------------------------------------------------------

def connect(mt5, cfg: dict):
    """Attach to the Wednesday terminal and verify the login.

    Path-only: no login/password/server is ever passed, so the script
    cannot log in as any other account. Aborts (FetchError) unless the
    terminal is logged in as the configured Wednesday account on the
    configured server. The server name is compared whitespace-
    normalised (the FundedNext terminal reports "FundedNext-Server 3"
    with a space; the Wednesday server must match the same way).
    Returns the account info record.
    """
    terminal_path = cfg["terminal_path"]
    if not Path(terminal_path).exists():
        raise FetchError(
            f"terminal_not_found: no terminal at {terminal_path!r} "
            "(copy the terminal and complete the one-time manual "
            "login first -- checklist steps 3-4)")
    if not mt5.initialize(path=terminal_path):
        raise FetchError(
            f"terminal_not_attached: mt5.initialize(path="
            f"{terminal_path!r}) failed: {mt5.last_error()}")
    info = mt5.account_info()
    if info is None:
        raise FetchError("terminal_not_attached: mt5.account_info() "
                         "returned None: no login")
    login = str(getattr(info, "login", ""))
    server = str(getattr(info, "server", ""))
    want_login = cfg["login"]
    want_server = "".join(cfg["server"].split())
    got_server = "".join(server.split())
    if login != want_login or got_server != want_server:
        raise FetchError(
            f"wrong_account: terminal is logged in as {login} on "
            f"{server!r}, not {want_login} on {cfg['server']!r}: "
            "refusing to fetch from the wrong account")
    return info


def check_availability(mt5, symbol: str, warmup_tries: int = WARMUP_TRIES,
                       warmup_wait_s: float = WARMUP_WAIT_S,
                       sleep=time.sleep):
    """Availability probe for one OFFERED symbol (FundedNext §3.2).

    Returns a record: offered, selected, warmup bars, last bar time
    (server-stamped epoch) and close. A symbol the venue does not
    offer returns offered=False WITHOUT selecting or retrying it.
    An offered symbol whose warm-up fails after `warmup_tries`
    raises FetchError (recorded in errors, never silent).
    """
    info = mt5.symbol_info(symbol)
    if info is None:
        return {"symbol": symbol, "offered": False, "selected": False,
                "warmup_bars": 0, "last_bar_time": None,
                "last_bar_close": None}
    if not mt5.symbol_select(symbol, True):
        raise FetchError(f"{symbol}: symbol_select failed: "
                         f"{mt5.last_error()}")
    last_err = None
    for attempt in range(1, warmup_tries + 1):
        rates = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M1, 0, 5)
        if rates is not None and len(rates) > 0:
            last = rates[-1]
            return {"symbol": symbol, "offered": True, "selected": True,
                    "warmup_bars": len(rates),
                    "last_bar_time": int(last["time"]),
                    "last_bar_close": float(last["close"])}
        last_err = mt5.last_error()
        if attempt < warmup_tries:
            sleep(warmup_wait_s)
    raise FetchError(
        f"{symbol}: warm-up copy_rates_from_pos failed after "
        f"{warmup_tries} tries: {last_err}")


def measure_stamp_offset(last_bar_time_s: int, now_utc_s: float) -> int:
    """Measure the server stamp offset from one fresh last bar.

    The forming bar's stamp is the start of the current minute in
    server time; `now_utc_s` floored to the minute is the same instant
    in UTC. The difference is the offset, rounded to the nearest hour
    (MT5 servers use whole-hour offsets; a forming bar up to a minute
    stale would otherwise bias the measure by up to 60s).
    """
    minute_start = (int(now_utc_s) // 60) * 60
    raw = last_bar_time_s - minute_start
    rounded = int(round(raw / 3600.0)) * 3600
    return rounded


def spread_snapshot(mt5, symbol: str, server: str):
    """Live spread + specs for one symbol, from the terminal itself.

    The terminal's symbol_info_tick is the broker's own live quote.
    Used because the fetch runs on the device, where no MCP credential
    is available; the terminal tick is the same venue price.
    """
    tick = mt5.symbol_info_tick(symbol)
    info = mt5.symbol_info(symbol)
    if tick is None or info is None:
        return {"bid": None, "ask": None, "spread": None,
                "volume_min": None, "contract_size": None,
                "at": _utc_now_iso(),
                "source": "mt5 terminal symbol_info_tick "
                          f"({server})"}
    bid = float(tick.bid)
    ask = float(tick.ask)
    return {"bid": bid, "ask": ask, "spread": ask - bid,
            "volume_min": float(getattr(info, "volume_min", 0) or 0),
            "contract_size": float(
                getattr(info, "trade_contract_size", 0) or 0),
            "at": _utc_now_iso(),
            "source": "mt5 terminal symbol_info_tick "
                      f"({server})"}


# ---------------------------------------------------------------------------
# Day-by-day fetch (FundedNext §3.4): copy_rates_range per UTC day, stamps
# corrected by the measured offset, deduplicated by UTC time.
# ---------------------------------------------------------------------------

def fetch_asset_mt5(mt5, symbol: str, from_utc: datetime,
                    to_utc: datetime, offset_s: int,
                    first_day_min_bars: int = FIRST_DAY_MIN_BARS,
                    first_day_wait_s: float = FIRST_DAY_WAIT_S,
                    sleep=time.sleep):
    """Fetch one asset's M1 bars from `from_utc` to `to_utc`.

    Each UTC day is one copy_rates_range call (datetimes passed in
    server time = UTC + offset). Returned stamps are server-stamped;
    the offset is subtracted before any bar is kept. Weekend days
    legitimately return zero bars. The first day is retried (up to 3
    tries, 60s waits) while it returns fewer than `first_day_min_bars`
    bars, because a cold history cache serves partial history first.
    Returns a dict with the bars (ascending UTC, deduplicated by
    timestamp), the day count, and the first/last UTC timestamps.
    """
    from_s = int(from_utc.timestamp())
    to_s = int(to_utc.timestamp())
    bars = {}
    days = 0
    day = from_utc.date()
    first = True
    while True:
        day_start = datetime(day.year, day.month, day.day,
                             tzinfo=timezone.utc)
        if day_start >= to_utc:
            break
        day_end = min(day_start + timedelta(days=1), to_utc)
        srv_from = (day_start + timedelta(seconds=offset_s)
                    ).replace(tzinfo=None)
        srv_to = (day_end + timedelta(seconds=offset_s)
                  ).replace(tzinfo=None)
        got = None
        tries = 3 if first else 1
        for attempt in range(1, tries + 1):
            rates = mt5.copy_rates_range(symbol, mt5.TIMEFRAME_M1,
                                         srv_from, srv_to)
            got = rates if rates is not None else []
            if not first or len(got) >= first_day_min_bars:
                break
            if attempt < tries:
                sleep(first_day_wait_s)
        days += 1
        first = False
        for row in got:
            utc_time = int(row["time"]) - offset_s
            if utc_time < from_s or utc_time > to_s:
                continue
            bars[utc_time] = row
        day += timedelta(days=1)
    ordered = [bars[ts] for ts in sorted(bars)]
    return {
        "symbol": symbol,
        "bars": ordered,
        "days": days,
        "first_ts": int(ordered[0]["time"]) - offset_s if ordered else None,
        "last_ts": int(ordered[-1]["time"]) - offset_s if ordered else None,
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


def _bar_field(row, name, default=0):
    """Read one bar field from a dict (tests) or a numpy.void record
    (real MT5 bars, which have no .get)."""
    if isinstance(row, dict):
        value = row.get(name, default)
        return value if value is not None else default
    try:
        value = row[name]
    except (KeyError, IndexError, ValueError):
        return default
    return value if value is not None else default


def write_csv(symbol, bars, path, offset_s: int):
    """Write MT5 bars as the CSV the lab's --source csv consumes.

    Mapping (FundedNext §3.4): server-stamped `time` minus the measured
    offset -> UTC seconds; tick_volume as-is; volume = real_volume
    or 0 (no traded volume exists on these CFD/forex bars).
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["timestamp", "open", "high", "low", "close",
                    "volume", "tick_volume"])
        for row in bars:
            w.writerow([int(row["time"]) - offset_s,
                        float(row["open"]), float(row["high"]),
                        float(row["low"]), float(row["close"]),
                        float(_bar_field(row, "real_volume", 0) or 0),
                        float(_bar_field(row, "tick_volume", 0) or 0)])
    return path


# ---------------------------------------------------------------------------
# Lab invocation (device): --source csv --generation-guard, nothing else.
# The generation guard is mandatory here: without it the run folds the
# live MT5 ledger into the output registry, which would contaminate
# Wednesday evidence with December executions (FundedNext §4.1).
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


def oos_trade_count(obs_path, oos_ev):
    """Number of OOS trades in an observations jsonl, verified.

    Counts lines with a truthy `oos_split` and sums their R; the count
    is returned ONLY when the sum matches `oos_ev` (the verdict file
    records oos_ev but not the OOS trade count -- FundedNext evidence
    §2.2). A mismatch, a missing file, or a missing oos_ev returns
    None ("not documented"), never a guessed count.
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
                if not d.get("oos_split"):
                    continue
                r = d.get("r")
                if not isinstance(r, (int, float)):
                    return None
                count += 1
                total += float(r)
    except OSError:
        return None
    if count == 0:
        return None
    if abs(total - float(oos_ev)) > 0.001:
        return None
    return count


def load_canonical_hashes(path):
    """Read-only read of the live registry for variant_hash_match.

    The file is opened read-only and never written; an unreadable
    registry degrades to match=None for every strategy (best effort,
    as in the Dec 5 script). NOTE: this is the hash-match read only.
    Universe derivation uses load_registry_assets instead and refuses
    on an unreadable registry -- the two reads have different failure
    contracts by design.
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
            "reason": ("core gates pass on Wednesday venue bars"
                       if core_ok(rep) else
                       "core gates fail on Wednesday venue bars"),
            "sensitivity": None,
            "recommendation": None,
            "recommendation_reason": None,
            "mt5_leg": "not_tested",
        }
    return results


def attach_sensitivity(results, sens_reports, cost_r):
    """Attach the cost_r sensitivity outcome to the primary verdicts.

    Clearance for auto execution needs the core gates (EV>0, PF>1) in
    BOTH runs (FundedNext §10 fork A). The primary `passed` field is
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


def load_mt5_leg(path):
    """strategy_id -> "pass"/"fail" from the MT5-leg merged verdicts.

    Best effort: a missing or unreadable file means every strategy is
    "not_tested" (recorded, never assumed). The MT5 leg is the
    ForTraders MT5 retest (retest_mt5_dec5_merged.json).
    """
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - best effort
        return {}
    out = {}
    for sid, row in (data.get("results") or {}).items():
        if isinstance(row, dict):
            out[str(sid)] = ("pass" if row.get("passed") else "fail")
    return out


def recommend(row):
    """Clearance recommendation for one verdict row.

    The rule is the FundedNext evidence-bundle §3 rule, applied
    mechanically (governance still decides; this is a proposal):
      "clear"                  passed, sensitivity core holds, and
                               sensitivity EV >= +0.05R, with no
                               opposing MT5-leg verdict;
      "clear_with_conditions"  passed and sensitivity core holds, but
                               the sensitivity margin is thin
                               (< +0.05R) or the MT5 leg opposes;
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
    if row.get("mt5_leg") == "fail":
        return ("clear_with_conditions",
                "MT5 leg opposes (failed on ForTraders MT5 bars)")
    if float(sens_ev) >= CLEAN_CLEAR_SENS_EV:
        return ("clear",
                "sensitivity EV >= +0.05R and no opposing MT5-leg "
                "verdict")
    return ("clear_with_conditions",
            "thin sensitivity margin (sensitivity EV < +0.05R)")


# ---------------------------------------------------------------------------
# Cleared-for-auto-execution file (FundedNext §6.4/§7.2 shape): a governance
# record outside the registry. The file starts as an empty DRAFT (account
# null, draft true) and stays empty until the first clearance decision;
# an empty file means "no auto execution". Adoption is the user's tap.
# ---------------------------------------------------------------------------

def validate_cleared(data, account, venue, broker, server):
    """Validate a cleared_strategies.json document; returns problems.

    A draft (draft true, cleared [], account null) is valid: it is the
    pre-adoption state. Anything else must name the configured account,
    venue, broker, and server.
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
    if data.get("account") != account:
        problems.append(
            f"account is {data.get('account')!r}, expected {account!r}")
    if data.get("venue") != venue:
        problems.append(
            f"venue is {data.get('venue')!r}, expected {venue!r}")
    if data.get("broker") != broker:
        problems.append(
            f"broker is {data.get('broker')!r}, expected {broker!r}")
    if data.get("server") != server:
        problems.append(
            f"server is {data.get('server')!r}, expected {server!r}")
    cleared = data.get("cleared")
    if not isinstance(cleared, list):
        problems.append("'cleared' is not a list")
        return problems
    for i, entry in enumerate(cleared):
        for key in ("strategy_id", "asset", "family", "venue", "broker",
                    "server", "status", "cleared_at", "cleared_by",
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
        if entry.get("server") != server:
            problems.append(f"cleared[{i}] server is not {server!r}")
    return problems


def load_cleared(path, account, venue, broker, server):
    """Load a cleared_strategies.json file; a missing file means the
    empty draft."""
    path = Path(path)
    if not path.exists():
        return empty_cleared(account, venue, broker, server)
    data = json.loads(path.read_text(encoding="utf-8"))
    problems = validate_cleared(data, account, venue, broker, server)
    if problems:
        raise ValueError(f"cleared file {path} is invalid: {problems}")
    return data


def empty_cleared(account, venue, broker, server):
    """The cleared file as it starts: an empty DRAFT.

    The draft carries account None (filled at adoption) and draft True;
    the engine reads the emptiness as "no auto execution".
    """
    return {"account": account, "venue": venue, "broker": broker,
            "server": server, "draft": True,
            "updated_at": _utc_now_iso(), "cleared": []}


# ---------------------------------------------------------------------------
# Phases
# ---------------------------------------------------------------------------

def _default_run_dir(cfg):
    if cfg and cfg.get("run_dir"):
        return Path(cfg["run_dir"])
    return Path.home() / "retest-wednesday-dec9"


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
    """Config check + universe derivation + stamp offset + M1 bars.

    Refuses cleanly (exit 2) with a named reason when the config has
    no account, the terminal file is missing, or the attach fails;
    exit 3 with no_venue_bars when no asset yields venue bars.
    """
    cfg = _resolve_config(args)
    if cfg is None:
        return EXIT_REFUSED
    run_dir = Path(args.run_dir) if args.run_dir else _default_run_dir(cfg)
    run_dir.mkdir(parents=True, exist_ok=True)
    now_utc = datetime.now(timezone.utc)
    window_start = datetime.strptime(
        cfg["window_start"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
    print(f"account: {cfg['login']} on {cfg['server']} "
          f"({cfg['broker']}, venue {cfg['venue']})")
    print(f"scope: {cfg['scope']}")
    print(f"validation end: {VALIDATION_END_STR} UTC")
    print(f"window start: {window_start.strftime('%Y-%m-%d %H:%M')} UTC")
    mt5 = _load_mt5()
    try:
        info = connect(mt5, cfg)
        print(f"terminal confirmed: login {info.login} on "
              f"{info.server}, balance {info.balance}, "
              f"equity {info.equity}")
    except FetchError as exc:
        print(f"REFUSED: {exc}", flush=True)
        return EXIT_REFUSED
    try:
        return _fetch_connected(mt5, cfg, args, run_dir, now_utc,
                                window_start)
    finally:
        mt5.shutdown()


def _fetch_connected(mt5, cfg, args, run_dir, now_utc, window_start):
    try:
        registry_assets = load_registry_assets(args.canonical_registry)
    except RegistryError as exc:
        print(f"REFUSED: {exc}", flush=True)
        return EXIT_REFUSED
    try:
        universe_info = derive_universe(mt5, registry_assets,
                                         cfg["scope"], args.pairs_file)
    except PairsProviderError as exc:
        print(f"REFUSED: {exc}", flush=True)
        return EXIT_REFUSED
    universe = universe_info["universe"]
    print(f"universe derived: {len(universe)} assets "
          f"({', '.join(a.upper() for a in universe) or 'none'})")
    print(f"registry assets not offered: "
          f"{universe_info['registry_not_offered']}")
    print(f"offered symbols with no registry entries: "
          f"{len(universe_info['offered_not_in_registry'])}")
    print(f"excluded by scope {cfg['scope']!r}: "
          f"{universe_info['excluded_by_scope']}")
    if not universe:
        print("REFUSED: no_venue_bars: the derived universe is empty "
              "(no registry asset is offered on this terminal under "
              f"scope {cfg['scope']!r})", flush=True)
        return EXIT_NO_BARS
    try:
        assets = _eligible_assets(args, universe)
    except ValueError as exc:
        print(f"REFUSED: unknown_asset: {exc}", flush=True)
        return EXIT_REFUSED
    manifest_assets = {}
    errors = {}
    out_of_scope = {}
    for asset in universe_info["excluded_by_scope"]:
        out_of_scope[asset] = (
            f"registry asset offered on this terminal but outside "
            f"scope {cfg['scope']!r}; never selected, never retried, "
            "never recorded as a failure")
    for symbol in universe_info["offered_not_in_registry"]:
        out_of_scope[symbol] = ("offered on this terminal but no "
                                 "registry entries; no lab strategies "
                                 "to evaluate")
    for asset in assets:
        symbol = asset.upper()
        try:
            avail = check_availability(mt5, symbol)
        except FetchError as exc:
            errors[symbol] = f"availability failed: {exc}"
            print(f"{symbol}: AVAILABILITY FAILED ({exc}); continuing",
                  flush=True)
            continue
        if not avail["offered"]:
            errors[symbol] = ("not offered on this account; "
                              "skipped loudly")
            print(f"{symbol}: {errors[symbol]}", flush=True)
            continue
        offset = measure_stamp_offset(avail["last_bar_time"],
                                      time.time())
        print(f"{symbol}: offered, warm-up {avail['warmup_bars']} bars, "
              f"last bar {_fmt(avail['last_bar_time'])} "
              f"(server stamp), stamp offset {offset}s", flush=True)
        if args.dry_run:
            continue
        try:
            fetched = fetch_asset_mt5(mt5, symbol, window_start, now_utc,
                                      offset)
        except Exception as exc:  # noqa: BLE001 - per-asset failure
            errors[symbol] = f"fetch failed: {exc}"
            print(f"{symbol}: FETCH FAILED ({exc}); continuing", flush=True)
            continue
        bars = fetched["bars"]
        problems = verify_bars(
            [{"time": b["time"] - offset} for b in bars],
            int(window_start.timestamp()), int(now_utc.timestamp()),
            time.time())
        if problems:
            errors[symbol] = f"bar verification failed: {problems[:3]}"
            print(f"{symbol}: {errors[symbol]}", flush=True)
            continue
        if len(bars) < MIN_BARS:
            errors[symbol] = (f"only {len(bars)} bars fetched "
                              f"(minimum {MIN_BARS}); skipped loudly")
            print(f"{symbol}: {errors[symbol]}", flush=True)
            continue
        snap = spread_snapshot(mt5, symbol, cfg["server"])
        write_csv(asset, bars, run_dir / f"{asset}_m1.csv", offset)
        first, last = fetched["first_ts"], fetched["last_ts"]
        span_min = (last - first) / 60.0
        manifest_assets[symbol] = {
            "fetched": len(bars),
            "fetched_range_utc": _fmt_range(first, last),
            "reached_window_start":
                first <= int(window_start.timestamp()) + 60,
            "first_bar_utc": _fmt(first),
            "days": fetched["days"],
            "stamp_offset_seconds": offset,
            "stamp_offset_raw": (avail["last_bar_time"]
                                 - (int(time.time()) // 60) * 60),
            "gap_minutes": round(span_min - len(bars), 1),
            "spread_snapshot": snap,
            "spread": snap.get("spread"),
            "volume_min": snap.get("volume_min"),
            "contract_size": snap.get("contract_size"),
        }
        print(f"{symbol}: {len(bars)} bars "
              f"{_fmt_range(first, last)} "
              f"({fetched['days']} day-slices, offset {offset}s, "
              f"spread {snap.get('spread')})", flush=True)

    if args.dry_run:
        return EXIT_OK
    if not manifest_assets:
        print("REFUSED: no_venue_bars: no asset yielded venue bars "
              f"(errors: {errors})", flush=True)
        return EXIT_NO_BARS
    manifest = {
        "run": cfg["run_name"],
        "fetched_at": _utc_now_iso(),
        "account": cfg["login"],
        "venue": cfg["venue"],
        "broker": cfg["broker"],
        "server": cfg["server"],
        "terminal": cfg["terminal_path"],
        "scope": cfg["scope"],
        "source": "Wednesday venue bars (MT5 terminal "
                  f"{cfg['terminal_path']}, path-only attach, read-only)",
        "window_start_utc": window_start.strftime("%Y-%m-%d %H:%M"),
        "validation_end_utc": VALIDATION_END_STR,
        "validation_end_s": VALIDATION_END_S,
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
    """Compose retest_wednesday_dec9.json from the per-asset results."""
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
    mt5_leg = load_mt5_leg(args.mt5_leg)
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
            row["mt5_leg"] = mt5_leg.get(sid, "not_tested")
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
            "server": manifest.get("server"),
            "account": manifest.get("account"),
            "terminal": manifest.get("terminal"),
            "interval": "M1",
            "stamp_offset_seconds": info.get("stamp_offset_seconds"),
            "gap_minutes": info.get("gap_minutes"),
            "cost_r": 0.0,
            "spread_snapshot": info.get("spread_snapshot"),
            "volume_min": info.get("volume_min"),
            "contract_size": info.get("contract_size"),
            "sensitivity": sens,
        }

    run_name = manifest.get("run", "retest_wednesday_dec9")
    raw = {
        "run": run_name,
        "at": _utc_now_iso(),
        "source": manifest.get("source"),
        "venue": manifest.get("venue"),
        "broker": manifest.get("broker"),
        "server": manifest.get("server"),
        "account": manifest.get("account"),
        "terminal": manifest.get("terminal"),
        "scope": manifest.get("scope"),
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
        "server": manifest.get("server"),
        "account": manifest.get("account"),
        "terminal": manifest.get("terminal"),
        "scope": manifest.get("scope"),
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
# clearance-evidence.md shape. What changes from the FundedNext version:
# the venue is the Wednesday terminal; the recommendation table carries
# the AUTO-execution consequence (a clear means the ENGINE may execute
# on the Wednesday account); the register is empty until the user's
# adoption tap; the cleared file DRAFT is referenced, not written here.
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
    lines = []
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
        count = oos_trade_count(obs_path, r.get("oos_ev"))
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
                         f"{win['overlap_fraction']:.3f})")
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
        lines = []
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

    run = merged.get("run", "retest_wednesday_dec9")
    src = merged.get("source", "Wednesday venue bars")
    doc = f"""# Clearance evidence — Wednesday Clash, {merged.get('account') or 'account TBD'}

Venue: {merged.get('venue') or 'mt5'} / {merged.get('broker') or 'ForTraders'} / {merged.get('server') or 'FTTrading-Server'} / account {merged.get('account') or 'TBD'}.
Terminal: `{merged.get('terminal') or 'mt5-wed<login>'}` (path-only attach, read-only fetch).
Run: {run} (merged {merged.get('at') or 'n/a'}). Source: {src}.
Scope: {merged.get('scope') or 'forex'} — the Wednesday direction is Forex only; crypto, metals and indices are out of scope.
Validation run: {merged.get('validation_run') or VALIDATION_RUN} (end {merged.get('validation_run_end_utc') or VALIDATION_END_STR} UTC).

**Consequence of a clear:** the user chose AUTO execution for Wednesday (2026-12-08 ~13:28 EET, against the manual recommendation). A "clear" here means the ENGINE may execute the strategy on the Wednesday account — not an evaluator recommendation. Nothing in this bundle trades, grants consent, or arms anything: clearance, the profile update to auto, live consent, the Algo toggle, and the third-worker capacity decision are all separate user taps.

## 1. What was retested

{section_asset_table()}

## 2. The seven gates

Same seven gates as the Dec 3/5 MT5 leg, the Match-Trader leg and the FundedNext leg: sample_size ≥ 20 trades; positive EV > 0.0R; profit factor > 1.0; OOS pass ≥ 8 trades and EV > 0; walk-forward ≥ 2 folds with winners > half; drawdown ≤ the governed cap (12.0R); Monte Carlo survivability ≥ 0.6. `passed` requires all seven, with oos_ev present. The lab invocation is identical in every leg (`--source csv --csv-path <csv> --assets <asset> --output-dir out-<asset> --generation-guard --quiet [--cost-r X]`).

{section_gate_rows()}

## 3. Sensitivity (cost_r = spread / median SL distance)

The primary run is cost_r=0. The sensitivity run re-evaluates with cost_r = spread / median SL distance, where the spread is the Wednesday terminal's live spread (symbol_info_tick) and the median SL distance is the median of the `sl_dist` values in the primary observations. Clearance needs the core gates (EV>0, PF>1) in BOTH runs. A clean clear also needs sensitivity EV ≥ +0.05R; below that, a surviving edge is "clear_with_conditions" (thin margin), never "clear".

{_sensitivity_rows(merged, stage_map)}

## 4. Recommendation

**Clear: {len(cleared)}** — {", ".join(sorted(r.get('strategy_id') for r in cleared)) if cleared else "none"}.
**Clear with conditions: {len(conditioned)}** — {", ".join(sorted(r.get('strategy_id') for r in conditioned)) if conditioned else "none"}.
**Reject: {len(rejected)}**.

{_report_recommendation_table(merged)}

### The register (proposal)

{section_registrations()}

### The cleared file (draft)

The cleared file is a governance record outside the registry, per-venue, never merged across venues. The draft at `files/wednesday-day-of-checklist/cleared_strategies.json` is EMPTY (`draft: true`, `account: null`) until the user's adoption tap: an empty file means "no auto execution". Adoption fills the account and the cleared entries; only the user's tap writes it.

## 5. Failures

{section_failure_reasons()}

## 6. OOS trade counts (verified)

| Strategy | OOS trades | OOS EV |
|---|---|---|
{_oos_table(merged, run_dir, stage_map)}

## 7. Hashes and file layout

- Verdict file: `{run}.json` (sha256 `{_file_sha(Path(run_dir) / f'{run}.json') if (Path(run_dir) / f'{run}.json').exists() else 'n/a'}` — computed at report time from the merged file in the run dir).
- Per-asset raw verdicts: `out-<asset>/results.json` in the run dir.
- The canonical registry is read-only for variant_hash_match; it is never written by this retest.

## 8. What this evidence does NOT say

- It does not prove the Wednesday engine will behave the same as the lab replay (the step-6 finding: lab replay vs live engine disagree on ICT trigger frequency — lab gives v3 1 venue trade over 31 days, yet live December traded 122 trips on M1 cloud bars Dec 3–7). Resolve before any cutover decision.
- It does not cover any asset the terminal did not offer, any asset outside scope, or any strategy outside the registry.
- It does not grant consent, arm the engine, or authorise a trade. Auto execution still needs the Wednesday profile update to auto + the cleared file, live consent, the Algo toggle, and the third-worker capacity decision — all user taps.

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
        prog="run_retest_wednesday_dec9.py",
        description="Wednesday venue retest (ForTraders FTTrading-Server)")
    p.add_argument("--config",
                   default=str(default_config_path()),
                   help="path to wednesday_retest_config.json")
    p.add_argument("--run-dir",
                   help="run dir (default: from the config, else "
                        "~/retest-wednesday-dec9)")
    p.add_argument("--canonical-registry",
                   default=r"C:\projac\TraderAIG\research\strategy_lab"
                           r"\data\registry.json",
                   help="path to the live registry.json (read-only)")
    p.add_argument("--pairs-file",
                   default=None,
                   help="path to operations/pairs.yaml (default: the "
                        "repo's operations/pairs.yaml)")
    p.add_argument("--venv-py",
                   default=r"C:\projac\TraderAIG\.venv\Scripts\python.exe",
                   help="repo venv python (device)")
    sub = p.add_subparsers(dest="command", required=True)

    f = sub.add_parser("fetch", help="fetch M1 venue bars from the "
                                     "Wednesday terminal")
    f.add_argument("--run-dir", default=argparse.SUPPRESS,
                   help="run dir (also accepted before the subcommand)")
    f.add_argument("--assets",
                   help="comma-separated lowercase assets to fetch "
                        "(default: the derived universe)")
    f.add_argument("--dry-run", action="store_true",
                   help="config check + availability + stamp offset "
                        "only; fetch no bars")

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
    m.add_argument("--mt5-leg",
                   default=str(DEFAULT_MT5_LEG),
                   help="MT5-leg merged verdicts file "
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
