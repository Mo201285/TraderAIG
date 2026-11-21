"""Provider-neutral, bounded FX/Crypto bars and registered-source intake."""
from pathlib import Path
import sys
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.contracts import Candle  # noqa: E402
from core.market_plane import MarketRead  # noqa: E402
from operations.api import app  # noqa: E402
from persistence.db import bind_test_session  # noqa: E402
from persistence.models_accounts import (  # noqa: E402
    EvidenceRecord,
    ResearchQueueItemRecord,
    SourceRegistryRecord,
)
from persistence.repositories_accounts import (  # noqa: E402
    EvidenceRepository,
    SourceRegistryRepository,
)
from research.evidence_plane import EvidencePlaneService  # noqa: E402
from research.market_data import (  # noqa: E402
    normalize_market_bars,
    summarize_market_window,
)

OPERATOR = "market-data-intake-principal"
SOURCE_ID = "registered-crypto"


def _bars(**overrides):
    row = {
        "time": 1_700_000_000,
        "open": 100.0,
        "high": 105.0,
        "low": 99.0,
        "close": 104.0,
        "volume": 12.5,
    }
    row.update(overrides)
    return [row]


def _window(**overrides):
    fields = {
        "source_id": SOURCE_ID,
        "market_type": "crypto",
        "provider": "Registered Exchange",
        "source_uri": "https://exchange.example/market-data",
        "symbol": "BTC/USDT",
        "timeframe": "1h",
        "fetched_at": 1_700_000_100,
        "bars": _bars(),
    }
    fields.update(overrides)
    return normalize_market_bars(**fields)


def test_normalized_market_window_keeps_real_volume_fields_and_is_stable():
    window = _window(bars=[
        {"time": "2023-11-14T22:13:20Z", "open": 100, "high": 105,
         "low": 99, "close": 104, "volume": 12.5},
        {"time": 1_700_003_600, "open": 104, "high": 107,
         "low": 103, "close": 106, "tick_volume": 30},
    ], fetched_at=1_700_003_700)
    payload = window.evidence_payload()
    assert payload["timeframe"] == "H1"
    assert payload["bars"][0]["volume"] == 12.5
    assert "tick_volume" not in payload["bars"][0]
    assert payload["bars"][1]["tick_volume"] == 30
    assert "volume" not in payload["bars"][1]
    roundtrip_payload = {key: value for key, value in payload.items()
                         if key != "data_as_of"}
    assert window.payload_hash == normalize_market_bars(
        **roundtrip_payload).payload_hash


@pytest.mark.parametrize("changes, message", [
    ({"market_type": "equities"}, "market_type"),
    ({"timeframe": "nonsense"}, "timeframe"),
    ({"bars": _bars(high=98)}, "inconsistent OHLC"),
    ({"bars": _bars(time=True)}, "finite number"),
    ({"bars": _bars(time="2024-01-01T00:00:00")}, "include a timezone"),
    ({"fetched_at": 1_699_999_999}, "cannot precede"),
])
def test_normalizer_fails_closed_for_invalid_market_windows(changes, message):
    with pytest.raises(ValueError, match=message):
        _window(**changes)


def test_normalizer_rejects_duplicate_or_oversized_bar_windows():
    duplicate = _bars() * 2
    with pytest.raises(ValueError, match="strictly increasing"):
        _window(bars=duplicate, fetched_at=1_700_000_100)
    with pytest.raises(ValueError, match="cannot exceed 500"):
        _window(bars=_bars() * 501)
    with pytest.raises(ValueError, match="262144-byte"):
        _window(source_uri="x" * 262_145)


def test_market_window_summary_is_deterministic_and_unannualized():
    window = _window(
        bars=[
            {"time": 1_700_000_000, "open": 100, "high": 105,
             "low": 99, "close": 100},
            {"time": 1_700_003_600, "open": 100, "high": 110,
             "low": 98, "close": 110},
            {"time": 1_700_007_200, "open": 110, "high": 111,
             "low": 90, "close": 99},
        ],
        fetched_at=1_700_007_300,
    )
    summary = summarize_market_window(window)
    metrics = summary["metrics"]
    assert summary["method"] == "market_window_descriptives_v1"
    assert summary["bar_count"] == 3
    assert summary["window_hash"] == window.payload_hash
    assert metrics["close_change_fraction"] == pytest.approx(-0.01)
    assert metrics["up_close_steps"] == 1
    assert metrics["down_close_steps"] == 1
    assert metrics["unchanged_close_steps"] == 0
    assert metrics["mean_absolute_close_change_fraction"] == pytest.approx(0.1)
    assert metrics["sample_std_close_change_fraction"] == pytest.approx(
        (0.02) ** 0.5)
    assert metrics["max_close_drawdown_fraction"] == pytest.approx(-0.1)
    assert summary["read_only"] is True
    assert summary["is_authorisation"] is False
    assert "bars" not in summary


def test_market_window_summary_omits_sample_deviation_with_too_few_returns():
    summary = summarize_market_window(_window())
    assert summary["metrics"]["mean_absolute_close_change_fraction"] is None
    assert summary["metrics"]["sample_std_close_change_fraction"] is None


def test_market_window_summary_rejects_nonfinite_derived_metrics():
    window = _window(bars=[{
        "time": 1_700_000_000,
        "open": 1e-308,
        "high": 1e308,
        "low": 1e-308,
        "close": 1e-308,
    }])
    with pytest.raises(ValueError, match="not finite"):
        summarize_market_window(window)


@pytest.fixture
def client(monkeypatch):
    import governance.identity as gov
    from governance.identity import (
        Subscription,
        SubscriptionPlan,
        SubscriptionStatus,
        User,
    )

    idents = gov.identity
    saved = (idents._users, idents._subscriptions, idents._audit)
    idents._users = {}
    idents._subscriptions = {}
    idents._audit = []

    user = User(user_id=OPERATOR, email=f"{OPERATOR}@x.co",
                display_name="Market-data route operator",
                plan=SubscriptionPlan.INSTITUTIONAL,
                subscription_status=SubscriptionStatus.ACTIVE)
    user.grant_plan_entitlements()
    idents._users[OPERATOR] = user
    idents._subscriptions[OPERATOR] = Subscription(
        subscription_id=f"test-sub-{OPERATOR}", user_id=OPERATOR,
        plan=SubscriptionPlan.INSTITUTIONAL, status=SubscriptionStatus.ACTIVE,
        started_at=time.time(), expires_at=time.time() + 3600)

    session = bind_test_session()
    session.execute(delete(ResearchQueueItemRecord))
    session.execute(delete(EvidenceRecord))
    session.execute(delete(SourceRegistryRecord))
    session.commit()
    monkeypatch.setattr("persistence.repositories_accounts.make_live_session",
                        lambda: session)
    monkeypatch.setattr("operations.api.identity.principal_user_id",
                        lambda: OPERATOR)
    SourceRegistryRepository(session).register(
        source_id=SOURCE_ID, source_type="crypto",
        provider="Registered Exchange", kind="market",
        url_or_feed="https://exchange.example/market-data",
        frequency="hourly", markets=["BTC/USDT"],
        reliability=0.9, license="test")
    yield TestClient(app), session
    idents._users, idents._subscriptions, idents._audit = saved


def _act_as_free_principal(monkeypatch):
    """Downgrade the sole operator to FREE so `_guard` must refuse.

    A second identity would flip the deployment into multi-tenant mode and turn
    session enforcement back on, producing a 401 before the entitlement gate.
    """
    import governance.identity as gov
    from governance.identity import SubscriptionPlan, SubscriptionStatus

    user = gov.identity._users[OPERATOR]
    user.plan = SubscriptionPlan.FREE
    user.subscription_status = SubscriptionStatus.ACTIVE
    user.grant_plan_entitlements()
    gov.identity._subscriptions[OPERATOR].plan = SubscriptionPlan.FREE
    monkeypatch.setattr("operations.api._acting_actor", lambda: OPERATOR)
    return OPERATOR


def _intake_payload(**overrides):
    payload = {
        "source_id": SOURCE_ID,
        "market_type": "crypto",
        "symbol": "BTCUSDT",
        "timeframe": "1h",
        "fetched_at": 1_700_000_100,
        "bars": _bars(),
    }
    payload.update(overrides)
    return payload


def _market_candidate_payload(**overrides):
    payload = {
        "problem": "does the observed volatility shift persist over the next close?",
        "candidate_type": "volatility_shift",
        "expected_value": 0.8,
        "data_availability": 0.7,
        "research_cost": 0.4,
        "risk": 0.3,
        "novelty": 0.6,
        "reproducibility": 0.7,
    }
    payload.update(overrides)
    return payload


def test_market_data_mutations_require_the_risk_capability(client, monkeypatch):
    """Intake and capture write durable market evidence, so they are not free."""
    http, _session = client
    _act_as_free_principal(monkeypatch)
    for route in ("/research/market-data/intake",
                  "/research/market-data/capture"):
        response = http.post(route, json={})
        assert response.status_code == 403, (route, response.text)
        assert ("entitlement 'can_manage_risk' required"
                in response.json()["detail"])


def test_market_data_intake_requires_active_registry_coverage_and_roundtrips(client):
    http, session = client
    first = http.post("/research/market-data/intake",
                      json=_intake_payload())
    second = http.post("/research/market-data/intake",
                       json=_intake_payload())
    assert first.status_code == second.status_code == 200
    body = first.json()
    assert body["is_new"] is True
    assert second.json()["is_new"] is False
    evidence = body["evidence"]
    assert evidence["source_kind"] == "market"
    assert evidence["source_uri"] == "https://exchange.example/market-data"
    assert evidence["markets"] == ["BTCUSDT"]
    assert evidence["timeframes"] == ["H1"]
    assert evidence["market_data"]["provider"] == "Registered Exchange"
    assert evidence["market_data"]["bars"][0]["volume"] == 12.5
    assert evidence["research_content"] is None
    assert evidence["is_authorisation"] is False
    assert evidence["trade_authority"] == "risk/governor.py"
    listed = http.get("/evidence", params={"source_kind": "market"})
    assert listed.status_code == 200
    listed_evidence = listed.json()["evidence"][0]
    assert listed_evidence["market_data_available"] is True
    assert "market_data" not in listed_evidence
    detail = http.get(f"/evidence/{evidence['evidence_id']}")
    assert detail.status_code == 200
    assert detail.json()["evidence"]["market_data"]["bars"][0]["volume"] == 12.5
    stored = session.get(EvidenceRecord, evidence["evidence_id"])
    assert stored is not None
    assert '"BTCUSDT"' in stored.market_data_json
    assert '"volume":12.5' in stored.market_data_json
    assert session.query(ResearchQueueItemRecord).count() == 0


def test_market_evidence_analysis_route_returns_only_descriptive_metrics(client):
    http, _ = client
    intake = http.post("/research/market-data/intake",
                       json=_intake_payload())
    assert intake.status_code == 200
    evidence_id = intake.json()["evidence"]["evidence_id"]

    response = http.get(
        f"/research/market-data/{evidence_id}/analysis")
    assert response.status_code == 200
    body = response.json()
    summary = body["analysis"]
    assert body["read_only"] is True
    assert body["is_authorisation"] is False
    assert summary["symbol"] == "BTCUSDT"
    assert summary["timeframe"] == "H1"
    assert summary["bar_count"] == 1
    assert summary["evidence_id"] == evidence_id
    assert summary["evidence_content_hash"] == intake.json()["evidence"]["content_hash"]
    assert summary["metrics"]["sample_std_close_change_fraction"] is None
    assert "bars" not in summary


def test_market_evidence_analysis_route_refuses_unknown_and_nonmarket_rows(client):
    http, _ = client
    non_market = EvidencePlaneService().ingest(
        source_kind="news", external_id="story-analysis",
        headline="A news item", content_hash="news-analysis")
    missing = http.get("/research/market-data/missing/analysis")
    not_market = http.get(
        f"/research/market-data/{non_market['evidence_id']}/analysis")
    assert missing.status_code == 404
    assert missing.json()["reason"] == "unknown_evidence"
    assert not_market.status_code == 400
    assert not_market.json()["reason"] == "market_context_unavailable"


def test_market_evidence_analysis_route_refuses_nonfinite_derived_metrics(client):
    http, _ = client
    intake = http.post("/research/market-data/intake", json=_intake_payload(
        bars=[{
            "time": 1_700_000_000,
            "open": 1e-308,
            "high": 1e308,
            "low": 1e-308,
            "close": 1e-308,
        }],
        fetched_at=1_700_000_100,
    ))
    assert intake.status_code == 200
    evidence_id = intake.json()["evidence"]["evidence_id"]
    response = http.get(
        f"/research/market-data/{evidence_id}/analysis")
    assert response.status_code == 409
    assert response.json()["reason"] == "market_data_invalid"


def test_market_evidence_can_be_enqueued_with_explicit_scores(client):
    http, session = client
    intake = http.post("/research/market-data/intake",
                       json=_intake_payload())
    assert intake.status_code == 200
    evidence_id = intake.json()["evidence"]["evidence_id"]
    assert session.query(ResearchQueueItemRecord).count() == 0

    response = http.post(
        f"/research/queue/from-market-evidence/{evidence_id}",
        json=_market_candidate_payload())
    assert response.status_code == 200
    result = response.json()
    item = result["item"]
    assert result["action"] == "enqueued_from_market_evidence"
    assert item["evidence_ids"] == [evidence_id]
    assert item["evidence_lineage"][0]["evidence_id"] == evidence_id
    assert item["market_type"] == "crypto"
    assert item["candidate_type"] == "volatility_shift"
    assert item["symbol"] == "BTCUSDT"
    assert item["timeframe"] == "1h"
    assert item["is_authorisation"] is False
    assert result["is_authorisation"] is False
    assert "market_data" not in item["evidence_lineage"][0]


def test_market_evidence_enqueue_rejects_missing_or_caller_derived_fields(client):
    http, session = client
    intake = http.post("/research/market-data/intake",
                       json=_intake_payload())
    evidence_id = intake.json()["evidence"]["evidence_id"]
    missing_score = _market_candidate_payload()
    missing_score.pop("risk")
    responses = (
        http.post(
            f"/research/queue/from-market-evidence/{evidence_id}",
            json=missing_score),
        http.post(
            f"/research/queue/from-market-evidence/{evidence_id}",
            json=_market_candidate_payload(expected_value=True)),
        http.post(
            f"/research/queue/from-market-evidence/{evidence_id}",
            json=_market_candidate_payload(symbol="ETHUSDT")),
    )
    assert [response.status_code for response in responses] == [400, 400, 400]
    assert [response.json()["reason"] for response in responses] == [
        "invalid_problem", "invalid_problem", "invalid_problem"]
    assert session.query(ResearchQueueItemRecord).count() == 0


def test_market_evidence_enqueue_requires_existing_evidence_with_bars(client):
    http, session = client
    non_market = EvidencePlaneService().ingest(
        source_kind="news", external_id="story-1", headline="A news item",
        content_hash="news-story-1")
    unknown = http.post(
        "/research/queue/from-market-evidence/missing",
        json=_market_candidate_payload())
    not_market = http.post(
        f"/research/queue/from-market-evidence/{non_market['evidence_id']}",
        json=_market_candidate_payload())
    assert unknown.status_code == 404
    assert unknown.json()["reason"] == "unknown_evidence"
    assert not_market.status_code == 400
    assert not_market.json()["reason"] == "market_context_unavailable"
    assert session.query(ResearchQueueItemRecord).count() == 0


def test_market_evidence_enqueue_refuses_timeframes_not_supported_by_queue(client):
    http, session = client
    intake = http.post("/research/market-data/intake",
                       json=_intake_payload(timeframe="2h"))
    assert intake.status_code == 200
    evidence_id = intake.json()["evidence"]["evidence_id"]
    response = http.post(
        f"/research/queue/from-market-evidence/{evidence_id}",
        json=_market_candidate_payload())
    assert response.status_code == 400
    assert response.json()["reason"] == "unsupported_queue_timeframe"
    assert session.query(ResearchQueueItemRecord).count() == 0


def test_market_data_intake_rejects_unregistered_and_mislabeled_data(client):
    http, _ = client
    unknown_source = http.post(
        "/research/market-data/intake",
        json=_intake_payload(source_id="not-registered"))
    unknown_symbol = http.post(
        "/research/market-data/intake",
        json=_intake_payload(symbol="ETHUSDT"))
    mismatch = http.post(
        "/research/market-data/intake",
        json=_intake_payload(market_type="fx"))
    invalid_bars = http.post(
        "/research/market-data/intake",
        json=_intake_payload(bars=_bars(low=110)))
    generic_bar_payload = http.post("/evidence/intake", json={
        "source_kind": "market", "payload_hash": "d" * 64,
        "market_data": {"bars": _bars()},
    })
    assert unknown_source.status_code == 404
    assert unknown_source.json()["reason"] == "unknown_source"
    assert unknown_symbol.status_code == 400
    assert unknown_symbol.json()["reason"] == "unregistered_market"
    assert mismatch.status_code == 400
    assert mismatch.json()["reason"] == "market_type_mismatch"
    assert invalid_bars.status_code == 400
    assert invalid_bars.json()["reason"] == "invalid_market_data"
    assert generic_bar_payload.status_code == 400
    assert generic_bar_payload.json()["reason"] == "invalid_intake"


def test_market_data_intake_rejects_retired_sources(client):
    http, session = client
    SourceRegistryRepository(session).set_status(SOURCE_ID, "retired")
    response = http.post("/research/market-data/intake",
                         json=_intake_payload())
    assert response.status_code == 409
    assert response.json()["reason"] == "source_inactive"


def test_market_data_capture_reads_cached_plane_without_pulling(client, monkeypatch):
    http, _ = client
    reads = []

    def cached_read(symbol, timeframe, count=300, *, allow_pull=True,
                    max_age_seconds=None, account_scope=""):
        reads.append((symbol, timeframe, count, allow_pull))
        return MarketRead(
            symbol="BTCUSDT", timeframe="H1",
            candles=[Candle(
                symbol="BTCUSDT", timeframe="H1", time=1_700_000_000,
                open=100, high=105, low=99, close=104, volume=12.5,
                tick_volume=30)],
            source="cex:okx", version=7,
            read_at=1_700_000_100 + len(reads),
            freshness="fresh")

    monkeypatch.setattr("core.market_plane.market_plane.read", cached_read)
    payload = {"source_id": SOURCE_ID, "symbol": "BTCUSDT",
               "timeframe": "1h"}
    first = http.post("/research/market-data/capture", json=payload)
    second = http.post("/research/market-data/capture", json=payload)
    assert first.status_code == second.status_code == 200
    assert reads == [
        ("BTCUSDT", "1h", 500, False),
        ("BTCUSDT", "1h", 500, False),
    ]
    evidence = first.json()["evidence"]
    assert evidence["market_data"]["market_plane"] == {
        "source": "cex:okx", "version": 7,
        "read_at": 1_700_000_101, "freshness": "fresh",
    }
    assert evidence["market_data"]["bars"][0]["tick_volume"] == 30
    assert first.json()["is_new"] is True
    assert second.json()["is_new"] is False


def test_market_data_capture_refuses_missing_cached_bars(client, monkeypatch):
    http, session = client
    monkeypatch.setattr(
        "core.market_plane.market_plane.read",
        lambda *args, **kwargs: MarketRead(
            symbol="BTCUSDT", timeframe="H1", source="cex:okx"))
    response = http.post("/research/market-data/capture", json={
        "source_id": SOURCE_ID, "symbol": "BTCUSDT", "timeframe": "1h"})
    assert response.status_code == 409
    assert response.json()["reason"] == "market_data_unavailable"
    assert session.query(EvidenceRecord).count() == 0


def test_market_data_intake_requires_principal(client, monkeypatch):
    http, _ = client
    monkeypatch.setattr("operations.api.identity.principal_user_id",
                        lambda: None)
    response = http.post("/research/market-data/intake",
                         json=_intake_payload())
    assert response.status_code == 409
    assert response.json()["reason"] == "no_principal"


def test_repository_limits_market_payloads_and_market_only(client):
    _, session = client
    repository = EvidenceRepository(session)
    with pytest.raises(ValueError, match="only valid for market"):
        repository.ingest(
            source_kind="news", content_hash="a" * 64, market_data={"x": 1})
    with pytest.raises(ValueError, match="262144-byte"):
        repository.ingest(
            source_kind="market", content_hash="b" * 64,
            market_data={"x": "x" * 262_145})
