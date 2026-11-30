"""Referral tracking: the read-only funnel, journey, and alerts.

The properties pinned here are the ones the bundle promises and the
governance boundaries require:

- the funnel counts the lifecycle from stored rows only (issued /
  attributed / verified / declined / pending; events received; rewarded;
  reward failed; orphaned), per provider and per code, over a creation-day
  cohort series;
- clicks are a separate, click-only number -- never converted into signups,
  sales, or rewards, and never attributed to a single code or sponsor;
- an orphaned event is listed, never silently dropped;
- the journey joins one code's rows and names its gaps;
- the two operator alerts fire at their thresholds (5 orphaned events in a
  day; 3 failed webhook deliveries in 24h) and only once per condition per
  day (watermark);
- the service is read-only: it exposes no write, and calling it changes no
  stored row;
- every outgoing payload carries `is_authorisation: False` and names the
  Risk Governor, so tracking never reads as a permission.
"""

from datetime import datetime, timezone
from pathlib import Path
import sys

import pytest
from sqlalchemy import delete, update

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from accounts.referral_tracking import (  # noqa: E402
    ORPHAN_DAILY_THRESHOLD,
    WEBHOOK_FAILURE_THRESHOLD,
    ReferralTracking,
)
from persistence.db import bind_test_session  # noqa: E402
from persistence.models import UserRecord  # noqa: E402
from persistence.models_accounts import (  # noqa: E402
    AccountConnectionRecord,
    AccountIdentityRecord,
    AccountRecord,
    ExternalProviderRecord,
    ExternalReferralEvent,
    ProviderWebhookDelivery,
    ReferralRecord,
)
from persistence.models_attribution import (  # noqa: E402
    ForTradersAffiliateClickDailyRecord,
)
from persistence.models_trades import AccountStrategyBindingRecord  # noqa: E402
from persistence.repositories_accounts import (  # noqa: E402
    EVENT_ATTRIBUTED,
    EVENT_RECEIVED,
    REWARD_ISSUED,
    AccountConsistencyChecker,
    AccountRegistryRepository,
    ExternalProviderRepository,
    ProviderWebhookDeliveryRepository,
    ReferralEventRepository,
    ReferralRepository,
)

SPONSOR = "track-sponsor"
OTHER_SPONSOR = "track-other-sponsor"
REFERRED = "track-referred"


@pytest.fixture
def session():
    s = bind_test_session()
    for model in (ReferralRecord, ExternalReferralEvent, AccountRecord,
                  AccountConnectionRecord, AccountIdentityRecord,
                  AccountStrategyBindingRecord, ExternalProviderRecord,
                  UserRecord, ProviderWebhookDelivery,
                  ForTradersAffiliateClickDailyRecord):
        s.execute(delete(model))
    s.commit()
    yield s
    # the rows this file creates (accounts and referrals owned by
    # tracking principals with no DB user row) would trip the
    # consistency checker for any later test in the run: clean them up.
    for model in (ReferralRecord, ExternalReferralEvent, AccountRecord,
                  AccountConnectionRecord, AccountIdentityRecord,
                  AccountStrategyBindingRecord, ExternalProviderRecord,
                  UserRecord, ProviderWebhookDelivery,
                  ForTradersAffiliateClickDailyRecord):
        s.execute(delete(model))
    s.commit()


@pytest.fixture
def provider(session):
    ExternalProviderRepository(session).register(
        provider_id="fortraders", name="ForTraders",
        provider_type="funded-prop", referral_program="referral",
        tracking_method="referral_code",
        verification_method="verified-provider-purchase",
        referral_reward_product="challenge_basic",
        supported_venues=["mt5"],
        supported_accounts=["challenge", "demo", "funded"],
        policy_adapter="providers.fortraders:ForTradersProviderAdapter")
    return ExternalProviderRepository(session).get("fortraders")


@pytest.fixture
def tracking(session, provider):
    return ReferralTracking(
        referral_repo=ReferralRepository(session),
        event_repo=ReferralEventRepository(session),
        checker=AccountConsistencyChecker(session),
        delivery_repo=ProviderWebhookDeliveryRepository(session),
        click_summary=lambda: {"redirect_requests": 42,
                               "last_redirect_at": 1796000000.0})


@pytest.fixture
def account(session):
    return _account(session, "TRK-1001")


def _account(session, login):
    return AccountRegistryRepository(session).register(
        venue="mt5", venue_login=login, venue_server="S",
        owner_user_id=REFERRED, display_name="Referred account")


def _issue(session, code, owner=SPONSOR):
    return ReferralRepository(session).issue(
        provider_id="fortraders", referral_code=code, owner_user_id=owner)


def _event(session, referral, reg="REG-1", reward_product="challenge_basic"):
    return ReferralEventRepository(session).record(
        provider_id="fortraders", referral_code=referral["referral_code"],
        external_registration_id=reg, referral_id=referral["referral_id"],
        channel="external", reward_product=reward_product)


def _set_created(session, model, key, value, key_field="referral_id"):
    session.execute(
        update(model).where(getattr(model, key_field) == key).values(
            created_at=value))
    session.commit()


def _seed_full_lifecycle(session):
    """One verified+rewarded, one attributed, one pending, one declined.

    One account has one origin per provider, so each attributed referral
    gets its own account.
    """
    account1 = _account(session, "TRK-2001")
    account2 = _account(session, "TRK-2002")
    verified = _issue(session, "FT-T-1")
    ReferralRepository(session).attribute(
        verified["referral_id"], account1["account_id"], REFERRED)
    ReferralRepository(session).verify(verified["referral_id"])
    event = _event(session, verified, reg="REG-1")
    ReferralEventRepository(session).attribute(
        event["event_id"], verified["referral_id"], account1["account_id"],
        REFERRED)
    ReferralEventRepository(session).set_reward(
        event["event_id"], REWARD_ISSUED)

    attributed = _issue(session, "FT-T-2")
    ReferralRepository(session).attribute(
        attributed["referral_id"], account2["account_id"], REFERRED)

    pending = _issue(session, "FT-T-3")
    declined = _issue(session, "FT-T-4")
    ReferralRepository(session).decline(declined["referral_id"])
    return verified, attributed, pending, declined


# -- funnel --------------------------------------------------------------


def test_funnel_counts_full_lifecycle(session, tracking, account):
    _seed_full_lifecycle(session)
    funnel = tracking.funnel()

    assert funnel["issued"] == 4
    assert funnel["attributed"] == 2
    assert funnel["verified"] == 1
    assert funnel["declined"] == 1
    assert funnel["pending"] == 1
    assert funnel["events_received"] == 1
    assert funnel["rewarded"] == 1
    assert funnel["reward_failed"] == 0
    assert funnel["orphaned_events"] == 0
    assert funnel["is_authorisation"] is False
    assert funnel["trade_authority"] == "risk/governor.py"
    assert funnel["read_only"] is True


def test_funnel_by_provider_and_by_code(session, tracking, account):
    _seed_full_lifecycle(session)
    funnel = tracking.funnel()

    assert funnel["by_provider"]["fortraders"]["issued"] == 4
    assert funnel["by_provider"]["fortraders"]["verified"] == 1
    assert funnel["by_provider"]["fortraders"]["rewarded"] == 1
    codes = {row["referral_code"]: row for row in funnel["by_code"]}
    assert codes["FT-T-1"]["verified"] == 1
    assert codes["FT-T-1"]["rewarded"] == 1
    assert codes["FT-T-2"]["attributed"] == 1
    assert codes["FT-T-2"]["verified"] == 0
    assert codes["FT-T-3"]["pending"] == 1
    assert codes["FT-T-4"]["declined"] == 1
    # Aggregate only, no user PII (owner decision 5.6).
    assert all("owner_user_id" not in row for row in funnel["by_code"])


def test_funnel_owner_scoped(session, tracking, account):
    _seed_full_lifecycle(session)
    _issue(session, "FT-T-5", owner=OTHER_SPONSOR)

    mine = tracking.funnel(owner_user_id=SPONSOR)
    assert mine["issued"] == 4
    assert mine["clicks"] is None  # clicks are not attributable to a sponsor

    theirs = tracking.funnel(owner_user_id=OTHER_SPONSOR)
    assert theirs["issued"] == 1
    assert theirs["verified"] == 0


def test_funnel_clicks_separate_and_never_converted(session, tracking,
                                                    account):
    _seed_full_lifecycle(session)
    funnel = tracking.funnel()

    assert funnel["clicks"]["redirect_requests"] == 42
    assert funnel["clicks"]["click_tracking_only"] is True
    assert funnel["clicks"]["conversion_tracking"] is False
    # Clicks never leak into the lifecycle counts.
    assert funnel["verified"] == 1
    assert funnel["rewarded"] == 1
    assert funnel["events_received"] == 1


def test_funnel_clicks_unavailable_is_none_not_zero(session, provider):
    tracking = ReferralTracking(
        referral_repo=ReferralRepository(session),
        event_repo=ReferralEventRepository(session),
        checker=AccountConsistencyChecker(session),
        delivery_repo=ProviderWebhookDeliveryRepository(session),
        click_summary=lambda: (_ for _ in ()).throw(RuntimeError("down")))
    assert tracking.funnel()["clicks"] is None


def test_funnel_date_filter(session, tracking, account):
    verified, _, _, _ = _seed_full_lifecycle(session)
    _set_created(session, ReferralRecord, verified["referral_id"],
                 "2026-11-28T10:00:00+00:00")
    _set_created(session, ExternalReferralEvent,
                 ReferralEventRepository(session).list_all()[0]["event_id"],
                 "2026-11-28T11:00:00+00:00", key_field="event_id")

    assert tracking.funnel(since="2026-11-29")["issued"] == 3
    assert tracking.funnel(until="2026-11-28")["issued"] == 1
    assert tracking.funnel(since="2026-11-28",
                           until="2026-11-28")["issued"] == 1


def test_funnel_rejects_a_malformed_date(session, tracking):
    with pytest.raises(ValueError):
        tracking.funnel(since="not-a-date")
    with pytest.raises(ValueError):
        tracking.funnel(until="2026-13-01")


def test_series_is_creation_day_cohort(session, tracking, account):
    verified, attributed, _, _ = _seed_full_lifecycle(session)
    _set_created(session, ReferralRecord, verified["referral_id"],
                 "2026-11-28T10:00:00+00:00")
    _set_created(session, ReferralRecord, attributed["referral_id"],
                 "2026-11-29T10:00:00+00:00")
    _set_created(session, ExternalReferralEvent,
                 ReferralEventRepository(session).list_all()[0]["event_id"],
                 "2026-11-28T11:00:00+00:00", key_field="event_id")

    series = {row["day"]: row for row in tracking.funnel()["series"]}
    # The verified referral was created on the 28th: it counts as issued AND
    # verified on the 28th (creation-day cohort, current status).
    assert series["2026-11-28"]["issued"] == 1
    assert series["2026-11-28"]["verified"] == 1
    assert series["2026-11-28"]["rewarded"] == 1
    assert series["2026-11-29"]["issued"] == 1
    assert series["2026-11-29"]["attributed"] == 1
    assert series["2026-11-29"]["verified"] == 0
    assert "creation-day cohort" in tracking.funnel()["series_basis"]


def test_orphans_listed_never_dropped(session, tracking, account):
    verified, _, _, _ = _seed_full_lifecycle(session)
    # Delete the provider row out-of-band: the event's provider is gone.
    session.execute(delete(ExternalProviderRecord).where(
        ExternalProviderRecord.provider_id == "fortraders"))
    session.commit()

    funnel = tracking.funnel()
    assert funnel["orphaned_events"] == 1
    assert funnel["orphans"][0]["kinds"] == ["unknown_provider"]
    assert funnel["orphans"][0]["event_id"] is not None
    # The orphan is still counted in the funnel totals, not hidden.
    assert funnel["events_received"] == 1


# -- journey ---------------------------------------------------------------


def test_journey_full(session, tracking, account):
    verified, _, _, _ = _seed_full_lifecycle(session)
    journey = tracking.journey(provider_id="fortraders",
                               referral_code="FT-T-1")

    assert journey["referral"]["referral_id"] == verified["referral_id"]
    assert len(journey["events"]) == 1
    assert journey["events"][0]["event_status"] == EVENT_ATTRIBUTED
    assert journey["reward"]["granted"] is True
    assert journey["reward"]["reward_status"] == REWARD_ISSUED
    assert journey["gaps"] == []
    assert journey["clicks"]["scope"] == "provider"
    assert journey["clicks"]["click_tracking_only"] is True
    assert journey["is_authorisation"] is False


def test_journey_gaps(session, tracking, account):
    _issue(session, "FT-T-9")
    assert tracking.journey(provider_id="fortraders",
                            referral_code="FT-T-9")["gaps"] == ["no_event"]

    attributed, _, _, _ = _seed_full_lifecycle(session)
    journey = tracking.journey(provider_id="fortraders",
                               referral_code="FT-T-2")
    assert journey["gaps"] == ["no_event", "attributed_not_verified"]


def test_journey_event_not_attributed_gap(session, tracking, account):
    verified, _, _, _ = _seed_full_lifecycle(session)
    # A second event on the verified code, still received (not attributed).
    ReferralEventRepository(session).record(
        provider_id="fortraders", referral_code="FT-T-1",
        external_registration_id="REG-2",
        referral_id=verified["referral_id"])
    journey = tracking.journey(provider_id="fortraders",
                               referral_code="FT-T-1")
    assert "event_not_attributed" in journey["gaps"]


def test_journey_unknown_code_raises(session, tracking):
    with pytest.raises(ValueError):
        tracking.journey(provider_id="fortraders", referral_code="FT-NOPE")


def test_journey_orphaned_gap(session, tracking, account):
    _seed_full_lifecycle(session)
    session.execute(delete(ExternalProviderRecord).where(
        ExternalProviderRecord.provider_id == "fortraders"))
    session.commit()
    journey = tracking.journey(provider_id="fortraders",
                               referral_code="FT-T-1")
    assert "orphaned" in journey["gaps"]


# -- alerts ----------------------------------------------------------------


def _orphan_event(session, reg, day="2026-11-30"):
    """An orphaned event by direct insert (unknown provider), dated `day`.

    Same pattern as the rewards test's orphan: the provider "ghost" does
    not exist, so the consistency checker reports the event as orphaned
    (unknown_provider). `created_at` is set explicitly so the daily alert
    count is deterministic.
    """
    import uuid

    row = ExternalReferralEvent(
        event_id=uuid.uuid4().hex, provider_id="ghost",
        referral_code="FT-X", referral_id="", external_registration_id=reg,
        channel="external", reward_product="", event_status=EVENT_RECEIVED,
        created_at=f"{day}T10:00:00+00:00")
    session.add(row)
    session.commit()
    return row


def _orphan_today(session, *, n, day="2026-11-30"):
    """Create `n` orphaned events dated `day` (unique registrations)."""
    import uuid

    for _ in range(n):
        _orphan_event(session, f"REG-O-{uuid.uuid4().hex[:8]}", day=day)


def test_alert_state_orphan_threshold(session, tracking):
    _orphan_today(session, n=4)
    state = tracking.alert_state(today="2026-11-30")
    assert state["orphans_today"] == 4
    assert state["orphan_threshold"] == ORPHAN_DAILY_THRESHOLD
    assert state["orphan_breached"] is False

    _orphan_today(session, n=1)
    state = tracking.alert_state(today="2026-11-30")
    assert state["orphans_today"] == 5
    assert state["orphan_breached"] is True


def test_alert_state_orphan_counts_only_today(session, tracking):
    _orphan_today(session, n=5, day="2026-11-29")
    state = tracking.alert_state(today="2026-11-30")
    assert state["orphans_today"] == 0
    assert state["orphan_breached"] is False


def _deliveries(session, *, outcome, n, created_at):
    repo = ProviderWebhookDeliveryRepository(session)
    for _ in range(n):
        repo.record(provider_id="fortraders", outcome=outcome)
    for row in repo.list_all(outcome=outcome):
        _set_created(session, ProviderWebhookDelivery, row["delivery_id"],
                     created_at, key_field="delivery_id")


def test_alert_state_webhook_failures(session, tracking):
    now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    _deliveries(session, outcome="bad_signature", n=2,
                created_at="2026-11-30T10:00:00+00:00")
    state = tracking.alert_state(now=now)
    assert state["webhook_failures_24h"] == 2
    assert state["webhook_threshold"] == WEBHOOK_FAILURE_THRESHOLD
    assert state["webhook_breached"] is False

    _deliveries(session, outcome="unknown_code", n=1,
                created_at="2026-11-30T11:00:00+00:00")
    state = tracking.alert_state(now=now)
    assert state["webhook_failures_24h"] == 3
    assert state["webhook_breached"] is True


def test_alert_state_webhook_failures_ignore_old_and_duplicates(session,
                                                                tracking):
    now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    _deliveries(session, outcome="bad_signature", n=5,
                created_at="2026-11-28T10:00:00+00:00")  # older than 24h
    _deliveries(session, outcome="duplicate", n=5,
                created_at="2026-11-30T10:00:00+00:00")  # benign dedupe
    _deliveries(session, outcome="accepted", n=5,
                created_at="2026-11-30T10:00:00+00:00")
    state = tracking.alert_state(now=now)
    assert state["webhook_failures_24h"] == 0
    assert state["webhook_breached"] is False


class _FakeSender:
    def __init__(self):
        self.sent = []

    def alert(self, level, title, body, channel="all"):
        self.sent.append((level, title, body))
        return "console"


def test_check_and_alert_sends_once_per_day(session, tracking, tmp_path):
    _orphan_today(session, n=5)
    sender = _FakeSender()
    state_path = str(tmp_path / "referral_tracking_alerts.json")
    now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)

    first = tracking.check_and_alert(state_path=state_path, sender=sender,
                                     now=now)
    assert first["alerted"] == ["orphan"]
    assert len(sender.sent) == 1

    second = tracking.check_and_alert(state_path=state_path, sender=sender,
                                      now=now)
    assert second["alerted"] == []
    assert len(sender.sent) == 1  # no repeat while the breach persists

    # A fresh breach on a new day alerts again (new watermark day).
    _orphan_today(session, n=5, day="2026-12-01")
    next_day = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    third = tracking.check_and_alert(state_path=state_path, sender=sender,
                                     now=next_day)
    assert third["alerted"] == ["orphan"]
    assert len(sender.sent) == 2


def test_check_and_alert_quiet_when_nothing_breached(session, tracking,
                                                     tmp_path):
    sender = _FakeSender()
    result = tracking.check_and_alert(
        state_path=str(tmp_path / "referral_tracking_alerts.json"),
        sender=sender,
        now=datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc))
    assert result["breached"] is False
    assert result["alerted"] == []
    assert sender.sent == []


# -- read-only ---------------------------------------------------------------


def test_tracking_is_read_only(session, tracking, account):
    _seed_full_lifecycle(session)
    before_referrals = len(ReferralRepository(session).list_all())
    before_events = len(ReferralEventRepository(session).list_all())

    tracking.funnel()
    tracking.journey(provider_id="fortraders", referral_code="FT-T-1")
    tracking.alert_state()

    assert len(ReferralRepository(session).list_all()) == before_referrals
    assert len(ReferralEventRepository(session).list_all()) == before_events
    # No write vocabulary on the service at all.
    for name in ("issue", "record", "record_event", "grant", "verify",
                 "attribute", "decline"):
        assert not hasattr(ReferralTracking, name)
