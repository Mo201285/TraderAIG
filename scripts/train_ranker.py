"""Train the candidate-ranker (machine-learning-integration bundle §5.1).

Weekly automatic OFFLINE batch on the device -- this script is the batch.
It never trains during a trading cycle, never calls a live endpoint, never
touches the engine, the rail flag, live authorization, or the cloud, and
never writes to the strategy registry.

WHAT IT DOES
    1. Freeze a snapshot: registry entries + the lab run metadata + the
       Dec 3 retest verdicts (+ an optional read-only PG extract of live
       round trips / experiences / vetoes behind --pg). The snapshot is
       canonical JSON; its SHA-256 is recorded in the model record. The
       training reads ONLY the snapshot file, never the live DB.
    2. Train the ranker (logistic regression, pinned scikit-learn) on the
       labeled registry history: label = passed the 7 gates in the
       validation attached to the entry; features = candidate attributes +
       live per-asset aggregates (leakage-safe -- see ranker.py).
    3. Evaluate out-of-sample on the time-ordered test window: the Dec 3
       retest verdicts (train on data up to 2026-12-01, test on the Dec 3
       window). Acceptance = AUC >= 0.6 AND calibration error <= 0.15.
    4. Report the verdict. With --apply, register the model (RESEARCH
       stage) in the model registry with its snapshot hash and OOS metrics
       attached -- accepted or not, the attempt is on record. A model that
       is not accepted stays in research and ranks nothing; promotion is a
       separate governed ReviewLoop action.

USAGE
    # Dry-run (default): freeze, train, evaluate, report. Registers nothing.
    python -m scripts.train_ranker --data-dir research/strategy_lab/data
    # Same, plus the read-only live extract from PostgreSQL:
    python -m scripts.train_ranker --pg
    # Register the trained model (RESEARCH stage) in the model registry:
    python -m scripts.train_ranker --apply

WHAT IT NEVER DOES
    It never trains on the 30 November trips alone (the training rows are
    the lab's labeled validation history); it never uses random k-fold or
    hypothetical-profit metrics (rejected by the bundle); it never installs
    anything (a missing scikit-learn fails closed with a clear message);
    it never touches ai/dspy/ and never makes a network call.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from research.strategy_lab import ranker as ranker_mod  # noqa: E402
from research.strategy_lab.model_registry import (  # noqa: E402
    MODEL_ID, ModelRegistry)

DEFAULT_DATA_DIR = REPO_ROOT / "research" / "strategy_lab" / "data"
DEFAULT_REGISTRY_PATH = DEFAULT_DATA_DIR / "model_registry.json"
DEFAULT_SNAPSHOT_DIR = DEFAULT_DATA_DIR / "snapshots"

#: Live-extract cutoff, 2026-12-01 00:00 UTC (epoch seconds). The test
#: window starts at the validation end (2026-12-01 00:39, MT5-stamped),
#: so live aggregates must only include executions recorded BEFORE the
#: test window: the 30 November trips are all closed before this cutoff,
#: and nothing at or after it may leak into a feature. The cutoff is
#: recorded in the snapshot manifest so the claim is checkable
#: (charter road step 3, fix (a)).
LIVE_CUTOFF_EPOCH = 1796083200.0
LIVE_CUTOFF_ISO = "2026-12-01T00:00:00Z"

# The time-ordered test window (bundle §3.6): the merged retest
# verdicts (scripts/merge_retest_verdicts.py), stored as the retest
# summary. Only strategies with a retest verdict are test rows; their
# features come from the registry entry (the Nov 30 validation, before
# the retest window). The window is whatever the latest merged cycle
# qualifies -- the Dec 4 merge holds 57 in-registry test rows, up from
# the Dec 3 cycle's 4; the OOS numbers are reported with the window
# size every run, and a small window is still a small window.
RETEST_FILENAME = "retest_mt5_dec3.json"


def _canonical_json(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":")).encode("utf-8")


def _read_registry_entries(data_dir: Path) -> list:
    """Read the lab registry, tolerating the file's known trailing garbage
    (a partial second document after the array -- pre-existing file issue,
    flagged in the training report; the loader reads the first document
    only and records the anomaly in the snapshot manifest)."""
    path = data_dir / "registry.json"
    text = path.read_text(encoding="utf-8")
    decoder = json.JSONDecoder()
    entries, end = decoder.raw_decode(text)
    trailing = text[end:].strip()
    return entries, bool(trailing)


def _read_retest_verdicts(data_dir: Path) -> dict:
    """Dec 3 retest verdicts: {strategy_id: {"passed": bool, ...}}.

    The retest summary must sit beside the lab data
    (``<data-dir>/retest_mt5_dec3.json``) or be pointed at with --retest.
    The script never reaches for a hardcoded operator path: a ranker with
    no OOS window cannot be evaluated, and an unevaluated model cannot be
    accepted, so a missing file refuses loudly instead of silently
    training on a different window.
    """
    candidate = data_dir / RETEST_FILENAME
    if candidate.exists():
        raw = json.loads(candidate.read_text(encoding="utf-8"))
        results = raw.get("results") or raw
        if isinstance(results, dict):
            return {sid: {"passed": bool(v.get("passed")),
                          "trades": v.get("trades"),
                          "expected_value": v.get("expected_value")}
                    for sid, v in results.items()
                    if isinstance(v, dict) and "passed" in v}, str(candidate)
    return {}, ""


def _veto_strategy_id(raw) -> str:
    """The strategy a veto belongs to, from its checks' details.

    ``risk_vetoes.candidate_id`` holds a decision UUID, not a strategy
    id, so the veto feature cannot join on it. The only stored link is
    inside ``checks_json``: the ``strategy_gate`` check's detail carries
    ``strategy_id`` when the gate knew the strategy. A veto with no
    strategy_id in any check detail is unattributable -- counted, never
    invented. ``checks_json`` arrives as a parsed list (JSONB) or a
    JSON string (TEXT), and a detail may carry the key with a None
    value, which is also unattributable. A strategy_id found on a check
    other than ``strategy_gate`` is accepted as a fallback (the probe
    found the key on exactly one check per veto).
    """
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return ""
    items = data if isinstance(data, list) else [data]
    fallback = ""
    for item in items:
        if not isinstance(item, dict):
            continue
        detail = item.get("detail") or {}
        if not isinstance(detail, dict) or "strategy_id" not in detail:
            continue
        value = detail.get("strategy_id")
        if isinstance(value, str) and value.strip():
            if str(item.get("name") or "") == "strategy_gate":
                return value.strip()
            if not fallback:
                fallback = value.strip()
    return fallback


def _live_extract_pg(env_path: str | None = None,
                     cutoff: float = LIVE_CUTOFF_EPOCH,
                     engine=None, registry_ids=None) -> dict:
    """Read-only live aggregates from PostgreSQL (experiences, vetoes,
    closed round trips per asset). SELECT only; never writes. Requires the
    device .env to be loaded BEFORE importing persistence.db.

    The .env lives with the LIVE checkout (C:\\projac\\TraderAIG\\.env);
    a dev worktree (device-main) has none, so loading the worktree's
    .env would silently fall back to the stale SQLite file and freeze an
    empty live section. The lookup order is: --env-path, the worktree
    .env when it exists, then the live checkout .env. The engine must
    resolve to PostgreSQL or the extract refuses -- a silent SQLite
    fallback would freeze wrong data and call it live.

    ``cutoff`` (epoch seconds) is the live-extract date cutoff: only
    executions recorded BEFORE it enter the snapshot, so no feature is
    computed from the test window itself (fix (a)). ``engine`` and
    ``registry_ids`` are injection points for tests; production always
    resolves the real engine and the registry's strategy ids, and the
    veto attribution is classified against them (fix (b)).
    """
    if engine is None:
        import dotenv
        candidates = []
        if env_path:
            candidates.append(Path(env_path))
        candidates.append(REPO_ROOT / ".env")
        candidates.append(Path(r"C:\projac\TraderAIG\.env"))
        env_used = None
        for candidate in candidates:
            if candidate.exists():
                dotenv.load_dotenv(candidate)
                env_used = str(candidate)
                break
        if env_used is None:
            raise ValueError(
                "refusing the live extract: no .env found (looked for "
                "--env-path, the worktree .env, and the live checkout .env)")
        from persistence.db import engine
    else:
        env_used = "injected engine (test)"
    if engine.url.get_backend_name() != "postgresql":
        raise ValueError(
            "refusing the live extract: the engine resolved to "
            f"{engine.url.get_backend_name()}, not postgresql -- refusing "
            "a silent SQLite fallback")
    from sqlalchemy import text
    live = {"trips_by_asset": {}, "vetoes_by_strategy": {},
            "veto_attribution": {"attributed": 0, "unattributed": 0,
                                 "unknown_strategy": 0},
            "experiences_by_candidate": {}, "env_used": env_used,
            "live_cutoff_epoch": cutoff, "live_cutoff_iso": LIVE_CUTOFF_ISO}
    with engine.begin() as conn:
        trips = conn.execute(text(
            "SELECT symbol, COUNT(*), "
            "AVG(CASE WHEN net_pnl > 0 THEN 1.0 ELSE 0.0 END), "
            "AVG(net_pnl) FROM round_trips "
            "WHERE status = 'closed' AND closed_at < :cutoff "
            "GROUP BY symbol"), {"cutoff": cutoff}).fetchall()
        for symbol, n, win_rate, ev in trips:
            live["trips_by_asset"][symbol] = {
                "trips": int(n),
                "win_rate": round(float(win_rate or 0.0), 4),
                "ev": round(float(ev or 0.0), 4),
            }
        vetoes = conn.execute(text(
            "SELECT recorded_at, checks_json FROM risk_vetoes "
            "WHERE recorded_at < :cutoff"), {"cutoff": cutoff}).fetchall()
        for _recorded_at, raw in vetoes:
            strategy_id = _veto_strategy_id(raw)
            if not strategy_id:
                live["veto_attribution"]["unattributed"] += 1
                continue
            if registry_ids is not None and strategy_id not in registry_ids:
                live["veto_attribution"]["unknown_strategy"] += 1
                continue
            live["veto_attribution"]["attributed"] += 1
            live["vetoes_by_strategy"][strategy_id] = (
                live["vetoes_by_strategy"].get(strategy_id, 0) + 1)
        experiences = conn.execute(text(
            "SELECT candidate_id, COUNT(*) FROM experiences "
            "WHERE candidate_id IS NOT NULL AND timestamp < :cutoff "
            "GROUP BY candidate_id"), {"cutoff": cutoff}).fetchall()
        for candidate_id, n in experiences:
            live["experiences_by_candidate"][candidate_id] = int(n)
    return live


def build_snapshot(data_dir: Path, retest_path: str | None,
                   include_pg: bool, env_path: str | None = None) -> dict:
    entries, trailing_garbage = _read_registry_entries(data_dir)
    if retest_path:
        raw = json.loads(Path(retest_path).read_text(encoding="utf-8"))
        results = raw.get("results") or raw
        retest = {sid: {"passed": bool(v.get("passed")),
                        "trades": v.get("trades"),
                        "expected_value": v.get("expected_value")}
                  for sid, v in results.items()
                  if isinstance(v, dict) and "passed" in v}
        retest_source = retest_path
    else:
        retest, retest_source = _read_retest_verdicts(data_dir)
    if not retest:
        raise ValueError(
            "refusing to train: no retest verdicts found (looked in "
            f"{data_dir / RETEST_FILENAME}; pass --retest to point at the "
            "retest summary); a ranker with no OOS window cannot be "
            "evaluated")
    results_path = data_dir / "results.json"
    run_meta = {}
    if results_path.exists():
        run = json.loads(results_path.read_text(encoding="utf-8"))
        run_meta = {"run_id": run.get("run_id"), "ran_at": run.get("ran_at"),
                    "source": run.get("source"), "count": run.get("count")}
    live = _live_extract_pg(env_path, registry_ids={
        e.get("strategy_id") for e in entries
        if e.get("strategy_id")}) if include_pg else {}
    snapshot = {
        "built_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "registry_entries": entries,
        "run_meta": run_meta,
        "retest_verdicts": retest,
        "retest_source": retest_source,
        "live": live,
        "live_included": bool(include_pg),
        "registry_trailing_garbage": trailing_garbage,
        "bar_source": "mt5",
    }
    snapshot["snapshot_hash"] = hashlib.sha256(
        _canonical_json({k: v for k, v in snapshot.items()
                         if k != "snapshot_hash"})).hexdigest()
    return snapshot


def _live_assets_for_snapshot(snapshot: dict) -> dict:
    """Per-asset live aggregates for feature extraction, from the frozen
    snapshot only. Vetoes are counted per strategy (from the
    ``strategy_gate`` check detail -- see _veto_strategy_id) and summed
    per asset through the registry entries' strategy ids. Vetoes with no
    strategy id, or a strategy id outside the registry, stay out of the
    per-asset totals and are accounted in the snapshot's
    ``live.veto_attribution`` instead of silently dropped."""
    live = snapshot.get("live") or {}
    assets: dict = {}
    for symbol, agg in (live.get("trips_by_asset") or {}).items():
        assets[symbol] = {"trips": agg.get("trips", 0),
                          "win_rate": agg.get("win_rate", 0.0),
                          "ev": agg.get("ev", 0.0),
                          "vetoes": 0}
    vetoes = live.get("vetoes_by_strategy") or {}
    entries = {e.get("strategy_id"): e
               for e in snapshot.get("registry_entries") or []}
    for strategy_id, count in vetoes.items():
        entry = entries.get(strategy_id)
        if entry is None:
            continue
        asset = str(entry.get("asset") or "").strip().upper()
        if not asset:
            continue
        assets.setdefault(asset, {"trips": 0, "win_rate": 0.0, "ev": 0.0,
                                  "vetoes": 0})
        assets[asset]["vetoes"] += int(count)
    return assets


def build_rows(snapshot: dict):
    """Train rows (registry history) and OOS test rows (merged retest
    window)."""
    live_assets = _live_assets_for_snapshot(snapshot)
    entries = snapshot["registry_entries"]
    train_rows = []
    for entry in entries:
        validation = entry.get("validation") or {}
        if "passed" not in validation:
            continue
        train_rows.append({
            "candidate_id": entry.get("strategy_id", ""),
            "features": ranker_mod.extract_candidate_features(
                entry, live_assets),
            "label": bool(validation.get("passed")),
        })
    by_id = {e.get("strategy_id"): e for e in entries}
    test_rows = []
    for strategy_id, verdict in snapshot["retest_verdicts"].items():
        entry = by_id.get(strategy_id)
        if entry is None:
            continue
        test_rows.append({
            "candidate_id": strategy_id,
            "features": ranker_mod.extract_candidate_features(
                entry, live_assets),
            "label": bool(verdict.get("passed")),
        })
    return train_rows, test_rows


def retrain_from_snapshot(snapshot: dict):
    """Deterministic retrain from a frozen snapshot: same snapshot +
    same code + random_state=7 reproduces the model. The registry
    stores metadata, never a pickled model, so this is the only
    persistence story: a model IS its snapshot hash plus this function.
    Returns ``(model, oos_metrics, train_rows, test_rows)``."""
    train_rows, test_rows = build_rows(snapshot)
    model = ranker_mod.train_ranker(train_rows)
    oos_metrics = ranker_mod.evaluate_oos(model, test_rows)
    return model, oos_metrics, train_rows, test_rows


def find_snapshot(snapshot_dir: Path, snapshot_hash: str) -> dict:
    """Load a snapshot by hash from the snapshot dir (fail-closed).

    Snapshot files are named ``<date>_<hash8>.json``; the full hash
    inside must match, or the file is not the snapshot the model was
    trained on and ranking from it is refused.
    """
    for path in sorted(Path(snapshot_dir).glob(
            f"*_{snapshot_hash[:8]}.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        if raw.get("snapshot_hash") == snapshot_hash:
            return raw
    raise ValueError(
        f"refusing to rank: no snapshot {snapshot_hash} in "
        f"{snapshot_dir} -- a model without its training snapshot "
        "cannot be retrained, so it ranks nothing")


def _next_version(registry: ModelRegistry, model_id: str) -> str:
    today = datetime.date.today().isoformat()
    n = 1
    while registry.get_model(model_id, f"{today}-v{n}") is not None:
        n += 1
    return f"{today}-v{n}"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Train the candidate-ranker (offline weekly batch).")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--retest", type=str, default=None,
                        help="path to the retest verdicts JSON (a merged "
                             "cycle file from "
                             "scripts/merge_retest_verdicts.py)")
    parser.add_argument("--snapshot-dir", type=Path,
                        default=DEFAULT_SNAPSHOT_DIR)
    parser.add_argument("--model-registry", type=Path,
                        default=DEFAULT_REGISTRY_PATH)
    parser.add_argument("--pg", action="store_true",
                        help="include the read-only PG live extract "
                             "(experiences, vetoes, closed round trips)")
    parser.add_argument("--env-path", type=str, default=None,
                        help="device .env to load for the --pg extract "
                             "(default: worktree .env, else the live "
                             "checkout .env)")
    parser.add_argument("--apply", action="store_true",
                        help="register the trained model (RESEARCH stage) "
                             "in the model registry; without it, dry-run")
    parser.add_argument("--rank-queue", action="store_true",
                        help="rank the candidate-stage queue with the "
                             "ACTIVE APPROVED model (retrained from its "
                             "snapshot); with no approved model print the "
                             "unranked queue and exit 0")
    args = parser.parse_args(argv)

    if args.rank_queue:
        return _rank_queue(args)

    snapshot = build_snapshot(args.data_dir, args.retest, args.pg,
                              args.env_path)
    snapshot_hash = snapshot["snapshot_hash"]
    snapshot_dir = args.snapshot_dir
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    snapshot_path = (snapshot_dir /
                     f"{datetime.date.today().isoformat()}_{snapshot_hash[:8]}.json")
    snapshot_path.write_text(
        json.dumps(snapshot, indent=2, ensure_ascii=False), encoding="utf-8")

    train_rows, test_rows = build_rows(snapshot)
    print(f"snapshot: {snapshot_path}")
    print(f"snapshot hash: {snapshot_hash}")
    print(f"registry trailing garbage in source file: "
          f"{snapshot['registry_trailing_garbage']}")
    print(f"train rows: {len(train_rows)} "
          f"({sum(1 for r in train_rows if r['label'])} passed, "
          f"{sum(1 for r in train_rows if not r['label'])} failed)")
    print(f"test rows (retest window): {len(test_rows)} "
          f"({sum(1 for r in test_rows if r['label'])} passed, "
          f"{sum(1 for r in test_rows if not r['label'])} failed)")
    print(f"live data included: {snapshot['live_included']}")
    if snapshot["live_included"]:
        print("live cutoff: "
              f"{snapshot['live'].get('live_cutoff_iso')} "
              f"(epoch {snapshot['live'].get('live_cutoff_epoch')}); "
              "veto attribution: "
              f"{snapshot['live'].get('veto_attribution')}")

    model = ranker_mod.train_ranker(train_rows)
    import sklearn
    oos_metrics = ranker_mod.evaluate_oos(model, test_rows)
    importances = ranker_mod.model_feature_importances(model)
    oos_metrics["sklearn_version"] = sklearn.__version__
    oos_metrics["snapshot_hash"] = snapshot_hash
    oos_metrics["train_rows"] = len(train_rows)
    oos_metrics["bar_source"] = "mt5"
    print("OOS metrics: " + json.dumps(oos_metrics, ensure_ascii=False))
    print("feature importances: " +
          json.dumps(importances, ensure_ascii=False))
    print(f"ACCEPTED: {oos_metrics['accepted']} "
          f"({oos_metrics['acceptance_rule']})")
    if not oos_metrics["accepted"]:
        print("NOT ACCEPTED: the model stays in research and ranks nothing.")

    if not args.apply:
        print("dry-run: nothing registered.")
        return 0

    # Engine guard (charter road step 3, fix (c)): --apply is the only
    # production path that writes to the model registry, and it must
    # never register while a live engine runs. Registration is RESEARCH
    # stage and ranks nothing, but the guard is the choke point: a model
    # registered during live trading could be promoted later without
    # anyone noticing the live state it was trained under.
    from research.strategy_lab.model_registry import model_engine_guard
    if model_engine_guard():
        print("refusing --apply: a live engine is running "
              "(model_engine_guard); registration deferred -- rerun with "
              "the engines stopped.")
        return 1

    registry = ModelRegistry(str(args.model_registry))
    registry.load()
    version = _next_version(registry, MODEL_ID)
    entry = registry.register(
        MODEL_ID, version, snapshot_hash,
        features=list(ranker_mod.FEATURE_NAMES),
        feature_importances=importances,
        oos_metrics=oos_metrics,
        bar_source="mt5",
        sklearn_version=sklearn.__version__,
        created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
    )
    print(f"registered model {entry.key} at stage "
          f"{entry.stage.value} in {args.model_registry}")
    return 0


def _rank_queue(args) -> int:
    """Rank the candidate-stage queue with the ACTIVE APPROVED model.

    The queue is the data-dir registry's candidate-stage entries, in
    registry order; the live features come from the model's training
    snapshot (frozen at training time -- the model only ever sees the
    live aggregates it was trained and evaluated on). With no approved
    active model the queue is printed unchanged (ranked_by "none") and
    the run exits 0 -- fail-closed, no behaviour change without an
    approved model. With one, the model is retrained from its own
    snapshot and the retrained OOS must still be accepted, or ranking
    is refused.
    """
    from research.strategy_lab.model_registry import ModelRegistry
    registry = ModelRegistry(str(args.model_registry))
    registry.load()
    entry = ranker_mod.active_approved_model(registry)
    entries, _trailing = _read_registry_entries(args.data_dir)
    candidates = [e for e in entries if e.get("stage") == "candidate"]
    if entry is None:
        print("no active approved model; queue unchanged (input order).")
        for e in candidates:
            print(f"  {e.get('strategy_id', '')}")
        return 0
    snapshot = find_snapshot(args.snapshot_dir,
                             entry.training_snapshot_hash)
    model, oos_metrics, _train_rows, _test_rows = retrain_from_snapshot(
        snapshot)
    if not ranker_mod.acceptance_check(oos_metrics):
        print(f"refusing to rank: the retrained model {entry.key} no "
              f"longer clears the OOS bars {oos_metrics}; it ranks "
              "nothing until it is re-evaluated.")
        return 1
    live_assets = _live_assets_for_snapshot(snapshot)
    result = ranker_mod.rank_lab_queue(
        candidates, live_assets, model=model, model_entry=entry,
        oos_metrics=oos_metrics)
    print(f"ranked by {entry.key} (snapshot "
          f"{entry.training_snapshot_hash[:8]}, "
          f"OOS AUC {oos_metrics['auc']}, calibration "
          f"{oos_metrics['calibration_error']})")
    for verdict in result["verdicts"]:
        print(f"  {verdict.candidate_id}: p={verdict.probability:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
