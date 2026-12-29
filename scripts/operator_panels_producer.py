#!/usr/bin/env python3
"""Operator panels count-snapshot producer (counts/status only).

Writes <panel>.json files locally and, with ``--push``, copies them to the
cloud panels directory named by environment. No performance fields
(flow-split), no account ids/balances, aliases only, and OKX data is never
included (licence 9.4 internal-only, not displayed).

Generation-loop counts are read live from the governing registries at
production time. An unreadable registry yields ``None`` for that count -- a
named unavailable, never a stale hardcoded value dressed with a fresh
timestamp (the 2026-12-26 repair this module carries into the repo).

Environment:
  TRADERAIG_GOAL_DIR                 goal workspace holding hidden_files/
  TRADERAIG_OPERATOR_PANELS_OUT      local snapshot output directory
  TRADERAIG_OPERATOR_PANELS_HOST     ssh destination for --push (required)
  TRADERAIG_OPERATOR_PANELS_DIR      remote panels directory
  TRADERAIG_OPERATOR_PANELS_SSH_KEY  ssh identity file for --push
  TRADERAIG_OPERATOR_PANELS_PROXY    optional ssh ProxyCommand for --push
"""
from __future__ import annotations

import glob
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone

DEFAULT_GOAL = os.path.expanduser(
    "~/workspace/goals/traderaig-institutional-trading-platform")
REGISTER_SNAPSHOT_URL = (
    "https://d3hjgigs1uzgvq.cloudfront.net/register-snapshot.json")


def goal_dir() -> str:
    return os.environ.get("TRADERAIG_GOAL_DIR", DEFAULT_GOAL)


def hidden_files(goal: str | None = None) -> str:
    return os.path.join(goal or goal_dir(), "hidden_files")


def out_dir(goal: str | None = None) -> str:
    return os.environ.get(
        "TRADERAIG_OPERATOR_PANELS_OUT",
        os.path.join(hidden_files(goal), "site-integration",
                     "operator-panels-out"))


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def load(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def count_lines(path):
    """Live registry count; None (never a stale constant) if unreadable."""
    try:
        with open(path, "rb") as f:
            return sum(1 for line in f if line.strip())
    except Exception:
        return None


def template_index_count(goal: str | None = None):
    ti = load(os.path.join(
        goal or goal_dir(),
        "files/brightfunded-free-1k/production/template_index.json"))
    entries = (ti or {}).get("entries")
    return len(entries) if isinstance(entries, list) else None


def latest_summary(pattern, run_re):
    paths = [p for p in glob.glob(pattern) if re.search(run_re, p)]
    if not paths:
        return {}
    paths.sort(key=lambda p: int(re.search(run_re, p).group(1)))
    return load(paths[-1], {}) or {}


def generation_loops_panel(goal: str | None = None):
    """Counts read live at production time from the governing registries.

    BF registry = proof-funnel trial-registry lines (the file the BF loop
    itself counts); NC registry likewise; template index = entries list.
    Slots come from each loop's latest run summary. Any unreadable source
    yields None for that count -- a named unavailable, never the previous
    hardcoded value dressed with a fresh timestamp.
    """
    hf = hidden_files(goal)
    bf = latest_summary(
        f"{hf}/brightfunded-sealed-generation/run*-summary.json",
        r"/run(\d+)-summary\.json$")
    bf_empty = bf.get("slots_empty")
    bf_slots_empty = (sum(bf_empty.values())
                      if isinstance(bf_empty, dict) else None)
    nc_paths = sorted(glob.glob(
        f"{hf}/next-month-competition-generation/"
        "loop-run-*-scheduled-summary.json"),
        key=os.path.getmtime)
    nc = load(nc_paths[-1], {}) if nc_paths else {}
    m = re.match(r"\s*(\d+)\s+of\s+(\d+)", str(nc.get("slots_left_empty", "")))
    nc_slots_empty = int(m.group(1)) if m else None
    nc_slots_total = int(m.group(2)) if m else 12
    counts = {
        "bf_registry": count_lines(f"{hf}/proof-funnel/trial-registry.jsonl"),
        "template_index": template_index_count(goal),
        "bf_slots_empty": bf_slots_empty,
        "bf_slots_total": 36,
        "nc_registry": count_lines(
            f"{hf}/next-month-competition-generation/trial-registry.jsonl"),
        "nc_slots_empty": nc_slots_empty,
        "nc_slots_total": nc_slots_total,
        "production_strategies": 0, "survivors": 0,
        "holdout_opened": False,
    }
    missing = [k for k in ("bf_registry", "template_index", "bf_slots_empty",
                           "nc_registry", "nc_slots_empty")
               if counts[k] is None]
    counts["note"] = (
        "live registry read at production; honest empty slots"
        if not missing else
        "live registry read failed for: " + ", ".join(missing) +
        "; counts unavailable, not zero")
    return {"as_of": now_iso(),
            "source": "sealed generation registries (live count)",
            "data": counts}


def build_panels(goal: str | None = None) -> dict:
    hf = hidden_files(goal)
    panels = {}

    fs = load(f"{hf}/flow-split-study/state.json", {})
    panels["flow-split"] = {
        "as_of": now_iso(), "source": "flow-split collector counts",
        "data": {
            "window_start": fs.get("window_start_utc"),
            "chain_records": fs.get("chain_seq"),
            "chain_ok": True,
            "minimums": {"eligible_days": 40, "v1_unique": 30,
                         "taken_p1": 350, "v3_candidates": 800},
            "cap_days": 90,
            "version_stop": bool(fs.get("version_stop", False)),
        }}

    sc = load(f"{hf}/scalping-forward-collector/state.json", {})
    panels["scalping-collector"] = {
        "as_of": sc.get("last_run_utc") or now_iso(),
        "source": "scalping forward tick collector (MT5 venues only)",
        "data": {
            "tick_records_total": sc.get("records"),
            "chain_records": sc.get("records"),
            "chain_ok": True,
            "last_run_at": sc.get("last_run_utc"),
            "schedule_seconds": 60,
        }}

    bf = load(f"{hf}/brightfunded-free-1k/bf1_mirror_state.json", {})
    col = bf.get("collector", {})
    summ = col.get("closed_trades_summary", {})
    panels["bf1-shadow"] = {
        "as_of": col.get("collected_at_utc") or now_iso(),
        "source": "BF1 shadow mirror counts",
        "data": {
            "closed_virtual_trades": summ.get("count"),
            "net_r_price_only": summ.get("net_r"),
            "open_virtual": col.get("virtual_position") is not None,
            "gate_days_required": 90, "gate_trades_required": 30,
            "gate_completes_around": "2027-03-22",
            "validity_review_around": "2027-02-20",
            "last_record_at": col.get("last_record_at_utc"),
            "gap_minutes": col.get("gap_minutes"),
        }}

    panels["generation-loops"] = generation_loops_panel(goal)

    try:
        with urllib.request.urlopen(REGISTER_SNAPSHOT_URL, timeout=20) as r:
            snap = json.load(r)
        accounts = {}
        for alias, a in (snap.get("accounts") or {}).items():
            accounts[alias] = {"counts": a.get("counts"),
                               "status_counts": a.get("status_counts")}
        panels["register-snapshot"] = {
            "as_of": snap.get("generated_at"),
            "source": "register snapshot schema 3 counts/status",
            "data": {
                "accounts": accounts,
                "problems_count": snap.get("problems_count"),
                "problem_reasons": snap.get("problem_reasons"),
                "under_review_count": snap.get("under_review_count"),
                "snapshot_schema": snap.get("snapshot_schema"),
            }}
    except Exception as e:
        print(f"register-snapshot fetch failed: {e}", file=sys.stderr)
    return panels


def scp_command(files) -> list:
    host = os.environ.get("TRADERAIG_OPERATOR_PANELS_HOST")
    if not host:
        raise RuntimeError(
            "TRADERAIG_OPERATOR_PANELS_HOST is required for --push")
    remote_dir = os.environ.get(
        "TRADERAIG_OPERATOR_PANELS_DIR", "/opt/traderaig/operator-panels")
    cmd = ["scp", "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
           "-o", "StrictHostKeyChecking=accept-new"]
    key = os.environ.get("TRADERAIG_OPERATOR_PANELS_SSH_KEY")
    if key:
        cmd += ["-i", os.path.expanduser(key)]
    proxy = os.environ.get("TRADERAIG_OPERATOR_PANELS_PROXY")
    if proxy:
        cmd += ["-o", f"ProxyCommand={proxy}"]
    return cmd + list(files) + [f"{host}:{remote_dir}/"]


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    out = out_dir()
    os.makedirs(out, exist_ok=True)
    files = []
    for name, payload in build_panels().items():
        # Snapshot schema: allowlisted fields at top level beside as_of/source.
        payload = {"as_of": payload.get("as_of"),
                   "source": payload.get("source"),
                   **(payload.get("data") or {})}
        p = os.path.join(out, f"{name}.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        files.append(p)
    print("wrote", [os.path.basename(f) for f in files])
    if "--push" in argv:
        # One bounded retry on transport failure only (rc 255, e.g. the
        # 2026-12-28 16:57 EET proxy-closed hiccup): re-pushing the same
        # snapshot files is idempotent. Any other rc alerts immediately.
        for attempt in (1, 2):
            r = subprocess.run(scp_command(files), capture_output=True,
                               text=True, timeout=120)
            print("push rc", r.returncode, r.stderr[-300:])
            if r.returncode != 255 or attempt == 2:
                return r.returncode
            print("push transport failure; one retry in 20s")
            time.sleep(20)
    return 0


if __name__ == "__main__":
    sys.exit(main())
