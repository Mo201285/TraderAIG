"""The single recommendations register feed (design §6, step 3).

One feed for every account and venue, read from ``mirror_alerts``:
the NEW/FINISHED groups per account, the under-review list, and
per-card readiness. Totals are always per account, never combined
across accounts (the December rule: each owner's total stands
alone, even when the cycle is shared).

The under-review list carries no execution fields -- no entry
range, stop, target, or size -- by construction: the lab registry
never holds them, and the feed never invents them. An entry is
under review when the lab holds it at candidate or validated stage
and no active clearance covers it.

Readiness is the display rule of ``operations.alert_display``: when
the alert's account is not covered by the per-account live read,
the live conditions are ``unknown`` and the overall readiness is
``unknown`` -- never guessed, never shown ready, never blocked as
not ready (decided 2026-12-08). A feed built without live coverage
shows unknown readiness for every card; that is the honest answer,
not a gap.

``read_new_recommendations`` is the register reader that replaces
the FundedNext signal-alert cron's ``recommendations.json`` scp pull:
a poller reads new recommendations for one account from this feed
and advances a ``received_at`` watermark. It never reads a file on
the device, and it never touches the live cron or the evaluator
schedule.
"""

from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from operations.alert_display import (
    compute_display_readiness,
    format_countdown,
    group_alerts,
)
from operations.clearance_index import load_clearance_index
from persistence.repositories import MirrorRepository

FEED_SCHEMA = 1

#: Lab stages that count as "under review": the strategy has
#: validation evidence but no active clearance. Paper/production
#: are live stages, research has no validation to show, and
#: quarantined is a demotion sink, never a recommendation.
UNDER_REVIEW_STAGES = ("candidate", "validated")

#: Default registry file, repo-relative. The registry file is lab
#: output, not a tracked repo file: when it is missing the feed
#: reports the problem and returns an empty under-review list
#: rather than failing the whole feed.
DEFAULT_REGISTRY_REL = "research/strategy_lab/registry.json"


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _iso_utc(moment: float) -> str:
    return datetime.fromtimestamp(
        float(moment), tz=timezone.utc).isoformat().replace("+00:00", "Z")


def build_under_review(*, clearance_index=None,
                       registry_path=None) -> Tuple[List[Dict[str, Any]],
                                                    List[str]]:
    """The under-review list (design §5 F4): candidate/validated lab
    entries with no active clearance, without execution fields.

    Returns ``(items, problems)``. A missing or unreadable registry
    or clearance index yields an empty list and a recorded problem --
    never an exception, never an invented entry.
    """
    problems: List[str] = []
    try:
        index = clearance_index or load_clearance_index()
    except Exception as exc:  # the feed must never fail on the index
        return [], ["clearance index unreadable: %s" % exc]
    active = {str(sid) for sid in index.active_strategy_ids()}
    problems.extend(str(p) for p in (index.problems or []))
    path = Path(registry_path) if registry_path is not None else (
        _repo_root() / DEFAULT_REGISTRY_REL)
    if not os.path.exists(path):
        problems.append("registry file not found: %s" % path)
        return [], problems
    try:
        from research.strategy_lab.contracts import PromotionStage
        from research.strategy_lab.registry import StrategyRegistry

        registry = StrategyRegistry(path=str(path))
        registry.load()
    except Exception as exc:
        problems.append("registry unreadable (%s): %s" % (path, exc))
        return [], problems
    items: List[Dict[str, Any]] = []
    for stage_name in UNDER_REVIEW_STAGES:
        stage = PromotionStage(stage_name)
        for entry in registry.list(stage):
            sid = str(entry.strategy_id)
            if sid in active:
                continue
            validation = entry.validation
            evidence: Dict[str, Any] = {}
            if validation is not None:
                evidence = {
                    "trades": int(validation.samples or 0),
                    "win_rate": float(validation.win_rate or 0.0),
                    "ev_r": float(validation.expected_value or 0.0),
                    "profit_factor": float(
                        validation.profit_factor or 0.0),
                    "oos_ev": validation.oos_ev,
                    "walkforward": "%d/%d" % (
                        int(validation.walkforward_wins or 0),
                        int(validation.walkforward_folds or 0)),
                    "survival": float(
                        validation.monte_carlo_survival or 0.0),
                    "max_drawdown_r": float(
                        validation.max_drawdown or 0.0),
                }
            items.append({
                "strategy_id": sid,
                "asset": str(entry.asset),
                "family": str(entry.family.value),
                "stage": stage_name,
                "venue": str(entry.venue or "mt5"),
                "evidence": evidence,
            })
    items.sort(key=lambda item: item["strategy_id"])
    return items, problems


def _with_readiness(repo: MirrorRepository, entry: Dict[str, Any], *,
                    live: Optional[Dict[str, Any]], now: float
                    ) -> Dict[str, Any]:
    """Attach the display readiness + countdown to one NEW card.

    The entry itself is copied, never mutated in place. Bars come
    from the stored window; without a window the bar conditions are
    unknown. Live coverage comes from ``live``; without it the live
    conditions are unknown and the overall is unknown.
    """
    card = dict(entry)
    payload = entry.get("payload") or {}
    acct = str(payload.get("account") or "")
    symbol = str(payload.get("symbol") or "").upper()
    bars: List[Any] = []
    window = repo.get_alert_window(str(payload.get("alert_id") or ""))
    if window is not None:
        bars = (window.get("payload") or {}).get("bars") or []
    coverage = (live or {}).get(acct) if isinstance(live, dict) else None
    covered = coverage is not None
    risk_breaches = None
    position_open = None
    if covered:
        risk_breaches = coverage.get("risk_breaches")
        positions = coverage.get("positions") or {}
        position_open = positions.get(symbol) if isinstance(
            positions, dict) else None
    card["readiness"] = compute_display_readiness(
        payload, bars, now=float(now), account_covered=covered,
        risk_breaches=risk_breaches, position_open=position_open)
    card["countdown"] = format_countdown(
        payload.get("expires_at"), float(now))
    return card


def build_register_feed(session, *, account=None, clearance_index=None,
                        registry_path=None, live=None, now=None
                        ) -> Dict[str, Any]:
    """The single register feed from ``mirror_alerts``.

    ``session`` is a persistence session (live or test). ``account``
    restricts the feed to one account (login or profile id); without
    it every account appears, each with its own groups and counts --
    never a combined total. ``live`` maps account ->
    ``{"risk_breaches": int | None, "positions": {symbol: bool}}``;
    an account absent from it is uncovered and its cards show
    unknown readiness.
    """
    moment = float(now) if now is not None else time.time()
    repo = MirrorRepository(session)
    entries = repo.list_alert_records(
        account=str(account).strip() if account else None, limit=500)
    per_account: Dict[str, List[Dict[str, Any]]] = {}
    for entry in entries:
        acct = str((entry.get("payload") or {}).get("account") or "")
        per_account.setdefault(acct, []).append(entry)
    accounts: Dict[str, Any] = {}
    for acct in sorted(per_account):
        grouped = group_alerts(per_account[acct])
        new_cards = [_with_readiness(repo, entry, live=live, now=moment)
                     for entry in grouped["new"]]
        accounts[acct] = {
            "new": new_cards,
            "finished": list(grouped["finished"]),
            "counts": {"new": len(new_cards),
                       "finished": len(grouped["finished"])},
        }
    under_review, problems = build_under_review(
        clearance_index=clearance_index, registry_path=registry_path)
    return {
        "schema": FEED_SCHEMA,
        "generated_at": _iso_utc(moment),
        "accounts": accounts,
        "under_review": under_review,
        "problems": problems,
    }


def read_new_recommendations(session, account, *,
                             since_received_at: float = 0.0,
                             limit: int = 100
                             ) -> Tuple[List[Dict[str, Any]], float]:
    """New recommendations for one account, after a watermark.

    The replacement for the FundedNext signal-alert cron's
    ``recommendations.json`` scp pull: a poller calls this with the
    watermark from its last poll and gets every NEW-group record for
    the account with ``received_at`` past the watermark, oldest
    first, plus the new watermark (the highest ``received_at`` seen,
    or the input watermark when nothing is new). A poller that
    restarts re-reads from its stored watermark; alert_ids let it
    dedupe. At most ``limit`` records are returned per call.
    """
    since = float(since_received_at or 0.0)
    repo = MirrorRepository(session)
    entries = repo.list_alert_records(
        account=str(account).strip(), statuses=("open", "entered"),
        limit=max(1, min(int(limit), 500)))
    fresh = [e for e in entries
             if float(e.get("received_at") or 0.0) > since]
    fresh.sort(key=lambda e: (float(e.get("received_at") or 0.0),
                              str(e.get("alert_id") or "")))
    watermark = since
    for entry in fresh:
        watermark = max(watermark, float(entry.get("received_at") or 0.0))
    return fresh, watermark
