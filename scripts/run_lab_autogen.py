"""Automated strategy-lab generation loop (lab-auto-generation bundle).

Runs one generation cycle over the loop's asset set (crypto + Forex from
``operations/pairs.yaml`` v2, plus XAUUSD by bundle recommendation):
per asset, a feed-health pre-flight (worker ``/candles``) -> CSV -> the
lab run (``--source csv --generation-guard``) -> archived results ->
one run-log line.

The loop writes research/candidate registry entries only. It never
promotes past CANDIDATE, never touches a governed entry (validated /
paper / production / quarantined), never touches live trading, engines,
risk policy, the allow-list, or live consent, and never uses the
rejected ML ranker (OOS AUC 0.3444). Learning proposes; governance
alone decides.

Bar source: the December workers' MT5 terminals via HTTP ``/candles``
(the retest precedent). Never ``--source mt5`` (a standalone process
cannot init MT5 while the backend holds the terminal lock), never
Twelve Data (the lab path has no future-bar guard), never synthetic
(no invented bars). Zero Twelve Data credits per cycle.

Usage (on the device, as Administrator):
    python.exe scripts/run_lab_autogen.py --data-dir <live data dir>
    python.exe scripts/run_lab_autogen.py --dry-run [--assets btcusd,ethusd]

``--dry-run`` runs the full cycle against a fresh temp data dir seeded
with a synthetic registry, so it can never touch the live registry.

Exit codes: 0 = cycle completed, at least one asset evaluated;
2 = every asset skipped (systemic feed failure, loud); 1 = loop error
(lock held, bad data dir, crash).
"""

from __future__ import annotations

import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# The loop's asset set, in lab order (metal -> crypto -> forex), from
# operations/pairs.yaml v3: the 21 crypto+Forex pairs the user authorized
# plus XAUUSD (bundle recommendation: existing lab coverage, best Dec-4
# retest passes). Indices are NOT in the set: not asked, and they classify
# as instrument_type "unknown", so they could never leave research.
# USDCNH was removed 2026-12-07: the venue terminals do not offer
# the symbol (adapter: "this terminal does not offer the symbol"),
# so the feed can never produce its bars; it skipped every cycle.
LOOP_ASSETS: Tuple[str, ...] = (
    "xauusd",
    "btcusd", "ethusd", "xrpusd", "solusd", "bnbusd",
    "eurusd", "gbpusd", "usdjpy", "usdcad", "audusd", "nzdusd",
    "usdchf", "usdsek", "eurgbp", "eurjpy", "gbpjpy", "audjpy",
    "cadjpy", "chfjpy", "euraud", "gbpaud",
)

# CEX leg (lab-universe expansion §15): OKX public klines for the
# USDT pairs that will trade on OKX accounts. MT5 terminals never
# see these symbols, so this is a SEPARATE set from LOOP_ASSETS,
# not an extension of it. The lab pages history-candles per asset;
# no keys are needed (public endpoint). Instrument ids are the
# exchange's — the lab never invents them; a new CEX asset is a new
# row in contracts.CEX_ASSET_TO_INST plus a new universe entry, not
# a string transform. The table lives in contracts so the registry
# bind (joint م8) and the autogen read the same vocabulary.
from research.strategy_lab.contracts import CEX_ASSET_TO_INST as CEX_ASSETS
from research.strategy_lab.cost_model import (
    CEX_TIMEFRAMES, MT5_TIMEFRAMES)

# The default cycle set: BOTH legs. The scheduled wrapper passes
# no --assets, so the default is what actually runs -- while the
# CEX leg was opt-in only it never ran (2026-12-13 cycle: MT5
# leg only, zero CEX entries, no error). An explicit --assets
# still selects exactly the named subset, and --venue alone
# selects that leg. 22 MT5 + btcusdt/ethusdt = 24 assets.
DEFAULT_ASSETS: Tuple[str, ...] = LOOP_ASSETS + tuple(CEX_ASSETS)

CRYPTO_ASSETS = frozenset(
    ("btcusd", "ethusd", "xrpusd", "solusd", "bnbusd"))

BAR_COUNT = 3000
# MT5 bar stamps run +60 min vs true UTC (verified Dec 1); all recency
# math below is on the stamped clock, exactly like the retest scripts.
STAMP_OFFSET = 3600
FUTURE_TOLERANCE_S = 300
# Crypto trades 24/7: a last bar older than 2h means the feed is dead.
CRYPTO_MAX_AGE_S = 2 * 3600
# Forex/metal close on weekends: 7 days covers a full weekend + holidays
# while still refusing genuinely dead feeds (EURUSD last bar Aug 2024,
# USDCAD bars stopped Dec 3 ~13:00 UTC).
FOREX_MAX_AGE_S = 7 * 86400
WORKER_PORTS: Tuple[int, ...] = (8101, 8100)
FETCH_TIMEOUT_S = 60
#: A worker whose candle cache is still warming answers 503
#: ``warming: true`` instead of a live MT5 fetch (2026-12-06
#: thread-starvation fix). One retry after a short delay lets the
#: background refresh land, so the first cycle after a deploy still
#: evaluates instead of skipping every asset once. The delay is
#: capped here: a worker that stays warming is a feed failure, not
#: a reason to wait out the cycle.
WARMING_RETRY_DELAY_S = 10.0
LAB_TIMEOUT_S = 600
ARCHIVE_KEEP_CYCLES = 8
REGISTRY_WARN_ENTRIES = 800
# Structural bound: the grid is 40 variants/asset-frame on MT5
# and 35 on CEX (fee-aware target floor drops the sub-1.5R spec
# per family, wider-stop design 1.4), so (22 MT5 + 2 CEX) assets
# x 2 frames (M15/H1, both legs since the 2026-12-14 lab-live
# ICT alignment) can hold at most 1920
# distinct tagged strategy_ids, plus the frozen legacy entries.
# The loop warns at 800 and never deletes a registry entry;
# retention past the bound is a governance call.
REGISTRY_BOUND_ENTRIES = 1920

DEFAULT_VENV_PYTHON = Path(
    r"C:\projac\TraderAIG\.venv\Scripts\python.exe")


def stamped_now(now: Optional[float] = None) -> float:
    """Wall clock on the MT5 bar-stamp clock (UTC + 60 min)."""
    return (time.time() if now is None else now) + STAMP_OFFSET


def check_bar_window(candles: List[Dict], asset: str,
                     expected_count: int,
                     now: Optional[float] = None,
                     clock_offset_s: int = STAMP_OFFSET) -> Dict:
    """Fail-closed feed-health gate for one asset's bar window.

    Requires the exact bar count, strictly increasing bar times, no bar
    from the future (beyond the 300 s tolerance), and a last bar no older
    than the market's closure window (2h crypto, 7d Forex/metal). Returns
    ``{"count", "first", "last", "age_s"}``. ``clock_offset_s`` is
    the bar-stamp offset vs true UTC: MT5 bars run +3600 s
    (STAMP_OFFSET, the default); OKX bars are true UTC, so the CEX
    leg passes 0. Raises ``ValueError`` with the reason on any
    failure -- the caller skips the asset loudly.
    """
    if len(candles) != expected_count:
        raise ValueError(
            "%s: worker returned %d bars, expected %d"
            % (asset.upper(), len(candles), expected_count))
    times = []
    for bar in candles:
        try:
            times.append(float(bar["time"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(
                "%s: bar without a numeric time: %r" % (asset.upper(), bar)
            ) from exc
    if any(b <= a for a, b in zip(times, times[1:])):
        raise ValueError("%s: bar times are not strictly increasing"
                         % asset.upper())
    ref = (time.time() if now is None else now) + clock_offset_s
    last = times[-1]
    if last > ref + FUTURE_TOLERANCE_S:
        raise ValueError(
            "%s: newest bar %.0f is %.0fs ahead of the stamped clock"
            % (asset.upper(), last, last - ref))
    max_age = (CRYPTO_MAX_AGE_S if asset.lower() in CRYPTO_ASSETS
               or asset.lower() in CEX_ASSETS
               else FOREX_MAX_AGE_S)
    age = ref - last
    if age > max_age:
        raise ValueError(
            "%s: last bar is %.0fs old (max %.0fs) -- feed is stale"
            % (asset.upper(), age, max_age))
    return {"count": len(candles), "first": times[0], "last": last,
            "age_s": round(age, 1)}


def _http_get_json(url: str, timeout: int) -> Dict:
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _warming_retry_after(exc: urllib.error.HTTPError) -> Optional[float]:
    """Delay before retrying a warming 503, or None when it is not one."""
    try:
        payload = json.loads(exc.read().decode("utf-8"))
    except Exception:  # noqa: BLE001 - not a warming body
        return None
    if not isinstance(payload, dict) or payload.get("warming") is not True:
        return None
    try:
        delay = float(payload.get("retry_after_s")
                      or WARMING_RETRY_DELAY_S)
    except (TypeError, ValueError):
        delay = WARMING_RETRY_DELAY_S
    return min(max(delay, 0.0), WARMING_RETRY_DELAY_S)


def fetch_worker_candles(symbol: str, count: int,
                         ports: Sequence[int] = WORKER_PORTS,
                         timeout: int = FETCH_TIMEOUT_S,
                         timeframe: str = "M15") -> List[Dict]:
    """Fetch generation-frame bars for one symbol from a December worker.

    Generation frames are M15/H1 (lab-live ICT alignment: no MT5
    frame below M15 is generated); callers pass MT5_TIMEFRAMES.

    Tries the worker ports in order (:8101, then :8100). Any failure --
    unreachable, bad payload, short count -- tries the next port; all
    ports failing raises ``RuntimeError``. Never invents bars. A
    warming 503 is retried once per port after a short delay, so a
    cold cache costs seconds, not a cycle.
    """
    last_error: Optional[Exception] = None
    for port in ports:
        url = ("http://127.0.0.1:%d/candles?symbol=%s&timeframe=%s&count=%d"
               % (port, symbol, timeframe, count))
        for attempt in (1, 2):
            try:
                data = _http_get_json(url, timeout)
                candles = data["candles"]
            except urllib.error.HTTPError as exc:
                delay = (_warming_retry_after(exc) if attempt == 1
                         else None)
                if delay is not None:
                    time.sleep(delay)
                    continue
                last_error = exc
                break
            except (urllib.error.URLError, TimeoutError, ValueError,
                    KeyError, json.JSONDecodeError) as exc:
                last_error = exc
                break
            if len(candles) != count:
                last_error = RuntimeError(
                    "%s: worker :%d returned %d bars, expected %d"
                    % (symbol, port, len(candles), count))
                break
            return candles
    raise RuntimeError(
        "%s: worker /candles failed on all ports %s: %s"
        % (symbol, list(ports), last_error))

OKX_PAGE_SIZE = 300
OKX_PAGE_PACING_S = 0.15


def fetch_okx_candles(symbol: str, count: int,
                      timeframe: str = "M15") -> List[Dict]:
    """Fetch bars for one CEX asset from OKX public history-candles.

    Generation frames are M15/H1 (wider-stop design: no CEX frame
    below M15 is generated); the venue maps the label to its bar
    interval and refuses nothing here -- an unknown label falls
    back inside the venue, so callers pass CEX_TIMEFRAMES only.

    ``symbol`` is the lab asset (``btcusdt``); the OKX instrument id
    comes from CEX_ASSETS. Pages ``after`` = the oldest timestamp
    seen so far -- OKX's ``after`` walks BACKWARD in time -- until
    ``count`` bars are collected, with 150 ms between pages. The
    venue returns newest first per page; the result is de-duplicated
    by timestamp and sorted oldest first, in the worker-dict shape
    the lab expects (``time`` in seconds, OHLCV + tick_volume).
    Raises ``RuntimeError`` on a short window or a non-``"0"`` API
    code -- the caller skips the asset loudly. No keys: the endpoint
    is public.
    """
    from execution.cex.venues import OKXVenue

    asset = str(symbol).strip().lower()
    inst_id = CEX_ASSETS.get(asset)
    if inst_id is None:
        raise RuntimeError(
            "%s: not a CEX asset (no OKX instrument id)" % asset.upper())
    want = int(count)
    if want <= 0:
        raise RuntimeError("%s: bad bar count %d" % (asset.upper(), want))
    venue = OKXVenue(mode=OKXVenue.TESTNET)
    bars: List[Dict] = []
    seen = set()
    before_ms: Optional[int] = None
    while len(bars) < want:
        page = venue.fetch_history_candles(
            inst_id, timeframe, OKX_PAGE_SIZE, before_ms=before_ms)
        if not page:
            break
        for bar in page:
            # _mk_candles returns Candle objects; normalize to the
            # worker-dict shape the lab (and write_bars_csv) expects.
            row = {"time": float(bar.time), "open": float(bar.open),
                   "high": float(bar.high), "low": float(bar.low),
                   "close": float(bar.close),
                   "volume": float(bar.volume),
                   "tick_volume": float(bar.tick_volume)}
            ts = row["time"]
            if ts in seen:
                continue
            seen.add(ts)
            bars.append(row)
        before_ms = int(min(float(bar.time) for bar in page) * 1000)
        if len(page) < OKX_PAGE_SIZE:
            break
        time.sleep(OKX_PAGE_PACING_S)
    bars.sort(key=lambda b: float(b["time"]))
    if len(bars) != want:
        raise RuntimeError(
            "%s: OKX returned %d bars, expected %d"
            % (asset.upper(), len(bars), want))
    return bars


def write_bars_csv(path: Path, candles: List[Dict]) -> Path:
    """Write bars in the lab's CSV format (same as scripts/backtest.py)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["timestamp", "open", "high", "low", "close",
                         "volume", "tick_volume"])
        for bar in candles:
            writer.writerow([bar["time"], bar["open"], bar["high"],
                             bar["low"], bar["close"],
                             bar.get("volume", 0),
                             bar.get("tick_volume", 0)])
    return path


def read_registry_entries(data_dir: Path) -> List[Dict]:
    """Read the registry as raw entries (raises ValueError if unusable)."""
    path = Path(data_dir) / "registry.json"
    if not path.exists():
        raise ValueError(
            "no registry.json in %s -- refusing (a loop must never "
            "populate a fresh registry silently)" % data_dir)
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        raise ValueError(
            "registry.json in %s is unreadable: %s" % (data_dir, exc)
        ) from exc
    if not isinstance(entries, list):
        raise ValueError(
            "registry.json in %s is not a list" % data_dir)
    return entries


def validate_data_dir(data_dir: Path) -> int:
    """Fail closed unless the data dir holds a non-empty live registry."""
    entries = read_registry_entries(data_dir)
    if not entries:
        raise ValueError(
            "registry.json in %s is empty -- refusing to populate a "
            "fresh registry" % data_dir)
    return len(entries)


def _pid_alive(pid: int) -> bool:
    if not pid:
        return False
    pid = int(pid)
    if os.name == "nt":
        # Windows has no signal-0: os.kill(pid, 0) is CTRL_C_EVENT (== 0),
        # so GenerateConsoleCtrlEvent() sends a Ctrl-C to the console --
        # the CI KeyboardInterrupt at test_lock_removes_stale_lock.
        # Same tasklist probe as accounts/supervisor.py and
        # operations/host.py (exact-field match, host.py shape).
        try:
            out = subprocess.run(
                ["tasklist", "/FI", "PID eq %d" % pid, "/NH"],
                capture_output=True, text=True, timeout=5).stdout or ""
        except Exception:
            return False
        return any(
            part == str(pid)
            for line in out.splitlines()
            for part in line.split())
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def acquire_lock(data_dir: Path) -> Path:
    """Single-runner lock: refuse if another cycle is alive.

    A lock whose pid is dead is stale: it is removed, so a crashed cycle
    never blocks the next one silently.
    """
    lock_path = Path(data_dir) / ".autogen.lock"
    if lock_path.exists():
        try:
            pid = int(json.loads(
                lock_path.read_text(encoding="utf-8")).get("pid") or 0)
        except (ValueError, OSError):
            pid = 0
        if _pid_alive(pid):
            raise RuntimeError(
                "another generation cycle is running (pid %d); refusing"
                % pid)
        lock_path.unlink()
    payload = {"pid": os.getpid(),
               "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                           time.gmtime())}
    lock_path.write_text(json.dumps(payload), encoding="utf-8")
    return lock_path


def release_lock(lock_path: Path) -> None:
    try:
        lock_path.unlink()
    except FileNotFoundError:
        pass

def run_lab_subprocess(repo_root: Path, venv_python: Path, csv_path: Path,
                       asset: str, data_dir: Path,
                       timeout: int = LAB_TIMEOUT_S,
                       venue: str = "mt5",
                       timeframe: str = "M15") -> Dict:
    """Run one asset through the lab with the generation guard on.

    Returns ``{"returncode", "tail"}``; a timeout is returncode 124.
    The lab writes into ``data_dir`` (the live registry) -- the caller
    archives ``results.json`` right after, before the next asset runs.
    """
    cmd = [str(venv_python),
           str(Path(repo_root) / "scripts" / "strategy_lab_run.py"),
           "--source", "csv", "--csv-path", str(csv_path),
           "--assets", asset.lower(), "--output-dir", str(data_dir),
           "--generation-guard", "--quiet", "--venue", venue,
           "--timeframe", timeframe]
    try:
        proc = subprocess.run(cmd, cwd=str(repo_root), capture_output=True,
                              text=True, timeout=timeout)
        tail = "\n".join(
            (proc.stdout + proc.stderr).strip().splitlines()[-20:])
        return {"returncode": proc.returncode, "tail": tail}
    except subprocess.TimeoutExpired:
        return {"returncode": 124,
                "tail": "lab run timed out after %ds" % timeout}


#: Archive freshness marking. Comparing a rewritten file's mtime
#: against the lab start instant is not reliable on Windows: file
#: timestamps derive from a coarse system-clock tick (~15 ms), so a
#: fast rewrite (the H1 frame, whose strategy already exists) can
#: carry an mtime *before* the recorded start and be wrongly
#: rejected as stale -- CI #511. Instead the caller stamps the
#: archive candidates with a known-old sentinel mtime before the
#: lab runs; any rewrite moves the mtime to ~now, far past the
#: archive threshold, while a file the lab never touched keeps the
#: sentinel and stays excluded. Content is never altered, so the
#: lab's own read of the previous ``results.json`` (drawdown-policy
#: persistence) is unaffected.
ARCHIVE_SENTINEL_AGE_S = 3600.0
ARCHIVE_THRESHOLD_AGE_S = 3540.0


def _archive_candidate_names(asset: str) -> Tuple[str, str]:
    return ("results.json", "observations_%s.jsonl" % asset.lower())


def mark_archive_candidates_stale(data_dir: Path, asset: str,
                                  lab_started: float) -> Dict[str, float]:
    """Stamp archive candidates with the sentinel mtime.

    Returns ``{name: original_mtime}`` for the files that existed,
    so the caller can restore the mtime of any file the lab did
    not rewrite (a failed or no-write run leaves no trace).
    """
    sentinel = lab_started - ARCHIVE_SENTINEL_AGE_S
    originals: Dict[str, float] = {}
    for name in _archive_candidate_names(asset):
        src = Path(data_dir) / name
        if not src.exists():
            continue
        originals[name] = src.stat().st_mtime
        os.utime(src, (sentinel, sentinel))
    return originals


def restore_archive_candidate_mtimes(data_dir: Path,
                                     originals: Dict[str, float],
                                     keep: Sequence[str] = ()) -> None:
    """Restore pre-mark mtimes for candidates not in ``keep``."""
    for name, mtime in originals.items():
        if name in keep:
            continue
        src = Path(data_dir) / name
        if src.exists():
            os.utime(src, (mtime, mtime))


def archive_asset_results(data_dir: Path, cycle_id: str, asset: str,
                          started_at: float,
                          timeframe: str = "M15") -> List[str]:
    """Copy a finished asset's results into the cycle archive.

    Only files the lab actually rewrote in this run are archived --
    a failed run must never archive the previous asset's
    ``results.json`` as this asset's. ``started_at`` is the archive
    threshold: the caller marks candidates with a sentinel mtime
    ``ARCHIVE_SENTINEL_AGE_S`` before the lab start and passes
    ``lab_started - ARCHIVE_THRESHOLD_AGE_S`` here, so a rewrite is
    recognised however coarse the filesystem timestamp is, and an
    untouched file (still at the sentinel) is excluded. Frames
    archive side by side (``<asset>/m15``, ``<asset>/h1``); neither
    overwrites the other's results.json.
    """
    dest = Path(data_dir) / "autogen" / cycle_id / asset.lower()
    dest = dest / str(timeframe).lower()
    dest.mkdir(parents=True, exist_ok=True)
    archived = []
    for name in _archive_candidate_names(asset):
        src = Path(data_dir) / name
        if not src.exists():
            continue
        if src.stat().st_mtime < started_at:
            continue
        shutil.copy2(src, dest / name)
        archived.append(name)
    return archived


def prune_archives(data_dir: Path,
                   keep: int = ARCHIVE_KEEP_CYCLES) -> List[str]:
    """Keep the newest ``keep`` cycle archives; delete older ones."""
    autogen_dir = Path(data_dir) / "autogen"
    if not autogen_dir.exists():
        return []
    cycles = sorted(
        d for d in autogen_dir.iterdir()
        if d.is_dir() and len(d.name) == 15 and d.name[8] == "-"
        and d.name.replace("-", "").isdigit())
    if len(cycles) <= keep:
        return []
    deleted = []
    for old in cycles[:len(cycles) - keep]:
        shutil.rmtree(old)
        deleted.append(old.name)
    return deleted


def _registry_snapshot(data_dir: Path) -> Dict[str, Tuple[str, str]]:
    """Map strategy_id -> (asset, stage) for a before/after diff."""
    out = {}
    for entry in read_registry_entries(data_dir):
        if isinstance(entry, dict) and entry.get("strategy_id"):
            out[str(entry["strategy_id"])] = (
                str(entry.get("asset", "")).upper(),
                str(entry.get("stage", "")))
    return out


def run_cycle(data_dir: Path, repo_root: Path, venv_python: Path,
              assets: Optional[Sequence[str]] = None,
              count: int = BAR_COUNT, dry_run: bool = False,
              now: Optional[float] = None,
              fetch_fn: Optional[Callable] = None,
              lab_fn: Optional[Callable] = None,
              venue: Optional[str] = None) -> Tuple[int, Dict]:
    """Run one generation cycle. Returns ``(exit_code, summary)``.

    Raises ``RuntimeError``/``ValueError`` for loop-level failures (lock
    held, bad data dir, asset outside the loop set); per-asset failures
    are recorded in the summary and never abort the cycle.
    """
    data_dir = Path(data_dir)
    venue_norm = (str(venue).strip().lower()
                  if venue is not None else None)
    if assets is not None:
        raw_assets = assets
    elif venue_norm == "cex":
        raw_assets = tuple(CEX_ASSETS)
    elif venue_norm == "mt5":
        raw_assets = LOOP_ASSETS
    else:
        raw_assets = DEFAULT_ASSETS
    selected = [str(a).strip().lower() for a in raw_assets]
    selected = [a for a in selected if a]
    allowed = set(LOOP_ASSETS) | set(CEX_ASSETS)
    bad = [a for a in selected if a not in allowed]
    if bad:
        raise ValueError(
            "assets outside the auto-generation set: %s" % bad)
    if venue_norm is not None:
        venue = venue_norm
        if venue not in ("mt5", "cex"):
            raise ValueError("unknown venue: %s" % venue)
        wrong = [a for a in selected
                 if ("cex" if a in CEX_ASSETS else "mt5") != venue]
        if wrong:
            raise ValueError(
                "assets %s do not belong to venue %s" % (wrong, venue))
    if not selected:
        raise ValueError("no assets selected for the generation cycle")
    cycle_id = time.strftime("%Y%m%d-%H%M%S",
                             time.gmtime(now if now is not None
                                         else time.time()))
    started = time.time()
    lock_path = acquire_lock(data_dir)
    try:
        registry_before = validate_data_dir(data_dir)
        registry_warning = registry_before >= REGISTRY_WARN_ENTRIES
        if registry_warning:
            print("WARNING: registry holds %d entries (warn at %d, "
                  "structural bound %d) -- review retention; the loop "
                  "never deletes registry entries"
                  % (registry_before, REGISTRY_WARN_ENTRIES,
                     REGISTRY_BOUND_ENTRIES), flush=True)
        cycle_dir = data_dir / "autogen" / cycle_id
        bars_dir = cycle_dir / "bars"
        bars_dir.mkdir(parents=True, exist_ok=True)
        per_asset: Dict[str, Dict] = {}
        evaluated = 0
        fetch = fetch_fn or fetch_worker_candles
        lab = lab_fn or run_lab_subprocess
        for asset in selected:
            symbol = asset.upper()
            asset_venue = (venue if venue is not None else
                         ("cex" if asset in CEX_ASSETS else "mt5"))
            # Generation frames are M15+H1 on both legs (CEX
            # wider-stop design 2026-12-13; MT5 lab-live ICT
            # alignment 2026-12-14): no frame below M15 is
            # generated, costs are charged per trade inside the
            # lab, and narrow-stop variants are rejected there by
            # name. Legacy M1-trigger entries are frozen history.
            frames = (CEX_TIMEFRAMES if asset_venue == "cex"
                      else MT5_TIMEFRAMES)
            t_asset = time.time()
            per_frame: Dict[str, Dict] = {}
            for frame in frames:
                label = "%s %s" % (symbol, frame)
                try:
                    if asset_venue == "cex" and fetch_fn is None:
                        candles = fetch_okx_candles(
                            symbol, count, timeframe=frame)
                    elif asset_venue != "cex" and fetch_fn is None:
                        candles = fetch_worker_candles(
                            symbol, count, timeframe=frame)
                    else:
                        candles = fetch(symbol, count)
                    info = check_bar_window(
                        candles, asset, count, now=now,
                        clock_offset_s=(0 if asset_venue == "cex"
                                        else STAMP_OFFSET))
                except Exception as exc:  # noqa: BLE001 - per-frame skip
                    per_frame[frame] = {"status": "skipped",
                                        "reason": str(exc),
                                        "venue": asset_venue,
                                        "timeframe": frame}
                    print("%s: SKIPPED (%s)" % (label, exc), flush=True)
                    continue
                csv_name = "%s_%s.csv" % (asset, frame.lower())
                csv_path = write_bars_csv(bars_dir / csv_name, candles)
                before = _registry_snapshot(data_dir)
                lab_started = time.time()
                marked = mark_archive_candidates_stale(
                    data_dir, asset, lab_started)
                try:
                    result = lab(repo_root, venv_python, csv_path,
                                 asset, data_dir, venue=asset_venue,
                                 timeframe=frame)
                except Exception as exc:  # noqa: BLE001 - per-frame failure
                    restore_archive_candidate_mtimes(data_dir, marked)
                    per_frame[frame] = {"status": "failed",
                                        "reason": str(exc),
                                        "bars": info,
                                        "venue": asset_venue,
                                        "timeframe": frame}
                    print("%s: LAB FAILED (%s)" % (label, exc),
                          flush=True)
                    continue
                if result.get("returncode") != 0:
                    restore_archive_candidate_mtimes(data_dir, marked)
                    per_frame[frame] = {"status": "failed",
                                        "reason": result.get("tail", ""),
                                        "bars": info,
                                        "venue": asset_venue,
                                        "timeframe": frame}
                    print("%s: LAB FAILED (rc=%s)"
                          % (label, result.get("returncode")),
                          flush=True)
                    continue
                archived = archive_asset_results(
                    data_dir, cycle_id, asset,
                    lab_started - ARCHIVE_THRESHOLD_AGE_S,
                    timeframe=frame)
                restore_archive_candidate_mtimes(
                    data_dir, marked, keep=archived)
                after = _registry_snapshot(data_dir)
                new = sorted(sid for sid, (a, _s) in after.items()
                             if sid not in before and a == symbol)
                promoted = sorted(
                    sid for sid, (a, stage) in after.items()
                    if sid in before and before[sid][1] != stage
                    and a == symbol)
                per_frame[frame] = {
                    "status": "evaluated", "bars": info,
                    "new_registered": new,
                    "venue": asset_venue,
                    "timeframe": frame,
                    "promoted_to_candidate": promoted,
                    "archived": archived,
                    "elapsed_s": round(time.time() - t_asset, 1)}
                print("%s: evaluated (%d bars, %d new, %d promoted)"
                      % (label, info["count"], len(new), len(promoted)),
                      flush=True)
            # Both legs run two frames; one summary shape.
            statuses = [f["status"] for f in per_frame.values()]
            status = ("evaluated" if "evaluated" in statuses else
                      "failed" if "failed" in statuses else "skipped")
            per_asset[asset] = {
                "status": status,
                "venue": asset_venue,
                "timeframes": per_frame,
                "new_registered": sorted(
                    sid for f in per_frame.values()
                    for sid in f.get("new_registered", [])),
                "promoted_to_candidate": sorted(
                    sid for f in per_frame.values()
                    for sid in f.get("promoted_to_candidate", [])),
                "elapsed_s": round(time.time() - t_asset, 1)}
            if status != "evaluated":
                per_asset[asset]["reason"] = "; ".join(
                    "%s: %s" % (tf, f.get("reason", ""))
                    for tf, f in per_frame.items()
                    if f.get("reason"))
            if per_asset[asset]["status"] == "evaluated":
                evaluated += 1
        registry_after = len(read_registry_entries(data_dir))
        deleted = prune_archives(data_dir)
        summary = {
            "cycle_id": cycle_id,
            "dry_run": dry_run,
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                        time.gmtime(started)),
            "assets": per_asset,
            "evaluated_assets": evaluated,
            "skipped_assets": sum(
                1 for v in per_asset.values()
                if v.get("status") == "skipped"),
            "failed_assets": sum(
                1 for v in per_asset.values()
                if v.get("status") == "failed"),
            "registry_before": registry_before,
            "registry_after": registry_after,
            "registry_warning": registry_warning,
            "pruned_cycles": deleted,
            "elapsed_s": round(time.time() - started, 1),
        }
        log_path = data_dir / "autogen_runs.jsonl"
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(summary, ensure_ascii=False) + "\n")
        return (0 if evaluated >= 1 else 2), summary
    finally:
        release_lock(lock_path)


def seed_dry_run_registry(data_dir: Path) -> Dict:
    """Seed a scratch data dir with a synthetic registry for --dry-run.

    Three BTCUSD grid entries: one PAPER (the guard must leave it
    untouched), one CANDIDATE (evidence refresh only), one RESEARCH
    (may advance to CANDIDATE). Returns the seeded strategy ids.
    """
    from research.strategy_lab.contracts import (
        MATRIX_FAMILIES, ValidationReport)
    from research.strategy_lab.genome import matrix_variants
    from research.strategy_lab.registry import StrategyRegistry

    variants = matrix_variants(MATRIX_FAMILIES.keys(), "BTCUSD",
                               timeframe="M15")
    sids = [v.definition.strategy_id for v in variants[:3]]
    passing = ValidationReport(strategy_id=sids[0], asset="BTCUSD",
                               passed=True, timeframe="M15",
                               gates={"positive_ev": True,
                                      "profit_factor": True})
    registry = StrategyRegistry(str(Path(data_dir) / "registry.json"))
    registry.register(sids[0], "dryrun-paper",
                      variants[0].family, "BTCUSD", timeframe="M15")
    registry.promote(sids[0])
    registry.promote(sids[0], validation=passing)
    registry.promote(sids[0])
    registry.register(sids[1], "dryrun-candidate",
                      variants[1].family, "BTCUSD", timeframe="M15")
    registry.promote(sids[1])
    registry.register(sids[2], "dryrun-research",
                      variants[2].family, "BTCUSD", timeframe="M15")
    return {"paper": sids[0], "candidate": sids[1], "research": sids[2],
            "stages": {sid: registry.get(sid).stage.value for sid in sids}}


def main(argv=None) -> int:
    import argparse

    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-dir", type=Path, default=None,
                    help="lab data dir holding registry.json "
                    "(required unless --dry-run)")
    ap.add_argument("--assets", type=str, default=None,
                    help="comma-separated asset subset of the loop set "
                    "(default: all %d, MT5 + CEX legs)"
                    % len(DEFAULT_ASSETS))
    ap.add_argument("--venue", type=str, default=None,
                    choices=["mt5", "cex"],
                    help="venue leg to run (default: derived from "
                    "--assets; a venue that mismatches an asset is "
                    "refused)")
    ap.add_argument("--count", type=int, default=BAR_COUNT,
                    help="bars per asset-frame: M15+H1 on both legs "
                    "(default %d)" % BAR_COUNT)
    ap.add_argument("--dry-run", action="store_true",
                    help="full cycle against a fresh temp data dir seeded "
                    "with a synthetic registry; never touches the live "
                    "registry")
    ap.add_argument("--repo-root", type=Path, default=ROOT,
                    help="repo checkout holding scripts/strategy_lab_run.py")
    ap.add_argument("--venv-python", type=Path, default=DEFAULT_VENV_PYTHON,
                    help="python carrying the lab dependencies")
    args = ap.parse_args(argv)

    if args.dry_run:
        data_dir = Path(tempfile.mkdtemp(prefix="lab-autogen-dryrun-"))
        seeded = seed_dry_run_registry(data_dir)
        print("dry-run: scratch data dir %s (seeded %s)"
              % (data_dir, seeded), flush=True)
        if args.data_dir is not None:
            print("dry-run: ignoring --data-dir %s" % args.data_dir,
                  flush=True)
    else:
        if args.data_dir is None:
            ap.error("--data-dir is required (or use --dry-run)")
        data_dir = args.data_dir
    try:
        code, summary = run_cycle(
            data_dir, args.repo_root, args.venv_python,
            assets=(args.assets.split(",") if args.assets else None),
            count=args.count, dry_run=args.dry_run,
            venue=args.venue)
    except (RuntimeError, ValueError) as exc:
        print("lab-autogen: refusing: %s" % exc, flush=True)
        return 1
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    if args.dry_run:
        print("dry-run scratch data dir (kept for inspection): %s"
              % data_dir)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
