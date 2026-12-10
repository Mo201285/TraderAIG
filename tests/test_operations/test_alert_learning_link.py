"""Tests for chart-alerts step (e): the learning-core link.

Settled recommendation outcomes (won / lost / expired_open /
expired_untouched / indeterminate, chart-measured in R) feed the
shared learning core as `recommendation_outcome` evidence -- one row
per (account, strategy, UTC day). The link is a reader of settled
records, never a writer of outcomes: it never re-settles, never
recomputes an outcome, never touches the growth ledger or the
proof-of-fire counters, and an unsettled alert contributes nothing.
An indeterminate outcome is recorded as indeterminate, never
guessed into a win or a loss.
"""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, ".")

from operations.alert_learning_link import (  # noqa: E402
    LinkError,
    LinkGateway,
    RecommendationLinkJob,
    ROW_FIELDS,
    aggregate_recommendation_outcomes,
    main,
    record_recommendation_day,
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
# Boundary, pinned: reader only -- never settles, never touches money
# ---------------------------------------------------------------------------


def test_link_never_settles_recomputes_or_touches_money():
    source = Path(__file__).resolve().parents[2] / "operations" / \
        "alert_learning_link.py"
    text = source.read_text(encoding="utf-8")
    for forbidden in ("apply_alert_outcome", "measure_outcome",
                      "GrowthLedgerRepository", "ManagementProofRepository",
                      "promote_", "demote_", "set_threshold"):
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
