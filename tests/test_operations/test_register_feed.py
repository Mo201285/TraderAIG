"""Tests for the single register feed (recommendations step 3).

Covers the revoked state + runner in the mirror store, the
per-account feed separation, the under-review list without
execution fields, the unknown-readiness rule, and the register
reader that replaces the recommendations.json scp pull.
"""
import sys
from datetime import datetime, timezone

import pytest

sys.path.insert(0, ".")

from operations.alert_display import group_alerts  # noqa: E402
from operations.clearance_index import ClearanceIndex  # noqa: E402
from operations.mirror import (  # noqa: E402
    ALERT_STATUSES,
    SETTLED_ALERT_STATUSES,
    apply_alert_outcome,
    apply_alert_revocation,
    build_alert_record,
    content_hash,
    validate_alert_record,
    validate_revoked_alert_record,
)
from operations.register_feed import (  # noqa: E402
    build_register_feed,
    build_under_review,
    read_new_recommendations,
)
from persistence.db import bind_test_session  # noqa: E402
from persistence.repositories import MirrorRepository  # noqa: E402
from research.strategy_lab.contracts import (  # noqa: E402
    PromotionStage,
    StrategyFamily,
    ValidationReport,
)
from research.strategy_lab.registry import StrategyRegistry  # noqa: E402

BASE = 1796000000.0


def _iso(epoch):
    return datetime.fromtimestamp(float(epoch), tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def _event(**overrides):
    event = {
        "strategy_id": "audusd:ict_liquidity_sweep_reversal:v1",
        "symbol": "AUDUSD",
        "direction": "long",
        "entry": 0.6565,
        "entry_range": [0.656493, 0.656547],
        "entry_bar_time": _iso(BASE - 60),
        "expires_at": _iso(BASE + 3600),
        "stop_loss": 0.65641,
        "sl_distance": 0.00009,
        "sl_distance_usd_per_lot": 9.0,
        "risk_usd": 1000.0,
        "risk_pct_equity": 1.0,
        "take_profit_1": 0.65659,
        "take_profit_2": 0.65668,
        "lots": 5.0,
        "volume_min": 0.01,
        "volume_max": 5.0,
        "volume_step": 0.01,
        "competition_max_lots": 5.0,
        "commission_usd": 30.0,
        "net_ev_usd": 459.0,
        "reason": {"strategy": "audusd:ict_liquidity_sweep_reversal:v1"},
        "invalidation": "a candle close beyond the stop loss",
        "condition": "thin margin: sensitivity EV +0.0345R",
        "key": "audusd:ict_liquidity_sweep_reversal:v1:long:%d" % int(BASE),
        "issued_at": _iso(BASE),
        "bar_window_ref": {
            "venue": "match-trader", "symbol": "AUDUSD",
            "timeframe": "M1", "from": _iso(BASE - 18000),
            "to": _iso(BASE - 60), "bars": 300,
        },
        "account": "101377873",
        "venue": "match-trader",
        "server": "Match-Trader",
        "status": "open",
        "source": "evaluator-chain:fundednext",
    }
    event["alert_id"] = event["key"]
    event.update(overrides)
    return event


def _record(**overrides):
    return build_alert_record(_event(**overrides), published_by="device")


def _record_for(account, tag):
    """One record with a distinct alert_id (the mirror upserts by it)."""
    key = ("audusd:ict_liquidity_sweep_reversal:v1:long:%d:%s"
           % (int(BASE), tag))
    return _record(account=account, key=key, alert_id=key)


def _revocation(**overrides):
    block = {
        "status": "revoked",
        "reason": "clearance withdrawn: sensitivity margin gone",
        "revoked_at": _iso(BASE + 120),
        "revoked_by": "owner",
    }
    block.update(overrides)
    return block


@pytest.fixture()
def session():
    from sqlalchemy import delete

    from persistence.models import MirrorAlertDB, MirrorAlertWindowDB

    sess = bind_test_session()
    for model in (MirrorAlertDB, MirrorAlertWindowDB):
        sess.execute(delete(model))
    sess.commit()
    yield sess
    for model in (MirrorAlertDB, MirrorAlertWindowDB):
        sess.execute(delete(model))
    sess.commit()
    sess.close()


def _save(session, record, received_at):
    return MirrorRepository(session).save_alert_record(
        record["alert_id"], record, received_at=received_at)


# ---------------------------------------------------------------------------
# Store: revoked state + runner
# ---------------------------------------------------------------------------

def test_revoked_is_a_settled_status():
    assert "revoked" in ALERT_STATUSES
    assert "revoked" in SETTLED_ALERT_STATUSES


def test_revoke_moves_open_to_revoked_with_reason_and_time():
    record = _record()
    revoked = apply_alert_revocation(record, _revocation())
    assert revoked["status"] == "revoked"
    assert revoked["revocation"]["reason"] == (
        "clearance withdrawn: sensitivity margin gone")
    assert revoked["revocation"]["revoked_at"] == _iso(BASE + 120)
    assert revoked["revocation"]["revoked_by"] == "owner"
    assert revoked["content_hash"] == content_hash(revoked)
    assert revoked["content_hash"] != record["content_hash"]
    # The recommendation itself is untouched by the revocation.
    for key in ("alert_id", "venue", "symbol", "account", "strategy_id",
                "direction", "entry", "entry_range", "stop_loss",
                "take_profit_1", "take_profit_2", "lots", "risk_usd",
                "issued_at", "expires_at", "bar_window_ref"):
        assert revoked[key] == record[key]
    assert validate_revoked_alert_record(
        revoked, stored_status="open", stored=record) is None


def test_revoked_card_lands_in_finished_not_new():
    revoked = apply_alert_revocation(_record(), _revocation())
    grouped = group_alerts([{"payload": revoked}])
    assert grouped["new"] == []
    assert len(grouped["finished"]) == 1
    assert grouped["finished"][0]["payload"]["status"] == "revoked"


def test_revoked_is_final_for_outcome_and_second_revocation():
    revoked = apply_alert_revocation(_record(), _revocation())
    with pytest.raises(ValueError, match="already settled"):
        apply_alert_outcome(revoked, {
            "status": "won", "r": 1.0, "realised_r": 1.0,
            "entry_bar": BASE, "entry_price": 0.6565,
            "exit_bar": BASE + 600, "exit_price": 0.65659,
            "path": [], "gap_entry": False, "no_tp": False,
            "measured_from": {"venue": "match-trader", "symbol": "AUDUSD",
                              "timeframe": "M1", "bars": 300},
            "decided_at": _iso(BASE + 600),
        })
    with pytest.raises(ValueError, match="already settled"):
        apply_alert_revocation(revoked, _revocation())


def test_revocation_requires_reason_and_time():
    record = _record()
    with pytest.raises(ValueError, match="reason is required"):
        apply_alert_revocation(record, _revocation(reason="  "))
    with pytest.raises(ValueError, match="revoked_at"):
        apply_alert_revocation(record, _revocation(revoked_at="soon"))
    with pytest.raises(ValueError, match="status must be revoked"):
        apply_alert_revocation(record, _revocation(status="won"))


def test_outcome_cannot_revoke():
    record = _record()
    with pytest.raises(ValueError, match="not an outcome"):
        apply_alert_outcome(record, {
            "status": "revoked", "path": [], "gap_entry": False,
            "no_tp": False,
            "measured_from": {"venue": "match-trader", "symbol": "AUDUSD",
                              "timeframe": "M1", "bars": 300},
            "decided_at": _iso(BASE + 600),
        })


def test_runner_is_recorded_from_the_event_source():
    record = _record()
    assert record["runner"] == "evaluator-chain:fundednext"
    assert record["source"] == "device"
    assert validate_alert_record(record) is None


def test_runner_defaults_to_empty_for_events_without_source():
    event = _event()
    del event["source"]
    record = build_alert_record(event, published_by="device")
    assert record["runner"] == ""


def test_runner_survives_the_round_trip(session):
    record = _record()
    entry = _save(session, record, BASE + 10)
    assert entry["runner"] == "evaluator-chain:fundednext"
    assert entry["payload"]["runner"] == "evaluator-chain:fundednext"
    assert entry["source"] == "device"
    again = MirrorRepository(session).get_alert_record(record["alert_id"])
    assert again["runner"] == "evaluator-chain:fundednext"


def test_runner_survives_settlement_and_revocation(session):
    record = _record()
    _save(session, record, BASE + 10)
    revoked = apply_alert_revocation(record, _revocation())
    entry = _save(session, revoked, BASE + 130)
    assert entry["runner"] == "evaluator-chain:fundednext"
    assert entry["payload"]["revocation"]["reason"].startswith(
        "clearance withdrawn")


# ---------------------------------------------------------------------------
# Repository: per-account filter
# ---------------------------------------------------------------------------

def test_list_alert_records_filters_by_account(session):
    _save(session, _record_for("1556265", "a"), BASE + 10)
    _save(session, _record_for("1848210", "b"), BASE + 20)
    repo = MirrorRepository(session)
    assert len(repo.list_alert_records()) == 2
    mine = repo.list_alert_records(account="1556265")
    assert len(mine) == 1
    assert mine[0]["account"] == "1556265"
    assert repo.list_alert_records(account="nobody") == []


# ---------------------------------------------------------------------------
# Feed: per-account separation, under review, readiness, reader
# ---------------------------------------------------------------------------

def _registry_with_validated(tmp_path):
    path = tmp_path / "registry.json"
    registry = StrategyRegistry(path=str(path))
    for strategy_id, asset in (
            ("nzdusd:ict_liquidity_sweep_reversal:v0", "NZDUSD"),
            ("nzdusd:ict_liquidity_sweep_reversal:v6", "NZDUSD"),
            ("nzdusd:ict_liquidity_sweep_reversal:v7", "NZDUSD"),
            ("audusd:ict_liquidity_sweep_reversal:v1", "AUDUSD")):
        report = ValidationReport(
            strategy_id=strategy_id, asset=asset, samples=37,
            win_rate=0.5, expected_value=0.489, profit_factor=2.39,
            oos_ev=1.14, walkforward_wins=4, walkforward_folds=4,
            monte_carlo_survival=0.977, max_drawdown=1.2, passed=True,
            timeframe="M15")
        registry.register(
            strategy_id, "hash-%s" % strategy_id,
            StrategyFamily.ICT_LIQUIDITY_SWEEP_REVERSAL, asset,
            initial=PromotionStage.RESEARCH, validation=report,
            timeframe="M15")
        assert registry.promote(strategy_id) is True
        # VALIDATED needs a passing report passed to promote itself.
        assert registry.promote(strategy_id, validation=report) is True
    assert path.exists()
    return path


def _empty_index():
    return ClearanceIndex(files=[], active_entries=[], revoked_entries=[],
                          problems=[], gaps=[])


def test_feed_keeps_accounts_separate(session, tmp_path):
    _save(session, _record_for("1556265", "a"), BASE + 10)
    _save(session, _record_for("1848210", "b"), BASE + 20)
    feed = build_register_feed(
        session, clearance_index=_empty_index(),
        registry_path=str(_registry_with_validated(tmp_path)),
        now=BASE + 30)
    assert sorted(feed["accounts"]) == ["1556265", "1848210"]
    assert feed["accounts"]["1556265"]["counts"] == {
        "new": 1, "finished": 0}
    assert feed["accounts"]["1848210"]["counts"] == {
        "new": 1, "finished": 0}
    assert "1556265" not in str(feed["accounts"]["1848210"]["new"])
    # No combined total anywhere in the feed.
    assert "total" not in feed
    assert all("total" not in group
               for group in feed["accounts"].values())


def test_feed_account_filter_returns_only_that_account(session, tmp_path):
    _save(session, _record_for("1556265", "a"), BASE + 10)
    _save(session, _record_for("1848210", "b"), BASE + 20)
    feed = build_register_feed(
        session, account="1556265", clearance_index=_empty_index(),
        registry_path=str(_registry_with_validated(tmp_path)),
        now=BASE + 30)
    assert list(feed["accounts"]) == ["1556265"]


def test_feed_under_review_has_no_execution_fields(session, tmp_path):
    feed = build_register_feed(
        session, clearance_index=_empty_index(),
        registry_path=str(_registry_with_validated(tmp_path)),
        now=BASE + 30)
    assert [item["strategy_id"] for item in feed["under_review"]] == [
        "audusd:ict_liquidity_sweep_reversal:v1",
        "nzdusd:ict_liquidity_sweep_reversal:v0",
        "nzdusd:ict_liquidity_sweep_reversal:v6",
        "nzdusd:ict_liquidity_sweep_reversal:v7",
    ]
    for item in feed["under_review"]:
        assert item["stage"] == "validated"
        assert item["asset"] in ("AUDUSD", "NZDUSD")
        assert item["evidence"]["trades"] == 37
        assert item["evidence"]["ev_r"] == 0.489
        for forbidden in ("entry", "entry_range", "stop_loss",
                          "take_profit_1", "take_profit_2", "lots",
                          "risk_usd"):
            assert forbidden not in item
            assert forbidden not in item["evidence"]


def test_feed_under_review_excludes_actively_cleared(session, tmp_path):
    index = _empty_index()
    index.active_entries = [{
        "strategy_id": "nzdusd:ict_liquidity_sweep_reversal:v0",
        "status": "active"}]
    items, _problems = build_under_review(
        clearance_index=index,
        registry_path=str(_registry_with_validated(tmp_path)))
    assert [item["strategy_id"] for item in items] == [
        "audusd:ict_liquidity_sweep_reversal:v1",
        "nzdusd:ict_liquidity_sweep_reversal:v6",
        "nzdusd:ict_liquidity_sweep_reversal:v7",
    ]


def test_feed_under_review_is_empty_when_registry_missing(session):
    items, problems = build_under_review(
        clearance_index=_empty_index(),
        registry_path="/nonexistent/registry.json")
    assert items == []
    assert problems and "not found" in problems[0]


def test_feed_readiness_is_unknown_without_live_coverage(
        session, tmp_path):
    _save(session, _record(account="1556265"), BASE + 10)
    feed = build_register_feed(
        session, clearance_index=_empty_index(),
        registry_path=str(_registry_with_validated(tmp_path)),
        now=BASE + 30)
    card = feed["accounts"]["1556265"]["new"][0]
    assert card["readiness"]["overall"] == "unknown"
    assert card["readiness"]["conditions"]["risk_lines_green"] == "unknown"
    assert card["readiness"]["conditions"]["no_open_position"] == "unknown"


def test_feed_readiness_uses_live_coverage_when_given(session, tmp_path):
    _save(session, _record(account="1556265"), BASE + 10)
    feed = build_register_feed(
        session, clearance_index=_empty_index(),
        registry_path=str(_registry_with_validated(tmp_path)),
        live={"1556265": {"risk_breaches": 0,
                          "positions": {"AUDUSD": False}}},
        now=BASE + 30)
    card = feed["accounts"]["1556265"]["new"][0]
    assert card["readiness"]["conditions"]["risk_lines_green"] == "pass"
    assert card["readiness"]["conditions"]["no_open_position"] == "pass"


def test_feed_finished_group_holds_revoked(session, tmp_path):
    record = _record(account="1556265")
    _save(session, record, BASE + 10)
    revoked = apply_alert_revocation(record, _revocation())
    _save(session, revoked, BASE + 130)
    feed = build_register_feed(
        session, clearance_index=_empty_index(),
        registry_path=str(_registry_with_validated(tmp_path)),
        now=BASE + 200)
    group = feed["accounts"]["1556265"]
    assert group["counts"] == {"new": 0, "finished": 1}
    assert group["finished"][0]["payload"]["status"] == "revoked"
    assert group["finished"][0]["payload"]["revocation"]["reason"] == (
        "clearance withdrawn: sensitivity margin gone")


def test_read_new_recommendations_watermark(session):
    one = _record_for("35609990", "one")
    two = _record_for("35609990", "two")
    _save(session, one, BASE + 10)
    _save(session, two, BASE + 20)
    _save(session, _record_for("1556265", "other"), BASE + 30)
    found, watermark = read_new_recommendations(
        session, "35609990", since_received_at=0.0)
    assert [e["alert_id"] for e in found] == [
        one["alert_id"], two["alert_id"]]
    assert watermark == BASE + 20
    found, watermark = read_new_recommendations(
        session, "35609990", since_received_at=watermark)
    assert found == []
    assert watermark == BASE + 20
    found, watermark = read_new_recommendations(
        session, "35609990", since_received_at=BASE + 15)
    assert [e["alert_id"] for e in found] == [two["alert_id"]]
    assert watermark == BASE + 20


def test_read_new_recommendations_ignores_settled(session):
    record = _record(account="35609990")
    _save(session, record, BASE + 10)
    revoked = apply_alert_revocation(record, _revocation())
    _save(session, revoked, BASE + 130)
    found, watermark = read_new_recommendations(
        session, "35609990", since_received_at=0.0)
    assert found == []
    assert watermark == 0.0


# ---------------------------------------------------------------------------
# API: POST /mirror/alert/revoke + GET /mirror/register
# ---------------------------------------------------------------------------

TOKEN = "test-register-feed-token"


@pytest.fixture()
def api_client():
    from fastapi.testclient import TestClient

    from operations.api import app

    return TestClient(app)


@pytest.fixture(autouse=True)
def _bridge_token(monkeypatch):
    monkeypatch.setenv("TRADERAIG_LIVE_STATE_TOKEN", TOKEN)


@pytest.fixture(autouse=True)
def _clear_mirror_tables():
    """Mirror rows are per-test: a stored alert must never leak into
    the next test's 404/409 assertion."""
    from sqlalchemy import delete

    from persistence.db import make_live_session
    from persistence.models import MirrorAlertDB, MirrorAlertWindowDB

    session = make_live_session()
    try:
        for model in (MirrorAlertDB, MirrorAlertWindowDB):
            session.execute(delete(model))
        session.commit()
    finally:
        session.close()
    yield
    session = make_live_session()
    try:
        for model in (MirrorAlertDB, MirrorAlertWindowDB):
            session.execute(delete(model))
        session.commit()
    finally:
        session.close()


@pytest.fixture()
def _persistence(monkeypatch):
    monkeypatch.setenv("TRADERAIG_PERSIST", "1")


def _auth_headers(token=TOKEN):
    return {"Authorization": "Bearer %s" % token}


def _post_alert(api_client, record):
    return api_client.post(
        "/mirror/alert",
        json={"payload": record, "received_at": BASE, "source": "device"},
        headers=_auth_headers())


def _post_revoke(api_client, revoked):
    return api_client.post(
        "/mirror/alert/revoke",
        json={"payload": revoked, "received_at": BASE, "source": "device"},
        headers=_auth_headers())


def test_api_revoke_revokes_then_re_revoke_is_409(api_client, _persistence):
    record = _record(account="1556265")
    assert _post_alert(api_client, record).status_code == 200
    revoked = apply_alert_revocation(record, _revocation())
    assert _post_revoke(api_client, revoked).status_code == 200
    stored = api_client.get(
        "/mirror/alert", params={"alert_id": record["alert_id"]},
        headers=_auth_headers()).json()
    assert stored["payload"]["status"] == "revoked"
    assert stored["payload"]["revocation"]["reason"] == (
        "clearance withdrawn: sensitivity margin gone")
    assert stored["payload"]["runner"] == "evaluator-chain:fundednext"
    assert _post_revoke(api_client, revoked).status_code == 409


def test_api_revoke_unknown_alert_is_404(api_client, _persistence):
    revoked = apply_alert_revocation(_record(), _revocation())
    assert _post_revoke(api_client, revoked).status_code == 404


def test_api_revoke_bad_block_is_400(api_client, _persistence):
    record = _record()
    assert _post_alert(api_client, record).status_code == 200
    bad = dict(record)
    bad["status"] = "revoked"
    bad["revocation"] = {"status": "revoked", "revoked_at": _iso(BASE + 120),
                         "revoked_by": "owner"}
    assert _post_revoke(api_client, bad).status_code == 400


def test_api_register_feed_groups_per_account(api_client, _persistence):
    assert _post_alert(
        api_client, _record_for("1556265", "a")).status_code == 200
    assert _post_alert(
        api_client, _record_for("1848210", "b")).status_code == 200
    resp = api_client.get("/mirror/register",
                          headers=_auth_headers())
    assert resp.status_code == 200
    feed = resp.json()["feed"]
    assert feed["schema"] == 1
    assert sorted(feed["accounts"]) == ["1556265", "1848210"]
    assert feed["accounts"]["1556265"]["counts"] == {
        "new": 1, "finished": 0}
    assert feed["accounts"]["1848210"]["counts"] == {
        "new": 1, "finished": 0}
    assert "total" not in feed
    assert isinstance(feed["under_review"], list)
    assert isinstance(feed["problems"], list)


def test_api_register_feed_account_filter(api_client, _persistence):
    assert _post_alert(
        api_client, _record_for("1556265", "a")).status_code == 200
    assert _post_alert(
        api_client, _record_for("1848210", "b")).status_code == 200
    resp = api_client.get("/mirror/register",
                          params={"account": "1556265"},
                          headers=_auth_headers())
    assert resp.status_code == 200
    assert list(resp.json()["feed"]["accounts"]) == ["1556265"]
