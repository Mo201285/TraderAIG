import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from operations.site_phases345 import (
    ChartLayer,
    ReportItem,
    ReportRegistry,
    chart_honesty_payload,
    launch_status_payload,
    validate_payload,
)


def _registry():
    registry = ReportRegistry()
    assert registry.register(ReportItem(
        "daily-1", "daily", "تقرير يومي", visibility="public",
        source="daily_report", as_of="2027-01-01T21:00:00+00:00"))[0] == 201
    assert registry.register(ReportItem(
        "weekly-1", "weekly", "تقرير أسبوعي", visibility="registered",
        source="weekly_report"))[0] == 201
    assert registry.register(ReportItem(
        "ops-1", "daily", "تقرير مشغّل", visibility="operator",
        source="operator"))[0] == 201
    return registry


def test_report_layers_never_leak_downward():
    registry = _registry()
    _, public = registry.list_for("public")
    _, registered = registry.list_for("registered")
    _, operator = registry.list_for("operator")
    assert [r["report_id"] for r in public["reports"]] == ["daily-1"]
    assert [r["report_id"] for r in registered["reports"]] == [
        "daily-1", "weekly-1"]
    assert len(operator["reports"]) == 3
    assert registry.list_for("admin")[0] == 404


def test_empty_registry_unavailable_not_invented():
    _, payload = ReportRegistry().list_for("public")
    assert payload["reports"] == [] and payload["count"] == 0
    assert payload["freshness"] == "unavailable"
    assert payload["unavailable_reason"] == "no_published_reports"


def test_correction_must_name_original_and_stale_visible():
    registry = ReportRegistry()
    assert registry.register(ReportItem(
        "fix-1", "daily", "تصحيح", status="corrected"))[0] == 422
    assert registry.register(ReportItem(
        "fix-1", "daily", "تصحيح", status="corrected",
        correction_of="daily-1"))[0] == 201
    assert registry.register(ReportItem(
        "old-1", "weekly", "قديم", status="stale"))[0] == 201
    _, payload = registry.list_for("public")
    by_id = {r["report_id"]: r for r in payload["reports"]}
    assert by_id["fix-1"]["correction_of"] == "daily-1"
    assert by_id["old-1"]["status"] == "stale"
    assert by_id["old-1"]["as_of"] is None  # غير متاح, not fabricated


def test_forbidden_keys_fail_closed_at_any_depth():
    assert validate_payload({"a": [{"login": "1556265"}]}) == "login"
    assert validate_payload({"price": 1}) == "price"
    assert validate_payload({"reports": []}) is None
    registry = _registry()
    _, payload = registry.list_for("operator")
    assert validate_payload(payload) is None
    assert "1556265" not in str(payload)


def test_chart_honesty_missing_unavailable_never_zero():
    payload = chart_honesty_payload()
    assert payload["layers"] == [] and payload["freshness"] == "unavailable"
    layer = ChartLayer("poi", "نقطة اهتمام")
    view = layer.public_view()
    assert view["age_seconds"] is None and view["as_of"] is None
    assert view["freshness"] == "unavailable"
    assert view["truth_claim"] is False and view["enabled"] is False


def test_chart_layer_freshness_age_and_measured_need_gate():
    now = datetime(2027, 1, 1, 21, 0, tzinfo=UTC)
    fresh = ChartLayer(
        "liq", "سيولة", source="mirror",
        as_of=(now - timedelta(seconds=60)).isoformat(),
        stale_after_seconds=300, measured_need=True)
    stale = ChartLayer(
        "poi", "نقطة اهتمام", source="mirror",
        as_of=(now - timedelta(seconds=3600)).isoformat(),
        stale_after_seconds=300, measured_need=True)
    unneeded = ChartLayer(
        "extra", "طبقة زائدة", source="mirror",
        as_of=now.isoformat(), stale_after_seconds=300,
        measured_need=False)
    payload = chart_honesty_payload([fresh, stale, unneeded], now=now)
    by_id = {layer["layer_id"]: layer for layer in payload["layers"]}
    assert by_id["liq"]["freshness"] == "fresh"
    assert by_id["liq"]["age_seconds"] == 60
    assert by_id["liq"]["enabled"] is True
    assert by_id["poi"]["freshness"] == "stale"
    assert by_id["poi"]["enabled"] is False
    # No new layer before measured need, even when fresh.
    assert by_id["extra"]["enabled"] is False
    assert payload["clean_by_default"] is True
    assert validate_payload(payload) is None


def test_launch_status_honest_no_prices_no_activation_no_grants():
    payload = launch_status_payload()
    assert payload["status_ar"] == "قيد الإطلاق"
    assert payload["production_strategies"] == 0
    assert payload["survivors"] == 0
    assert payload["holdout_opened"] is False
    assert payload["entitlements_enabled"] is False
    assert payload["activation_available"] is False
    assert payload["clearance"] == []
    assert payload["live_consent"] == "not_granted"
    assert payload["promise"] is None
    assert validate_payload(payload) is None
    assert "price" not in str(payload).lower()


def test_routes_audience_and_non_get_404(monkeypatch):
    from fastapi.testclient import TestClient

    from governance import cognito_auth
    from operations import api as api_module

    monkeypatch.setattr(api_module, "_SITE_REPORT_REGISTRY", _registry())

    class _Identity:
        def __init__(self, operator=False):
            self.sub = "sub-1"
            self.operator_claim = operator

    def fake_verify(token):
        if token == "registered-token":
            return _Identity()
        if token == "operator-token":
            return _Identity(operator=True)
        raise cognito_auth.CognitoAuthError("bad")

    monkeypatch.setattr(cognito_auth, "verify_id_token", fake_verify)
    client = TestClient(api_module.app)

    public = client.get("/site/reports")
    assert public.status_code == 200
    assert public.headers["cache-control"] == "no-store"
    assert [r["report_id"] for r in public.json()["reports"]] == ["daily-1"]
    # Bad token and machine token fall to public layer only, never up.
    for headers in ({"X-Cognito-Id-Token": "garbage"},
                    {"X-Service-Token": "machine"}):
        payload = client.get("/site/reports", headers=headers).json()
        assert payload["audience"] == "public"
        assert len(payload["reports"]) == 1
    registered = client.get("/site/reports", headers={
        "X-Cognito-Id-Token": "registered-token"}).json()
    assert registered["audience"] == "registered"
    assert len(registered["reports"]) == 2
    operator = client.get("/site/reports", headers={
        "X-Cognito-Id-Token": "operator-token"}).json()
    assert operator["audience"] == "operator"
    assert len(operator["reports"]) == 3

    chart = client.get("/site/chart-honesty")
    assert chart.status_code == 200
    assert chart.json()["freshness"] == "unavailable"
    launch = client.get("/site/launch-status")
    assert launch.status_code == 200
    assert launch.json()["production_strategies"] == 0
    assert launch.json()["activation_available"] is False

    for path in ("/site/reports", "/site/chart-honesty",
                 "/site/launch-status"):
        assert client.post(path, json={}).status_code == 404
        assert client.delete(path).status_code == 404
