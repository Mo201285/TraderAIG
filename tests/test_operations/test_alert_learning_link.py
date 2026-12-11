"""Tests for recommendations step 5 (generalising chart-alerts
step (e)): the learning-core link + lesson proposals.

Settled recommendation outcomes (won / lost / expired_open /
expired_untouched / indeterminate, venue-measured in R) feed the
shared learning core as `recommendation_outcome` evidence -- one row
per (account, strategy, UTC day). The link is a reader of settled
records, never a writer of outcomes: it never re-settles, never
recomputes an outcome, never touches the growth ledger or the
proof-of-fire counters, and an unsettled alert contributes nothing.
An indeterminate outcome is recorded as indeterminate, never
guessed into a win or a loss. Step 5 adds the proposal path: from
stored outcome rows the link drafts lesson proposals -- one per
(account, strategy, venue) -- always status "proposed", always
naming its account, for governance alone to judge.
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, ".")

from operations.alert_learning_link import (  # noqa: E402
    LINK_CADENCE_DAYS,
    PROPOSAL_LESSON_SOURCE,
    RECOMMENDATION_OUTCOME_SOURCE,
    ROW_FIELDS,
    LinkError,
    LinkGateway,
    RecommendationLinkJob,
    aggregate_recommendation_outcomes,
    main,
    proposal_lesson_id_for,
    propose_recommendation_lessons,
    record_proposal_lessons,
    record_recommendation_day,
    render_proposal_markdown,
    render_recommendation_markdown,
    rollup_recommendation_window,
)
from operations.learning_core import utc_day_bounds  # noqa: E402
from operations.mirror import (  # noqa: E402
    apply_alert_outcome,
    apply_alert_revocation,
    build_alert_record,
    content_hash,
)
from persistence.db import bind_test_session  # noqa: E402
from persistence.repositories import (  # noqa: E402
    LearningRecommendationOutcomeRepository,
)

BASE = 1796700000  # 2026-12-08T03:20:00Z, a minute boundary
DAY = "2026-12-08"
DAY_START, DAY_END = utc_day_bounds(DAY)

STRATEGY_V1 = "audusd:ict_liquidity_sweep_reversal:v1"
STRATEGY_OB = "audusd:order_block:v3"
ACCOUNT_FP = "101377873"
ACCOUNT_FN = "35609990"
# Step 5: the December and CEX shapes the generalised link must carry.
STRATEGY_CEX = "btcusdt:ob_mitigation:v3"
STRATEGY_DEC = "btcusd:ict_liquidity_sweep_reversal:v1"
ACCOUNT_DEC = "1556265"
ACCOUNT_DEC2 = "1848210"
ACCOUNT_CEX = "okx-demo"


def _iso(epoch):
    return datetime.fromtimestamp(float(epoch), tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def _event(**overrides):
    """A valid alert event (the step (c) shape), venue/symbol aware."""
    venue = overrides.pop("venue", "match-trader")
    symbol = overrides.pop("symbol", "AUDUSD")
    event = {
        "strategy_id": STRATEGY_V1,
        "symbol": symbol,
        "direction": "long",
        "entry": 0.6565,
        "entry_range": [0.656493, 0.656547],
        "entry_bar_time": _iso(BASE - 60),
        "expires_at": _iso(BASE + 3600),
        "stop_loss": 0.65641,
        "sl_distance": 0.00009,
        "risk_usd": 1000.0,
        "take_profit_1": 0.65659,
        "take_profit_2": 0.65668,
        "lots": 5.0,
        "reason": {"decision": "cleared_with_conditions"},
        "invalidation": "a candle close beyond the stop loss",
        "condition": "thin margin",
        "key": "%s:long:%d" % (STRATEGY_V1, BASE - 60),
        "issued_at": _iso(BASE),
        "bar_window_ref": {
            "venue": venue, "symbol": symbol,
            "timeframe": "M1", "from": _iso(BASE - 300 * 60),
            "to": _iso(BASE - 60), "bars": 300,
        },
        "account": ACCOUNT_FP,
        "venue": venue,
        "server": "Match-Trader",
        "status": "open",
    }
    event["alert_id"] = event["key"]
    event.update(overrides)
    return event


def _record(**overrides):
    """A valid stored alert record (open), via the step (b) builder."""
    return build_alert_record(_event(**overrides),
                              published_by="TAIG-Evaluator-Chain",
                              collected_at=BASE)


def _settled(status, *, venue="match-trader", symbol="AUDUSD",
             account=ACCOUNT_FP, strategy=STRATEGY_V1,
             direction="long", r=None, realised=None, unrealised=None,
             entry_bar=None, entry_price=None, exit_bar=None,
             exit_price=None, path=None, decided=BASE + 3600,
             gap_entry=False, no_tp=False, alert_id=None,
             record_overrides=None):
    """A valid settled record, via the step (c) settler."""
    overrides = dict(record_overrides or {})
    if alert_id is not None:
        overrides["alert_id"] = alert_id
        overrides["key"] = alert_id
    record = _record(venue=venue, symbol=symbol, account=account,
                     strategy_id=strategy, direction=direction,
                     **overrides)
    outcome = {
        "status": status,
        "r": r, "realised_r": realised, "unrealised_r": unrealised,
        "entry_bar": entry_bar, "entry_price": entry_price,
        "exit_bar": exit_bar, "exit_price": exit_price,
        "path": list(path or []),
        "gap_entry": gap_entry, "no_tp": no_tp,
        "measured_from": {"venue": venue, "symbol": symbol,
                          "timeframe": "M1", "bars": 304},
        "decided_at": _iso(decided),
    }
    return apply_alert_outcome(record, outcome, decided_at=decided)


def _won(**kwargs):
    kwargs.setdefault("r", 1.0)
    kwargs.setdefault("realised", 1.0)
    kwargs.setdefault("entry_bar", BASE + 60)
    kwargs.setdefault("entry_price", 0.6565)
    kwargs.setdefault("exit_bar", BASE + 240)
    kwargs.setdefault("exit_price", 0.6565)
    kwargs.setdefault("path", ["entry", "tp1", "tp2"])
    return _settled("won", **kwargs)


def _lost(**kwargs):
    kwargs.setdefault("r", -1.0)
    kwargs.setdefault("realised", -1.0)
    kwargs.setdefault("entry_bar", BASE + 60)
    kwargs.setdefault("entry_price", 0.6565)
    kwargs.setdefault("exit_bar", BASE + 120)
    kwargs.setdefault("exit_price", 0.65641)
    kwargs.setdefault("path", ["entry"])
    return _settled("lost", **kwargs)


def _expired_open(**kwargs):
    kwargs.setdefault("r", 0.5)
    kwargs.setdefault("realised", 0.0)
    kwargs.setdefault("unrealised", 0.5)
    kwargs.setdefault("entry_bar", BASE + 60)
    kwargs.setdefault("entry_price", 0.6565)
    kwargs.setdefault("exit_bar", BASE + 3600)
    kwargs.setdefault("exit_price", 0.6566)
    kwargs.setdefault("path", ["entry"])
    return _settled("expired_open", **kwargs)


def _expired_untouched(**kwargs):
    return _settled("expired_untouched", **kwargs)


def _indeterminate(**kwargs):
    kwargs.setdefault("entry_bar", BASE + 60)
    kwargs.setdefault("entry_price", 0.6565)
    kwargs.setdefault("exit_bar", BASE + 120)
    kwargs.setdefault("path", ["entry"])
    return _settled("indeterminate", **kwargs)


def _revoked(alert_id="alert-revoked", **kwargs):
    """A revoked record: a revocation block, no outcome block."""
    record = _record(alert_id=alert_id, **kwargs)
    return apply_alert_revocation(record, {
        "status": "revoked",
        "reason": "clearance withdrawn: sensitivity margin gone",
        "revoked_at": _iso(BASE + 120),
        "revoked_by": "owner",
    })


def _aggregate(records, day=DAY, start=DAY_START, end=DAY_END):
    return aggregate_recommendation_outcomes(
        records, day=day, day_start=start, day_end=end)


# ---------------------------------------------------------------------------
# Aggregation: one settled status at a time
# ---------------------------------------------------------------------------


def test_revoked_alert_is_never_measured():
    rows, skipped = _aggregate([_revoked(alert_id="alert-revoked")])
    assert rows == []
    assert len(skipped) == 1
    assert skipped[0]["alert_id"] == "alert-revoked"
    assert skipped[0]["reason"].startswith("revoked")


def test_won_alert_aggregates_with_r():
    rows, skipped = _aggregate([_won(alert_id="alert-won")])
    assert skipped == []
    assert len(rows) == 1
    row = rows[0]
    assert set(row) == set(ROW_FIELDS)
    assert row["account_id"] == ACCOUNT_FP
    assert row["strategy_id"] == STRATEGY_V1
    assert row["venue"] == "match-trader"
    assert row["day"] == DAY
    assert row["alerts_settled"] == 1
    assert row["alerts_entered"] == 1
    assert row["won"] == 1
    assert row["lost"] == 0
    assert row["total_r"] == 1.0
    assert row["realised_r"] == 1.0
    assert row["unrealised_r"] == 0.0
    assert row["gross_win_r"] == 1.0
    assert row["gross_loss_r"] == 0.0
    assert row["profit_factor_r"] is None  # no losses: no invented ratio
    assert row["win_rate"] == 1.0
    assert row["ev_per_entered_r"] == 1.0
    assert row["entry_rate"] == 1.0
    assert row["symbols"] == ["AUDUSD"]
    assert row["alert_ids"] == ["alert-won"]
    assert row["unknown"] == ["independent_signals", "regime",
                              "sample_adequate"]
    assert row["source"] == "recommendation_outcome"


def test_lost_alert_is_minus_one_r():
    rows, skipped = _aggregate([_lost(alert_id="alert-lost")])
    assert skipped == []
    row = rows[0]
    assert row["lost"] == 1
    assert row["total_r"] == -1.0
    assert row["realised_r"] == -1.0
    assert row["gross_win_r"] == 0.0
    assert row["gross_loss_r"] == 1.0
    assert row["profit_factor_r"] == 0.0
    assert row["win_rate"] == 0.0
    assert row["ev_per_entered_r"] == -1.0


def test_breakeven_won_zero_r_counts_as_win_not_loss():
    rows, _ = _aggregate([_won(alert_id="alert-be", r=0.0, realised=0.0,
                               path=["entry", "tp1"])])
    row = rows[0]
    assert row["won"] == 1
    assert row["lost"] == 0
    assert row["total_r"] == 0.0
    assert row["win_rate"] == 1.0
    assert row["ev_per_entered_r"] == 0.0
    assert row["profit_factor_r"] is None


def test_expired_open_carries_realised_plus_m2m():
    rows, _ = _aggregate([_expired_open(alert_id="alert-eo")])
    row = rows[0]
    assert row["expired_open"] == 1
    assert row["alerts_entered"] == 1
    assert row["total_r"] == 0.5
    assert row["realised_r"] == 0.0
    assert row["unrealised_r"] == 0.5  # still open at expiry: not money
    assert row["win_rate"] is None  # expired_open is neither win nor loss
    assert row["ev_per_entered_r"] == 0.5


def test_expired_untouched_has_no_entry_and_no_r():
    rows, _ = _aggregate([_expired_untouched(alert_id="alert-eu")])
    row = rows[0]
    assert row["expired_untouched"] == 1
    assert row["alerts_entered"] == 0
    assert row["total_r"] == 0.0
    assert row["win_rate"] is None
    assert row["ev_per_entered_r"] is None  # nothing entered with an R
    assert row["entry_rate"] == 0.0


def test_indeterminate_is_recorded_as_indeterminate():
    rows, _ = _aggregate([_indeterminate(alert_id="alert-ind")])
    row = rows[0]
    assert row["indeterminate"] == 1
    assert row["alerts_entered"] == 1  # it entered; its outcome is unknown
    assert row["won"] == 0
    assert row["lost"] == 0
    assert row["total_r"] == 0.0
    assert row["win_rate"] is None
    assert row["ev_per_entered_r"] is None  # no measured R in the denominator


def test_mixed_day_aggregates_across_statuses():
    rows, skipped = _aggregate([
        _won(alert_id="a1"), _lost(alert_id="a2"),
        _expired_open(alert_id="a3"), _expired_untouched(alert_id="a4"),
        _indeterminate(alert_id="a5"),
    ])
    assert skipped == []
    assert len(rows) == 1
    row = rows[0]
    assert row["alerts_settled"] == 5
    assert row["alerts_entered"] == 4
    assert (row["won"], row["lost"], row["expired_open"],
            row["expired_untouched"], row["indeterminate"]) == (1, 1, 1, 1, 1)
    assert row["total_r"] == 0.5  # +1.0 - 1.0 + 0.5
    assert row["realised_r"] == 0.0
    assert row["unrealised_r"] == 0.5
    assert row["gross_win_r"] == 1.5
    assert row["gross_loss_r"] == 1.0
    assert row["profit_factor_r"] == 1.5
    assert row["win_rate"] == 0.5  # over decided entered alerts only
    assert row["ev_per_entered_r"] == 0.1667  # 0.5 / 3 entered-with-R
    assert row["entry_rate"] == 0.8
    assert row["alert_ids"] == ["a1", "a2", "a3", "a4", "a5"]


def test_two_strategies_and_two_accounts_make_separate_rows():
    rows, skipped = _aggregate([
        _won(alert_id="a1"),
        _lost(alert_id="a2", strategy=STRATEGY_OB),
        _won(alert_id="a3", account=ACCOUNT_FN, venue="fundednext-mt5"),
    ])
    assert skipped == []
    assert len(rows) == 3
    keys = {(row["account_id"], row["strategy_id"]) for row in rows}
    assert keys == {(ACCOUNT_FP, STRATEGY_V1), (ACCOUNT_FP, STRATEGY_OB),
                    (ACCOUNT_FN, STRATEGY_V1)}
    by_key = {(row["account_id"], row["strategy_id"]): row for row in rows}
    assert by_key[(ACCOUNT_FP, STRATEGY_OB)]["lost"] == 1
    assert by_key[(ACCOUNT_FN, STRATEGY_V1)]["venue"] == "fundednext-mt5"


# ---------------------------------------------------------------------------
# Aggregation: skips (fail-closed, never counted)
# ---------------------------------------------------------------------------


def test_open_and_entered_alerts_contribute_nothing():
    entered = _settled("entered", entry_bar=BASE + 60,
                       entry_price=0.6565, alert_id="alert-ent")
    rows, skipped = _aggregate([_record(alert_id="alert-open"), entered])
    assert rows == []
    assert len(skipped) == 2
    assert all(s["reason"].startswith("not_settled") for s in skipped)
    assert {s["alert_id"] for s in skipped} == {"alert-open", "alert-ent"}


def test_decided_outside_the_day_is_skipped():
    rows, skipped = _aggregate(
        [_won(alert_id="alert-next", decided=BASE + 86400)])
    assert rows == []
    assert len(skipped) == 1
    assert skipped[0]["reason"].startswith("decided_outside_day")


def test_tampered_record_is_skipped():
    record = _won(alert_id="alert-tampered")
    record["lots"] = 6.0  # identity change, hash not recomputed
    rows, skipped = _aggregate([record])
    assert rows == []
    assert len(skipped) == 1
    assert skipped[0]["reason"].startswith("invalid_settled_record")


def test_measured_from_mismatch_is_skipped():
    record = _won(alert_id="alert-mm")
    record["outcome"]["measured_from"]["venue"] = "mt5"
    record["content_hash"] = content_hash(record)
    rows, skipped = _aggregate([record])
    assert rows == []
    assert len(skipped) == 1
    assert skipped[0]["reason"].startswith("measured_from_mismatch")


def test_venue_mismatch_inside_one_bucket_is_skipped():
    rows, skipped = _aggregate([
        _won(alert_id="a1"),
        _won(alert_id="a2", venue="fundednext-mt5"),
    ])
    assert len(rows) == 1
    assert rows[0]["alerts_settled"] == 1
    assert len(skipped) == 1
    assert skipped[0]["reason"].startswith("venue_mismatch")
    assert skipped[0]["alert_id"] == "a2"


def test_non_dict_record_is_skipped():
    rows, skipped = _aggregate(["not-a-record", None])
    assert rows == []
    assert len(skipped) == 2
    assert all(s["reason"] == "record_not_an_object" for s in skipped)


# ---------------------------------------------------------------------------
# Rollup + markdown
# ---------------------------------------------------------------------------


def test_rollup_window_sums_two_days():
    day2_start, day2_end = utc_day_bounds("2026-12-09")
    rows_day1, _ = _aggregate([_won(alert_id="a1"), _lost(alert_id="a2")])
    rows_day2, _ = _aggregate(
        [_won(alert_id="a3", account=ACCOUNT_FN, venue="fundednext-mt5",
               decided=BASE + 86400 + 3600)],
        day="2026-12-09", start=day2_start, end=day2_end)
    rolled = rollup_recommendation_window(rows_day1 + rows_day2)
    assert len(rolled) == 1
    roll = rolled[0]
    assert roll["strategy_id"] == STRATEGY_V1
    assert roll["days_covered"] == ["2026-12-08", "2026-12-09"]
    assert roll["accounts"] == [ACCOUNT_FP, ACCOUNT_FN]  # string-sorted
    assert roll["alerts_settled"] == 3
    assert roll["won"] == 2
    assert roll["lost"] == 1
    assert roll["total_r"] == 1.0  # +1 -1 +1
    assert roll["win_rate"] == 0.6667  # 2 / 3, from sums, never averaged
    assert roll["ev_per_entered_r"] == 0.3333
    assert roll["sample_adequate"] is None
    assert roll["independent_signals"] is None
    assert roll["per_account"][ACCOUNT_FP]["alerts_settled"] == 2
    assert roll["per_account"][ACCOUNT_FN]["total_r"] == 1.0


def test_rollup_window_empty_is_empty():
    assert rollup_recommendation_window([]) == []


def test_render_markdown_table_carries_the_numbers():
    rows, _ = _aggregate([_won(alert_id="a1"), _lost(alert_id="a2")])
    text = render_recommendation_markdown(
        rows, title="Recommendation outcomes 2026-12-08")
    assert STRATEGY_V1 in text
    assert ACCOUNT_FP in text
    assert "1.00R" in text  # total R +0.00R... won +1, lost -1
    assert "0.00R" in text
    assert "not money" in text


def test_render_markdown_empty_is_honest():
    text = render_recommendation_markdown([], title="Nothing yet")
    assert "No recommendation outcomes recorded" in text
    assert "not a measured zero" in text


# ---------------------------------------------------------------------------
# Fail-closed writer
# ---------------------------------------------------------------------------


def test_record_recommendation_day_fail_closed(monkeypatch):
    def _boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(
        "persistence.repositories.LearningRecommendationOutcomeRepository",
        lambda *args, **kwargs: _BoomRepo(_boom))
    rows, _ = _aggregate([_won(alert_id="a1")])
    assert record_recommendation_day(rows[0]) is False


class _BoomRepo:
    def __init__(self, boom):
        self._boom = boom

    def save_day(self, row):
        self._boom()


# ---------------------------------------------------------------------------
# The job: gateway + store, injected
# ---------------------------------------------------------------------------


class _FakeGateway:
    def __init__(self, records):
        self._records = list(records)

    def list_settled_alerts(self):
        return list(self._records)


class _FakeStore:
    def __init__(self):
        self.saved = {}

    def save_day(self, row):
        key = (row["account_id"], row["strategy_id"], row["day"])
        self.saved[key] = dict(row)


class _FailingGateway:
    def list_settled_alerts(self):
        raise LinkError("mirror_unavailable: down")


class _FailingStore:
    def save_day(self, row):
        raise RuntimeError("boom")


def test_job_records_one_day_row():
    store = _FakeStore()
    job = RecommendationLinkJob(
        _FakeGateway([_won(alert_id="a1"), _lost(alert_id="a2")]), store)
    summary = job.run_once(day=DAY, day_start=DAY_START, day_end=DAY_END)
    assert summary["checked"] == 2
    assert summary["recorded"] == 1
    assert summary["skipped"] == []
    assert len(store.saved) == 1
    row = next(iter(store.saved.values()))
    assert row["alerts_settled"] == 2
    assert row["total_r"] == 0.0


def test_job_dry_run_writes_nothing():
    store = _FakeStore()
    job = RecommendationLinkJob(_FakeGateway([_won(alert_id="a1")]), store)
    summary = job.run_once(day=DAY, day_start=DAY_START, day_end=DAY_END,
                           dry_run=True)
    assert summary["recorded"] == 0
    assert store.saved == {}
    assert len(summary["rows"]) == 1  # computed, not written


def test_job_skips_open_alerts_and_records_the_rest():
    store = _FakeStore()
    job = RecommendationLinkJob(
        _FakeGateway([_record(alert_id="alert-open"),
                      _won(alert_id="a1")]), store)
    summary = job.run_once(day=DAY, day_start=DAY_START, day_end=DAY_END)
    assert summary["checked"] == 2
    assert summary["recorded"] == 1
    assert len(summary["skipped"]) == 1
    assert summary["skipped"][0]["alert_id"] == "alert-open"


def test_job_gateway_failure_raises_link_error():
    job = RecommendationLinkJob(_FailingGateway(), _FakeStore())
    with pytest.raises(LinkError, match="mirror_unavailable"):
        job.run_once(day=DAY, day_start=DAY_START, day_end=DAY_END)


def test_job_store_failure_raises_link_error():
    job = RecommendationLinkJob(_FakeGateway([_won(alert_id="a1")]),
                                _FailingStore())
    with pytest.raises(LinkError, match="link_write_failed"):
        job.run_once(day=DAY, day_start=DAY_START, day_end=DAY_END)


def test_job_rerun_rewrites_the_same_row():
    store = _FakeStore()
    gateway = _FakeGateway([_won(alert_id="a1")])
    job = RecommendationLinkJob(gateway, store)
    job.run_once(day=DAY, day_start=DAY_START, day_end=DAY_END)
    job.run_once(day=DAY, day_start=DAY_START, day_end=DAY_END)
    assert len(store.saved) == 1  # upsert, never a duplicate day


# ---------------------------------------------------------------------------
# The gateway: mirror reads only, truncation refused
# ---------------------------------------------------------------------------


class _FakeClient:
    def __init__(self, result=None, error=None):
        self._result = result
        self._error = error
        self.seen_statuses = None

    def fetch_alerts(self, *, statuses=None):
        self.seen_statuses = statuses
        if self._error is not None:
            raise self._error
        return self._result


def test_gateway_lists_settled_alerts_only():
    payload = _won(alert_id="a1")
    client = _FakeClient({"ok": True, "alerts": [{"payload": payload}],
                          "count": 1})
    gateway = LinkGateway(client)
    assert gateway.list_settled_alerts() == [payload]
    assert set(client.seen_statuses) == {
        "won", "lost", "expired_open", "expired_untouched", "indeterminate"}


def test_gateway_refuses_truncated_list():
    client = _FakeClient({"ok": True,
                          "alerts": [{"payload": {}}] * 500,
                          "count": 500})
    with pytest.raises(LinkError, match="list_truncated"):
        LinkGateway(client).list_settled_alerts()


def test_gateway_refuses_count_above_returned():
    client = _FakeClient({"ok": True, "alerts": [{"payload": {}}],
                          "count": 7})
    with pytest.raises(LinkError, match="list_truncated"):
        LinkGateway(client).list_settled_alerts()


def test_gateway_refuses_non_list_response():
    client = _FakeClient({"ok": True, "alerts": "nope"})
    with pytest.raises(LinkError, match="no list"):
        LinkGateway(client).list_settled_alerts()


def test_gateway_wraps_client_failure():
    client = _FakeClient(error=RuntimeError("down"))
    with pytest.raises(LinkError, match="mirror_unavailable"):
        LinkGateway(client).list_settled_alerts()


def test_gateway_from_env_missing_raises(monkeypatch):
    monkeypatch.delenv("TRADERAIG_LIVE_STATE_CLOUD_URL", raising=False)
    monkeypatch.delenv("TRADERAIG_LIVE_STATE_TOKEN", raising=False)
    with pytest.raises(LinkError, match="transport_unconfigured"):
        LinkGateway.from_env()


# ---------------------------------------------------------------------------
# LinkGateway.from_env: the cloud service token for mirror reads
# ---------------------------------------------------------------------------


def _link_gateway_env(monkeypatch):
    monkeypatch.setenv("TRADERAIG_LIVE_STATE_CLOUD_URL",
                       "https://api.example.invalid")
    monkeypatch.setenv("TRADERAIG_LIVE_STATE_TOKEN", "fake-bridge-token")
    monkeypatch.setenv("TRADERAIG_CLOUD_SERVICE_TOKEN",
                       "fake-cloud-service-token")


def test_link_gateway_from_env_requires_cloud_service_token(monkeypatch):
    """The link fails closed without the cloud service token.

    Old behaviour: LinkGateway.from_env required only the cloud URL
    and the bridge token, so the link started and then every register
    read was refused 401 and the pass failed on mirror_unavailable.
    The cloud service token is now required up front, named.
    """
    monkeypatch.setenv("TRADERAIG_LIVE_STATE_CLOUD_URL",
                       "https://api.example.invalid")
    monkeypatch.setenv("TRADERAIG_LIVE_STATE_TOKEN", "fake-bridge-token")
    monkeypatch.delenv("TRADERAIG_CLOUD_SERVICE_TOKEN", raising=False)
    with pytest.raises(LinkError,
                       match="TRADERAIG_CLOUD_SERVICE_TOKEN"):
        LinkGateway.from_env()


class _LinkGatewayFakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def read(self):
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _LinkGatewayMiddlewareOpener:
    """Fake cloud middleware: mirror GETs need the service token."""

    def __init__(self, expected_service_token, responses):
        self.expected = expected_service_token
        self.responses = list(responses)
        self.requests = []

    def open(self, request, timeout=None):
        self.requests.append(request)
        headers = {k.lower(): v for k, v in request.headers.items()}
        if request.get_method() == "GET":
            if headers.get("x-service-token") != self.expected:
                raise urllib.error.HTTPError(
                    request.full_url, 401, "Unauthorized", {}, None)
        return _LinkGatewayFakeResponse(self.responses.pop(0))


def test_link_gateway_list_settled_alerts_reads_with_service_token(
        monkeypatch):
    """End to end: from_env -> client -> middleware -> alerts.

    The exact live failure, replayed: the link's first step,
    list_settled_alerts, GETs /mirror/alerts. With the cloud service
    token enrolled, the read lands 200 and the alerts come back.
    Old behaviour: from_env never passed a service token to the
    client, so the read failed closed (mirror_unavailable)
    instead of landing 200 -- before the read fix, the same
    missing wiring surfaced as the live 401.
    """
    payload = _won(alert_id="a1")
    opener = _LinkGatewayMiddlewareOpener("fake-cloud-service-token", [
        {"ok": True, "alerts": [{"payload": payload}], "count": 1}])
    _link_gateway_env(monkeypatch)
    monkeypatch.setattr(urllib.request, "build_opener",
                        lambda: opener)
    gateway = LinkGateway.from_env()
    assert gateway.list_settled_alerts() == [payload]
    assert [c.full_url for c in opener.requests] == [
        "https://api.example.invalid/mirror/alerts?status=won,lost,"
        "expired_open,expired_untouched,indeterminate",
    ]
    headers = {k.lower(): v
               for k, v in opener.requests[0].headers.items()}
    assert headers.get("x-service-token") == "fake-cloud-service-token"
    assert "authorization" not in headers


# ---------------------------------------------------------------------------
# Boundary, pinned: reader only -- never settles, never touches money
# ---------------------------------------------------------------------------


def test_link_never_settles_recomputes_or_touches_money():
    source = Path(__file__).resolve().parents[2] / "operations" / \
        "alert_learning_link.py"
    text = source.read_text(encoding="utf-8")
    for forbidden in ("apply_alert_outcome", "measure_outcome",
                      "GrowthLedgerRepository", "ManagementProofRepository",
                      "promote_", "demote_", "set_threshold",
                      "record_lesson_status", "strategy_lab"):
        assert forbidden not in text, forbidden


# ---------------------------------------------------------------------------
# Repository: round trip + upsert + reads
# ---------------------------------------------------------------------------


def _repo_row(day="2026-12-22"):
    # The record must be decided on the repo day itself: 2026-12-22
    # is 14 days after BASE (2026-12-08T03:20:00Z).
    decided = BASE + 14 * 86400 + 3600
    rows, _ = _aggregate([_won(alert_id="a1", decided=decided)], day=day,
                         start=utc_day_bounds(day)[0],
                         end=utc_day_bounds(day)[1])
    return rows[0]


def test_repo_round_trip_upsert_and_reads():
    # A unique day: bind_test_session() shares one in-memory DB
    # across the file, so a repo test must never assert global counts
    # on a day other tests also write (test-isolation skill).
    repo_day = "2026-12-22"
    session = bind_test_session()
    repo = LearningRecommendationOutcomeRepository(session)
    row = _repo_row(repo_day)
    repo.save_day(row)
    stored = repo.get_day(ACCOUNT_FP, STRATEGY_V1, repo_day)
    assert stored is not None
    assert stored["total_r"] == 1.0
    assert stored["won"] == 1
    assert stored["alert_ids"] == ["a1"]
    assert stored["unknown"] == row["unknown"]
    # Upsert: a re-run rewrites the same row, never duplicates it.
    row["total_r"] = 2.0
    repo.save_day(row)
    assert repo.get_day(ACCOUNT_FP, STRATEGY_V1, repo_day)["total_r"] == 2.0
    assert len(repo.list_for_day(repo_day)) == 1
    assert len(repo.list_for_strategy(
        STRATEGY_V1, start_day=repo_day, end_day="2026-12-23")) == 1
    assert len(repo.list_for_window(repo_day, "2026-12-23")) == 1
    assert repo.get_day(ACCOUNT_FP, STRATEGY_OB, repo_day) is None


def test_repo_requires_keys():
    session = bind_test_session()
    repo = LearningRecommendationOutcomeRepository(session)
    with pytest.raises(ValueError, match="needs account_id"):
        repo.save_day({"strategy_id": STRATEGY_V1, "day": DAY})
    with pytest.raises(ValueError, match="needs account_id"):
        repo.save_day({"account_id": ACCOUNT_FP, "day": DAY})
    with pytest.raises(ValueError, match="needs account_id"):
        repo.save_day({"account_id": ACCOUNT_FP,
                       "strategy_id": STRATEGY_V1})


# ---------------------------------------------------------------------------
# CLI smoke: help + fail-closed without bridge env
# ---------------------------------------------------------------------------


def test_cli_help_exits_zero():
    with pytest.raises(SystemExit) as excinfo:
        main(["--help"])
    assert excinfo.value.code == 0


def test_cli_without_bridge_env_refuses(monkeypatch):
    monkeypatch.delenv("TRADERAIG_LIVE_STATE_CLOUD_URL", raising=False)
    monkeypatch.delenv("TRADERAIG_LIVE_STATE_TOKEN", raising=False)
    assert main(["--date", DAY]) == 2


def test_cli_bad_date_refuses():
    assert main(["--date", "not-a-date"]) == 2


# ---------------------------------------------------------------------------
# Step 5: the link generalises across venues/accounts/pairs
# ---------------------------------------------------------------------------


def _btc_short_record_overrides():
    return {"entry": 50216.1, "stop_loss": 50316.1,
            "take_profit_1": 50116.1, "take_profit_2": 50016.1,
            "entry_range": [50166.1, 50266.1],
            "server": "FTTrading-Server"}


def _btc_long_record_overrides():
    return {"entry": 90000.0, "stop_loss": 89000.0,
            "take_profit_1": 91000.0, "take_profit_2": 92000.0,
            "entry_range": [89900.0, 90100.0], "server": "okx"}


def _rows_for_proposals():
    records = [
        _won(alert_id="dec1-a", venue="mt5", symbol="BTCUSD",
             account=ACCOUNT_DEC, strategy=STRATEGY_DEC, direction="short",
             entry_price=50216.1, exit_price=50016.1,
             record_overrides=_btc_short_record_overrides()),
        _lost(alert_id="dec1-b", venue="mt5", symbol="BTCUSD",
              account=ACCOUNT_DEC, strategy=STRATEGY_DEC, direction="short",
              entry_price=50216.1, exit_price=50316.1,
              record_overrides=_btc_short_record_overrides()),
        _won(alert_id="dec2-a", venue="mt5", symbol="BTCUSD",
             account=ACCOUNT_DEC2, strategy=STRATEGY_DEC, direction="short",
             entry_price=50216.1, exit_price=50016.1,
             record_overrides=_btc_short_record_overrides()),
        _won(alert_id="cex-a", venue="cex", symbol="BTCUSDT",
             account=ACCOUNT_CEX, strategy=STRATEGY_CEX, direction="long",
             entry_price=90000.0, exit_price=92000.0,
             record_overrides=_btc_long_record_overrides()),
    ]
    rows, skipped = _aggregate(records)
    assert skipped == []
    return rows


def test_settled_records_from_all_venues_aggregate_into_separate_rows():
    records = [
        _won(alert_id="cex-1", venue="cex", symbol="BTCUSDT",
             account=ACCOUNT_CEX, strategy=STRATEGY_CEX, direction="long",
             entry_price=90000.0, exit_price=92000.0,
             record_overrides=_btc_long_record_overrides()),
        _lost(alert_id="fn-1", venue="fundednext-mt5", symbol="AUDUSD",
              account=ACCOUNT_FN, strategy=STRATEGY_V1),
        _won(alert_id="fp-1", venue="match-trader", symbol="AUDUSD",
             account=ACCOUNT_FP, strategy=STRATEGY_V1),
        _lost(alert_id="dec-1", venue="mt5", symbol="BTCUSD",
              account=ACCOUNT_DEC, strategy=STRATEGY_DEC, direction="short",
              entry_price=50216.1, exit_price=50316.1,
              record_overrides=_btc_short_record_overrides()),
    ]
    rows, skipped = _aggregate(records)
    assert skipped == []
    assert len(rows) == 4
    by_key = {(r["account_id"], r["strategy_id"]): r for r in rows}
    assert by_key[(ACCOUNT_CEX, STRATEGY_CEX)]["venue"] == "cex"
    assert by_key[(ACCOUNT_CEX, STRATEGY_CEX)]["symbols"] == ["BTCUSDT"]
    assert by_key[(ACCOUNT_FN, STRATEGY_V1)]["venue"] == "fundednext-mt5"
    assert by_key[(ACCOUNT_FP, STRATEGY_V1)]["venue"] == "match-trader"
    assert by_key[(ACCOUNT_DEC, STRATEGY_DEC)]["venue"] == "mt5"
    assert by_key[(ACCOUNT_DEC, STRATEGY_DEC)]["symbols"] == ["BTCUSD"]


def test_revoked_cex_record_contributes_nothing_and_proposes_nothing():
    rows, skipped = _aggregate([
        _revoked(alert_id="cex-revoked", venue="cex", symbol="BTCUSDT",
                 account=ACCOUNT_CEX, strategy=STRATEGY_CEX)])
    assert rows == []
    assert len(skipped) == 1
    assert "revoked" in skipped[0]["reason"]
    drafts, proposal_skipped = propose_recommendation_lessons(rows, day=DAY)
    assert drafts == []
    assert proposal_skipped == []


def test_propose_drafts_one_per_account_strategy_venue():
    rows = _rows_for_proposals()
    assert len(rows) == 3
    drafts, skipped = propose_recommendation_lessons(rows, day=DAY)
    assert skipped == []
    assert len(drafts) == 3
    by_key = {(d["account_id"], d["strategy_id"]): d for d in drafts}
    dec1 = by_key[(ACCOUNT_DEC, STRATEGY_DEC)]
    assert dec1["status"] == "proposed"
    assert dec1["requires_governance"] is True
    assert dec1["source"] == "recommendation_outcome"
    assert dec1["account_id"] == ACCOUNT_DEC
    assert dec1["evidence_refs"]["venue"] == "mt5"
    assert dec1["evidence_refs"]["alerts_settled"] == 2
    assert dec1["evidence_refs"]["won"] == 1
    assert dec1["evidence_refs"]["lost"] == 1
    assert dec1["evidence_refs"]["total_r"] == 0.0
    assert dec1["evidence_refs"]["symbols"] == ["BTCUSD"]
    assert sorted(dec1["evidence_refs"]["alert_ids"]) == ["dec1-a", "dec1-b"]
    assert ACCOUNT_DEC in dec1["statement"]
    assert dec1["pending_decision"]
    assert len({d["lesson_id"] for d in drafts}) == 3


def test_proposal_lesson_id_names_account_and_venue():
    one = proposal_lesson_id_for(day=DAY, account_id=ACCOUNT_DEC,
                                 strategy_id=STRATEGY_DEC, venue="mt5",
                                 statement="same words")
    other = proposal_lesson_id_for(day=DAY, account_id=ACCOUNT_DEC2,
                                   strategy_id=STRATEGY_DEC, venue="mt5",
                                   statement="same words")
    third = proposal_lesson_id_for(day=DAY, account_id=ACCOUNT_DEC,
                                   strategy_id=STRATEGY_DEC, venue="cex",
                                   statement="same words")
    assert one != other
    assert one != third
    assert proposal_lesson_id_for(day=DAY, account_id=ACCOUNT_DEC,
                                  strategy_id=STRATEGY_DEC, venue="mt5",
                                  statement="same words") == one
    assert one.startswith("lesson-")


def test_propose_skips_unattributed_empty_and_wrong_source_rows():
    good, _ = _aggregate([_won(alert_id="g-1")])
    assert len(good) == 1
    bad_account = dict(good[0], account_id="")
    bad_source = dict(good[0], source="something_else")
    empty = dict(good[0], alerts_settled=0)
    drafts, skipped = propose_recommendation_lessons(
        [bad_account, bad_source, empty, good[0]], day=DAY)
    assert len(drafts) == 1
    assert drafts[0]["account_id"] == ACCOUNT_FP
    assert len(skipped) == 3
    assert {s["reason"].split(":")[0] for s in skipped} == {
        "unattributed", "wrong_source", "no_settled_alerts"}


def test_propose_never_blends_accounts():
    rows = _rows_for_proposals()
    drafts, _ = propose_recommendation_lessons(rows, day=DAY)
    dec_drafts = [d for d in drafts if d["strategy_id"] == STRATEGY_DEC]
    assert len(dec_drafts) == 2
    for draft in dec_drafts:
        assert draft["account_id"] in (ACCOUNT_DEC, ACCOUNT_DEC2)
        assert draft["account_id"] != ""
        if draft["account_id"] == ACCOUNT_DEC:
            assert draft["evidence_refs"]["alert_ids"] == ["dec1-a", "dec1-b"]
            assert ACCOUNT_DEC2 not in draft["statement"]
        else:
            assert draft["evidence_refs"]["alert_ids"] == ["dec2-a"]
            assert ACCOUNT_DEC not in draft["statement"]


def test_record_proposal_lessons_writes_proposed_only_and_is_idempotent():
    from persistence.repositories import LearningLessonRepository

    rows = _rows_for_proposals()
    drafts, _ = propose_recommendation_lessons(rows, day="2026-12-23")
    assert drafts
    result = record_proposal_lessons(drafts)
    assert result["recorded"] == len(drafts)
    assert result["skipped"] == []
    repo = LearningLessonRepository()
    for draft in drafts:
        stored = repo.get(draft["lesson_id"])
        assert stored is not None
        assert stored["status"] == "proposed"
        assert stored["account_id"] == draft["account_id"]
        assert stored["source"] == "recommendation_outcome"
    again = record_proposal_lessons(drafts)
    assert again["recorded"] == len(drafts)
    assert again["skipped"] == []


def test_record_proposal_lessons_fail_closed_on_store_failure():
    class _BoomStore:
        def save(self, lesson):
            raise RuntimeError("boom")

    rows = _rows_for_proposals()
    drafts, _ = propose_recommendation_lessons(rows, day=DAY)
    result = record_proposal_lessons(drafts, store=_BoomStore())
    assert result["recorded"] == 0
    assert len(result["skipped"]) == len(drafts)
    assert all(s["reason"].startswith("record_failed")
               for s in result["skipped"])


def test_link_cadence_is_one_utc_day_and_source_is_named():
    assert LINK_CADENCE_DAYS == 1
    assert PROPOSAL_LESSON_SOURCE == "recommendation_outcome"
    assert PROPOSAL_LESSON_SOURCE == RECOMMENDATION_OUTCOME_SOURCE


def test_render_proposal_markdown_states_proposal_only():
    rows = _rows_for_proposals()
    drafts, _ = propose_recommendation_lessons(rows, day=DAY)
    text = render_proposal_markdown(drafts, title="Proposals for 2026-12-22")
    assert '"proposed"' in text
    assert ACCOUNT_DEC in text
    assert ACCOUNT_DEC2 in text
    assert "Pending decision" in text
    empty = render_proposal_markdown([], title="Proposals for 2026-12-22")
    assert "nothing was measured" in empty
    assert ACCOUNT_DEC not in empty


def _cli_propose_env(monkeypatch, rows, lessons=None):
    class _FakeOutcomes:
        def __init__(self, session=None):
            pass

        def list_for_day(self, day, account_id=None):
            return [dict(r) for r in rows]

        def list_for_window(self, start_day, end_day, account_id=None):
            return [dict(r) for r in rows]

    class _FakeSession:
        def close(self):
            pass

    monkeypatch.setattr("persistence.db.make_live_session",
                        lambda: _FakeSession())
    monkeypatch.setattr("persistence.db.persistence_enabled", lambda: True)
    monkeypatch.setattr(
        "persistence.repositories.LearningRecommendationOutcomeRepository",
        _FakeOutcomes)
    if lessons is not None:
        class _FakeLessons:
            def __init__(self, session=None):
                pass

            def save(self, lesson):
                lessons.append(dict(lesson))

        monkeypatch.setattr(
            "persistence.repositories.LearningLessonRepository",
            _FakeLessons)


def test_cli_propose_prints_drafts_without_writing(monkeypatch, capsys):
    rows = _rows_for_proposals()
    _cli_propose_env(monkeypatch, rows)
    code = main(["--propose", "--date", DAY, "--format", "json"])
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert len(out["drafts"]) == 3
    assert all(d["status"] == "proposed" for d in out["drafts"])
    assert {d["account_id"] for d in out["drafts"]} == {
        ACCOUNT_DEC, ACCOUNT_DEC2, ACCOUNT_CEX}


def test_cli_record_proposals_records_drafts(monkeypatch, capsys):
    rows = _rows_for_proposals()
    saved = []
    _cli_propose_env(monkeypatch, rows, lessons=saved)
    code = main(["--propose", "--date", DAY, "--record-proposals"])
    assert code == 0
    assert len(saved) == 3
    assert all(s["status"] == "proposed" for s in saved)
    assert "recorded 3 proposal(s)" in capsys.readouterr().out


def test_cli_record_proposals_without_propose_refuses():
    assert main(["--record-proposals"]) == 2
