from pathlib import Path
import sys
from http.client import IncompleteRead
from urllib.error import HTTPError, URLError

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.api import app  # noqa: E402
from providers import fortraders_catalog, fortraders_reference as reference  # noqa: E402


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


@pytest.fixture
def client():
    return TestClient(app)


def test_public_reference_is_read_only_sourced_and_not_imported(
        client, monkeypatch):
    response = _Response(
        b"<html><script>hidden secret</script><h1>Tournaments</h1>"
        b"<p>Generic max drawdown guidance.</p></html>")
    requested = {}

    def open_public_url(request, timeout):
        requested["url"] = request.full_url
        requested["timeout"] = timeout
        return response

    monkeypatch.setattr(reference, "_open_public_url", open_public_url)
    result = client.get("/challenge/providers/fortraders/public-reference")

    assert result.status_code == 200
    body = result.json()
    assert body["source_url"] == reference.SOURCE_URL
    assert body["reference_scope"] == "generic_public_tournament_guidance"
    assert body["is_authorisation"] is False
    assert body["policy_imported"] is False
    assert "Tournaments Generic max drawdown guidance." == body["content"]
    assert "hidden secret" not in body["content"]
    assert requested == {"url": reference.SOURCE_URL, "timeout": 8}
    assert response.read_limit == reference._MAX_RESPONSE_BYTES + 1
    assert body["fetched_at"]
    assert set(app.openapi()["paths"][
        "/challenge/providers/fortraders/public-reference"]) == {"get"}


def test_account_catalog_exposes_all_groups_and_marks_non_mt5_options_unselectable(
        client):
    response = client.get(
        "/challenge/providers/fortraders/account-catalog")

    assert response.status_code == 200
    body = response.json()
    assert body["reference_scope"] == "curated_public_product_catalog"
    assert body["reviewed_at"]
    assert body["is_authorisation"] is False
    assert body["trade_authority"] == "risk/governor.py"
    products = {item["id"]: item for item in body["account_types"]}
    groups = {item["group"] for item in products.values()}
    assert {"Forex", "Tournaments", "24/7 Trading", "Crypto",
            "Futures", "Legacy accounts"} <= groups
    assert products["tournament_free_entry"]["selection_enabled"] is True
    assert products["tournament_paid_entry"]["selection_enabled"] is True
    assert products["tournament_free_entry"]["program_type"] == "tournament"
    assert products["forex_fast_1_step"]["program_type"] == "challenge"
    assert products["forex_instant"]["program_type"] == "funded"
    assert products["futures_fast_1_step"]["selection_enabled"] is False
    assert products["crypto_fast"]["selection_enabled"] is False
    assert all(item["source_url"].startswith("https://")
               for item in products.values())
    assert set(app.openapi()["paths"][
        "/challenge/providers/fortraders/account-catalog"]) == {"get"}


@pytest.mark.parametrize(
    "company",
    ["For Traders", "ForTraders", "FT Trading", "FT Trading Ltd."],
)
def test_provider_identity_recognizes_fortraders_terminal_company_aliases(company):
    assert fortraders_catalog.is_fortraders_provider(company)


def test_incomplete_public_reference_is_an_explicit_service_error(
        client, monkeypatch):
    monkeypatch.setattr(
        reference,
        "_open_public_url",
        lambda *_args, **_kwargs: _IncompleteResponse(),
    )

    response = client.get("/challenge/providers/fortraders/public-reference")

    assert response.status_code == 503
    assert response.json()["reason"] == "public_reference_unavailable"
    assert response.json()["policy_imported"] is False


def test_unavailable_upstream_is_an_explicit_service_error(client, monkeypatch):
    def fail(_request, *, timeout):
        raise URLError("offline")

    monkeypatch.setattr(reference, "_open_public_url", fail)
    response = client.get("/challenge/providers/fortraders/public-reference")

    assert response.status_code == 503
    assert response.json()["reason"] == "public_reference_unavailable"
    assert response.json()["is_authorisation"] is False
    assert response.json()["policy_imported"] is False


def test_oversized_reference_is_rejected(client, monkeypatch):
    response = _Response(b"x" * (reference._MAX_RESPONSE_BYTES + 1))
    monkeypatch.setattr(
        reference, "_open_public_url", lambda *_args, **_kwargs: response)

    result = client.get("/challenge/providers/fortraders/public-reference")

    assert result.status_code == 503
    assert result.json()["reason"] == "public_reference_unavailable"


def test_unexpected_upstream_page_is_not_presented_as_the_guide(
        client, monkeypatch):
    response = _Response(b"<html><p>Temporary access notice.</p></html>")
    monkeypatch.setattr(
        reference, "_open_public_url", lambda *_args, **_kwargs: response)

    result = client.get("/challenge/providers/fortraders/public-reference")

    assert result.status_code == 503
    assert result.json()["reason"] == "public_reference_unavailable"


def test_redirects_cannot_leave_the_trusted_https_host():
    handler = reference._TrustedHostRedirectHandler()

    with pytest.raises(HTTPError, match="redirect outside trusted ForTraders host"):
        handler.redirect_request(
            None, None, 302, "Found", {}, "https://example.com/redirect")
