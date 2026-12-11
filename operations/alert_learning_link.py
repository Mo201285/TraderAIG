"""Recommendations step 5: link settled recommendation outcomes into
the shared learning core as `recommendation_outcome` evidence -- and
draft lesson proposals from them, for governance alone to judge.

Built on chart-alerts step (e), generalised in step 5 to every
venue, account and pair in the register (design
files/recommendation-system/design.md §2.10/§6 step 5): a
recommendation's venue-measured R never enters the growth ledger as
money or the proof-of-fire counters -- it enters the learning core
as a new evidence kind, `recommendation_outcome`, per strategy per
venue: alerts settled, entered, won / lost / expired / indeterminate,
realised R, win rate, EV in R. That evidence feeds the weekly
regime-split verdict (EV and PF per strategy now have a second
source besides executed trades) and the revocation conditions
written in the clearance files ("first 20 live trades" is now read
from measured alerts, not from 20 executed trades that may never
come). Revocation itself stays a governance decision on the device:
this link records evidence; it never revokes, never clears, never
promotes or demotes.

Proposals are the second half of the link: from stored outcome rows
the link drafts lesson proposals -- one per (account, strategy,
venue) -- through the core's `build_lesson`, always status
"proposed", always `requires_governance`, always naming its
account. Learning proposes; governance alone decides. A proposal is
never a decision, never an applied change, never a write to the lab
registry: this module contains no call that moves a lesson out
of "proposed" (a test pins that), and a revoked alert never
produces a proposal -- revoked records never reach the stored rows
a proposal is drafted from.

This module is a READER of settled records, never a writer of
outcomes, and a DRAFTER of lesson proposals, never a decider of
them: it reads settled alerts from the mirror register (the
outcome job, step (c), already settled them; a settled outcome is
final), aggregates one UTC day of them into per-(account, strategy)
rows, and upserts those rows into the learning core's store; and
from stored rows it drafts lesson proposals for governance to
judge. It never re-settles, never recomputes an outcome, never
mutates a record -- there is no settle/measure call anywhere in
this module, and a test pins that. An unsettled alert (open/entered)
contributes nothing. An `indeterminate` outcome is recorded as
indeterminate, never guessed into a win or a loss. An alert whose
outcome block fails the mirror's own settled-record validation is
skipped with a reason, never counted.

Honesty rules, same as steps 1-5: a field the evidence does not
establish is None and is listed in `unknown`, never a guessed zero.
Alerts carry no regime label, so no regime is ever derived here
(the row's unknown list carries it). Alerts are not certified as
independent signals -- one alert is one evaluator signal, but two
alerts on one day may share a regime -- so `independent_signals`
stays None and sample adequacy is never claimed from an alert
count (same rule as the core's trip counts). The day a row belongs
to is the UTC day of the outcome's `decided_at`: the day the
outcome was measured, like round trips counted by `closed_at`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from operations.learning_core import (  # noqa: E402
    build_lesson, previous_utc_day, utc_day_bounds,
)
from operations.live_state import (  # noqa: E402
    LIVE_STATE_CLOUD_SERVICE_TOKEN_ENV,
    LiveStateClient,
)
from operations.mirror import (  # noqa: E402
    MEASURED_ALERT_STATUSES,
    SETTLED_ALERT_STATUSES,
    validate_settled_alert_record,
)

logger = logging.getLogger("operations.alert_learning_link")

__all__ = [
    "LINK_CADENCE_DAYS",
    "LinkError",
    "LinkGateway",
    "MIRROR_LIST_LIMIT",
    "PROPOSAL_LESSON_SOURCE",
    "RECOMMENDATION_OUTCOME_SOURCE",
    "ROW_FIELDS",
    "RecommendationLinkJob",
    "aggregate_recommendation_outcomes",
    "main",
    "proposal_lesson_id_for",
    "propose_recommendation_lessons",
    "record_proposal_lessons",
    "record_recommendation_day",
    "render_proposal_markdown",
    "render_recommendation_markdown",
    "rollup_recommendation_window",
]

#: The evidence kind name (design §7): recommendation outcomes are
#: their own kind in the learning core, never mixed into trip money.
RECOMMENDATION_OUTCOME_SOURCE = "recommendation_outcome"

#: The lesson source a proposal is recorded with (a value of the
#: core's LESSON_SOURCES): it names the measured outcome as the
#: proposal's origin, so governance can tell a proposal from a
#: review lesson at a glance.
PROPOSAL_LESSON_SOURCE = "recommendation_outcome"

#: Cadence: the link sweeps one UTC day of measured outcomes per
#: pass, once a day, just after UTC midnight (the default day is
#: the previous UTC day). One day per pass keeps each proposal
#: attributable to the day it was measured on; a longer window is
#: read through the read-only --window rollup, never proposed
#: from. No scheduler is created here -- the live schedule is a
#: separate tap.
LINK_CADENCE_DAYS = 1

#: The mirror list endpoint clamps `limit` to 1-500 (step (b)): a
#: listing that hits the clamp may be truncated, so the job refuses
#: it instead of linking a partial day.
MIRROR_LIST_LIMIT = 500

#: The fields a complete recommendation-outcome row always carries.
#: `None` is a real value here (a rate with no denominator), never a
#: missing key -- same rule as the core's EVIDENCE_FIELDS.
ROW_FIELDS = (
    "account_id", "strategy_id", "venue", "day",
    "alerts_settled", "alerts_entered",
    "won", "lost", "expired_open", "expired_untouched", "indeterminate",
    "realised_r", "unrealised_r", "total_r",
    "gross_win_r", "gross_loss_r", "profit_factor_r",
    "win_rate", "ev_per_entered_r", "entry_rate",
    "symbols", "alert_ids", "unknown", "source", "computed_at",
)

#: Fields the evidence never establishes for a recommendation row.
ROW_UNKNOWN = ("independent_signals", "regime", "sample_adequate")


class LinkError(Exception):
    """The link job itself cannot work (transport, truncation, write).

    Skipped alerts are rows in the summary, never this exception: a
    job that read the register and measured nothing is a completed
    pass, not a failure.
    """


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _opt_float(value: Any) -> Optional[float]:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if number != number:  # NaN is not a measurement
        return None
    return number


def _round4(value: Optional[float]) -> Optional[float]:
    return round(value, 4) if value is not None else None


def _parse_iso_utc(text: Any) -> Optional[float]:
    """ISO-8601 UTC text -> epoch seconds, or None when unparseable.

    Local copy of mirror._parse_iso_utc's rule, kept here so the
    link never imports mirror internals: only the public
    `validate_settled_alert_record` is reused.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        parsed = datetime.fromisoformat(
            text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _rate(numerator: int, denominator: int) -> Optional[float]:
    """A rate is a measurement only over a non-empty denominator."""
    if denominator <= 0:
        return None
    return round(numerator / denominator, 4)


def _profit_factor_r(gross_win: float, gross_loss: float) -> Optional[float]:
    """PF in R is undefined without losses. Gross loss 0 with wins
    -> None (a ratio over zero is not "infinite"), never an invented
    number -- same rule as the core's _profit_factor."""
    if gross_loss <= 0:
        return None
    return round(gross_win / gross_loss, 4)


def _empty_bucket() -> Dict[str, Any]:
    return {
        "venue": None,
        "alerts_settled": 0,
        "alerts_entered": 0,
        "won": 0,
        "lost": 0,
        "expired_open": 0,
        "expired_untouched": 0,
        "indeterminate": 0,
        "realised_r": 0.0,
        "unrealised_r": 0.0,
        "total_r": 0.0,
        "gross_win_r": 0.0,
        "gross_loss_r": 0.0,
        "symbols": set(),
        "alert_ids": [],
    }


# ---------------------------------------------------------------------------
# Pure aggregation: settled records -> one row per (account, strategy, day)
# ---------------------------------------------------------------------------


def aggregate_recommendation_outcomes(
        records: Sequence[Dict[str, Any]], *, day: str,
        day_start: float, day_end: float
        ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Aggregate one UTC day of settled alert records.

    `records` are settled alert payloads as read from the mirror
    register (each record is the recommendation as issued plus its
    measured outcome block). Returns `(rows, skipped)`: one row per
    (account, strategy) with at least one settled alert decided in
    [day_start, day_end), and one skip entry per record that
    contributed nothing, with its reason.

    Skip reasons (fail-closed, never counted):
    * `record_not_an_object` -- not a dict at all.
    * `not_settled` -- status open/entered: an unsettled alert is
      not evidence yet (design §10: no R before settlement).
    * `revoked` -- a revoked alert is never measured (design §2.6):
      the clearance was withdrawn or the strategy blocked, so the
      alert contributes no R.
    * `invalid_settled_record` -- the record fails the mirror's own
      settled-record validation (fields, outcome block, forward
      move, envelope hash): a tampered or malformed record is never
      counted.
    * `measured_from_mismatch` -- the outcome's measured_from
      (venue/symbol/timeframe) is not the record's own: the outcome
      was not measured on this alert's window.
    * `decided_outside_day` -- the outcome was decided on another
      UTC day; it belongs to that day's close, not this one.
    * `venue_mismatch` -- a second venue inside one
      (account, strategy) bucket: one account is one venue, so a
      disagreement is a data anomaly, not a second venue.

    Rates follow the core's honesty rule (measured only over a
    known denominator): `win_rate` is wins / (wins + losses) --
    expired_open and indeterminate are their own buckets, never
    guessed into a win or a loss; `ev_per_entered_r` is total R /
    entered alerts that carry a measured R (entered minus
    indeterminate, which has no R); `entry_rate` is entered /
    settled. `total_r` is the settled R as the outcome job measured
    it: for expired_open it includes the unrealised mark-to-market,
    which is carried separately in `unrealised_r` so a reader can
    see how much of the day's R was still open at expiry.
    """
    buckets: Dict[Tuple[str, str], Dict[str, Any]] = {}
    skipped: List[Dict[str, Any]] = []

    for record in records or []:
        if not isinstance(record, dict):
            skipped.append({"alert_id": None,
                            "reason": "record_not_an_object"})
            continue
        alert_id = str(record.get("alert_id") or "").strip() or None
        status = str(record.get("status") or "")
        if status not in SETTLED_ALERT_STATUSES:
            skipped.append({
                "alert_id": alert_id,
                "reason": ("not_settled: status %s contributes nothing "
                           "until the outcome job settles it" % status),
            })
            continue
        if status == "revoked":
            skipped.append({
                "alert_id": alert_id,
                "reason": "revoked: a revoked alert is never measured",
            })
            continue
        error = validate_settled_alert_record(record, stored_status="open")
        if error is not None:
            skipped.append({
                "alert_id": alert_id,
                "reason": "invalid_settled_record: %s" % error,
            })
            continue
        outcome = record.get("outcome") or {}
        measured = outcome.get("measured_from") or {}
        if (str(measured.get("venue") or "")
                != str(record.get("venue") or "")
                or str(measured.get("symbol") or "")
                != str(record.get("symbol") or "")
                or str(measured.get("timeframe") or "")
                != str(record.get("timeframe") or "")):
            skipped.append({
                "alert_id": alert_id,
                "reason": ("measured_from_mismatch: the outcome was not "
                           "measured on this alert's venue/symbol/"
                           "timeframe"),
            })
            continue
        decided = _parse_iso_utc(outcome.get("decided_at"))
        if decided is None or not (day_start <= decided < day_end):
            skipped.append({
                "alert_id": alert_id,
                "reason": "decided_outside_day: the outcome belongs to "
                          "another UTC day's close",
            })
            continue
        account = str(record.get("account") or "").strip()
        strategy = str(record.get("strategy_id") or "").strip()
        venue = str(record.get("venue") or "").strip()
        bucket = buckets.setdefault((account, strategy), _empty_bucket())
        if bucket["venue"] is None:
            bucket["venue"] = venue
        elif bucket["venue"] != venue:
            skipped.append({
                "alert_id": alert_id,
                "reason": ("venue_mismatch: account %s already has venue "
                           "%s in this day's row" % (account, bucket["venue"])),
            })
            continue
        bucket["alerts_settled"] += 1
        bucket[status] += 1
        if outcome.get("entry_bar") is not None:
            bucket["alerts_entered"] += 1
        r_value = _opt_float(outcome.get("r"))
        if r_value is not None:
            bucket["total_r"] += r_value
            if r_value > 0:
                bucket["gross_win_r"] += r_value
            elif r_value < 0:
                bucket["gross_loss_r"] += -r_value
        realised = _opt_float(outcome.get("realised_r"))
        if realised is not None:
            bucket["realised_r"] += realised
        unrealised = _opt_float(outcome.get("unrealised_r"))
        if unrealised is not None:
            bucket["unrealised_r"] += unrealised
        symbol = str(record.get("symbol") or "").strip()
        if symbol:
            bucket["symbols"].add(symbol)
        if alert_id:
            bucket["alert_ids"].append(alert_id)

    rows: List[Dict[str, Any]] = []
    computed_at = time.time()
    for (account, strategy) in sorted(buckets):
        bucket = buckets[(account, strategy)]
        entered = bucket["alerts_entered"]
        entered_with_r = entered - bucket["indeterminate"]
        rows.append({
            "account_id": account,
            "strategy_id": strategy,
            "venue": bucket["venue"],
            "day": str(day or ""),
            "alerts_settled": bucket["alerts_settled"],
            "alerts_entered": entered,
            "won": bucket["won"],
            "lost": bucket["lost"],
            "expired_open": bucket["expired_open"],
            "expired_untouched": bucket["expired_untouched"],
            "indeterminate": bucket["indeterminate"],
            "realised_r": round(bucket["realised_r"], 4),
            "unrealised_r": round(bucket["unrealised_r"], 4),
            "total_r": round(bucket["total_r"], 4),
            "gross_win_r": round(bucket["gross_win_r"], 4),
            "gross_loss_r": round(bucket["gross_loss_r"], 4),
            "profit_factor_r": _profit_factor_r(
                bucket["gross_win_r"], bucket["gross_loss_r"]),
            "win_rate": _rate(bucket["won"],
                              bucket["won"] + bucket["lost"]),
            "ev_per_entered_r": (
                _round4(bucket["total_r"] / entered_with_r)
                if entered_with_r > 0 else None),
            "entry_rate": _rate(entered, bucket["alerts_settled"]),
            "symbols": sorted(bucket["symbols"]),
            "alert_ids": sorted(bucket["alert_ids"]),
            "unknown": list(ROW_UNKNOWN),
            "source": RECOMMENDATION_OUTCOME_SOURCE,
            "computed_at": computed_at,
        })
    return rows, skipped


# ---------------------------------------------------------------------------
# Read-side rollup: window view for the weekly verdict, computed on read
# ---------------------------------------------------------------------------


def rollup_recommendation_window(
        rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Roll stored day rows up per strategy for the weekly verdict.

    Sums are recomputed from the raw totals (PF from gross R sums,
    win rate from summed wins/losses, EV from summed R over summed
    entered-with-R) -- a rate is never averaged across days. The
    result carries `sample_adequate: None` always: adequacy is
    judged on independent signals, and the core still has no signal
    counter. `per_account` keeps the fleet view attributable: the
    fleet total is a sum, never a blended row.
    """
    grouped: Dict[str, Dict[str, Any]] = {}
    for row in rows or []:
        strategy = str((row or {}).get("strategy_id") or "")
        bucket = grouped.setdefault(strategy, {
            "strategy_id": strategy,
            "days": set(),
            "accounts": set(),
            "venues": set(),
            "alerts_settled": 0,
            "alerts_entered": 0,
            "won": 0,
            "lost": 0,
            "expired_open": 0,
            "expired_untouched": 0,
            "indeterminate": 0,
            "realised_r": 0.0,
            "unrealised_r": 0.0,
            "total_r": 0.0,
            "gross_win_r": 0.0,
            "gross_loss_r": 0.0,
            "per_account": {},
        })
        bucket["days"].add(str(row.get("day") or ""))
        bucket["accounts"].add(str(row.get("account_id") or ""))
        bucket["venues"].add(str(row.get("venue") or ""))
        for field in ("alerts_settled", "alerts_entered", "won", "lost",
                      "expired_open", "expired_untouched", "indeterminate"):
            bucket[field] += int(row.get(field) or 0)
        for field in ("realised_r", "unrealised_r", "total_r",
                      "gross_win_r", "gross_loss_r"):
            bucket[field] += float(row.get(field) or 0.0)
        per_account = bucket["per_account"].setdefault(
            str(row.get("account_id") or ""), {
                "alerts_settled": 0, "alerts_entered": 0,
                "won": 0, "lost": 0, "total_r": 0.0})
        per_account["alerts_settled"] += int(row.get("alerts_settled") or 0)
        per_account["alerts_entered"] += int(row.get("alerts_entered") or 0)
        per_account["won"] += int(row.get("won") or 0)
        per_account["lost"] += int(row.get("lost") or 0)
        per_account["total_r"] += float(row.get("total_r") or 0.0)

    out: List[Dict[str, Any]] = []
    for strategy in sorted(grouped):
        bucket = grouped[strategy]
        entered_with_r = bucket["alerts_entered"] - bucket["indeterminate"]
        for account, account_bucket in bucket["per_account"].items():
            account_bucket["total_r"] = round(account_bucket["total_r"], 4)
        out.append({
            "strategy_id": strategy,
            "days_covered": sorted(day for day in bucket["days"] if day),
            "accounts": sorted(bucket["accounts"]),
            "venues": sorted(bucket["venues"]),
            "alerts_settled": bucket["alerts_settled"],
            "alerts_entered": bucket["alerts_entered"],
            "won": bucket["won"],
            "lost": bucket["lost"],
            "expired_open": bucket["expired_open"],
            "expired_untouched": bucket["expired_untouched"],
            "indeterminate": bucket["indeterminate"],
            "realised_r": round(bucket["realised_r"], 4),
            "unrealised_r": round(bucket["unrealised_r"], 4),
            "total_r": round(bucket["total_r"], 4),
            "profit_factor_r": _profit_factor_r(
                bucket["gross_win_r"], bucket["gross_loss_r"]),
            "win_rate": _rate(bucket["won"],
                              bucket["won"] + bucket["lost"]),
            "ev_per_entered_r": (
                _round4(bucket["total_r"] / entered_with_r)
                if entered_with_r > 0 else None),
            "entry_rate": _rate(bucket["alerts_entered"],
                                bucket["alerts_settled"]),
            # Alerts are not certified as independent signals: the
            # core cannot certify a sample as adequate, whatever the
            # alert count.
            "independent_signals": None,
            "sample_adequate": None,
            "per_account": bucket["per_account"],
            "unknown": list(ROW_UNKNOWN),
            "source": RECOMMENDATION_OUTCOME_SOURCE,
        })
    return out


# ---------------------------------------------------------------------------
# Lesson proposals: measured outcomes -> draft lessons, propose-only
# ---------------------------------------------------------------------------


def proposal_lesson_id_for(*, day: str, account_id: str, strategy_id: str,
                           venue: str, statement: str) -> str:
    """Deterministic proposal id: the same draft recorded twice is the
    same row, never a duplicate (the lesson repository upserts by id).

    Unlike the core's `lesson_id_for`, the digest names the account
    and the venue too: two accounts measuring the same strategy with
    the same words are two proposals, never one row that blends
    them. A lesson from 1556265 is never presented as 1848210's.
    """
    digest = hashlib.sha256(
        "|".join((str(day or ""), str(account_id or ""),
                  str(strategy_id or ""), str(venue or ""),
                  str(statement or "").strip())).encode("utf-8")
    ).hexdigest()[:12]
    return f"lesson-{digest}"


def _proposal_statement(*, strategy: str, account: str, venue: str,
                        symbols: Sequence[str], days: Sequence[str],
                        settled: int, entered: int,
                        ev_per_entered_r: Optional[float],
                        win_rate: Optional[float],
                        profit_factor_r: Optional[float]) -> str:
    """The proposal's statement: the measured fact, nothing else.

    A statement is a testable summary of the window's numbers; every
    number in it is carried exactly in `evidence_refs`, so governance
    can check it. No threshold, no recommendation to act -- the
    pending decision names the governance question instead.
    """
    head = "%s on %s (%s)" % (strategy, account, venue)
    if symbols:
        head += " [%s]" % ", ".join(symbols)
    parts = ["%d settled over %d day(s)" % (settled, len(days))]
    if entered > 0 and ev_per_entered_r is not None:
        parts.append("EV %+.4fR/entered" % ev_per_entered_r)
    if win_rate is not None:
        parts.append("win rate %.0f%%" % (win_rate * 100))
    if profit_factor_r is not None:
        parts.append("PF %.2fR" % profit_factor_r)
    if entered == 0:
        parts.append("no alert entered")
    return "%s: %s" % (head, ", ".join(parts))


#: The governance question every outcome proposal asks. The proposal
#: states the measured fact; this names what governance must judge.
PROPOSAL_PENDING_DECISION = (
    "On this measured evidence, keep the clearance, watch another "
    "week, or rework the strategy?"
)


def propose_recommendation_lessons(
        rows: Sequence[Dict[str, Any]], *, day: str
        ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Draft lesson proposals from stored recommendation-outcome rows.

    One draft per (account, strategy, venue) with at least one
    settled alert in the rows. Each draft is built through the
    core's `build_lesson`, so it is always status "proposed" and
    always `requires_governance`, always names its account, and
    always carries full attribution in `evidence_refs` (account,
    venue, strategy, symbols, days, counts, R totals, alert ids).
    The statement states the measured fact; the pending decision
    names the governance question. Nothing here decides anything:
    a draft is a proposal until governance moves it.

    Returns (drafts, skipped). A row is skipped, never blended,
    when it is not a `recommendation_outcome` row, when it has no
    account/strategy/venue, or when it settled nothing. A revoked
    alert never reaches this function: the aggregation step skips
    revoked records before a row is stored, so there is no revoked
    row to draft from.
    """
    groups: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    skipped: List[Dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, dict):
            skipped.append({"account_id": None, "strategy_id": None,
                            "venue": None,
                            "reason": "row_not_an_object"})
            continue
        account = str(row.get("account_id") or "").strip()
        strategy = str(row.get("strategy_id") or "").strip()
        venue = str(row.get("venue") or "").strip()
        if str(row.get("source") or "") != RECOMMENDATION_OUTCOME_SOURCE:
            skipped.append({
                "account_id": account or None,
                "strategy_id": strategy or None, "venue": venue or None,
                "reason": ("wrong_source: only recommendation_outcome "
                           "evidence proposes"),
            })
            continue
        if not account or not strategy or not venue:
            skipped.append({
                "account_id": account or None,
                "strategy_id": strategy or None, "venue": venue or None,
                "reason": ("unattributed: a proposal without account, "
                           "strategy and venue is never drafted"),
            })
            continue
        settled = int(row.get("alerts_settled") or 0)
        if settled <= 0:
            skipped.append({
                "account_id": account, "strategy_id": strategy,
                "venue": venue,
                "reason": "no_settled_alerts: the row measured nothing",
            })
            continue
        group = groups.setdefault((account, strategy, venue), {
            "days": set(), "symbols": set(), "alert_ids": [],
            "alerts_settled": 0, "alerts_entered": 0,
            "won": 0, "lost": 0, "expired_open": 0,
            "expired_untouched": 0, "indeterminate": 0,
            "realised_r": 0.0, "unrealised_r": 0.0, "total_r": 0.0,
            "gross_win_r": 0.0, "gross_loss_r": 0.0,
        })
        group["days"].add(str(row.get("day") or ""))
        for symbol in row.get("symbols") or []:
            if str(symbol or "").strip():
                group["symbols"].add(str(symbol).strip())
        for alert_id in row.get("alert_ids") or []:
            if str(alert_id or "").strip():
                group["alert_ids"].append(str(alert_id).strip())
        for field in ("alerts_settled", "alerts_entered", "won", "lost",
                      "expired_open", "expired_untouched", "indeterminate"):
            group[field] += int(row.get(field) or 0)
        for field in ("realised_r", "unrealised_r", "total_r",
                      "gross_win_r", "gross_loss_r"):
            group[field] += float(row.get(field) or 0.0)
    drafts: List[Dict[str, Any]] = []
    for (account, strategy, venue) in sorted(groups):
        group = groups[(account, strategy, venue)]
        entered = group["alerts_entered"]
        entered_with_r = entered - group["indeterminate"]
        ev = (_round4(group["total_r"] / entered_with_r)
              if entered_with_r > 0 else None)
        win_rate = _rate(group["won"], group["won"] + group["lost"])
        pf = _profit_factor_r(group["gross_win_r"], group["gross_loss_r"])
        days = sorted(d for d in group["days"] if d)
        statement = _proposal_statement(
            strategy=strategy, account=account, venue=venue,
            symbols=sorted(group["symbols"]), days=days,
            settled=group["alerts_settled"], entered=entered,
            ev_per_entered_r=ev, win_rate=win_rate, profit_factor_r=pf)
        evidence_refs = {
            "source": RECOMMENDATION_OUTCOME_SOURCE,
            "account_id": account, "strategy_id": strategy,
            "venue": venue, "symbols": sorted(group["symbols"]),
            "days": days,
            "alerts_settled": group["alerts_settled"],
            "alerts_entered": entered,
            "won": group["won"], "lost": group["lost"],
            "expired_open": group["expired_open"],
            "expired_untouched": group["expired_untouched"],
            "indeterminate": group["indeterminate"],
            "realised_r": round(group["realised_r"], 4),
            "unrealised_r": round(group["unrealised_r"], 4),
            "total_r": round(group["total_r"], 4),
            "gross_win_r": round(group["gross_win_r"], 4),
            "gross_loss_r": round(group["gross_loss_r"], 4),
            "profit_factor_r": pf, "win_rate": win_rate,
            "ev_per_entered_r": ev,
            "entry_rate": _rate(entered, group["alerts_settled"]),
            "alert_ids": sorted(set(group["alert_ids"])),
        }
        drafts.append(build_lesson(
            day=str(day or ""), statement=statement, strategy_id=strategy,
            regime=None, account_id=account,
            evidence_refs=evidence_refs,
            pending_decision=PROPOSAL_PENDING_DECISION,
            source=PROPOSAL_LESSON_SOURCE,
            lesson_id=proposal_lesson_id_for(
                day=str(day or ""), account_id=account,
                strategy_id=strategy, venue=venue, statement=statement)))
    return drafts, skipped


def record_proposal_lessons(drafts: Sequence[Dict[str, Any]], *,
                            store: Any = None,
                            session: Any = None) -> Dict[str, Any]:
    """Record draft lessons as proposals. Fail-closed per draft.

    Each draft is stored through `LearningLessonRepository.save`
    (upsert by lesson_id: recording the same draft twice rewrites
    the same row, never a duplicate). A storage failure is logged
    and reported as a skip, never raised into the caller's path.
    Returns {"recorded": n, "skipped": [...]}. The caller passes a
    store for tests, or a live session for the CLI; when neither
    is given, the repository binds its test session.
    """
    if store is None:
        from persistence.repositories import LearningLessonRepository

        try:
            store = LearningLessonRepository(session)
        except Exception:  # noqa: BLE001 - fail-closed by design
            logger.exception(
                "learning link: lesson store could not be opened")
            return {"recorded": 0, "skipped": [
                {"lesson_id":
                 str((draft or {}).get("lesson_id") or "") or None,
                 "reason": "record_failed: the store could not be opened"}
                for draft in drafts or []]}
    recorded = 0
    skipped: List[Dict[str, Any]] = []
    for draft in drafts or []:
        lesson_id = str((draft or {}).get("lesson_id") or "")
        try:
            store.save(dict(draft))
            recorded += 1
        except Exception:  # noqa: BLE001 - fail-closed by design
            logger.exception(
                "learning link: failed to record proposal lesson %s",
                lesson_id or "unknown")
            skipped.append({
                "lesson_id": lesson_id or None,
                "reason": "record_failed: the draft was not stored",
            })
    return {"recorded": recorded, "skipped": skipped}


def render_proposal_markdown(drafts: Sequence[Dict[str, Any]],
                             *, title: str) -> str:
    """Render draft lesson proposals for the reviewer.

    The section presents proposals, never decisions: every draft is
    status "proposed" until governance moves it. Honest empty state
    when there is nothing to propose.
    """
    lines = [f"## {title}", ""]
    if not drafts:
        lines.append("No lesson proposals from measured recommendation "
                     "outcomes for this period -- nothing was measured, "
                     "not a measured zero.")
        lines.append("")
        return "\n".join(lines)
    lines.append(
        "Draft lesson proposals from measured recommendation outcomes "
        "(step 5): each draft states a measured fact and names the "
        "governance question. A draft is a proposal only -- it is "
        "status \"proposed\" until governance moves it, and recording "
        "one changes no clearance, no stage, no threshold.")
    lines.append("")
    for draft in drafts:
        refs = draft.get("evidence_refs") or {}
        lines.append(
            f"- {draft.get('statement') or ''} "
            f"(account {draft.get('account_id') or 'unattributed'}, "
            f"venue {refs.get('venue') or 'unattributed'}, "
            f"lesson {draft.get('lesson_id') or 'unattributed'})")
        lines.append(
            f"  Pending decision: "
            f"{draft.get('pending_decision') or 'governance to judge'}.")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Fail-closed writes + the review reader
# ---------------------------------------------------------------------------


def record_recommendation_day(row: Dict[str, Any], *,
                              session: Any = None) -> bool:
    """Store one aggregated recommendation-outcome row. Fail-closed:
    a storage failure is logged and returns False; it never raises
    into the caller's path (same rule as the core's
    `record_evidence_day`)."""
    from persistence.repositories import (
        LearningRecommendationOutcomeRepository,
    )

    try:
        LearningRecommendationOutcomeRepository(session).save_day(dict(row))
        return True
    except Exception:  # noqa: BLE001 - fail-closed by design
        logger.exception(
            "learning link: failed to store recommendation-outcome row "
            "%s/%s/%s",
            row.get("account_id"), row.get("strategy_id"),
            row.get("day"))
        return False


def _fmt_r(value: Optional[float]) -> str:
    if value is None:
        return "—"
    return f"{value:+.2f}R"


def _fmt_rate(value: Optional[float]) -> str:
    return f"{value * 100:.1f}%" if value is not None else "n/a"


def render_recommendation_markdown(rows: Sequence[Dict[str, Any]],
                                   *, title: str) -> str:
    """Render the recommendation-outcome section the daily review /
    weekly verdict pastes alongside the core's section.

    `rows` are day rows (from `aggregate_recommendation_outcomes`
    or the store) or window rollups from
    `rollup_recommendation_window` -- both carry the same settled /
    entered / won / lost / R fields. Honest empty state when there
    is nothing: "no recommendation outcomes recorded" means nothing
    was measured, never a measured zero. The section presents
    evidence; it proposes no lesson and recommends no action --
    lessons are proposed by the readers from this evidence, for
    governance to judge.
    """
    lines = [f"## {title}", ""]
    if not rows:
        lines.append("No recommendation outcomes recorded for this "
                     "period -- nothing was measured, not a measured "
                     "zero. An alert contributes only once the outcome "
                     "job settles it.")
        lines.append("")
        return "\n".join(lines)
    lines.append(
        "Venue-measured recommendation R (design §7): alerts the "
        "outcome job settled, measured on their own venue windows. "
        "R is recommendation R, not money -- it never enters the "
        "growth ledger or the proof-of-fire counters. Indeterminate "
        "alerts carry no R; expired_open R includes unrealised "
        "mark-to-market on the half still open at expiry.")
    lines.append("")
    lines.append("| Strategy | Acct | Venue | Settled | Entered | Won | "
                 "Lost | Exp open | Exp untouch | Indet | Total R | "
                 "Realised R | PF(R) | Win rate | EV/entered |")
    lines.append("|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"
                 "---:|---:|---:|---:|")
    for row in rows:
        account_label = (
            row.get("account_id")
            or ", ".join(row.get("accounts") or [])
            or "unattributed")
        lines.append(
            f"| {row.get('strategy_id') or 'unattributed'} | "
            f"{account_label} | "
            f"{row.get('venue') or ', '.join(row.get('venues') or [])} | "
            f"{row.get('alerts_settled') or 0} | "
            f"{row.get('alerts_entered') or 0} | "
            f"{row.get('won') or 0} | "
            f"{row.get('lost') or 0} | "
            f"{row.get('expired_open') or 0} | "
            f"{row.get('expired_untouched') or 0} | "
            f"{row.get('indeterminate') or 0} | "
            f"{_fmt_r(row.get('total_r'))} | "
            f"{_fmt_r(row.get('realised_r'))} | "
            f"{_fmt_r(row.get('profit_factor_r'))} | "
            f"{_fmt_rate(row.get('win_rate'))} | "
            f"{_fmt_r(row.get('ev_per_entered_r'))} |")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# The link job: mirror register -> learning core, one UTC day per pass
# ---------------------------------------------------------------------------


class LinkGateway:
    """The mirror register as the link job sees it (LiveStateClient
    reads only -- the link never writes an alert record).

    A fake with the same method stands in for tests.
    """

    def __init__(self, client: LiveStateClient) -> None:
        self._client = client

    @classmethod
    def from_env(cls, *, timeout: float = 10.0) -> "LinkGateway":
        base_url = os.getenv("TRADERAIG_LIVE_STATE_CLOUD_URL", "").strip()
        token = os.getenv("TRADERAIG_LIVE_STATE_TOKEN", "").strip()
        if not base_url or not token:
            raise LinkError(
                "transport_unconfigured: TRADERAIG_LIVE_STATE_CLOUD_URL "
                "and TRADERAIG_LIVE_STATE_TOKEN are both required")
        service_token = os.getenv(
            LIVE_STATE_CLOUD_SERVICE_TOKEN_ENV, "").strip()
        if not service_token:
            raise LinkError(
                "transport_unconfigured: TRADERAIG_CLOUD_SERVICE_TOKEN "
                "is required for mirror reads")
        return cls(LiveStateClient(base_url, token, timeout=timeout,
                                   service_token=service_token))

    def list_settled_alerts(self) -> List[Dict[str, Any]]:
        try:
            result = self._client.fetch_alerts(
                statuses=MEASURED_ALERT_STATUSES)
        except Exception as exc:  # noqa: BLE001 -- the job must record
            # the refusal, not die on one alert's read.
            raise LinkError("mirror_unavailable: %s" % exc) from exc
        alerts = result.get("alerts")
        if not isinstance(alerts, list):
            raise LinkError(
                "mirror_unavailable: alerts response has no list")
        if len(alerts) >= MIRROR_LIST_LIMIT:
            raise LinkError(
                "list_truncated: the register returned %d alerts, the "
                "mirror list clamp -- a day linked from a truncated "
                "list would under-count" % len(alerts))
        count = result.get("count")
        if isinstance(count, int) and count > len(alerts):
            raise LinkError(
                "list_truncated: the register holds %d settled alerts "
                "but returned %d" % (count, len(alerts)))
        out: List[Dict[str, Any]] = []
        for entry in alerts:
            payload = entry.get("payload") if isinstance(entry, dict) else None
            if isinstance(payload, dict):
                out.append(payload)
        return out


class RecommendationLinkJob:
    """One pass over the settled register for one UTC day.

    The gateway is injected (production: `LinkGateway`); the store
    is injected (production: a
    `LearningRecommendationOutcomeRepository` -- any object with
    `save_day(row)` stands in). A pass lists every settled alert,
    aggregates the ones decided in the requested day, and upserts
    one row per (account, strategy). A re-run rewrites the same
    rows instead of duplicating them, because the day's measurement
    is a revision, not a second day -- so a late backfill (a
    `--date` in the past) is safe.
    """

    def __init__(self, gateway: Any, store: Any) -> None:
        self._gateway = gateway
        self._store = store
        self.results: List[Dict[str, Any]] = []

    def run_once(self, *, day: str, day_start: float, day_end: float,
                 dry_run: bool = False) -> Dict[str, Any]:
        records = self._gateway.list_settled_alerts()
        rows, skipped = aggregate_recommendation_outcomes(
            records, day=day, day_start=day_start, day_end=day_end)
        summary: Dict[str, Any] = {
            "day": str(day or ""),
            "checked": len(records),
            "recorded": 0,
            "skipped": skipped,
            "rows": [],
        }
        for row in rows:
            self.results.append({
                "account_id": row["account_id"],
                "strategy_id": row["strategy_id"],
                "alerts_settled": row["alerts_settled"],
                "total_r": row["total_r"],
            })
            summary["rows"].append(self.results[-1])
            if dry_run:
                continue
            try:
                self._store.save_day(dict(row))
            except Exception as exc:  # noqa: BLE001 - a failed write
                # is a failed pass, never a silent partial day.
                raise LinkError(
                    "link_write_failed: %s/%s %s: %s"
                    % (row.get("account_id"), row.get("strategy_id"),
                       day, exc)) from exc
            summary["recorded"] += 1
        return summary


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Link one UTC day of settled recommendation outcomes into the
    learning core, or roll stored rows up for the weekly verdict.

    Usage (on the device, repo venv python):
        python -m operations.alert_learning_link [--date YYYY-MM-DD]
            [--dry-run] [--format md|json] [--window START END]
            [--propose [--record-proposals]] [--timeout SECONDS]
    --date defaults to the previous UTC day, the day the morning
    review covers. --dry-run computes the day's rows and prints
    them without writing. --window rolls stored rows up per
    strategy for the weekly verdict (read-only). --propose drafts
    lesson proposals from stored outcome rows (read-only unless
    --record-proposals records them as status "proposed"). Exit 0 on a
    completed pass (skipped alerts are rows, not failure); exit 2
    when the job itself cannot work -- transport unconfigured,
    truncated register listing, failed write, bad arguments. A
    failed pass is never dressed up as a measured zero.
    """
    parser = argparse.ArgumentParser(
        description="Link settled recommendation outcomes into the "
                    "learning core as recommendation_outcome evidence; "
                    "--propose drafts lesson proposals from stored "
                    "outcome rows instead.")
    parser.add_argument("--date", default=None,
                        help="UTC day YYYY-MM-DD (default: previous UTC day)")
    parser.add_argument("--dry-run", action="store_true",
                        help="compute the day's rows without writing them")
    parser.add_argument("--format", dest="fmt", choices=("md", "json"),
                        default="md", help="output format (default: md)")
    parser.add_argument("--window", nargs=2, default=None,
                        metavar=("START", "END"),
                        help="roll stored rows up over START..END "
                             "(weekly verdict, read-only)")
    parser.add_argument("--propose", action="store_true",
                        help="draft lesson proposals from stored outcome "
                             "rows instead of linking a day (read-only "
                             "unless --record-proposals)")
    parser.add_argument("--record-proposals", action="store_true",
                        help="record the drafted proposals (status "
                             "proposed) in the lessons store; requires "
                             "--propose")
    parser.add_argument("--timeout", type=float, default=10.0,
                        help="mirror read timeout in seconds (default: 10)")
    args = parser.parse_args(argv)
    if args.record_proposals and not args.propose:
        print("--record-proposals requires --propose", file=sys.stderr)
        return 2

    # --- one day: date + transport first, so a missing bridge env
    # fails fast with transport_unconfigured before any DB touch.
    # --window and --propose read stored rows only, so neither
    # builds the gateway. --------------------------------------------
    date_label = None
    day_start = day_end = None
    gateway = None
    if not args.window and not args.propose:
        date_label = args.date or previous_utc_day()
        try:
            day_start, day_end = utc_day_bounds(date_label)
        except ValueError:
            print(f"bad --date {args.date!r}: expected YYYY-MM-DD",
                  file=sys.stderr)
            return 2
        try:
            gateway = LinkGateway.from_env(timeout=args.timeout)
        except LinkError as exc:
            print(f"learning-link: {exc}", file=sys.stderr)
            return 2

    try:
        from persistence.db import make_live_session, persistence_enabled
        from persistence.repositories import (
            LearningRecommendationOutcomeRepository,
        )

        if not persistence_enabled():
            print("persistence is disabled (TRADERAIG_PERSIST=0); "
                  "nothing to read", file=sys.stderr)
            return 2
        session = make_live_session()
    except Exception as exc:  # noqa: BLE001 - a failed read is exit 2
        print(f"learning-link read failed: {type(exc).__name__}: {exc}",
              file=sys.stderr)
        return 2

    try:
        repo = LearningRecommendationOutcomeRepository(session)

        # --- proposals (step 5, read-only unless --record-proposals) --
        if args.propose:
            if args.window:
                start_day, end_day = args.window
                try:
                    utc_day_bounds(start_day)
                    utc_day_bounds(end_day)
                except ValueError:
                    print(f"bad --window {args.window!r}: expected "
                          f"YYYY-MM-DD YYYY-MM-DD", file=sys.stderr)
                    return 2
                close_day = end_day
                try:
                    rows = repo.list_for_window(start_day, end_day)
                except Exception as exc:  # noqa: BLE001 - exit 2, not zero
                    print(f"learning-link read failed: {type(exc).__name__}: "
                          f"{exc}", file=sys.stderr)
                    return 2
            else:
                close_day = args.date or previous_utc_day()
                try:
                    utc_day_bounds(close_day)
                except ValueError:
                    print(f"bad --date {args.date!r}: expected YYYY-MM-DD",
                          file=sys.stderr)
                    return 2
                try:
                    rows = repo.list_for_day(close_day)
                except Exception as exc:  # noqa: BLE001 - exit 2, not zero
                    print(f"learning-link read failed: {type(exc).__name__}: "
                          f"{exc}", file=sys.stderr)
                    return 2
            drafts, skipped = propose_recommendation_lessons(
                rows, day=close_day)
            if args.fmt == "json":
                print(json.dumps(
                    {"day": close_day, "drafts": drafts,
                     "skipped": skipped}, indent=2, default=str))
            else:
                print(render_proposal_markdown(
                    drafts,
                    title="Recommendation-outcome lesson proposals "
                          f"for {close_day} ({len(drafts)} draft(s))"))
                for skip in skipped:
                    print(f"  skipped {skip.get('account_id') or '?'} "
                          f"{skip.get('strategy_id') or '?'}: "
                          f"{skip.get('reason')}")
            if args.record_proposals:
                result = record_proposal_lessons(drafts, session=session)
                print(f"recorded {result['recorded']} proposal(s), "
                      f"skipped {len(result['skipped'])}.")
                if result["skipped"]:
                    return 2
            return 0

        # --- window rollup (weekly verdict, read-only) ----------------
        if args.window:
            start_day, end_day = args.window
            try:
                rows = repo.list_for_window(start_day, end_day)
            except Exception as exc:  # noqa: BLE001 - exit 2, not zero
                print(f"learning-link read failed: {type(exc).__name__}: "
                      f"{exc}", file=sys.stderr)
                return 2
            rolled = rollup_recommendation_window(rows)
            if args.fmt == "json":
                print(json.dumps(
                    {"start": start_day, "end": end_day, "rows": rolled},
                    indent=2, default=str))
            else:
                print(render_recommendation_markdown(
                    rolled,
                    title=f"Recommendation outcomes {start_day} → "
                          f"{end_day} ({len(rolled)} strategy rollup(s))"))
            return 0

        # --- one day: link ------------------------------------------
        job = RecommendationLinkJob(gateway, repo)
        try:
            summary = job.run_once(
                day=date_label, day_start=day_start, day_end=day_end,
                dry_run=args.dry_run)
        except LinkError as exc:
            print(f"learning-link: {exc}", file=sys.stderr)
            return 2
        if args.fmt == "json":
            print(json.dumps(summary, indent=2, default=str))
        else:
            print(f"recommendation_outcome link for {date_label}: "
                  f"checked {summary['checked']} settled alert(s), "
                  f"recorded {summary['recorded']} day row(s), "
                  f"skipped {len(summary['skipped'])}.")
            for row in summary["rows"]:
                print(f"  {row['account_id']} {row['strategy_id']}: "
                      f"{row['alerts_settled']} settled, "
                      f"total {row['total_r']:+.2f}R")
            if summary["skipped"]:
                for skip in summary["skipped"]:
                    print(f"  skipped {skip.get('alert_id')}: "
                          f"{skip.get('reason')}")
            if args.dry_run:
                print("(dry run: nothing written)")
        return 0
    finally:
        try:
            session.close()
        except Exception:  # noqa: BLE001 - close must never mask the result
            pass


if __name__ == "__main__":
    raise SystemExit(main())
