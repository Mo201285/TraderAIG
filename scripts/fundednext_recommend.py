#!/usr/bin/env python3
"""FundedNext on-device recommendation evaluator (thin runner over
the generalised evaluator chain, recommendations system step 2).

Evaluates the user-cleared strategies on live FundedNext M1 venue
bars from the MT5 terminal on this device and emits a bundle §7.2-shaped
entry recommendation ONLY when every gate passes. Read-only: there is
no order path anywhere in this file, no trade is placed, no account
state is written, no EA is attached to any chart.

This file is a THIN RUNNER (step 2): the evaluation itself lives in
``operations/evaluator_chain.py`` (the step-10 chain, generalised in
step 2 with per-venue adapters). What stays here is the FundedNext
shape around it: the account config, the FundedNext profile and
account dict, the output contract (``recommendations.json`` in the
run dir, refreshed by the live task), and the CLI. The gates are the
chain's -- the FundedNext terms are the profile and the account dict,
not a second evaluator:

* provider daily 5% / overall 10%, owner per-trade 1% / daily 3% /
  trailing 10% / overall-warning 7% (equity <= 93,000), sizing 1% of
  equity with the 6% nominal cap recorded, session windowed trading
  over the competition window (Dec 1 -- Dec 14 19:00 UTC),
  competition id 67, $3/lot forex+commodities commission, 5 lots
  forex / 3 lots others, max 5 open positions.

The unbreakable gate (FundedNext bundle §7.1): no recommendation
without a strategy cleared on FundedNext's own bars. The cleared file
is the sole source of permission: an entry with status "active"
(decision "cleared" or "cleared_with_conditions") may be recommended,
on its own symbol only, in its own name. An empty cleared file emits
nothing and attaches to no terminal. This script never clears,
recommends, or implies clearance for any strategy itself.

DYNAMIC ACCOUNT (user requirement, 2026-12-07): the account is a
parameter, never hardcoded. A JSON config (scripts/
fundednext_evaluator_config.json, or --config) lists accounts by
login — each with server, broker, venue, terminal path and cleared
file — and names the active one; --account selects another. When the
user registers another account, switching is a config change only:
the evaluator verifies the terminal is logged in as the CONFIGURED
login on the CONFIGURED server (path-only attach, no password ever),
discovers that account's offered pairs with symbols_get(), and
evaluates ONLY cleared strategies whose symbol the account offers.
A strategy whose symbol the account does not offer is skipped with
an explicit row ("symbol not offered"), never retried, never recorded
as a failure.

Clearance is VENUE-scoped: the cleared file must match the account's
broker + venue + server exactly (the evidence is venue bars — the
same feed for every login on that server). Its "account" field is
provenance (the account the clearance was adopted for): a different
login on the same server is evaluated, with a prominent note in the
result, not refused. A different server or venue refuses loudly
(EvalError, fail-closed).

Bars: M1 only (retest design §3.1). The cleared evidence was produced
on M1 venue bars, so the live evaluation replays M1. The forming
(incomplete) bar is dropped: a live signal must fire on the last
COMPLETED bar. A feed whose last bar is more than 15 minutes stale is
a failed read, never "no signal".

Deltas from the old standalone evaluator (step 2, documented, not
hidden) -- the gates are the same lines, the arithmetic is the
chain's:
* Risk lines are checked in the chain's step-8 order (owner daily,
  provider daily, owner overall-warning, owner trailing, provider
  overall). The old script checked provider daily, provider
  overall, owner daily, owner overall-warning, owner trailing.
  The LINES are identical (same thresholds, same absolute values
  at the $100,000 baseline); only which line is NAMED first when
  several breach at once changes.
* Sizing reports the ACTUAL floored risk (``risk_usd`` = lots x
  per-lot SL risk; ``net_ev_usd`` = ev_r x actual risk - commission),
  where the old script reported the 1% TARGET risk. At trailing
  drawdown below 5% the step-9 ladder multiplier is 1.0, so the
  LOTS are identical; ``risk_usd``/``net_ev_usd`` differ only by the
  flooring gap. This is the step-9 semantics the design adopts.
* The run is recorded (the chain's run record) -- the old script
  recorded nothing, which is why ``evaluator_runs`` was empty in
  the v7 investigation.
* The step-8 pre-trade check runs on every sized recommendation
  (the old script had none); the session window refuses a run
  after the competition closes (Dec 14 19:00 UTC).
* ``--context-file`` feeds ONLY day_start/peak into the risk
  state; open symbols/count and equity still come from the
  terminal (the chain's live context). The old script took the
  whole context from the file.
* The risk-state file keeps the script's name
  (``fundednext_evaluator_state_<login>.json``) via the chain's
  ``risk_state_file`` override, so the day-start/peak series is
  unbroken across the migration.

State files (run dir, default C:/Users/Administrator/fundednext-eval):
  recommendations.json            canonical state for the ACTIVE account
                                  (what the watch pulls via scp)
  recommendations_<login>.json    per-account copy (same content)
  fundednext_evaluator_state_<login>.json
                                  day-start / peak for the risk lines
Inputs (pushed into the run dir by the watch, hash-gated):
  cleared_strategies.json / fundednext_cleared_definitions.json
A missing input is a failed read (EvalError), never an empty evaluation.

Exit codes: 0 on a completed evaluation (even with zero
recommendations — "no signal" is a result, not a failure), 2 when a
read itself failed (bars, symbols, terminal, cleared file).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from operations.account_profile import AccountProfile  # noqa: E402
from operations.evaluator_chain import (  # noqa: E402
    ChainError,
    Mt5VenueAdapter,
    load_cleared,
    run_chain,
)

BASELINE = 100000.0
BARS_M1 = 300           # recent M1 window per symbol (features need >= 30)
MAX_OPEN_POSITIONS = 5
COMMISSION_PER_LOT = 3.0   # competition terms: $3/lot forex+commodities
FOREX_MAX_LOTS = 5.0
OTHER_MAX_LOTS = 3.0
COMPETITION_ID = 67
SESSION_START = "2026-12-01T00:00:00Z"
SESSION_END = "2026-12-14T19:00:00Z"
DEFAULT_RUN_DIR = r"C:\Users\Administrator\fundednext-eval"
DEFAULT_CONFIG_PATH = os.path.join(HERE, "fundednext_evaluator_config.json")

#: The source stamped on every recommendation this runner issues
#: (the step-2 mandatory ``source`` field).
SOURCE = "evaluator-chain:fundednext"


class EvalError(RuntimeError):
    """A read failed: the evaluation is blind, never "no signal"."""


# ---------------------------------------------------------------------------
# Config: accounts by login, active account is a pointer, never code.
# ---------------------------------------------------------------------------

def load_config(path=DEFAULT_CONFIG_PATH):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except OSError as exc:
        raise EvalError(f"config unreadable: {exc}") from exc
    except ValueError as exc:
        raise EvalError(f"config corrupt: {exc}") from exc
    if not isinstance(data, dict):
        raise EvalError("config is not an object")
    accounts = data.get("accounts")
    if not isinstance(accounts, dict) or not accounts:
        raise EvalError("config has no 'accounts' mapping")
    for login, acct in accounts.items():
        for key in ("server", "broker", "venue", "terminal_path"):
            if not acct.get(key):
                raise EvalError(
                    f"config accounts[{login!r}] missing {key!r}")
    active = data.get("active_account")
    if active not in accounts:
        raise EvalError(
            f"config active_account {active!r} is not in 'accounts'")
    return data


def resolve_account(config, login=None):
    """Return (login, account dict). --account overrides active_account."""
    login = str(login or config["active_account"])
    acct = config["accounts"].get(login)
    if acct is None:
        raise EvalError(
            f"account {login!r} is not in the config — register it there "
            f"first (known: {sorted(config['accounts'])})")
    return login, dict(acct)


def _resolve_input(path, run_dir):
    if path is None:
        return None
    if os.path.isabs(path):
        return path
    return os.path.join(run_dir, path)


def _norm_server(server):
    """Server names differ in spacing between sources: the portal and
    the cleared file write "FundedNext-Server3", the terminal reports
    "FundedNext-Server 3". Whitespace is not identity — compare
    without it. (Case is kept: it is part of the name.)"""
    return "".join(str(server or "").split())


# ---------------------------------------------------------------------------
# Inputs: definitions snapshot.
# ---------------------------------------------------------------------------

def load_definitions(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError) as exc:
        raise EvalError(f"definitions snapshot unreadable: {exc}") from exc


# ---------------------------------------------------------------------------
# The FundedNext shape around the chain: profile + account dict.
# ---------------------------------------------------------------------------

def build_profile(account, cleared_path, login):
    """The FundedNext AccountProfile, built in code: advisory, the
    competition's provider lines (daily 5% / overall 10%), the
    owner's lines (per-trade 1% / daily 3% / trailing 10% /
    overall-warning 7%), 1%-of-equity sizing with the 6% nominal
    cap recorded, session windowed trading over the competition
    window, competition id 67. ``login`` is passed separately: the
    config accounts are keyed by login and carry no login field."""
    return AccountProfile(
        name="fundednext",
        venue="mt5",
        server=account["server"],
        login=str(login),
        symbols_offered=None,
        execution_mode="advisory",
        limits_provider={"daily_pct": 5.0, "overall_pct": 10.0},
        limits_owner={"per_trade_pct": 1.0, "daily_pct": 3.0,
                      "trailing_dd_pct": 10.0,
                      "overall_warning_pct": 7.0},
        sizing_base={"basis": "equity", "risk_per_trade_pct": 1.0,
                     "nominal_cap_pct": 6.0},
        cleared_file=str(cleared_path),
        session={"mode": "trading",
                 "start": SESSION_START, "end": SESSION_END},
        competition_id=COMPETITION_ID)


def build_account_dict(account, login):
    """The chain's account dict for a FundedNext account: the venue
    connection (login/server/broker/terminal) plus the competition
    terms the MT5 adapter reads (baseline start equity, $3/lot
    commission, 5/3 lot caps, max 5 open positions). ``login`` is
    passed separately: the config accounts are keyed by login."""
    return {"login": str(login),
            "server": account["server"],
            "broker": account["broker"],
            "venue": account["venue"],
            "terminal_path": account["terminal_path"],
            "baseline": BASELINE,
            "commission_per_lot": COMMISSION_PER_LOT,
            "competition_max_lots": {"forex": FOREX_MAX_LOTS,
                                     "other": OTHER_MAX_LOTS},
            "max_open_positions": MAX_OPEN_POSITIONS}


def _risk_state_path(run_dir, login):
    """The script's risk-state file name, kept across the migration
    so the day-start/peak series is unbroken (the chain writes its
    own ``evaluator_state_<login>.json`` by default)."""
    return os.path.join(run_dir, f"fundednext_evaluator_state_{login}.json")


# ---------------------------------------------------------------------------
# Orchestration: the chain, translated back into the script's contract.
# ---------------------------------------------------------------------------

def _translate_result(result, *, login, broker, run_dir,
                      cleared_file_account):
    """The chain's run result in the script's output shape: the
    watch reads ``recommendations.json`` and must see exactly what
    it saw before (same keys, same evaluated-row shape -- the
    chain's ``refusal_code`` is dropped, it was never in this
    contract). ``equity`` is present only once the run reached the
    live context, as before."""
    evaluated = []
    for row in result.evaluated:
        evaluated.append({
            "strategy_id": row.get("strategy_id"),
            "symbol": row.get("symbol"),
            "signal": bool(row.get("signal")),
            "recommendation": row.get("recommendation"),
            "refusal_reason": row.get("refusal_reason"),
            **({"skipped_not_offered": True}
               if row.get("skipped_not_offered") else {}),
        })
    out = {"account": login, "server": result.server,
           "broker": broker, "venue": result.venue,
           "run_dir": run_dir,
           "generated_at_utc": result.generated_at_utc,
           "cleared_file_account": cleared_file_account,
           "cleared_seen": result.cleared_seen,
           "offered_symbols": list(result.offered_symbols),
           "evaluated": evaluated,
           "recommendations": [r.to_dict()
                               for r in result.recommendations],
           "global_refusal": result.global_refusal,
           "notes": list(result.notes)}
    if result.equity is not None:
        out["equity"] = float(result.equity)
    return out


def evaluate(config, login=None, mt5=None, context=None, definitions=None,
             bars_limit=BARS_M1, run_dir=None, cleared_path=None,
             definitions_path=None, now_s=None):
    """Evaluate every active cleared strategy for the configured
    account. Returns the result dict. Raises EvalError only when a
    read itself failed."""
    login, account = resolve_account(config, login)
    run_dir = run_dir or config.get("run_dir") or DEFAULT_RUN_DIR
    cleared_path = (cleared_path or
                    _resolve_input(account.get("cleared_file"), run_dir) or
                    os.path.join(run_dir, "cleared_strategies.json"))
    definitions_path = (definitions_path or
                        os.path.join(run_dir,
                                     "fundednext_cleared_definitions.json"))
    profile = build_profile(account, cleared_path, login)
    chain_account = build_account_dict(account, login)
    # The cleared file is read here for the output contract (its
    # account provenance + the active count); the chain re-reads it
    # at evaluation time (§1) -- the same file, the same read. The
    # chain account (with the login) is passed so the provenance
    # note names the account, not None.
    try:
        active, cleared_doc, account_notes = load_cleared(
            cleared_path, chain_account)
    except ChainError as exc:
        raise EvalError(str(exc.detail)) from exc
    definitions = definitions or load_definitions(definitions_path)
    if not active:
        # Empty cleared file: no entry recommendations, and no
        # terminal attach at all. The emptiness is the gate, not
        # an error.
        now = datetime.now(timezone.utc) if now_s is None else \
            datetime.fromtimestamp(now_s, tz=timezone.utc)
        return {"account": login, "server": account["server"],
                "broker": account["broker"], "venue": account["venue"],
                "run_dir": run_dir,
                "generated_at_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "cleared_file_account": cleared_doc.get("account"),
                "cleared_seen": 0,
                "offered_symbols": [], "evaluated": [],
                "recommendations": [], "global_refusal": None,
                "notes": list(account_notes) + [
                    "cleared file holds no active entries -- "
                    "no recommendations, no terminal attach"]}
    adapter = Mt5VenueAdapter(mt5=mt5)
    risk_state = None
    if context is not None:
        # --context-file feeds ONLY day_start/peak into the risk
        # state; open symbols/count and equity still come from the
        # terminal (the chain's live context).
        for key in ("day_start_equity", "peak_equity"):
            if key not in context:
                raise EvalError(f"context is missing {key!r}")
        risk_state = {
            "day_start_equity": float(context["day_start_equity"]),
            "peak_equity": float(context["peak_equity"])}
    try:
        result = run_chain(
            profile=profile, adapter=adapter, account=chain_account,
            definitions=definitions, cleared_path=cleared_path,
            run_dir=run_dir, risk_state=risk_state,
            risk_state_file=_risk_state_path(run_dir, login),
            bars_limit=bars_limit, now=now_s,
            source=SOURCE, record=True)
    except ChainError as exc:
        raise EvalError(str(exc.detail)) from exc
    return _translate_result(
        result, login=login, broker=account["broker"], run_dir=run_dir,
        cleared_file_account=cleared_doc.get("account"))


def _atomic_write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def write_state(result, run_dir, login):
    """Canonical state for the active account (what the watch pulls)
    plus the per-account copy. Atomic, so the watch never reads a
    half-written file."""
    canonical = os.path.join(run_dir, "recommendations.json")
    per_account = os.path.join(
        run_dir, f"recommendations_{login}.json")
    _atomic_write_json(canonical, result)
    _atomic_write_json(per_account, result)
    return canonical


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="FundedNext on-device recommendation evaluator "
                    "(read-only, dynamic account).")
    parser.add_argument("--config", default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--account", default=None,
                        help="login to evaluate (default: active_account "
                        "from the config)")
    parser.add_argument("--run-dir", default=None)
    parser.add_argument("--cleared-file", default=None)
    parser.add_argument("--definitions-file", default=None)
    parser.add_argument("--context-file", default=None,
                        help="JSON context (equity, day_start_equity, "
                        "peak_equity, open_symbols); otherwise live from "
                        "the terminal.")
    parser.add_argument("--terminal-path", default=None,
                        help="override the configured terminal path")
    parser.add_argument("--bars", type=int, default=BARS_M1)
    parser.add_argument("--out", default=None,
                        help="override the state-file path")
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
        login, account = resolve_account(config, args.account)
        if args.terminal_path:
            account["terminal_path"] = args.terminal_path
        run_dir = args.run_dir or config.get("run_dir") or DEFAULT_RUN_DIR
        context = None
        if args.context_file:
            with open(args.context_file, encoding="utf-8") as fh:
                context = json.load(fh)
        result = evaluate(config, login=login, run_dir=run_dir,
                          cleared_path=args.cleared_file,
                          definitions_path=args.definitions_file,
                          context=context, bars_limit=args.bars)
        out_path = args.out or write_state(result, run_dir, login)
        if args.out:
            _atomic_write_json(out_path, result)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except EvalError as exc:
        err = {"verdict": "ERROR", "error": str(exc)[:1000],
               "generated_at_utc": datetime.now(timezone.utc).strftime(
                   "%Y-%m-%dT%H:%M:%SZ")}
        try:
            config = load_config(args.config)
            login, _acct = resolve_account(config, args.account)
            run_dir = args.run_dir or config.get("run_dir") \
                or DEFAULT_RUN_DIR
            err["account"] = login
            _atomic_write_json(
                os.path.join(run_dir, "recommendations.json"), err)
        except Exception:
            pass
        print(json.dumps(err, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
