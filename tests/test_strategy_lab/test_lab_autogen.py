"""Lab auto-generation loop tests (lab-auto-generation bundle §10).

Guard cases run the real lab entry points against synthetic bars in tmp
dirs; loop cases exercise the pure functions and one full cycle with a
fake feed + fake lab subprocess. The live registry and the live DB are
never touched here.
"""

import importlib.util
import json
import os
import random
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from research.strategy_lab.contracts import (  # noqa: E402
    MATRIX_FAMILIES, PromotionStage, StrategyFamily, ValidationReport)
from research.strategy_lab.genome import matrix_variants  # noqa: E402
from research.strategy_lab.registry import StrategyRegistry  # noqa: E402
from scripts.strategy_lab_run import _sync_registry_entry, run_all  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_autogen():
    spec = importlib.util.spec_from_file_location(
        "run_lab_autogen", REPO_ROOT / "scripts" / "run_lab_autogen.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


autogen = _load_autogen()

PASS = ValidationReport(strategy_id="x", asset="BTCUSD", passed=True,
                        timeframe="M15",
                        gates={"positive_ev": True,
                               "profit_factor": True})
FAIL = ValidationReport(strategy_id="x", asset="BTCUSD", passed=False,
                        gates={"positive_ev": False})


def _seed(reg, sid, stage, report=None):
    reg.register(sid, "h", StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL,
                 "BTCUSD", timeframe="M15")
    if stage in ("candidate", "validated", "paper", "quarantined"):
        reg.promote(sid)
    if stage in ("validated", "paper", "quarantined"):
        reg.promote(sid, validation=report or PASS)
    if stage == "paper":
        reg.promote(sid)
    if stage == "quarantined":
        reg.attach_validation(sid, FAIL)
    return reg.get(sid)


def _report(sid, passed):
    return ValidationReport(strategy_id=sid, asset="BTCUSD", passed=passed,
                            timeframe="M15",
                            gates={"positive_ev": passed})


# ---------------------------------------------------------------- guard

def test_guard_new_passing_registers_as_candidate():
    reg = StrategyRegistry()
    _sync_registry_entry(reg, "btcusd:ict_liquidity_sweep_reversal:v0:m15",
                         "h", StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL,
                         "BTCUSD", _report("btcusd:ict_liquidity_sweep_reversal:v0:m15", True),
                         generation_guard=True)
    assert reg.get(
        "btcusd:ict_liquidity_sweep_reversal:v0:m15").stage is PromotionStage.CANDIDATE


def test_guard_new_failing_registers_as_research():
    reg = StrategyRegistry()
    _sync_registry_entry(reg, "btcusd:ict_liquidity_sweep_reversal:v0:m15",
                         "h", StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL,
                         "BTCUSD", _report("btcusd:ict_liquidity_sweep_reversal:v0:m15", False),
                         generation_guard=True)
    assert reg.get(
        "btcusd:ict_liquidity_sweep_reversal:v0:m15").stage is PromotionStage.RESEARCH


def test_guard_research_promotes_to_candidate_only():
    reg = StrategyRegistry()
    _seed(reg, "s1", "research")
    _sync_registry_entry(reg, "s1", "h",
                         StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL,
                         "BTCUSD", _report("s1", True),
                         generation_guard=True)
    assert reg.get("s1").stage is PromotionStage.CANDIDATE


def test_guard_candidate_never_advances_past_candidate():
    reg = StrategyRegistry()
    _seed(reg, "s1", "candidate")
    _sync_registry_entry(reg, "s1", "h",
                         StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL,
                         "BTCUSD", _report("s1", True),
                         generation_guard=True)
    assert reg.get("s1").stage is PromotionStage.CANDIDATE


def test_guard_paper_untouched_on_failing_report():
    reg = StrategyRegistry()
    _seed(reg, "s1", "paper", report=PASS)
    before = reg.get("s1").validation
    _sync_registry_entry(reg, "s1", "h",
                         StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL,
                         "BTCUSD", _report("s1", False),
                         generation_guard=True)
    entry = reg.get("s1")
    assert entry.stage is PromotionStage.PAPER
    assert entry.validation is before


def test_guard_validated_untouched_on_failing_report():
    reg = StrategyRegistry()
    _seed(reg, "s1", "validated", report=PASS)
    _sync_registry_entry(reg, "s1", "h",
                         StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL,
                         "BTCUSD", _report("s1", False),
                         generation_guard=True)
    assert reg.get("s1").stage is PromotionStage.VALIDATED


def test_guard_quarantined_untouched_on_failing_report():
    reg = StrategyRegistry()
    _seed(reg, "s1", "quarantined", report=PASS)
    _sync_registry_entry(reg, "s1", "h",
                         StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL,
                         "BTCUSD", _report("s1", False),
                         generation_guard=True)
    assert reg.get("s1").stage is PromotionStage.QUARANTINED


def test_no_guard_paper_quarantines_on_failing_report():
    # Control: without the guard the same failing report DOES quarantine
    # a paper entry -- the guard is what protects it.
    reg = StrategyRegistry()
    _seed(reg, "s1", "paper", report=PASS)
    _sync_registry_entry(reg, "s1", "h",
                         StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL,
                         "BTCUSD", _report("s1", False))
    assert reg.get("s1").stage is PromotionStage.QUARANTINED


def test_no_guard_candidate_advances_to_validated():
    # Control: without the guard a passing candidate DOES advance.
    reg = StrategyRegistry()
    _seed(reg, "s1", "candidate")
    _sync_registry_entry(reg, "s1", "h",
                         StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL,
                         "BTCUSD", _report("s1", True))
    assert reg.get("s1").stage is PromotionStage.VALIDATED


# ------------------------------------------------- run_all guard, synthetic

def _synthetic_csv(path, bars=3000, seed=7):
    rng = random.Random(seed)
    price = 50000.0
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("timestamp,open,high,low,close,volume,tick_volume\n")
        for i in range(bars):
            price *= 1 + rng.uniform(-0.0004, 0.0004)
            o = price
            c = price * (1 + rng.uniform(-0.0004, 0.0004))
            fh.write("%d,%.2f,%.2f,%.2f,%.2f,10,10\n"
                     % (1767000000 + i * 60, o, max(o, c) * 1.0001,
                        min(o, c) * 0.9999, c))


def test_run_all_guard_caps_new_entries_at_candidate(tmp_path):
    _synthetic_csv(tmp_path / "ethusd.csv")
    summary = run_all(source="csv", count=3000,
                      csv_path=tmp_path / "ethusd.csv",
                      output_dir=tmp_path, assets=["ethusd"],
                      generation_guard=True)
    assert summary["assets"]["ethusd"]["bar_count"] == 3000
    assert summary["assets"]["ethusd"]["variant_count"] == 40
    assert summary["live_feed"] == {}
    reg = StrategyRegistry(tmp_path / "registry.json")
    reg.load()
    stages = {e.stage for e in reg.list()}
    assert stages <= {PromotionStage.RESEARCH, PromotionStage.CANDIDATE}
    assert reg.list(PromotionStage.CANDIDATE) or reg.list()


def test_run_all_guard_leaves_seeded_paper_untouched(tmp_path):
    variants = matrix_variants(MATRIX_FAMILIES.keys(), "BTCUSD",
                               timeframe="M15")
    paper_sid = variants[0].definition.strategy_id
    research_sid = variants[1].definition.strategy_id
    reg = StrategyRegistry(tmp_path / "registry.json")
    _seed(reg, paper_sid, "paper", report=PASS)
    _seed(reg, research_sid, "research")
    _synthetic_csv(tmp_path / "btcusd.csv")
    run_all(source="csv", count=3000, csv_path=tmp_path / "btcusd.csv",
            output_dir=tmp_path, assets=["btcusd"],
            generation_guard=True)
    reg = StrategyRegistry(tmp_path / "registry.json")
    reg.load()
    paper = reg.get(paper_sid)
    assert paper.stage is PromotionStage.PAPER
    assert paper.validation is not None and paper.validation.passed
    assert reg.get(research_sid).stage in (
        PromotionStage.RESEARCH, PromotionStage.CANDIDATE)


# --------------------------------------------------------- bar-window gate

def _bars(n, last, step=60, start=None):
    first = (last - (n - 1) * step) if start is None else start
    return [{"time": float(first + i * step), "open": 1.0, "high": 1.0,
             "low": 1.0, "close": 1.0} for i in range(n)]


def test_bar_window_ok_crypto_and_forex():
    now = 1_767_000_000.0
    last = now + autogen.STAMP_OFFSET
    info = autogen.check_bar_window(_bars(3000, last), "btcusd", 3000,
                                    now=now)
    assert info["count"] == 3000 and info["age_s"] == 0.0
    info = autogen.check_bar_window(_bars(3000, last), "eurusd", 3000,
                                    now=now)
    assert info["count"] == 3000


def test_bar_window_wrong_count():
    now = 1_767_000_000.0
    with pytest.raises(ValueError, match="expected 3000"):
        autogen.check_bar_window(
            _bars(2999, now + autogen.STAMP_OFFSET), "btcusd", 3000,
            now=now)


def test_bar_window_future_bar_refused():
    now = 1_767_000_000.0
    last = now + autogen.STAMP_OFFSET + autogen.FUTURE_TOLERANCE_S + 60
    with pytest.raises(ValueError, match="ahead of the stamped clock"):
        autogen.check_bar_window(_bars(3000, last), "btcusd", 3000,
                                 now=now)


def test_bar_window_stale_crypto_refused():
    now = 1_767_000_000.0
    last = now + autogen.STAMP_OFFSET - autogen.CRYPTO_MAX_AGE_S - 60
    with pytest.raises(ValueError, match="feed is stale"):
        autogen.check_bar_window(_bars(3000, last), "btcusd", 3000,
                                 now=now)


def test_bar_window_weekend_forex_accepted_but_dead_eurusd_refused():
    now = 1_767_000_000.0
    # Friday close -> Monday run: ~3 days old, inside the 7-day window.
    last = now + autogen.STAMP_OFFSET - 3 * 86400
    info = autogen.check_bar_window(_bars(3000, last), "eurusd", 3000,
                                    now=now)
    assert info["age_s"] == 3 * 86400
    # EURUSD last bar Aug 2024: months old, far past the 7-day window.
    last = now + autogen.STAMP_OFFSET - 400 * 86400
    with pytest.raises(ValueError, match="feed is stale"):
        autogen.check_bar_window(_bars(3000, last), "eurusd", 3000,
                                 now=now)


def test_bar_window_non_increasing_times_refused():
    bars = _bars(3000, 1_767_000_000.0 + autogen.STAMP_OFFSET)
    bars[1500]["time"] = bars[1499]["time"]
    with pytest.raises(ValueError, match="not strictly increasing"):
        autogen.check_bar_window(bars, "btcusd", 3000,
                                 now=1_767_000_000.0)


def test_bar_window_missing_time_refused():
    bars = _bars(10, 1_767_000_000.0 + autogen.STAMP_OFFSET)
    del bars[5]["time"]
    with pytest.raises(ValueError, match="without a numeric time"):
        autogen.check_bar_window(bars, "btcusd", 10,
                                 now=1_767_000_000.0)


# ------------------------------------------------------------ worker fetch

def _fake_response(payload):
    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return json.dumps(payload).encode("utf-8")
    return _Resp()


def test_fetch_worker_candles_falls_back_to_second_port(monkeypatch):
    import urllib.error
    calls = []

    def fake_urlopen(url, timeout=None):
        calls.append(url)
        if ":8101/" in url:
            raise urllib.error.URLError("refused")
        return _fake_response(
            {"candles": [{"time": 1.0}] * 3})

    monkeypatch.setattr(autogen.urllib.request, "urlopen", fake_urlopen)
    out = autogen.fetch_worker_candles("ETHUSD", 3)
    assert len(out) == 3
    assert len(calls) == 2 and ":8100/" in calls[1]


def test_fetch_worker_candles_all_ports_fail_raises(monkeypatch):
    import urllib.error
    monkeypatch.setattr(
        autogen.urllib.request, "urlopen",
        lambda url, timeout=None: (_ for _ in ()).throw(
            urllib.error.URLError("refused")))
    with pytest.raises(RuntimeError, match="failed on all ports"):
        autogen.fetch_worker_candles("ETHUSD", 3)


def test_fetch_worker_candles_short_count_tries_next_port(monkeypatch):
    calls = []

    def fake_urlopen(url, timeout=None):
        calls.append(url)
        if ":8101/" in url:
            return _fake_response({"candles": [{"time": 1.0}] * 2})
        return _fake_response({"candles": [{"time": 1.0}] * 3})

    monkeypatch.setattr(autogen.urllib.request, "urlopen", fake_urlopen)
    assert len(autogen.fetch_worker_candles("ETHUSD", 3)) == 3
    assert len(calls) == 2


def test_fetch_worker_candles_retries_a_warming_port_once(monkeypatch):
    """2026-12-06 thread-starvation fix: a warming 503 is retried
    once on the same port after the advertised delay, so a cold cache
    costs seconds, not a cycle."""
    import io
    import urllib.error

    calls = []
    sleeps = []

    def warming_error(url):
        body = json.dumps({"ok": False, "warming": True,
                           "retry_after_s": 5}).encode("utf-8")
        return urllib.error.HTTPError(url, 503, "Service Unavailable",
                                      {}, io.BytesIO(body))

    def fake_urlopen(url, timeout=None):
        calls.append(url)
        if ":8101/" in url and len(
                [c for c in calls if ":8101/" in c]) == 1:
            raise warming_error(url)
        return _fake_response({"candles": [{"time": 1.0}] * 3})

    monkeypatch.setattr(autogen.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(autogen.time, "sleep", lambda s: sleeps.append(s))
    assert len(autogen.fetch_worker_candles("ETHUSD", 3)) == 3
    assert len(calls) == 2 and ":8101/" in calls[0] and ":8101/" in calls[1]
    assert sleeps == [5.0]


def test_fetch_worker_candles_warming_on_both_ports_raises(monkeypatch):
    """A worker that stays warming is a feed failure: one retry per
    port, then the usual all-ports failure."""
    import io
    import urllib.error

    sleeps = []

    def fake_urlopen(url, timeout=None):
        body = json.dumps({"ok": False, "warming": True}).encode("utf-8")
        raise urllib.error.HTTPError(url, 503, "Service Unavailable",
                                     {}, io.BytesIO(body))

    monkeypatch.setattr(autogen.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(autogen.time, "sleep", lambda s: sleeps.append(s))
    with pytest.raises(RuntimeError, match="failed on all ports"):
        autogen.fetch_worker_candles("ETHUSD", 3)
    assert sleeps == [10.0, 10.0]


def test_write_bars_csv_roundtrip(tmp_path):
    path = tmp_path / "bars" / "btcusd.csv"
    bars = [{"time": 1000.0, "open": 1.0, "high": 1.1, "low": 0.9,
             "close": 1.05, "volume": 5, "tick_volume": 7}]
    autogen.write_bars_csv(path, bars)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "timestamp,open,high,low,close,volume,tick_volume"
    assert lines[1] == "1000.0,1.0,1.1,0.9,1.05,5,7"


# ------------------------------------------------------------ lock + archive

def test_lock_refuses_when_alive(tmp_path):
    (tmp_path / "registry.json").write_text("[]", encoding="utf-8")
    lock = tmp_path / ".autogen.lock"
    lock.write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="another generation cycle"):
        autogen.acquire_lock(tmp_path)


def test_lock_removes_stale_lock(tmp_path):
    lock = tmp_path / ".autogen.lock"
    lock.write_text(json.dumps({"pid": 999999}), encoding="utf-8")
    acquired = autogen.acquire_lock(tmp_path)
    assert acquired == lock
    assert json.loads(lock.read_text(encoding="utf-8"))["pid"] == os.getpid()
    autogen.release_lock(lock)
    assert not lock.exists()


def test_prune_archives_keeps_newest_eight(tmp_path):
    autogen_dir = tmp_path / "autogen"
    for i in range(10):
        (autogen_dir / ("202612%02d-030000" % (i + 1))).mkdir(parents=True)
    deleted = autogen.prune_archives(tmp_path)
    assert deleted == ["20261201-030000", "20261202-030000"]
    assert len(list(autogen_dir.iterdir())) == 8


def test_archive_asset_results_only_fresh_files(tmp_path):
    (tmp_path / "results.json").write_text("{}", encoding="utf-8")
    old = time.time() - 3600
    os.utime(tmp_path / "results.json", (old, old))
    obs = tmp_path / "observations_btcusd.jsonl"
    obs.write_text("{}\n", encoding="utf-8")
    archived = autogen.archive_asset_results(tmp_path, "20261207-030000",
                                             "btcusd", time.time() - 60)
    assert archived == ["observations_btcusd.jsonl"]
    assert (tmp_path / "autogen" / "20261207-030000" / "btcusd"
            / "m15" / "observations_btcusd.jsonl").exists()


# ------------------------------------------------------------ full cycle

def _seed_registry(data_dir, sid="seed:research:v1"):
    reg = StrategyRegistry(str(Path(data_dir) / "registry.json"))
    reg.register(sid, "h", StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL,
                 "BTCUSD", timeframe="M15")
    return reg


def _fake_fetch_factory(now):
    def fetch(symbol, count):
        last = now + autogen.STAMP_OFFSET
        return [{"time": float(last - (count - 1 - i) * 60), "open": 1.0,
                 "high": 1.0, "low": 1.0, "close": 1.0}
                for i in range(count)]
    return fetch


def _fake_lab_factory():
    def lab(repo_root, venv_python, csv_path, asset, data_dir,
              venue="mt5", timeframe="M15"):
        reg = StrategyRegistry(str(Path(data_dir) / "registry.json"))
        reg.load()
        sid = "%s:autogen_fake:v1" % asset.lower()
        if reg.get(sid) is None:
            reg.register(sid, "h",
                         StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL,
                         asset.upper(), venue=venue)
        (Path(data_dir) / "results.json").write_text(
            json.dumps({"asset": asset}), encoding="utf-8")
        return {"returncode": 0, "tail": ""}
    return lab


def test_run_cycle_fake_feed_and_lab(tmp_path):
    now = 1_767_000_000.0
    _seed_registry(tmp_path)
    code, summary = autogen.run_cycle(
        tmp_path, REPO_ROOT, Path("python.exe"),
        assets=["btcusd", "ethusd"], count=3, dry_run=True, now=now,
        fetch_fn=_fake_fetch_factory(now), lab_fn=_fake_lab_factory())
    assert code == 0
    assert summary["evaluated_assets"] == 2
    assert summary["registry_before"] == 1
    assert summary["registry_after"] == 3
    assert summary["assets"]["btcusd"]["status"] == "evaluated"
    assert summary["assets"]["ethusd"]["new_registered"] == [
        "ethusd:autogen_fake:v1"]
    assert (tmp_path / "autogen" / summary["cycle_id"] / "btcusd"
            / "m15" / "results.json").exists()
    assert (tmp_path / "autogen" / summary["cycle_id"] / "btcusd"
            / "h1" / "results.json").exists()
    assert set(summary["assets"]["btcusd"]["timeframes"]) == {
        "M15", "H1"}
    assert (tmp_path / "autogen" / summary["cycle_id"] / "bars"
            / "btcusd_m15.csv").exists()
    lines = (tmp_path / "autogen_runs.jsonl").read_text(
        encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["cycle_id"] == summary["cycle_id"]
    assert not (tmp_path / ".autogen.lock").exists()


def test_run_cycle_archives_results_with_coarse_mtime(tmp_path):
    """CI #511: a fast rewrite whose mtime lands before the recorded
    lab start (coarse Windows timestamp tick) is still this run's
    results and must archive for both frames."""
    now = 1_767_000_000.0
    _seed_registry(tmp_path)

    def lab(repo_root, venv_python, csv_path, asset, data_dir,
              venue="mt5", timeframe="M15"):
        path = Path(data_dir) / "results.json"
        path.write_text(json.dumps({"asset": asset,
                                    "timeframe": timeframe}),
                        encoding="utf-8")
        coarse = time.time() - 5
        os.utime(path, (coarse, coarse))
        return {"returncode": 0, "tail": ""}

    code, summary = autogen.run_cycle(
        tmp_path, REPO_ROOT, Path("python.exe"),
        assets=["btcusd"], count=3, dry_run=True, now=now,
        fetch_fn=_fake_fetch_factory(now), lab_fn=lab)
    assert code == 0
    for frame in ("m15", "h1"):
        archived = (tmp_path / "autogen" / summary["cycle_id"]
                    / "btcusd" / frame / "results.json")
        assert archived.exists()
        assert json.loads(archived.read_text(
            encoding="utf-8"))["timeframe"] == frame.upper()


def test_run_cycle_no_write_lab_archives_nothing_stale(tmp_path):
    """The sentinel marking must not weaken the stale guard: a lab
    that writes nothing archives nothing, and the previous file's
    mtime is restored untouched."""
    now = 1_767_000_000.0
    _seed_registry(tmp_path)
    stale = tmp_path / "results.json"
    stale.write_text(json.dumps({"asset": "previous"}),
                     encoding="utf-8")
    original_mtime = stale.stat().st_mtime

    def lab(repo_root, venv_python, csv_path, asset, data_dir,
              venue="mt5", timeframe="M15"):
        return {"returncode": 0, "tail": ""}

    code, summary = autogen.run_cycle(
        tmp_path, REPO_ROOT, Path("python.exe"),
        assets=["btcusd"], count=3, dry_run=True, now=now,
        fetch_fn=_fake_fetch_factory(now), lab_fn=lab)
    assert code == 0
    for frame in ("M15", "H1"):
        assert summary["assets"]["btcusd"]["timeframes"][frame][
            "archived"] == []
        assert not (tmp_path / "autogen" / summary["cycle_id"]
                    / "btcusd" / frame.lower()
                    / "results.json").exists()
    assert stale.stat().st_mtime == original_mtime


def test_run_cycle_all_skipped_returns_2(tmp_path):
    _seed_registry(tmp_path)
    code, summary = autogen.run_cycle(
        tmp_path, REPO_ROOT, Path("python.exe"),
        assets=["btcusd"], count=3, now=1_767_000_000.0,
        fetch_fn=lambda symbol, count: (_ for _ in ()).throw(
            RuntimeError("worker down")),
        lab_fn=_fake_lab_factory())
    assert code == 2
    assert summary["evaluated_assets"] == 0
    assert summary["assets"]["btcusd"]["status"] == "skipped"


def test_run_cycle_rejects_asset_outside_set(tmp_path):
    _seed_registry(tmp_path)
    with pytest.raises(ValueError, match="outside the auto-generation"):
        autogen.run_cycle(tmp_path, REPO_ROOT, Path("python.exe"),
                          assets=["us30"], count=3)


def test_run_cycle_lock_held_raises(tmp_path):
    _seed_registry(tmp_path)
    lock = tmp_path / ".autogen.lock"
    lock.write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="another generation cycle"):
        autogen.run_cycle(tmp_path, REPO_ROOT, Path("python.exe"),
                          assets=["btcusd"], count=3)
    assert lock.exists()


def test_run_cycle_empty_registry_refuses(tmp_path):
    (tmp_path / "registry.json").write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="is empty"):
        autogen.run_cycle(tmp_path, REPO_ROOT, Path("python.exe"),
                          assets=["btcusd"], count=3)


def test_run_cycle_missing_registry_refuses(tmp_path):
    with pytest.raises(ValueError, match="no registry.json"):
        autogen.run_cycle(tmp_path, REPO_ROOT, Path("python.exe"),
                          assets=["btcusd"], count=3)


def test_seed_dry_run_registry_stages(tmp_path):
    seeded = autogen.seed_dry_run_registry(tmp_path)
    reg = StrategyRegistry(str(tmp_path / "registry.json"))
    reg.load()
    assert reg.get(seeded["paper"]).stage is PromotionStage.PAPER
    assert reg.get(seeded["candidate"]).stage is PromotionStage.CANDIDATE
    assert reg.get(seeded["research"]).stage is PromotionStage.RESEARCH


def test_loop_asset_set_is_twenty_two_crypto_forex_plus_metal():
    assert len(autogen.LOOP_ASSETS) == 22
    assert autogen.LOOP_ASSETS[0] == "xauusd"
    assert "us30" not in autogen.LOOP_ASSETS
    assert "ethusd" in autogen.LOOP_ASSETS
    assert "usdcnh" not in autogen.LOOP_ASSETS  # venue does not offer it
    assert {"eurgbp", "eurjpy", "gbpjpy", "audjpy", "cadjpy", "chfjpy",
            "euraud", "gbpaud"} <= set(autogen.LOOP_ASSETS)


def test_default_assets_include_mt5_and_cex_legs():
    # The scheduled wrapper passes no --assets, so the default is
    # what runs: both legs, 22 MT5 + btcusdt/ethusdt = 24. While
    # the CEX leg was opt-in only, the 2026-12-13 cycle ran the
    # MT5 leg alone and registered zero CEX entries.
    assert len(autogen.DEFAULT_ASSETS) == 24
    assert autogen.DEFAULT_ASSETS[:22] == autogen.LOOP_ASSETS
    assert set(autogen.DEFAULT_ASSETS[22:]) == {"btcusdt", "ethusdt"}
    assert set(autogen.DEFAULT_ASSETS) == (
        set(autogen.LOOP_ASSETS) | set(autogen.CEX_ASSETS))


def test_run_cycle_default_selects_both_legs(tmp_path):
    now = 1_767_000_000.0
    _seed_registry(tmp_path)

    def fetch(symbol, count):
        # CEX bars are true UTC; MT5 bars run on the stamped clock.
        last = now if symbol.endswith("USDT") else (
            now + autogen.STAMP_OFFSET)
        return [{"time": float(last - (count - 1 - i) * 60),
                 "open": 1.0, "high": 1.0, "low": 1.0,
                 "close": 1.0} for i in range(count)]

    code, summary = autogen.run_cycle(
        tmp_path, REPO_ROOT, Path("python.exe"),
        count=3, dry_run=True, now=now,
        fetch_fn=fetch, lab_fn=_fake_lab_factory())
    assert code == 0
    assert set(summary["assets"]) == set(autogen.DEFAULT_ASSETS)
    assert summary["evaluated_assets"] == 24
    assert summary["assets"]["btcusdt"]["venue"] == "cex"
    assert summary["assets"]["ethusdt"]["venue"] == "cex"
    assert summary["assets"]["btcusd"]["venue"] == "mt5"


# ------------------------------------------------------------ CEX leg (§15)

def _fake_cex_fetch_factory(now):
    """CEX-clock bars: last bar at true UTC (no MT5 +3600 s stamp)."""
    def fetch(symbol, count):
        last = now
        return [{"time": float(last - (count - 1 - i) * 60), "open": 1.0,
                 "high": 1.0, "low": 1.0, "close": 1.0}
                for i in range(count)]
    return fetch


def _okx_history_fake(monkeypatch, *, newest_ms, total=3000, inclusive=True):
    """Fake OKXVenue._request serving M1 history-candles, newest first.

    Returns (all_timestamps_ms, calls): ``inclusive`` models the real
    API returning the cursor bar again on the next page, which the
    fetcher must dedupe.
    """
    from execution.cex.venues import OKXVenue

    all_ts = [newest_ms - i * 60000 for i in range(total)]
    calls = []

    def fake_request(self, method, url, **kwargs):
        calls.append(url)
        assert "history-candles" in url
        after = None
        if "after=" in url:
            after = int(url.split("after=")[1].split("&")[0])
        if after is None:
            window = all_ts[:300]
        elif inclusive:
            window = [t for t in all_ts if t <= after][:300]
        else:
            window = [t for t in all_ts if t < after][:300]
        rows = [[str(t), "50000", "50000", "50000", "50000", "1.5"]
                for t in window]
        return {"code": "0", "msg": "", "data": rows}

    monkeypatch.setattr(OKXVenue, "_request", fake_request)
    return all_ts, calls


def test_fetch_okx_candles_pages_ten_to_3000(monkeypatch):
    newest_ms = 1767000000000
    _all_ts, calls = _okx_history_fake(monkeypatch, newest_ms=newest_ms,
                                       total=3000, inclusive=True)
    bars = autogen.fetch_okx_candles("btcusdt", 3000)
    assert len(bars) == 3000
    times = [b["time"] for b in bars]
    assert times == sorted(times) and len(set(times)) == 3000
    assert times[0] == (newest_ms - 2999 * 60000) / 1000
    assert times[-1] == newest_ms / 1000
    assert all(set(b) == {"time", "open", "high", "low", "close",
                          "volume", "tick_volume"} for b in bars)
    assert len(calls) == 11  # 10 full pages + 1 tail page (inclusive cursor)


def test_fetch_okx_candles_exclusive_cursor_pages_ten(monkeypatch):
    newest_ms = 1767000000000
    _all_ts, calls = _okx_history_fake(monkeypatch, newest_ms=newest_ms,
                                       total=3000, inclusive=False)
    bars = autogen.fetch_okx_candles("btcusdt", 3000)
    assert len(bars) == 3000
    assert len(calls) == 10


def test_fetch_okx_candles_short_window_raises(monkeypatch):
    from execution.cex.venues import OKXVenue

    rows = [[str(1767000000000 - i * 60000), "1", "1", "1", "1", "1"]
            for i in range(100)]
    monkeypatch.setattr(
        OKXVenue, "_request",
        lambda self, method, url, **kwargs: {"code": "0", "msg": "",
                                             "data": rows})
    with pytest.raises(RuntimeError, match="OKX returned 100 bars"):
        autogen.fetch_okx_candles("btcusdt", 3000)


def test_fetch_okx_candles_nonzero_code_raises(monkeypatch):
    from execution.cex.venues import OKXVenue

    monkeypatch.setattr(
        OKXVenue, "_request",
        lambda self, method, url, **kwargs: {"code": "50114",
                                             "msg": "Invalid", "data": []})
    with pytest.raises(RuntimeError, match="OKX returned 0 bars"):
        autogen.fetch_okx_candles("btcusdt", 3000)


def test_fetch_okx_candles_unknown_asset_raises():
    with pytest.raises(RuntimeError, match="not a CEX asset"):
        autogen.fetch_okx_candles("eurusd", 10)


def test_bar_window_cex_offset_zero_accepts_fresh_okx_bar():
    now = 1_767_000_000.0
    info = autogen.check_bar_window(_bars(3000, now), "btcusdt", 3000,
                                    now=now, clock_offset_s=0)
    assert info["count"] == 3000 and info["age_s"] == 0.0


def test_bar_window_cex_offset_zero_refuses_future_bar():
    now = 1_767_000_000.0
    last = now + autogen.FUTURE_TOLERANCE_S + 60
    with pytest.raises(ValueError, match="ahead of the stamped clock"):
        autogen.check_bar_window(_bars(3000, last), "btcusdt", 3000,
                                 now=now, clock_offset_s=0)
    # The same bar is fine on the MT5 stamped clock (the offset matters).
    info = autogen.check_bar_window(_bars(3000, last), "btcusdt", 3000,
                                    now=now)
    assert info["count"] == 3000


def test_bar_window_btcusdt_counts_as_crypto_for_max_age():
    now = 1_767_000_000.0
    last = now - 3 * 3600  # 3h old: past the 2h crypto window, inside 7d forex
    with pytest.raises(ValueError, match="feed is stale"):
        autogen.check_bar_window(_bars(3000, last), "btcusdt", 3000,
                                 now=now, clock_offset_s=0)


def test_run_cycle_cex_asset_tags_venue_and_passes_it_to_lab(tmp_path):
    now = 1_767_000_000.0
    _seed_registry(tmp_path)
    seen = {}

    def lab_spy(repo_root, venv_python, csv_path, asset, data_dir,
                venue="mt5", timeframe="M15"):
        seen["venue"] = venue
        seen.setdefault("timeframes", []).append(timeframe)
        inner = _fake_lab_factory()
        return inner(repo_root, venv_python, csv_path, asset, data_dir,
                     venue=venue, timeframe=timeframe)

    code, summary = autogen.run_cycle(
        tmp_path, REPO_ROOT, Path("python.exe"),
        assets=["btcusdt"], count=3, dry_run=True, now=now,
        fetch_fn=_fake_cex_fetch_factory(now), lab_fn=lab_spy)
    assert code == 0
    assert summary["assets"]["btcusdt"]["status"] == "evaluated"
    assert summary["assets"]["btcusdt"]["venue"] == "cex"
    assert seen["venue"] == "cex"
    # CEX generation frames are M15+H1, never M1 (wider-stop design).
    assert seen["timeframes"] == ["M15", "H1"]
    assert set(summary["assets"]["btcusdt"]["timeframes"]) == {"M15", "H1"}
    reg = StrategyRegistry(str(tmp_path / "registry.json"))
    reg.load()
    assert reg.get("btcusdt:autogen_fake:v1").venue == "cex"


def test_run_cycle_cex_uses_true_utc_clock(tmp_path):
    # A bar 30 min ahead of true UTC is a future bar on the CEX clock
    # (offset 0) but fine on the MT5 stamped clock (+3600 s). If the
    # cycle wrongly applied STAMP_OFFSET to a CEX asset, this would
    # evaluate instead of skipping.
    now = 1_767_000_000.0
    _seed_registry(tmp_path)

    def fetch(symbol, count):
        last = now + 1800
        return [{"time": float(last - (count - 1 - i) * 60), "open": 1.0,
                 "high": 1.0, "low": 1.0, "close": 1.0}
                for i in range(count)]

    code, summary = autogen.run_cycle(
        tmp_path, REPO_ROOT, Path("python.exe"),
        assets=["btcusdt"], count=3, dry_run=True, now=now,
        fetch_fn=fetch, lab_fn=_fake_lab_factory())
    assert code == 2
    assert summary["assets"]["btcusdt"]["status"] == "skipped"
    assert summary["assets"]["btcusdt"]["venue"] == "cex"


def test_run_cycle_rejects_venue_mismatch(tmp_path):
    _seed_registry(tmp_path)
    with pytest.raises(ValueError, match="do not belong to venue"):
        autogen.run_cycle(tmp_path, REPO_ROOT, Path("python.exe"),
                          assets=["btcusdt"], count=3, venue="mt5")
    with pytest.raises(ValueError, match="do not belong to venue"):
        autogen.run_cycle(tmp_path, REPO_ROOT, Path("python.exe"),
                          assets=["btcusd"], count=3, venue="cex")


def test_run_all_venue_cex_registers_cex_entries(tmp_path):
    _synthetic_csv(tmp_path / "btcusdt.csv")
    summary = run_all(source="csv", count=3000,
                      csv_path=tmp_path / "btcusdt.csv",
                      output_dir=tmp_path, assets=["btcusdt"],
                      generation_guard=True, venue="cex",
                      timeframe="M15")
    assert summary["assets"]["btcusdt"]["bar_count"] == 3000
    reg = StrategyRegistry(tmp_path / "registry.json")
    reg.load()
    entries = reg.list()
    assert entries
    assert all(e.venue == "cex" for e in entries)
    assert all(e.asset == "BTCUSDT" for e in entries)
    # Timeframe identity + fee-assumption tag on every CEX entry.
    assert all(e.strategy_id.endswith(":m15") for e in entries)
    assert all(e.cost_model is not None
               and e.cost_model["fee_mode"] == "taker"
               for e in entries)


def test_sync_registry_entry_venue_mismatch_raises():
    reg = StrategyRegistry()
    with pytest.raises(ValueError, match="belongs to venue"):
        _sync_registry_entry(reg, "btcusdt:ict_liquidity_sweep_reversal:v0:m15",
                             "h", StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL,
                             "BTCUSDT", _report("btcusdt:ict_liquidity_sweep_reversal:v0:m15", True),
                             generation_guard=True, venue="mt5")
    assert reg.get("btcusdt:ict_liquidity_sweep_reversal:v0:m15") is None


def test_sync_registry_entry_cex_registers_with_venue():
    reg = StrategyRegistry()
    _sync_registry_entry(reg, "btcusdt:ict_liquidity_sweep_reversal:v0:m15",
                         "h", StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL,
                         "BTCUSDT", _report("btcusdt:ict_liquidity_sweep_reversal:v0:m15", True),
                         generation_guard=True, venue="cex")
    entry = reg.get("btcusdt:ict_liquidity_sweep_reversal:v0:m15")
    assert entry.venue == "cex"
    assert entry.stage is PromotionStage.CANDIDATE
