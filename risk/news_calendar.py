"""News-calendar sources for the shadow trading-window guard.

First source: the sealed official BLS schedule snapshot approved
2026-12-21 (``config/news/bls-schedule-snapshot.json``). Direct
fetches of www.bls.gov are bot-blocked from both environments and
the blsmon1 mirror is stale/incomplete, so coverage comes from a
sealed snapshot of the official pages: source URLs, retrieval date,
SHA-256 seal, completeness counts, weekly refresh. A snapshot that
fails seal/completeness/staleness yields NO complete currencies, so
the guard names its blindness (``news_calendar_incomplete`` /
``news_calendar_stale``) instead of silently passing.

Shadow only: this module feeds ``risk.trading_windows`` evaluations
whose ``live_effect`` is ``none``. It never blocks anything itself.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from risk.trading_windows import CalendarSnapshot, NewsEvent

DEFAULT_BLS_SNAPSHOT_PATH = (
    Path(__file__).resolve().parents[1]
    / "config" / "news" / "bls-schedule-snapshot.json"
)
# A sealed annual schedule is not a 6-hour feed: weekly refresh plus
# 3 days grace, then the snapshot is named stale (fail-closed).
BLS_SNAPSHOT_MAX_AGE = timedelta(days=10)
BLS_EXPECTED_COUNTS = {
    "Employment Situation": 12,
    "Consumer Price Index": 12,
    "Producer Price Index": 12,
    "U.S. Import and Export Price Indexes": 12,
    "Job Openings and Labor Turnover Survey": 12,
    "Employment Cost Index": 4,
    "Productivity and Costs": 8,
}


def _seal(snapshot: Dict[str, Any]) -> str:
    canonical = json.dumps(
        {k: snapshot.get(k) for k in ("sources", "retrieved_at", "events")},
        sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(canonical).hexdigest()


def verify_bls_snapshot(snapshot: Dict[str, Any],
                        now: Optional[datetime] = None) -> List[str]:
    """Named problems; empty means the snapshot is complete USD cover."""
    problems: List[str] = []
    if snapshot.get("sha256") != _seal(snapshot):
        problems.append("bls_snapshot_seal_mismatch")
    events = snapshot.get("events") or []
    counts: Dict[str, int] = {}
    for event in events:
        counts[event.get("title", "")] = counts.get(
            event.get("title", ""), 0) + 1
    for title, expected in BLS_EXPECTED_COUNTS.items():
        if counts.get(title, 0) != expected:
            problems.append(
                f"bls_snapshot_incomplete:{title}:"
                f"{counts.get(title, 0)}!={expected}")
    ids = [e.get("event_id") for e in events]
    if len(ids) != len(set(ids)):
        problems.append("bls_snapshot_duplicate_event_ids")
    try:
        retrieved = datetime.fromisoformat(str(snapshot["retrieved_at"]))
    except (KeyError, ValueError):
        problems.append("bls_snapshot_retrieved_at_invalid")
        return problems
    if retrieved.tzinfo is None:
        retrieved = retrieved.replace(tzinfo=timezone.utc)
    now_utc = now or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    if now_utc - retrieved > BLS_SNAPSHOT_MAX_AGE:
        problems.append("news_calendar_stale:bls_snapshot_age_exceeded")
    return problems


def load_bls_calendar(
    path: Optional[Path] = None,
    now: Optional[datetime] = None,
) -> Tuple[CalendarSnapshot, List[str]]:
    """CalendarSnapshot + named problems from the sealed BLS file.

    Complete USD coverage is claimed only when seal, completeness and
    staleness all pass; otherwise the snapshot carries its events for
    inspection but no complete currency, so the guard fails closed
    by name. ``fetched_at`` is the retrieval time and the caller must
    pass ``BLS_SNAPSHOT_MAX_AGE`` as the guard's calendar_max_age.
    """
    snapshot_path = Path(path) if path is not None else DEFAULT_BLS_SNAPSHOT_PATH
    try:
        snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return (CalendarSnapshot(source="bls_snapshot_unreadable"),
                [f"bls_snapshot_unreadable:{exc.__class__.__name__}"])
    problems = verify_bls_snapshot(snapshot, now=now)
    events = []
    for raw in snapshot.get("events") or []:
        try:
            when = datetime.fromisoformat(str(raw["scheduled_at_utc"]))
        except (KeyError, ValueError):
            problems.append("bls_snapshot_event_time_invalid")
            continue
        events.append(NewsEvent(
            title=str(raw.get("title", "")),
            currency=str(raw.get("currency", "USD")),
            impact=str(raw.get("impact", "")),
            event_time=when,
            source="bls_official_snapshot",
        ))
    try:
        retrieved = datetime.fromisoformat(str(snapshot["retrieved_at"]))
    except (KeyError, ValueError):
        retrieved = None
    return (CalendarSnapshot(
        events=tuple(events),
        fetched_at=retrieved,
        source="bls_official_snapshot",
        complete_currencies=() if problems else ("USD",),
    ), problems)


def merge_calendars(
    parts: Sequence[Tuple[CalendarSnapshot, timedelta]],
    now: datetime,
) -> CalendarSnapshot:
    """Merge per-source calendars (BLS snapshot + future BEA/Fed/ECB).

    Each source is judged fresh by its OWN max age at merge time; a
    stale source contributes its events but not its completeness, so
    one fresh source never masks another source's blindness. The
    merged snapshot is stamped ``fetched_at=now`` and must be
    re-merged (not cached past the shortest source max age).
    """
    now_utc = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    events: List[NewsEvent] = []
    complete: List[str] = []
    sources: List[str] = []
    for snapshot, max_age in parts:
        events.extend(snapshot.events)
        if snapshot.source:
            sources.append(snapshot.source)
        fetched = snapshot.fetched_at
        if fetched is None:
            continue
        fetched_utc = (fetched if fetched.tzinfo
                       else fetched.replace(tzinfo=timezone.utc))
        if now_utc - fetched_utc <= max_age:
            for currency in snapshot.complete_currencies:
                if currency not in complete:
                    complete.append(currency)
    return CalendarSnapshot(
        events=tuple(events),
        fetched_at=now_utc,
        source="+".join(sources),
        complete_currencies=tuple(complete),
    )
