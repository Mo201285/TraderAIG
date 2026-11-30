"""Referral tracking: the read-only funnel over the referral programme.

The programme itself (issue / attribute / verify / reward) lives in
`accounts/referral_attribution.py` and `accounts/referral_rewards.py`. This
module answers a different question: *what happened, and where did it stop?*
It aggregates the rows those modules wrote into a funnel, joins a single
code's rows into a journey, and evaluates the two operator alerts the owner
approved (orphaned events, repeated webhook failure).

Read-only by construction. It calls only `list`/`get` repository methods and
the consistency checker's orphan report; it never writes, never grants, never
verifies, and never reads or writes a trade permission. Every outgoing
payload carries `is_authorisation: False` and names the Risk Governor as the
only trade authority, exactly like the rest of the referral family.

Honesty rules, enforced here rather than trusted to callers:

* Clicks are provider-level only. The only click source is the public
  ForTraders affiliate link (`/r/fortraders`), counted as daily aggregates
  with no visitor identifiers and no per-code breakdown. Clicks are therefore
  reported as a separate, click-only number -- never converted into signups,
  sales, or rewards, and never attributed to a single code or sponsor.
* The daily series is a creation-day cohort: rows created on that day,
  counted by their *current* status. A referral created on Monday and
  verified on Wednesday counts as "issued" on Monday and "verified" on
  Monday too, because the store records no attribution timestamp -- only
  `created_at` and `verified_at`. The cohort basis is stated in the payload
  (`series_basis`) so nobody reads it as a transition-day series.
* An orphaned event is the consistency checker's definition: an event whose
  provider, referral, or attributed account is no longer known. Orphans are
  listed, never silently dropped; an orphan the store cannot attribute to an
  owner is excluded from that owner's view (fail closed).
* Scope (owner decision 5.1): the tracking serves the Wednesday round
  261202, December, and The5ers programmes. Referral rows carry no
  competition tag, so there is no code-level scope filter -- the funnel
  covers every registered provider programme, and the decided scope is the
  set of programmes it serves. If a programme tag is ever added to the
  referral rows, the filter belongs here, in `funnel()`.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from persistence.repositories_accounts import (
    EVENT_ATTRIBUTED,
    REFERRAL_ATTRIBUTED,
    REFERRAL_DECLINED,
    REFERRAL_PENDING,
    REFERRAL_VERIFIED,
    REWARD_FAILED,
    REWARD_ISSUED,
    AccountConsistencyChecker,
    ProviderWebhookDeliveryRepository,
    ReferralEventRepository,
    ReferralRepository,
)

# The authority flag every referral payload carries, so a registry row that
# answers "where did this account come from?" is never read as "may this
# account trade?". The Risk Governor is the only answer to that question.
TRADE_AUTHORITY = "risk/governor.py"
IS_AUTHORISATION = False

# Alert thresholds (owner decision 5.4).
ORPHAN_DAILY_THRESHOLD = 5
WEBHOOK_FAILURE_THRESHOLD = 3
WEBHOOK_FAILURE_WINDOW_HOURS = 24
# A delivery outcome that counts as a webhook failure. "duplicate" is a
# benign dedupe, not a failure; "accepted" is success.
WEBHOOK_FAILURE_OUTCOMES = frozenset({
    "unknown_provider",
    "invalid_body",
    "bad_signature",
    "unknown_code",
})

# The only click source. Clicks exist for ForTraders alone (the public
# affiliate link); every other provider has no click aggregate.
CLICK_PROVIDER_ID = "fortraders"


def _enrich(payload: Dict[str, Any]) -> Dict[str, Any]:
    return {**payload, "is_authorisation": IS_AUTHORISATION,
            "trade_authority": TRADE_AUTHORITY, "read_only": True}


def _day(value: Any) -> str:
    """The UTC calendar day (YYYY-MM-DD) of an ISO timestamp, or "".

    Strict: a string that is not a real calendar date (month 13, day 32)
    is not a day, so a malformed `since`/`until` is refused rather than
    silently matching nothing.
    """
    text = str(value or "").strip()[:10]
    try:
        return datetime.strptime(text, "%Y-%m-%d").strftime("%Y-%m-%d")
    except (ValueError, TypeError):
        return ""


def _parse_iso(value: Any) -> Optional[datetime]:
    try:
        parsed = datetime.fromisoformat(str(value or "").strip())
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _default_click_summary() -> Optional[Dict[str, Any]]:
    """The ForTraders click-only aggregate, or None when it cannot be read.

    The summary raises when the ForTraders provider is not registered or
    not active; a tracking read must not fail because the click aggregate
    is unavailable -- clicks are a side number, so they are reported as
    unavailable instead of zero.
    """
    try:
        from providers.fortraders_affiliate_tracking import (
            fortraders_affiliate_tracking,
        )

        return fortraders_affiliate_tracking.summary()
    except Exception:  # noqa: BLE001 - clicks are a side number
        return None


class ReferralTracking:
    """Read-only funnel, journey, and alert evaluation over referrals.

    All repositories are injectable so tests can run against a bound test
    session instead of the live store; the defaults are the live stores.
    """

    def __init__(
        self,
        *,
        referral_repo: Optional[ReferralRepository] = None,
        event_repo: Optional[ReferralEventRepository] = None,
        checker: Optional[AccountConsistencyChecker] = None,
        delivery_repo: Optional[ProviderWebhookDeliveryRepository] = None,
        click_summary: Optional[Callable[[], Optional[Dict[str, Any]]]] = None,
    ) -> None:
        self._referrals = referral_repo or ReferralRepository()
        self._events = event_repo or ReferralEventRepository()
        self._checker = checker or AccountConsistencyChecker()
        self._deliveries = delivery_repo or ProviderWebhookDeliveryRepository()
        self._click_summary = (
            click_summary if click_summary is not None
            else _default_click_summary
        )

    # -- funnel ----------------------------------------------------------

    def funnel(self, *, provider_id: str = "", owner_user_id: str = "",
               since: str = "", until: str = "") -> Dict[str, Any]:
        """Aggregate the referral funnel over the filtered cohort.

        `since`/`until` are UTC calendar days (YYYY-MM-DD) bounding the
        cohort by `created_at`. Counts are over the cohort only; the series
        is a creation-day cohort (see the module docstring).
        """
        provider_id = str(provider_id or "").strip()
        owner_user_id = str(owner_user_id or "").strip()
        since = str(since or "").strip()
        until = str(until or "").strip()
        if since and _day(since) == "":
            raise ValueError(f"since must be a YYYY-MM-DD date, got {since!r}")
        if until and _day(until) == "":
            raise ValueError(f"until must be a YYYY-MM-DD date, got {until!r}")

        if owner_user_id:
            referrals = self._referrals.list_for_owner(owner_user_id)
        elif provider_id:
            referrals = self._referrals.list_by_provider(provider_id)
        else:
            referrals = self._referrals.list_all()
        referrals = [r for r in referrals
                     if (not provider_id or r.get("provider_id") == provider_id)
                     and (not since or _day(r.get("created_at")) >= since)
                     and (not until or _day(r.get("created_at")) <= until)]
        referral_by_id = {r["referral_id"]: r for r in referrals
                          if r.get("referral_id")}
        referral_ids = set(referral_by_id)

        events = self._events.list_all()
        events = [e for e in events
                  if (not provider_id or e.get("provider_id") == provider_id)
                  and (not since or _day(e.get("created_at")) >= since)
                  and (not until or _day(e.get("created_at")) <= until)]
        if owner_user_id:
            events = [e for e in events
                      if e.get("referral_id") in referral_ids]

        orphans = self._orphans_for(referrals, provider_id, owner_user_id,
                                    since, until)

        clicks = self._clicks_for(provider_id, owner_user_id)

        by_provider = self._by_provider(referrals, events, orphans)
        by_code = self._by_code(referrals, events, orphans)
        series = self._series(referrals, events, orphans, since, until)

        return _enrich({
            "scope": {
                "provider_id": provider_id or None,
                "owner_user_id": owner_user_id or None,
                "since": since or None,
                "until": until or None,
                "programmes": ["wednesday-261202", "december", "the5ers"],
            },
            "issued": len(referrals),
            "attributed": sum(
                1 for r in referrals
                if r.get("attribution_status") in
                (REFERRAL_ATTRIBUTED, REFERRAL_VERIFIED)),
            "verified": sum(
                1 for r in referrals
                if r.get("attribution_status") == REFERRAL_VERIFIED),
            "declined": sum(
                1 for r in referrals
                if r.get("attribution_status") == REFERRAL_DECLINED),
            "pending": sum(
                1 for r in referrals
                if r.get("attribution_status") == REFERRAL_PENDING),
            "events_received": len(events),
            "rewarded": sum(
                1 for e in events
                if e.get("reward_status") == REWARD_ISSUED),
            "reward_failed": sum(
                1 for e in events
                if e.get("reward_status") == REWARD_FAILED),
            "orphaned_events": len(orphans),
            "orphans": orphans,
            "clicks": clicks,
            "by_provider": by_provider,
            "by_code": by_code,
            "series": series,
            "series_basis": (
                "creation-day cohort: rows created on that day, counted by "
                "their current status (the store records no attribution "
                "timestamp; verified uses verified_at only for the funnel "
                "total, not the series)"),
        })

    # -- journey -----------------------------------------------------------

    def journey(self, *, provider_id: str,
                referral_code: str) -> Dict[str, Any]:
        """Join one code's rows into a journey.

        Raises ValueError for an unknown code. Clicks are provider-level
        only (see the module docstring) and are reported as such, never as
        this code's clicks.
        """
        provider_id = str(provider_id or "").strip()
        referral_code = str(referral_code or "").strip()
        referral = self._referrals.get_by_code(provider_id, referral_code)
        if referral is None:
            raise ValueError(
                f"referral code {referral_code!r} is not issued for provider "
                f"{provider_id!r}")
        referral_id = str(referral.get("referral_id") or "")
        events = [e for e in self._events.list_all()
                  if str(e.get("referral_id") or "") == referral_id]
        events.sort(key=lambda e: str(e.get("created_at") or ""))

        reward = None
        for event in events:
            if event.get("reward_status") in (REWARD_ISSUED, REWARD_FAILED):
                reward = {
                    "event_id": event.get("event_id"),
                    "reward_status": event.get("reward_status"),
                    "reward_product": event.get("reward_product"),
                    "granted": event.get("reward_status") == REWARD_ISSUED,
                    "error_detail": event.get("error_detail") or "",
                }
                break
        if reward is None and events:
            first = events[0]
            reward = {
                "event_id": first.get("event_id"),
                "reward_status": first.get("reward_status") or "",
                "reward_product": first.get("reward_product") or "",
                "granted": False,
                "error_detail": "",
            }

        orphan_ids = {o["event_id"] for o in
                      self._checker.orphaned_referral_events()}
        gaps: List[str] = []
        if not events:
            gaps.append("no_event")
        if any(e.get("event_status") != EVENT_ATTRIBUTED for e in events):
            gaps.append("event_not_attributed")
        if referral.get("attribution_status") == REFERRAL_ATTRIBUTED:
            gaps.append("attributed_not_verified")
        if (referral.get("attribution_status") == REFERRAL_VERIFIED
                and reward is not None and not reward["granted"]
                and reward.get("reward_product")):
            gaps.append("verified_no_reward")
        if any(str(e.get("event_id") or "") in orphan_ids for e in events):
            gaps.append("orphaned")

        clicks = None
        if provider_id == CLICK_PROVIDER_ID:
            try:
                summary = self._click_summary()
            except Exception:  # noqa: BLE001 - clicks are a side number
                summary = None
            if summary is not None:
                clicks = {
                    "provider_id": CLICK_PROVIDER_ID,
                    "redirect_requests": summary.get("redirect_requests"),
                    "last_redirect_at": summary.get("last_redirect_at"),
                    "click_tracking_only": True,
                    "conversion_tracking": False,
                    "scope": "provider",
                    "note": ("provider-level clicks, not this code's clicks; "
                             "clicks never imply signups or sales"),
                }
        return _enrich({
            "referral": referral,
            "events": events,
            "reward": reward,
            "clicks": clicks,
            "gaps": gaps,
        })

    # -- alerts --------------------------------------------------------------

    def alert_state(self, *, today: str = "",
                    now: Optional[datetime] = None) -> Dict[str, Any]:
        """Evaluate the two operator alerts without sending anything.

        `today` is the UTC calendar day the orphan count is measured on
        (defaults to today). Webhook failures are counted over the last 24
        hours by delivery `created_at`.
        """
        now = now or datetime.now(timezone.utc)
        today = str(today or "").strip() or now.date().isoformat()

        orphans = self._orphans_for([], "", "", "", "")
        orphans_today = [o for o in orphans
                         if _day(o.get("created_at")) == today]
        orphan_breached = len(orphans_today) >= ORPHAN_DAILY_THRESHOLD

        window_start = now.timestamp() - WEBHOOK_FAILURE_WINDOW_HOURS * 3600
        failures = 0
        for delivery in self._deliveries.list_all():
            if delivery.get("outcome") not in WEBHOOK_FAILURE_OUTCOMES:
                continue
            created = _parse_iso(delivery.get("created_at"))
            if created is not None and created.timestamp() >= window_start:
                failures += 1
        webhook_breached = failures >= WEBHOOK_FAILURE_THRESHOLD

        return {
            "checked_at": now.isoformat(),
            "today": today,
            "orphans_today": len(orphans_today),
            "orphan_threshold": ORPHAN_DAILY_THRESHOLD,
            "orphan_breached": orphan_breached,
            "webhook_failures_24h": failures,
            "webhook_threshold": WEBHOOK_FAILURE_THRESHOLD,
            "webhook_breached": webhook_breached,
            "breached": orphan_breached or webhook_breached,
        }

    def check_and_alert(self, *, state_path: Optional[str] = None,
                        sender: Any = None, today: str = "",
                        now: Optional[datetime] = None) -> Dict[str, Any]:
        """Evaluate the alerts and send only on a new breach.

        The watermark (one alert per condition per UTC day) follows the
        tournament watch's pattern: a breach alerts once when it first
        appears, not on every check while it persists. `sender` defaults
        to the module-level `alerts` router; `state_path` defaults to
        `logs/referral_tracking_alerts.json` under the repo root.
        """
        state = self.alert_state(today=today, now=now)
        today = state["today"]
        path = Path(state_path) if state_path else (
            Path(__file__).resolve().parents[1] / "logs"
            / "referral_tracking_alerts.json")
        watermark = self._read_watermark(path)
        alerted: List[str] = []
        if sender is None:
            from operations.alerts import alerts as sender

        if state["orphan_breached"] and watermark.get("orphan_alerted_day") != today:
            sender.alert(
                "warn", "Referral tracking: orphaned events above threshold",
                f"orphaned referral events today: {state['orphans_today']} "
                f"(threshold {ORPHAN_DAILY_THRESHOLD}); review the orphan "
                f"list in Referrals tracking")
            watermark["orphan_alerted_day"] = today
            alerted.append("orphan")
        if state["webhook_breached"] and watermark.get("webhook_alerted_day") != today:
            sender.alert(
                "warn", "Referral tracking: repeated webhook failures",
                f"failed webhook deliveries in 24h: "
                f"{state['webhook_failures_24h']} "
                f"(threshold {WEBHOOK_FAILURE_THRESHOLD}); outcomes "
                f"{sorted(WEBHOOK_FAILURE_OUTCOMES)}")
            watermark["webhook_alerted_day"] = today
            alerted.append("webhook")
        if alerted:
            self._write_watermark(path, watermark)
        return {**state, "alerted": alerted}

    # -- internals ---------------------------------------------------------

    def _orphans_for(self, referrals: List[Dict[str, Any]],
                     provider_id: str, owner_user_id: str, since: str,
                     until: str) -> List[Dict[str, Any]]:
        """Orphaned events, joined with their event rows for `created_at`.

        The checker's rows carry no timestamp, so the join always reads the
        full event list (a filtered cohort would hide an orphan's date).
        An orphan whose event row is gone is still listed (with `created_at`
        None) -- never silently dropped.
        """
        referral_ids = {str(r.get("referral_id") or "") for r in referrals}
        event_by_id = {str(e.get("event_id") or ""): e
                       for e in self._events.list_all()}
        orphans = []
        for orphan in self._checker.orphaned_referral_events():
            event = event_by_id.get(str(orphan.get("event_id") or ""))
            created_at = (event or {}).get("created_at")
            if provider_id and orphan.get("provider_id") != provider_id:
                continue
            if owner_user_id and str(
                    orphan.get("referral_id") or "") not in referral_ids:
                continue
            if since and _day(created_at) and _day(created_at) < since:
                continue
            if until and _day(created_at) and _day(created_at) > until:
                continue
            orphans.append({**orphan, "created_at": created_at})
        return orphans

    def _clicks_for(self, provider_id: str,
                    owner_user_id: str) -> Optional[Dict[str, Any]]:
        """The ForTraders click-only aggregate, or None with the reason."""
        if owner_user_id:
            return None
        if provider_id and provider_id != CLICK_PROVIDER_ID:
            return None
        try:
            summary = self._click_summary()
        except Exception:  # noqa: BLE001 - clicks are a side number
            return None
        if summary is None:
            return None
        return {
            "provider_id": CLICK_PROVIDER_ID,
            "redirect_requests": summary.get("redirect_requests"),
            "last_redirect_at": summary.get("last_redirect_at"),
            "click_tracking_only": True,
            "conversion_tracking": False,
            "note": ("clicks only -- never signups, sales, or rewards; "
                     "provider-level, not per-code"),
        }

    @staticmethod
    def _by_provider(referrals: List[Dict[str, Any]],
                     events: List[Dict[str, Any]],
                     orphans: List[Dict[str, Any]]) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for row in referrals:
            provider = str(row.get("provider_id") or "unknown")
            bucket = out.setdefault(provider, {
                "issued": 0, "attributed": 0, "verified": 0, "declined": 0,
                "pending": 0, "events_received": 0, "rewarded": 0,
                "reward_failed": 0, "orphaned_events": 0})
            bucket["issued"] += 1
            status = row.get("attribution_status")
            if status in (REFERRAL_ATTRIBUTED, REFERRAL_VERIFIED):
                bucket["attributed"] += 1
            if status == REFERRAL_VERIFIED:
                bucket["verified"] += 1
            if status == REFERRAL_DECLINED:
                bucket["declined"] += 1
            if status == REFERRAL_PENDING:
                bucket["pending"] += 1
        for event in events:
            provider = str(event.get("provider_id") or "unknown")
            bucket = out.setdefault(provider, {
                "issued": 0, "attributed": 0, "verified": 0, "declined": 0,
                "pending": 0, "events_received": 0, "rewarded": 0,
                "reward_failed": 0, "orphaned_events": 0})
            bucket["events_received"] += 1
            if event.get("reward_status") == REWARD_ISSUED:
                bucket["rewarded"] += 1
            if event.get("reward_status") == REWARD_FAILED:
                bucket["reward_failed"] += 1
        for orphan in orphans:
            provider = str(orphan.get("provider_id") or "unknown")
            bucket = out.setdefault(provider, {
                "issued": 0, "attributed": 0, "verified": 0, "declined": 0,
                "pending": 0, "events_received": 0, "rewarded": 0,
                "reward_failed": 0, "orphaned_events": 0})
            bucket["orphaned_events"] += 1
        return out

    @staticmethod
    def _by_code(referrals: List[Dict[str, Any]],
                 events: List[Dict[str, Any]],
                 orphans: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """One row per code. No owner_user_id: the aggregate carries no user
        PII (owner decision 5.6); the operator reads a code's sponsor through
        the existing referral routes."""
        by_key: Dict[str, Dict[str, Any]] = {}
        for row in referrals:
            key = f"{row.get('provider_id')}|{row.get('referral_code')}"
            bucket = by_key.setdefault(key, {
                "provider_id": row.get("provider_id"),
                "referral_code": row.get("referral_code"),
                "referral_id": row.get("referral_id"),
                "issued": 0, "attributed": 0, "verified": 0, "declined": 0,
                "pending": 0, "events_received": 0, "rewarded": 0,
                "reward_failed": 0, "orphaned_events": 0})
            bucket["issued"] += 1
            status = row.get("attribution_status")
            if status in (REFERRAL_ATTRIBUTED, REFERRAL_VERIFIED):
                bucket["attributed"] += 1
            if status == REFERRAL_VERIFIED:
                bucket["verified"] += 1
            if status == REFERRAL_DECLINED:
                bucket["declined"] += 1
            if status == REFERRAL_PENDING:
                bucket["pending"] += 1
        referral_to_key = {str(r.get("referral_id") or ""):
                           f"{r.get('provider_id')}|{r.get('referral_code')}"
                           for r in referrals}
        for event in events:
            key = referral_to_key.get(str(event.get("referral_id") or ""))
            if key is None:
                key = f"{event.get('provider_id')}|{event.get('referral_code')}"
            bucket = by_key.setdefault(key, {
                "provider_id": event.get("provider_id"),
                "referral_code": event.get("referral_code"),
                "referral_id": event.get("referral_id"),
                "issued": 0, "attributed": 0, "verified": 0, "declined": 0,
                "pending": 0, "events_received": 0, "rewarded": 0,
                "reward_failed": 0, "orphaned_events": 0})
            bucket["events_received"] += 1
            if event.get("reward_status") == REWARD_ISSUED:
                bucket["rewarded"] += 1
            if event.get("reward_status") == REWARD_FAILED:
                bucket["reward_failed"] += 1
        for orphan in orphans:
            key = referral_to_key.get(str(orphan.get("referral_id") or ""))
            if key is None:
                key = (f"{orphan.get('provider_id')}|"
                       f"{orphan.get('referral_code')}")
            bucket = by_key.setdefault(key, {
                "provider_id": orphan.get("provider_id"),
                "referral_code": orphan.get("referral_code"),
                "referral_id": orphan.get("referral_id"),
                "issued": 0, "attributed": 0, "verified": 0, "declined": 0,
                "pending": 0, "events_received": 0, "rewarded": 0,
                "reward_failed": 0, "orphaned_events": 0})
            bucket["orphaned_events"] += 1
        return sorted(by_key.values(),
                      key=lambda b: (str(b.get("provider_id") or ""),
                                     str(b.get("referral_code") or "")))

    @staticmethod
    def _series(referrals: List[Dict[str, Any]],
                events: List[Dict[str, Any]],
                orphans: List[Dict[str, Any]], since: str,
                until: str) -> List[Dict[str, Any]]:
        """Daily creation-day cohort (see the module docstring)."""
        days = sorted({d for d in (
            [_day(r.get("created_at")) for r in referrals]
            + [_day(e.get("created_at")) for e in events]
            + [_day(o.get("created_at")) for o in orphans]) if d})
        if since:
            days = [d for d in days if d >= since]
        if until:
            days = [d for d in days if d <= until]
        series = []
        for day in days:
            day_referrals = [r for r in referrals
                             if _day(r.get("created_at")) == day]
            day_events = [e for e in events
                          if _day(e.get("created_at")) == day]
            day_orphans = [o for o in orphans
                           if _day(o.get("created_at")) == day]
            series.append({
                "day": day,
                "issued": len(day_referrals),
                "attributed": sum(
                    1 for r in day_referrals
                    if r.get("attribution_status") in
                    (REFERRAL_ATTRIBUTED, REFERRAL_VERIFIED)),
                "verified": sum(
                    1 for r in day_referrals
                    if r.get("attribution_status") == REFERRAL_VERIFIED),
                "rewarded": sum(
                    1 for e in day_events
                    if e.get("reward_status") == REWARD_ISSUED),
                "orphaned": len(day_orphans),
                "events_received": len(day_events),
            })
        return series

    @staticmethod
    def _read_watermark(path: Path) -> Dict[str, Any]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _write_watermark(path: Path, watermark: Dict[str, Any]) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(watermark, sort_keys=True),
                            encoding="utf-8")
        except OSError:
            # A tracking alert must never fail the trading path for a
            # watermark write; the next check retries the alert.
            pass


# Re-exported for callers that already import the thresholds from here.
__all__ = [
    "ReferralTracking",
    "ORPHAN_DAILY_THRESHOLD",
    "WEBHOOK_FAILURE_THRESHOLD",
    "WEBHOOK_FAILURE_OUTCOMES",
    "TRADE_AUTHORITY",
    "IS_AUTHORISATION",
]
