"""The5ers Phase A (read-only mirror) over the real app.

The layer under test is the one the domain tests cannot see: routes that
fetch a public page and serialise *something*. The failures guarded here
are:

- a public reference that reads like an authorisation or a policy import;
- a redirect that leaves the trusted https host;
- a rounds feed that invents a round, hides a failed fetch, or reports a
  stale payload as fresh;
- any provider module that imports the policy registry (Phase A is
  read-only: nothing it touches may reach the registry).
"""

from datetime import datetime, timezone
from pathlib import Path
import sys
from http.client import IncompleteRead
from urllib.error import HTTPError, URLError

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.api import app  # noqa: E402
from providers import the5ers_reference as reference  # noqa: E402
from providers import the5ers_rounds as rounds  # noqa: E402
from providers.the5ers import The5ersProviderAdapter  # noqa: E402


class _Response:
    def __init__(self, body: bytes):
        self.body = body
        self.read_limit = 0

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, limit: int) -> bytes:
        self.read_limit = limit
        return self.body


class _IncompleteResponse:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, _limit: int) -> bytes:
        raise IncompleteRead(b"<html>", 100)


_CONTESTS_HTML = (
    b"<html><body><h2>Latest competitions</h2>"
    b"<div>Top 100 | Contest 261202</div><p>100 winners every week!</p>"
    b"<p>Start 12/2/2026 Duration 6 days Participants 1,956/20,000 Prizes "
    b"10 primary winners + 1 secondary users win!</p><p>Sign up</p>"
    b"<div>Market Masters - CFD</div>"
    b"<p>Start 11/30/2026 Duration 7 days Participants 11,021/100,000 "
    b"Prizes 10 primary winners + 1 secondary users win!</p><p>Sign up</p>"
    b"<h2>FAQ</h2><p>Frequently Asked Questions</p>"
    b"</body></html>"
)


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture(autouse=True)
def _reset_rounds_cache():
    rounds.reset_rounds_cache()
    yield
    rounds.reset_rounds_cache()


@pytest.fixture
def fixed_now(monkeypatch):
    """Pin the rounds clock to 2026-11-27 21:00 UTC (round 261125 running)."""

    class _FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 27, 21, 0, tzinfo=timezone.utc)

    monkeypatch.setattr(rounds, "datetime", _FixedDatetime)


def _open_pinned(_request, timeout):
    return _Response(_CONTESTS_HTML)


def test_public_reference_is_read_only_sourced_and_not_imported(
        client, monkeypatch):
    response = _Response(
        b"<html><script>hidden secret</script><h1>Trading Competition</h1>"
        b"<p>Free entry to the weekly forex contest, with prizes for the "
        b"top 100.</p></html>")
    requested = {}

    def open_public_url(request, timeout):
        requested["url"] = request.full_url
        requested["timeout"] = timeout
        return response

    monkeypatch.setattr(reference, "_open_public_url", open_public_url)
    result = client.get("/challenge/providers/the5ers/public-reference")

    assert result.status_code == 200
    body = result.json()
    assert body["source_url"] == reference.SOURCE_URL
    assert body["reference_scope"] == "generic_public_contest_guidance"
    assert body["is_authorisation"] is False
    assert body["policy_imported"] is False
    assert ("Trading Competition Free entry to the weekly forex contest, "
            "with prizes for the top 100." == body["content"])
    assert "hidden secret" not in body["content"]
    assert requested == {"url": reference.SOURCE_URL, "timeout": 8}
    assert response.read_limit == reference._MAX_RESPONSE_BYTES + 1
    assert body["fetched_at"]
    assert set(app.openapi()["paths"][
        "/challenge/providers/the5ers/public-reference"]) == {"get"}


def test_unavailable_reference_upstream_is_an_explicit_service_error(
        client, monkeypatch):
    def fail(_request, *, timeout):
        raise URLError("offline")

    monkeypatch.setattr(reference, "_open_public_url", fail)
    response = client.get("/challenge/providers/the5ers/public-reference")

    assert response.status_code == 503
    assert response.json()["reason"] == "public_reference_unavailable"
    assert response.json()["is_authorisation"] is False
    assert response.json()["policy_imported"] is False


def test_account_catalog_exposes_contest_products(client):
    response = client.get("/challenge/providers/the5ers/account-catalog")

    assert response.status_code == 200
    body = response.json()
    assert body["reference_scope"] == "curated_public_product_catalog"
    assert body["reviewed_at"]
    assert body["is_authorisation"] is False
    assert body["trade_authority"] == "risk/governor.py"
    products = {item["id"]: item for item in body["account_types"]}
    groups = {item["group"] for item in products.values()}
    assert {"Weekly contests", "Special contests"} <= groups
    assert products["top100_weekly"]["selection_enabled"] is True
    assert products["top100_weekly"]["program_type"] == "tournament"
    assert products["market_masters_2026"]["selection_enabled"] is False
    assert products["torneo_fundsaction"]["selection_enabled"] is False
    assert all(item["source_url"].startswith("https://")
               for item in products.values())
    assert set(app.openapi()["paths"][
        "/challenge/providers/the5ers/account-catalog"]) == {"get"}


def test_adapter_descriptor_is_read_only():
    descriptor = The5ersProviderAdapter().descriptor()

    assert descriptor["provider_id"] == "the5ers"
    assert descriptor["supported_venues"] == ["mt5"]
    assert descriptor["supported_accounts"] == ["contest", "demo", "funded"]
    assert descriptor["policy_adapter"] == (
        "providers.the5ers:The5ersProviderAdapter")
    assert descriptor["is_authorisation"] is False
    assert descriptor["read_only"] is True
    assert descriptor["trade_authority"] == "risk/governor.py"


def test_rounds_feed_reports_current_and_next_round(
        client, monkeypatch, fixed_now):
    response = _Response(_CONTESTS_HTML)
    monkeypatch.setattr(rounds, "_open_public_url",
                        lambda *_args, **_kwargs: response)

    result = client.get("/challenge/providers/the5ers/rounds")

    assert result.status_code == 200
    body = result.json()
    assert body["ok"] is True
    assert body["stale"] is False
    assert body["source_url"] == rounds.SOURCE_URL
    assert body["fetched_at"] == "2026-11-27T21:00:00Z"
    assert body["last_successful_fetch_at"] == "2026-11-27T21:00:00Z"
    assert body["is_authorisation"] is False
    assert body["policy_imported"] is False
    assert response.read_limit == rounds._MAX_RESPONSE_BYTES + 1

    nxt = body["next"]
    assert nxt["round_id"] == "261202"
    assert nxt["status"] == "open"
    assert nxt["registrants"] == 1956
    assert nxt["capacity"] == 20000
    assert nxt["registration_open"] is True
    assert nxt["window"]["start_server"] == "2026-12-02T10:00:00+02:00"
    assert nxt["window"]["end_server"] == "2026-12-08T10:00:00+02:00"
    assert nxt["window"]["start_utc"] == "2026-12-02T08:00:00Z"
    assert nxt["window"]["end_utc"] == "2026-12-08T08:00:00Z"
    assert nxt["window"]["start_cairo"] == "2026-12-02T10:00:00+02:00"

    current = body["current"]
    assert current["round_id"] == "261125"
    assert current["status"] == "running"
    assert current["derived"] is True
    assert current["registrants"] is None
    assert current["capacity"] == 20000
    assert current["registration_open"] is False
    assert current["window"]["start_server"] == "2026-11-25T10:00:00+02:00"
    assert current["window"]["end_server"] == "2026-12-01T10:00:00+02:00"

    listed = {item["round_id"]: item for item in body["listed"]
              if item["round_id"]}
    assert listed["261202"]["registrants"] == 1956
    specials = [item for item in body["listed"]
                if item["round_id"] is None]
    assert specials[0]["name"] == "Market Masters - CFD"
    assert specials[0]["registrants"] == 11021
    assert set(app.openapi()["paths"][
        "/challenge/providers/the5ers/rounds"]) == {"get"}


def test_rounds_feed_serves_stale_payload_after_fetch_failure(
        client, monkeypatch, fixed_now):
    monkeypatch.setattr(rounds, "_open_public_url", _open_pinned)
    first = client.get("/challenge/providers/the5ers/rounds")
    assert first.status_code == 200
    assert first.json()["stale"] is False

    def fail(_request, *, timeout):
        raise URLError("offline")

    monkeypatch.setattr(rounds, "_open_public_url", fail)
    second = client.get("/challenge/providers/the5ers/rounds")

    assert second.status_code == 200
    body = second.json()
    assert body["stale"] is True
    assert body["last_successful_fetch_at"] == "2026-11-27T21:00:00Z"
    assert body["next"]["round_id"] == "261202"
    assert body["next"]["registrants"] == 1956
    assert body["last_error"]


def test_rounds_feed_without_cache_is_an_explicit_service_error(
        client, monkeypatch, fixed_now):
    def fail(_request, *, timeout):
        raise URLError("offline")

    monkeypatch.setattr(rounds, "_open_public_url", fail)
    response = client.get("/challenge/providers/the5ers/rounds")

    assert response.status_code == 503
    assert response.json()["reason"] == "rounds_unavailable"
    assert response.json()["is_authorisation"] is False
    assert response.json()["policy_imported"] is False


def test_redirects_cannot_leave_the_trusted_https_host():
    handler = reference._TrustedHostRedirectHandler()

    with pytest.raises(HTTPError, match="redirect outside trusted The5ers host"):
        handler.redirect_request(
            None, None, 302, "Found", {}, "https://example.com/redirect")


def test_provider_modules_never_import_the_policy_registry():
    root = Path(__file__).resolve().parents[2] / "providers"
    forbidden = (
        "challenge.policy",
        "challenge_policy_register",
        "ExternalProviderRepository",
        "from challenge",
        "import challenge",
    )
    for name in ("the5ers.py", "the5ers_reference.py", "the5ers_rounds.py",
                 "the5ers_catalog.py"):
        source = (root / name).read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in source, f"{name} reaches the registry: {token}"
