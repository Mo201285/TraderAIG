from pathlib import Path
import sys
import time

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.api import app  # noqa: E402
from research.equities.daily_validation import (  # noqa: E402
    validate_okx_daily_window,
)
from research.equities.market_data import normalize_equity_bars  # noqa: E402
from research.equities.okx import OkxMarketDataError  # noqa: E402

PRINCIPAL = "okx-equity-route-principal"
MARKET_ID = "XAAPL-USDT"
DAILY_BAR = 1_699_920_000


@pytest.fixture()
def client(monkeypatch):
    """A real ACTIVE institutional principal for the daily-capture mutation."""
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

    user = User(user_id=PRINCIPAL, email=f"{PRINCIPAL}@x.co",
                display_name="OKX route operator",
                plan=SubscriptionPlan.INSTITUTIONAL,
                subscription_status=SubscriptionStatus.ACTIVE)
    user.grant_plan_entitlements()
    idents._users[PRINCIPAL] = user
    idents._subscriptions[PRINCIPAL] = Subscription(
        subscription_id=f"test-sub-{PRINCIPAL}", user_id=PRINCIPAL,
        plan=SubscriptionPlan.INSTITUTIONAL, status=SubscriptionStatus.ACTIVE,
        started_at=time.time(), expires_at=time.time() + 3600)

    monkeypatch.setattr(
        "operations.api.identity.principal_user_id", lambda: PRINCIPAL)
    yield TestClient(app)
    idents._users, idents._subscriptions, idents._audit = saved


def _act_as_free_principal(monkeypatch):
    """Downgrade the sole operator to FREE so `_guard` must refuse.

    A second identity would flip the deployment into multi-tenant mode and turn
    session enforcement back on, producing a 401 before the entitlement gate.
    """
    import governance.identity as gov
    from governance.identity import SubscriptionPlan, SubscriptionStatus

    user = gov.identity._users[PRINCIPAL]
    user.plan = SubscriptionPlan.FREE
    user.subscription_status = SubscriptionStatus.ACTIVE
    user.grant_plan_entitlements()
    gov.identity._subscriptions[PRINCIPAL].plan = SubscriptionPlan.FREE
    monkeypatch.setattr("operations.api._acting_actor", lambda: PRINCIPAL)
    return PRINCIPAL


class FakeOKX:
    def list_instruments(self):
        return [{
            "market_id": MARKET_ID,
            "symbol": "AAPL",
            "quote_currency": "USDT",
            "state": "live",
            "tick_size": "0.01",
            "lot_size": "0.001",
            "listed_at": "1700000000000",
        }]

    def fetch_window(self, market_id, timeframe="D1", limit=100):
        if market_id != MARKET_ID:
            raise ValueError("market_id is not a live OKX X-stock spot instrument")
        return normalize_equity_bars(
            source_id="okx-xstocks-public",
            provider="OKX public market API",
            source_uri=(
                "https://www.okx.com/api/v5/market/candles"
                f"?instId={MARKET_ID}&bar=1Dutc&limit={limit}"),
            instrument_type="tokenized_equity",
            symbol="AAPL",
            exchange="OKX",
            currency="USDT",
            timeframe=timeframe,
            session_timezone="UTC",
            price_adjustment="unknown",
            fetched_at=DAILY_BAR + 86_500,
            bars=[{
                "time": DAILY_BAR,
                "open": 100,
                "high": 102,
                "low": 99,
                "close": 101,
                "volume": 12,
            }],
        )


def test_routes_require_an_acting_principal(monkeypatch):
    monkeypatch.setattr("operations.api.identity.principal_user_id", lambda: None)
    client = TestClient(app)

    response = client.get("/research/equities/okx/instruments")
    capture = client.post(
        "/research/equities/okx/daily-capture",
        params={"inst_id": MARKET_ID},
    )

    assert response.status_code == 409
    assert response.json()["reason"] == "no_principal"
    assert capture.status_code == 409
    assert capture.json()["reason"] == "no_principal"


def test_daily_capture_requires_the_risk_capability(client, monkeypatch):
    """Capturing OKX evidence writes durably; a free principal cannot do it."""
    _act_as_free_principal(monkeypatch)

    class NeverFetch:
        def fetch_window(self, *args, **kwargs):
            raise AssertionError("a free principal must never call OKX")

    monkeypatch.setattr(
        "operations.api._okx_equity_market_data", lambda: NeverFetch())
    response = client.post(
        "/research/equities/okx/daily-capture",
        params={"inst_id": MARKET_ID, "limit": 60})
    assert response.status_code == 403, response.text
    assert "entitlement 'can_manage_risk' required" in response.json()["detail"]


def test_instruments_and_candles_are_read_only(client, monkeypatch):
    monkeypatch.setattr(
        "operations.api._okx_equity_market_data", lambda: FakeOKX())

    instruments = client.get("/research/equities/okx/instruments")
    candles = client.get(
        "/research/equities/okx/candles",
        params={"inst_id": MARKET_ID, "timeframe": "D1", "limit": 60},
    )

    assert instruments.status_code == 200
    assert instruments.json()["instruments"][0]["market_id"] == MARKET_ID
    assert instruments.json()["read_only"] is True
    assert instruments.json()["is_authorisation"] is False
    assert candles.status_code == 200
    body = candles.json()
    assert body["market_id"] == MARKET_ID
    assert body["window"]["bars"][0]["volume"] == 12
    assert body["window"]["currency"] == "USDT"
    assert body["read_only"] is True
    assert body["is_authorisation"] is False


def test_daily_validation_route_returns_reproducible_nonproduction_report(
    client, monkeypatch
):
    monkeypatch.setattr(
        "operations.api._okx_equity_market_data", lambda: FakeOKX())

    response = client.get(
        "/research/equities/okx/daily-validation",
        params={"inst_id": MARKET_ID, "limit": 60},
    )

    assert response.status_code == 200
    body = response.json()
    validation = body["validation"]
    assert body["window"]["timeframe"] == "D1"
    assert validation["status"] == "structurally_valid"
    assert validation["scope"] == "daily_bar_structure_and_provenance_only"
    assert validation["session_timezone"] == "UTC"
    assert validation["session_calendar_verified"] is False
    assert validation["strategy_performance_validated"] is False
    assert validation["production_asset_eligibility"] == {
        "eligible": False,
        "reason": "tokenized_equity_research_only",
    }
    assert len(validation["content_hash"]) == 64
    assert body["read_only"] is True
    assert body["is_authorisation"] is False


def test_daily_validation_route_fails_closed_for_invalid_provider_bars(
    client, monkeypatch
):
    class InvalidDailyBars(FakeOKX):
        def fetch_window(self, market_id, timeframe="D1", limit=100):
            window = super().fetch_window(market_id, timeframe, limit)
            return normalize_equity_bars(
                source_id=window.source_id,
                provider=window.provider,
                source_uri=window.source_uri,
                instrument_type=window.instrument_type,
                symbol=window.symbol,
                exchange=window.exchange,
                currency=window.currency,
                timeframe=window.timeframe,
                session_timezone=window.session_timezone,
                price_adjustment=window.price_adjustment,
                fetched_at=window.fetched_at,
                bars=[{
                    "time": DAILY_BAR + 1,
                    "open": 100,
                    "high": 102,
                    "low": 99,
                    "close": 101,
                    "volume": 12,
                }],
            )

    monkeypatch.setattr(
        "operations.api._okx_equity_market_data",
        lambda: InvalidDailyBars(),
    )

    response = client.get(
        "/research/equities/okx/daily-validation",
        params={"inst_id": MARKET_ID, "limit": 60},
    )

    assert response.status_code == 502
    assert response.json()["reason"] == "provider_data_invalid"
    assert "detail" in response.json()


def test_daily_capture_persists_only_registered_validated_evidence(
    client, monkeypatch
):
    source = {
        "source_id": "okx-xstocks-public",
        "source_type": "tokenized_equity",
        "kind": "market",
        "status": "active",
        "markets": [MARKET_ID],
        "partner_id": "",
    }

    class FakeSources:
        def get(self, source_id):
            assert source_id == "okx-xstocks-public"
            return source

    captured = {}

    def fake_ingest(self, **kwargs):
        captured.update(kwargs)
        return {
            "evidence_id": "evidence-1",
            "content_hash": kwargs["content_hash"],
            "market_data": kwargs["market_data"],
            "is_new": True,
            "is_authorisation": False,
        }

    monkeypatch.setattr(
        "operations.api._research_sources_service", lambda: FakeSources())
    monkeypatch.setattr(
        "operations.api._okx_equity_market_data", lambda: FakeOKX())
    monkeypatch.setattr(
        "research.evidence_plane.EvidencePlaneService.ingest", fake_ingest)

    response = client.post(
        "/research/equities/okx/daily-capture",
        params={"inst_id": MARKET_ID, "limit": 60},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["action"] == "captured"
    assert body["is_new"] is True
    assert body["evidence"]["evidence_id"] == "evidence-1"
    assert body["is_authorisation"] is False
    assert "is_authorisation" not in captured["payload"]
    assert captured["source_kind"] == "market"
    assert captured["topic"] == "tokenized_equity_daily_window"
    assert captured["markets"] == [MARKET_ID]
    assert captured["timeframes"] == ["D1"]
    assert captured["content_hash"] == body["validation"]["content_hash"]
    assert captured["market_data"]["window"]["instrument_type"] == (
        "tokenized_equity")
    assert captured["market_data"]["validation"]["strategy_performance_validated"] is False


def test_daily_equity_evidence_analysis_revalidates_and_returns_descriptives(
    client, monkeypatch
):
    window = FakeOKX().fetch_window(MARKET_ID)
    validation = validate_okx_daily_window(MARKET_ID, window)
    evidence = {
        "source_kind": "market",
        "content_hash": validation["content_hash"],
        "market_data": {
            "market_id": MARKET_ID,
            "validation": validation,
            "window": window.as_dict(),
        },
    }
    monkeypatch.setattr(
        "research.evidence_plane.EvidencePlaneService.get",
        lambda _service, _evidence_id: evidence,
    )

    response = client.get("/research/market-data/evidence-daily/analysis")

    assert response.status_code == 200
    body = response.json()
    summary = body["analysis"]
    assert body["read_only"] is True
    assert body["is_authorisation"] is False
    assert summary["evidence_id"] == "evidence-daily"
    assert summary["method"] == "okx_daily_window_descriptives_v1"
    assert summary["symbol"] == "AAPL"
    assert summary["timeframe"] == "D1"
    assert summary["bar_count"] == 1
    assert summary["window_hash"] == validation["content_hash"]
    assert summary["metrics"]["mean_intrabar_range_fraction"] == pytest.approx(
        0.03)
    assert summary["metrics"]["sample_std_close_change_fraction"] is None
    assert "bars" not in summary

    evidence["content_hash"] = "mismatched-hash"
    rejected = client.get("/research/market-data/evidence-daily/analysis")
    assert rejected.status_code == 409
    assert rejected.json()["reason"] == "market_data_invalid"


def test_daily_capture_requires_active_registered_market_coverage(
    client, monkeypatch
):
    class FakeSources:
        def get(self, source_id):
            return {
                "source_type": "tokenized_equity",
                "kind": "market",
                "status": "active",
                "markets": ["XMSFT-USDT"],
            }

    class UnexpectedOKX:
        def fetch_window(self, *args, **kwargs):
            raise AssertionError("provider must not be called")

    monkeypatch.setattr(
        "operations.api._research_sources_service", lambda: FakeSources())
    monkeypatch.setattr(
        "operations.api._okx_equity_market_data", lambda: UnexpectedOKX())

    response = client.post(
        "/research/equities/okx/daily-capture",
        params={"inst_id": MARKET_ID},
    )

    assert response.status_code == 400
    assert response.json()["reason"] == "unregistered_market"


def test_invalid_market_request_is_400(client, monkeypatch):
    monkeypatch.setattr(
        "operations.api._okx_equity_market_data", lambda: FakeOKX())

    response = client.get(
        "/research/equities/okx/candles",
        params={"inst_id": "AAPL-USDT"},
    )

    assert response.status_code == 400
    assert response.json()["reason"] == "invalid_market_request"


def test_provider_failure_is_502_not_an_empty_success(client, monkeypatch):
    class FailedOKX:
        def list_instruments(self):
            raise OkxMarketDataError("upstream unavailable")

    monkeypatch.setattr(
        "operations.api._okx_equity_market_data", lambda: FailedOKX())

    response = client.get("/research/equities/okx/instruments")

    assert response.status_code == 502
    assert response.json()["reason"] == "provider_unavailable"
