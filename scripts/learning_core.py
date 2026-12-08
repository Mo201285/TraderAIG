"""Shared learning core: aggregate, read, and record lessons.

Reads one UTC day of learning evidence (per-strategy / per-regime /
per-account) and prints the learning-core section the daily review
(08:00 EET) pastes into its draft, or aggregates the day from the
stores steps 1-4 built and records it, or rolls a window up for the
weekly verdict, or records one lesson / one governance verdict on a
lesson.

Measurement and proposals only: the core never promotes or demotes a
strategy, never changes a threshold, cap, guard or management rule,
and never touches trading logic. A lesson is a proposal until
governance decides; --lesson-status records the verdict, it never
performs the change the lesson proposes. Exit 0 on success (an empty
day prints an honest empty state); exit 2 when the store cannot be
read, a requested write fails, or the arguments are bad -- a failed
read is never dressed up as a measured zero.

Usage (on the device, repo venv python):
    python scripts/learning_core.py [--date YYYY-MM-DD]
                                    [--account ID ...] [--format md|json]
                                    [--aggregate] [--regime LABEL]
                                    [--bar-source cloud|venue]
                                    [--window START END]
                                    [--lessons] [--status STATUS]
                                    [--lesson-add --statement TEXT
                                     [--strategy ID] [--regime LABEL]
                                     [--account ID] [--pending-decision TEXT]
                                     [--owner NAME] [--review-by YYYY-MM-DD]
                                     [--source daily_review|weekly_verdict|
                                              sprint|manual]]
                                    [--lesson-status LESSON_ID STATUS
                                     [--what-changed TEXT]
                                     [--decided-by NAME]]
--date defaults to the previous UTC day, the day the morning review
covers. --account may repeat; with no --account all accounts are
read. --aggregate computes the day's rows from the growth ledger,
proof events, veto rows, exit deals and round trips and records
them (an upsert of the same (account, strategy, regime, day) row, so
re-running it rewrites the day's measurement instead of duplicating
it). Without --aggregate and with nothing stored yet, the report is
computed from the same stores without writing, so the review can see
the day before it is closed. --window rolls stored rows up per
strategy per regime for the weekly verdict. --regime labels the day's
rows with the regime the weekly verdict derived; with none given the
rows carry no regime (unknown, never invented). --bar-source is
"cloud" today (verified 2026-12-06) and "venue" after step 6.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # noqa: BLE001 - dotenv is a device convenience
    pass


def _opt_float(value):
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _discover_accounts(session, day_start, day_end, stored_rows, args):
    """Accounts with any evidence for the day: baselines, stored
    rows, proof events, veto rows, or --account. An account that
    only had vetoes (no baseline, no stored row) is still found."""
    from persistence.repositories import (
        ChallengeRepository,
        ManagementProofRepository,
        RiskVetoRepository,
    )

    accounts = set(args.accounts or [])
    accounts.update(
        str(b.get("account_id") or "")
        for b in ChallengeRepository(session).load_baselines())
    accounts.update(str(r.get("account_id") or "") for r in stored_rows)
    accounts.update(
        str(e.get("account_id") or "")
        for e in ManagementProofRepository(session).list_for_day(
            day_start, day_end))
    accounts.update(
        str(v.get("account_id") or "")
        for v in RiskVetoRepository(session).list_for_day(
            day_start, day_end))
    accounts.discard("")
    return sorted(accounts)


def _compute_day(session, date_label, day_start, day_end, accounts,
                 regime, bar_source):
    """Aggregate one day from the step 1-4 stores, without writing."""
    from operations.learning_core import aggregate_day_evidence
    from persistence.repositories import (
        GrowthLedgerRepository,
        ManagementProofRepository,
        RiskVetoRepository,
    )
    from persistence.repositories_trades import (
        RoundTripRepository,
        TradeDealRepository,
    )

    ledger_rows = GrowthLedgerRepository(session).list_for_day(date_label)
    proof_events = ManagementProofRepository(session).list_for_day(
        day_start, day_end)
    vetoes = RiskVetoRepository(session).list_for_day(day_start, day_end)
    deals: list = []
    trips: list = []
    for account_id in accounts:
        deals.extend(TradeDealRepository(session).list_exits(
            day_start, day_end, account_id=account_id))
        trips.extend(RoundTripRepository(session).list_round_trips(
            account_id, closed_only=True,
            period_start=day_start, period_end=day_end))
    return aggregate_day_evidence(
        day=date_label, day_start=day_start, day_end=day_end,
        ledger_rows=ledger_rows, proof_events=proof_events,
        vetoes=vetoes, deals=deals, round_trips=trips,
        regime=regime, bar_source=bar_source)


def main(argv=None) -> int:
    from operations.learning_core import (
        build_lesson,
        previous_utc_day,
        record_evidence_day,
        record_lesson_status,
        render_markdown,
        rollup_window,
        utc_day_bounds,
    )

    parser = argparse.ArgumentParser(
        description="Shared learning core: evidence + lessons.")
    parser.add_argument("--date", default=None,
                        help="UTC day YYYY-MM-DD (default: previous UTC day)")
    parser.add_argument("--account", dest="accounts", action="append",
                        default=[], help="account id (repeatable; default: all)")
    parser.add_argument("--format", dest="fmt", choices=("md", "json"),
                        default="md", help="output format (default: md)")
    parser.add_argument("--aggregate", action="store_true",
                        help="compute the day's rows and record them")
    parser.add_argument("--regime", default=None,
                        help="regime label for the day's rows (default: unknown)")
    parser.add_argument("--bar-source", dest="bar_source",
                        choices=("cloud", "venue"), default="cloud",
                        help="bar provenance (default: cloud)")
    parser.add_argument("--window", nargs=2, default=None,
                        metavar=("START", "END"),
                        help="roll stored rows up over START..END (weekly verdict)")
    parser.add_argument("--lessons", action="store_true",
                        help="list lessons instead of the evidence report")
    parser.add_argument("--status", default=None,
                        help="lesson status filter for --lessons")
    parser.add_argument("--lesson-add", action="store_true",
                        help="record one lesson (needs --statement)")
    parser.add_argument("--statement", default=None,
                        help="the lesson, in testable form")
    parser.add_argument("--strategy", default=None,
                        help="strategy id the lesson is about")
    parser.add_argument("--pending-decision", default=None,
                        help="the governance decision the lesson waits on")
    parser.add_argument("--owner", default=None,
                        help="owner of the pending decision")
    parser.add_argument("--review-by", default=None,
                        help="review-by date for a watch-another-week lesson")
    parser.add_argument("--source", default="daily_review",
                        choices=("daily_review", "weekly_verdict",
                                 "sprint", "manual"),
                        help="where the lesson came from (default: daily_review)")
    parser.add_argument("--lesson-status", nargs=2, default=None,
                        metavar=("LESSON_ID", "STATUS"),
                        help="record governance's verdict on a lesson")
    parser.add_argument("--what-changed", default=None,
                        help="what the verdict changed (for --lesson-status)")
    parser.add_argument("--decided-by", default=None,
                        help="who decided (for --lesson-status)")
    args = parser.parse_args(argv)

    try:
        from persistence.db import make_live_session, persistence_enabled
        from persistence.repositories import (
            LearningEvidenceRepository,
            LearningLessonRepository,
        )

        if not persistence_enabled():
            print("persistence is disabled (TRADERAIG_PERSIST=0); "
                  "nothing to read", file=sys.stderr)
            return 2
        session = make_live_session()
    except Exception as exc:  # noqa: BLE001 - a failed read is exit 2
        print(f"learning-core read failed: {type(exc).__name__}: {exc}",
              file=sys.stderr)
        return 2

    try:
        evidence_repo = LearningEvidenceRepository(session)
        lesson_repo = LearningLessonRepository(session)

        # --- governance verdict on a lesson (bookkeeping only) --------
        if args.lesson_status:
            lesson_id, status = args.lesson_status
            try:
                updated = record_lesson_status(
                    session, lesson_id, status,
                    what_changed=args.what_changed,
                    decided_by=args.decided_by)
            except ValueError as exc:
                print(f"bad --lesson-status: {exc}", file=sys.stderr)
                return 2
            if updated is None:
                print(f"no lesson {lesson_id}", file=sys.stderr)
                return 2
            print(json.dumps(updated, indent=2, default=str))
            return 0

        # --- record one lesson ----------------------------------------
        if args.lesson_add:
            if not (args.statement or "").strip():
                print("--lesson-add needs --statement", file=sys.stderr)
                return 2
            try:
                lesson = build_lesson(
                    day=args.date or previous_utc_day(),
                    statement=args.statement,
                    strategy_id=args.strategy, regime=args.regime,
                    account_id=(args.accounts[0] if args.accounts else ""),
                    pending_decision=args.pending_decision,
                    owner=args.owner or "",
                    review_by=args.review_by, source=args.source)
                lesson_repo.save(lesson)
            except ValueError as exc:
                print(f"bad lesson: {exc}", file=sys.stderr)
                return 2
            except Exception as exc:  # noqa: BLE001 - a failed write is exit 2
                print(f"lesson write failed: {type(exc).__name__}: {exc}",
                      file=sys.stderr)
                return 2
            print(json.dumps(lesson, indent=2, default=str))
            return 0

        # --- list lessons ---------------------------------------------
        if args.lessons:
            try:
                lessons = lesson_repo.list(
                    status=args.status, strategy_id=args.strategy,
                    account_id=(args.accounts[0]
                                if args.accounts else None))
            except Exception as exc:  # noqa: BLE001 - a failed read is exit 2
                print(f"lesson read failed: {type(exc).__name__}: {exc}",
                      file=sys.stderr)
                return 2
            if args.fmt == "json":
                print(json.dumps({"lessons": lessons}, indent=2, default=str))
            else:
                print(render_markdown([], lessons, title="Learning lessons"))
            return 0

        # --- window rollup (weekly verdict) ---------------------------
        if args.window:
            start_day, end_day = args.window
            try:
                rows = []
                if args.accounts:
                    for account_id in args.accounts:
                        rows.extend(evidence_repo.list_for_window(
                            start_day, end_day, account_id=account_id))
                else:
                    rows = evidence_repo.list_for_window(start_day, end_day)
                lessons = [lesson for lesson in lesson_repo.list()
                           if start_day <= str(lesson.get("day") or "")
                           <= end_day]
            except Exception as exc:  # noqa: BLE001 - a failed read is exit 2
                print(f"learning-core read failed: {type(exc).__name__}: {exc}",
                      file=sys.stderr)
                return 2
            rolled = rollup_window(rows)
            if args.fmt == "json":
                print(json.dumps({"start": start_day, "end": end_day,
                                  "rows": rolled, "lessons": lessons},
                                 indent=2, default=str))
            else:
                print(render_markdown(
                    rolled, lessons,
                    title=f"Learning evidence {start_day} → {end_day} "
                          f"({len(rolled)} strategy/regime rollup(s))"))
            return 0

        # --- one day: report or aggregate -----------------------------
        date_label = args.date or previous_utc_day()
        try:
            day_start, day_end = utc_day_bounds(date_label)
        except ValueError:
            print(f"bad --date {args.date!r}: expected YYYY-MM-DD",
                  file=sys.stderr)
            return 2

        try:
            if args.accounts:
                stored = []
                for account_id in args.accounts:
                    stored.extend(evidence_repo.list_for_day(
                        date_label, account_id=account_id))
            else:
                stored = evidence_repo.list_for_day(date_label)
            lessons = [lesson for lesson in lesson_repo.list()
                       if str(lesson.get("day") or "") == date_label]

            rows = list(stored)
            if args.aggregate:
                accounts = _discover_accounts(
                    session, day_start, day_end, stored, args)
                if not accounts:
                    print(f"no accounts known for {date_label} (no baseline, "
                          f"no stored row, no --account)", file=sys.stderr)
                    return 2
                rows = _compute_day(session, date_label, day_start, day_end,
                                    accounts, args.regime, args.bar_source)
                for row in rows:
                    if not record_evidence_day(row, session=session):
                        print(f"learning-core write failed for "
                              f"{row.get('account_id')} "
                              f"{row.get('strategy_id')} {date_label}",
                              file=sys.stderr)
                        return 2
            elif not stored:
                # Nothing recorded yet: compute without writing, so the
                # review can see the day before it is closed.
                accounts = _discover_accounts(
                    session, day_start, day_end, stored, args)
                computed = _compute_day(session, date_label, day_start,
                                        day_end, accounts, args.regime,
                                        args.bar_source)
                # A computed row with no trips, no vetoes and no
                # management evidence is an empty account-strategy
                # day: leave it out rather than showing a row of
                # unknowns. A day with any evidence at all shows.
                rows = [row for row in computed
                        if row.get("trips") or row.get("vetoes_total")
                        or row.get("tp2_opportunities")
                        or row.get("time_stop_opportunities")
                        or row.get("breakeven_opportunities")
                        or row.get("stop_hits")]
        except Exception as exc:  # noqa: BLE001 - a failed read is exit 2
            print(f"learning-core read failed: {type(exc).__name__}: {exc}",
                  file=sys.stderr)
            return 2

        if args.fmt == "json":
            print(json.dumps({"date": date_label, "rows": rows,
                              "lessons": lessons}, indent=2, default=str))
        else:
            print(render_markdown(
                rows, lessons,
                title=f"Learning evidence {date_label}"))
            if not stored and not args.aggregate and rows:
                print("\n(Unrecorded: computed from the step 1-4 stores, "
                      "not yet closed. Run with --aggregate to record it.)")
        return 0
    finally:
        try:
            session.close()
        except Exception:  # noqa: BLE001 - close must never mask the result
            pass


if __name__ == "__main__":
    raise SystemExit(main())
