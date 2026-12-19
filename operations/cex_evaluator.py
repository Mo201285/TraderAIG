"""CEX evaluator (integration-design §8.6, joint م10).

One evaluation run for one CEX account, on the step-10 chain
contract: the CEX profile (7b rules) -> the m8 bind (registry
clearance + exchange discovery + live gate) -> the chain with
the CEX venue adapter (venue history candles only, book spread,
USDT balances, ad valorem taker fees) -> recommendation + alert
event. Advisory / measure-only: the evaluator never orders,
never starts or stops an engine, never grants live consent, and
never pushes anything itself -- the alert event is built and
returned (plus an optional alert_sink, the chart-alerts step (b)
seam), and step (b) owns the push to the mirror.

The account is dynamic (design §2, the FundedNext evaluator's
pattern): the profile name is the account, the symbols are
discovered from the exchange, the cleared file is re-read at
run time. The live registry's cleared CEX assets are [] today,
so a bound evaluation with an empty cleared file issues no
recommendation and attaches to nothing -- the emptiness is the
gate, not an error.

Run it as: ``python -m operations.cex_evaluator --profile
okx-demo --cleared-file <file> --definitions <file>``.
Exit 0 on a completed run (even with zero recommendations --
"no signal" is a result, not a failure), 2 when a read itself
failed or the inputs were unusable.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Sequence, Tuple

from operations.account_profile import AccountProfile, load_profile
from operations.evaluator_chain import (
    BARS_M1,
    ChainError,
    ChainReasonCode,
    ChainRunResult,
    CexVenueAdapter,
    RepoSignalBackend,
    SpotLongOnlySignalBackend,
    _utc_iso,
    run_chain,
)

#: m8 bind codes -> the chain's closed codes. A bind refusal is
#: an input problem for the evaluator (exit 2), never a silent
#: evaluation on an unbound venue.
_BIND_CODE_TO_CHAIN = {
    "profile_not_cex": ChainReasonCode.PROFILE_INVALID,
    "profile_invalid": ChainReasonCode.PROFILE_INVALID,
    "exchange_unknown": ChainReasonCode.PROFILE_INVALID,
    "cex_live_consent_required":
        ChainReasonCode.CEX_LIVE_CONSENT_REQUIRED,
}


def build_cex_account(
        profile: AccountProfile,
        paper_equity: Optional[float] = None,
) -> Dict[str, Any]:
    """The chain's account dict for a CEX profile: the profile
    name is the login (a CEX profile carries no server/login --
    the account is identified by its credentials_ref), the
    broker is the exchange, the venue is "cex". ``paper_equity``
    is the configured paper seed, carried for paper profiles
    only -- the adapter reads it, the venue never states it."""
    return {
        "login": profile.name,
        "server": None,
        "broker": profile.exchange or "cex",
        "venue": "cex",
        "exchange": profile.exchange,
        "mode": profile.mode,
        "paper_equity": paper_equity,
    }


def _bind_profile(
        profile: AccountProfile,
        bind: Optional[Callable[[AccountProfile], Any]] = None,
) -> Tuple[Any, Any]:
    """(bound venue, binding evidence) from the m8 bind. The
    engine itself is never started -- the bind constructs it,
    and the evaluator reads the venue + binding off it (the
    same read the m9 probe does: ``getattr(engine, "_venue")``
    / ``getattr(engine, "_binding")``). ``bind`` is the
    injectable seam for tests."""
    from operations.cex_registry_bind import (
        CexBindingError,
        bind_cex_engine,
    )

    fn = bind or bind_cex_engine
    try:
        engine = fn(profile)
    except CexBindingError as exc:
        code = _BIND_CODE_TO_CHAIN.get(
            exc.code, ChainReasonCode.UNKNOWN)
        raise ChainError(
            code, f"CEX bind refused: {exc}") from exc
    except ChainError:
        raise
    except Exception as exc:  # noqa: BLE001 -- a bind failure is
        # an input problem for the evaluator, never a crash.
        raise ChainError(
            ChainReasonCode.TRANSPORT_UNAVAILABLE,
            f"CEX bind failed: {exc}") from exc
    return (getattr(engine, "_venue", None),
            getattr(engine, "_binding", None))


def run_cex_evaluation(
        *,
        profile: AccountProfile,
        cleared_path: Any,
        definitions: Dict[str, Any],
        run_dir: Optional[Any] = None,
        risk_state: Optional[Dict[str, Any]] = None,
        bars_limit: int = BARS_M1,
        now: Optional[float] = None,
        base_dir: Optional[Path] = None,
        alert_sink: Optional[Callable[[Dict[str, Any],
                                       Sequence[Any]], None]] = None,
        record: bool = True,
        session: Optional[Any] = None,
        venue: Any = None,
        paper_equity: Optional[float] = None,
        signal: Optional[Any] = None,
        bind: Optional[Callable[[AccountProfile], Any]] = None,
) -> ChainRunResult:
    """Evaluate every active cleared CEX strategy for one CEX
    account, through the step-10 chain. Raises ChainError only
    when a read itself failed or the inputs were unusable -- a
    refusal of a strategy or of the whole run for a rule reason
    is data in the result, never an exception.

    The bind is lazy: it happens in the adapter's connect(),
    AFTER the chain re-reads the cleared file -- so an empty
    cleared file or an auto-mode profile never touches the
    exchange at all (the chain's gate order, preserved)."""
    if (not isinstance(profile, AccountProfile)
            or profile.venue != "cex"):
        raise ChainError(
            ChainReasonCode.PROFILE_INVALID,
            "the CEX evaluator needs a CEX AccountProfile "
            "(venue 'cex')")
    account = build_cex_account(profile, paper_equity=paper_equity)

    def _factory() -> Tuple[Any, Any]:
        return _bind_profile(profile, bind=bind)

    adapter = CexVenueAdapter(
        venue=venue, venue_factory=_factory, profile=profile,
        signal=signal
        or SpotLongOnlySignalBackend(RepoSignalBackend()),
        paper_equity=paper_equity)
    return run_chain(
        profile=profile, adapter=adapter, account=account,
        definitions=definitions, cleared_path=cleared_path,
        run_dir=run_dir, risk_state=risk_state,
        bars_limit=bars_limit, now=now, base_dir=base_dir,
        alert_sink=alert_sink, record=record, session=session,
        source="evaluator-chain:cex")


# ---------------------------------------------------------------------------
# CLI: one evaluation run for one CEX account
# ---------------------------------------------------------------------------


def _load_json_arg(path: Any, what: str) -> Dict[str, Any]:
    try:
        data = json.loads(Path(str(path)).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ChainError(
            ChainReasonCode.CLEARED_FILE_UNREADABLE,
            f"{what} unreadable: {exc}") from exc
    except ValueError as exc:
        raise ChainError(
            ChainReasonCode.CLEARED_FILE_INVALID,
            f"{what} corrupt: {exc}") from exc
    if not isinstance(data, dict):
        raise ChainError(
            ChainReasonCode.CLEARED_FILE_INVALID,
            f"{what} is not a JSON object")
    return data


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="CEX evaluator: one evaluation run for one CEX "
                    "account (read-only -- recommendations only, "
                    "never an order).")
    parser.add_argument("--profile", required=True,
                        help="CEX account profile name in the registry")
    parser.add_argument("--registry", default=None,
                        help="registry path (default: "
                        "config/account_profiles.json)")
    parser.add_argument("--cleared-file", required=True,
                        help="CEX cleared file, re-read at run time "
                        "(the profile's cleared_file should point at "
                        "the same file)")
    parser.add_argument("--definitions", required=True,
                        help="definitions snapshot (variant hashes)")
    parser.add_argument("--run-dir", default=None,
                        help="run dir holding the UTC-day risk-state "
                        "file (omit to seed the state per-run)")
    parser.add_argument("--context-file", default=None,
                        help="JSON risk state (day_start_equity, "
                        "peak_equity) -- overrides the run-dir state")
    parser.add_argument("--bars", type=int, default=BARS_M1)
    parser.add_argument("--now", type=float, default=None,
                        help="run time as UTC epoch seconds (default: "
                        "now) -- a fixed run time makes a run "
                        "reproducible, and a replay deterministic")
    parser.add_argument("--paper-equity", type=float, default=None,
                        help="configured equity seed for a paper "
                        "profile (a paper account has no venue "
                        "balances to read)")
    parser.add_argument("--no-record", action="store_true",
                        help="do not persist the run / sizing / check "
                        "records")
    parser.add_argument("--push-alerts", action="store_true",
                        help="push issued alerts to the mirror "
                        "(chart-alerts step (b); needs --push-state "
                        "or --run-dir for the pushed-alert state)")
    parser.add_argument("--push-state", default=None,
                        help="pushed-alert state file (default: "
                        "<run-dir>/alert_push_state.json)")
    parser.add_argument("--format", default="text",
                        choices=("text", "json"))
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Exit 0 on a completed run (even with zero
    recommendations), 2 when a read itself failed or the inputs
    were unusable -- the evaluators' contract, so a blind run
    fails loudly instead of evaluating on an assumption."""
    args = _parse_args(argv)
    try:
        profile = load_profile(
            args.profile,
            Path(args.registry) if args.registry else None)
        definitions = _load_json_arg(args.definitions, "definitions")
        risk_state = None
        if args.context_file:
            risk_state = _load_json_arg(
                args.context_file, "context file")
        sink = None
        pusher = None
        if args.push_alerts:
            from operations.alert_push import (
                AlertPushError, AlertPusher)
            state_path = args.push_state
            if state_path is None and args.run_dir:
                state_path = str(
                    Path(args.run_dir) / "alert_push_state.json")
            if state_path is None:
                raise ChainError(
                    ChainReasonCode.PUSH_UNCONFIGURED,
                    "--push-alerts needs --push-state or --run-dir")
            try:
                pusher = AlertPusher.from_env(
                    published_by="TAIG-CEX-Evaluator",
                    state_path=state_path)
            except AlertPushError as exc:
                raise ChainError(
                    ChainReasonCode.TRANSPORT_UNAVAILABLE,
                    str(exc)) from exc
            sink = pusher.make_sink()
        result = run_cex_evaluation(
            profile=profile, cleared_path=args.cleared_file,
            definitions=definitions, run_dir=args.run_dir,
            risk_state=risk_state, bars_limit=args.bars,
            now=args.now, paper_equity=args.paper_equity,
            record=not args.no_record, alert_sink=sink)
    except ChainError as exc:
        print(json.dumps({"verdict": "ERROR", "code": exc.code,
                          "error": exc.detail,
                          "generated_at_utc": _utc_iso(time.time())},
                         ensure_ascii=False))
        return 2
    except Exception as exc:  # noqa: BLE001 -- the CLI must fail
        # loudly, never with a traceback as the only record.
        print(json.dumps({"verdict": "ERROR", "code": "unknown",
                          "error": str(exc)[:500],
                          "generated_at_utc": _utc_iso(time.time())},
                         ensure_ascii=False))
        return 2
    receipts = list(pusher.receipts) if pusher is not None else []
    if args.format == "json":
        out = result.to_dict()
        out["push"] = [dict(receipt) for receipt in receipts]
        print(json.dumps(out, indent=2,
                         ensure_ascii=False, default=str))
    else:
        print(f"run {result.run_id} -- profile {result.profile_name} "
              f"({result.account} on {result.venue}) -- "
              f"{len(result.recommendations)} recommendation(s), "
              f"{len(result.evaluated)} evaluated, "
              f"cleared seen {result.cleared_seen}")
        if result.global_refusal:
            print(f"GLOBAL REFUSAL [{result.global_refusal_code}]: "
                  f"{result.global_refusal}")
        for row in result.evaluated:
            if row.get("recommendation"):
                rec = row["recommendation"]
                print(f"RECOMMEND {rec['strategy_id']} {rec['symbol']} "
                      f"{rec['direction']} {rec['lots']} lots "
                      f"(risk ${rec['risk_usd']:.2f}; "
                      f"alert {rec['alert_id']})")
            elif row.get("refusal_reason"):
                print(f"REFUSE {row['strategy_id']} "
                      f"[{row.get('refusal_code')}]: "
                      f"{row['refusal_reason']}")
        for note in result.notes:
            print(f"note: {note}")
        for receipt in receipts:
            if receipt.get("pushed"):
                print(f"PUSHED {receipt['alert_id']} "
                      f"({receipt['window_bars']} bars)")
            else:
                print(f"PUSH SKIP {receipt['alert_id']}: "
                      f"{receipt.get('skipped')}")
        print(f"recorded: {result.recorded}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
