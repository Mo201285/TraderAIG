"""Chart-alerts step (e): link settled recommendation outcomes into the
shared learning core as `recommendation_outcome` evidence.

Design (files/recommendation-chart-alerts/design.md §7/§8e): a
recommendation's chart-measured R never enters the growth ledger as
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

This module is a READER of settled records, never a writer of
outcomes: it reads settled alerts from the mirror register (the
outcome job, step (c), already settled them; a settled outcome is
final), aggregates one UTC day of them into per-(account, strategy)
rows, and upserts those rows into the learning core's store. It
never re-settles, never recomputes an outcome, never mutates a
record -- there is no settle/measure call anywhere in this module,
and a test pins that. An unsettled alert (open/entered) contributes
nothing. An `indeterminate` outcome is recorded as indeterminate,
never guessed into a win or a loss. An alert whose outcome block
fails the mirror's own settled-record validation is skipped with a
reason, never counted.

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
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from operations.learning_core import previous_utc_day, utc_day_bounds  # noqa: E402
from operations.live_state import LiveStateClient  # noqa: E402
from operations.mirror import (  # noqa: E402
    MEASURED_ALERT_STATUSES,
    SETTLED_ALERT_STATUSES,
    validate_settled_alert_record,
)

logger = logging.getLogger("operations.alert_learning_link")

__all__ = [
    "LinkError",
    "LinkGateway",
    "MIRROR_LIST_LIMIT",
    "RECOMMENDATION_OUTCOME_SOURCE",
    "ROW_FIELDS",
    "RecommendationLinkJob",
    "aggregate_recommendation_outcomes",
    "main",
    "record_recommendation_day",
    "render_recommendation_markdown",
    "rollup_recommendation_window",
]

#: The evidence kind name (design §7): recommendation outcomes are
#: their own kind in the learning core, never mixed into trip money.
RECOMMENDATION_OUTCOME_SOURCE = "recommendation_outcome"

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
        "Chart-measured recommendation R (design §7): alerts the "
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
        return cls(LiveStateClient(base_url, token, timeout=timeout))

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
                                                 [--dry-run]
                                                 [--format md|json]
                                                 [--window START END]
                                                 [--timeout SECONDS]
    --date defaults to the previous UTC day, the day the morning
    review covers. --dry-run computes the day's rows and prints
    them without writing. --window rolls stored rows up per
    strategy for the weekly verdict (read-only). Exit 0 on a
    completed pass (skipped alerts are rows, not failure); exit 2
    when the job itself cannot work -- transport unconfigured,
    truncated register listing, failed write, bad arguments. A
    failed pass is never dressed up as a measured zero.
    """
    parser = argparse.ArgumentParser(
        description="Link settled recommendation outcomes into the "
                    "learning core as recommendation_outcome evidence.")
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
    parser.add_argument("--timeout", type=float, default=10.0,
                        help="mirror read timeout in seconds (default: 10)")
    args = parser.parse_args(argv)

    # --- one day: date + transport first, so a missing bridge env
    # fails fast with transport_unconfigured before any DB touch ----
    date_label = None
    day_start = day_end = None
    gateway = None
    if not args.window:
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
