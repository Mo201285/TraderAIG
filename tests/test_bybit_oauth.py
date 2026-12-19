"""Bybit AI-subaccount OAuth PKCE: fake provider/values only."""
import hashlib
import sys
import urllib.parse
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from operations import bybit_live_enrolment as live  # noqa: E402
from operations import bybit_oauth as oauth  # noqa: E402
from operations import bybit_testnet_enrolment as testnet  # noqa: E402

CALLBACK = oauth.OFFICIAL_REDIRECT_URI


class FakeVault:
    def __init__(self):
        self.entries = {}

    def is_persistable(self):
        return True

    def exists(self, slot):
        return slot in self.entries

    def read(self, slot):
        return self.entries.get(slot)

    def set(self, slot, value):
        self.entries[slot] = value
        return True

    def delete(self, slot):
        return self.entries.pop(slot, None) is not None


def _start(vault):
    result = oauth.start(vault, CALLBACK, now=100.0)
    query = urllib.parse.parse_qs(
        urllib.parse.urlparse(result["authorization_url"]).query)
    return result, {k: v[0] for k, v in query.items()}


def _transport(calls):
    def call(method, url, headers, data):
        calls.append((method, url, headers, data))
        if url == oauth.TOKEN_URL:
            form = urllib.parse.parse_qs(data.decode())
            assert form["client_id"] == ["ai-agent"]
            assert form["grant_type"] == ["authorization_code"]
            assert form["redirect_uri"] == [CALLBACK]
            assert form["code_verifier"][0]
            return {"data": {"access_token": "fake-access-token",
                             "refresh_token": "fake-refresh-token"}}
        assert headers["Authorization"] == "Bearer fake-access-token"
        return {"data": {"list": [
            {"sub_account_id": "111", "account_name": "AI One",
             "api_key": "fake-ai-key-0001",
             "api_secret": "fake-ai-secret-0001"},
            {"sub_account_id": "222", "account_name": "AI Two",
             "api_key": "fake-ai-key-0002",
             "api_secret": "fake-ai-secret-0002"},
        ]}}
    return call


def test_start_is_pkce_s256_and_stores_only_state_hash():
    vault = FakeVault()
    result, query = _start(vault)
    assert query["client_id"] == "ai-agent"
    assert query["scope"] == "ai-account"
    assert query["response_type"] == "code"
    assert query["redirect_uri"] == CALLBACK
    assert query["code_challenge_method"] == "S256"
    flow = vault.entries[oauth.FLOW_SLOT]
    assert query["state"] not in flow
    verifier = oauth._load(vault, oauth.FLOW_SLOT)["code_verifier"]
    challenge = oauth._b64(hashlib.sha256(verifier.encode()).digest())
    assert query["code_challenge"] == challenge
    assert result["execution_locked"] is True
    assert verifier not in str(result)


def test_callback_selects_only_chosen_subaccount_and_erases_candidates():
    vault = FakeVault()
    _result, query = _start(vault)
    calls = []
    status = oauth.callback(
        vault, "fake-code", query["state"],
        transport=_transport(calls), now=110.0)
    assert status["awaiting_selection"] is True
    assert [c["name"] for c in status["candidates"]] == ["AI One", "AI Two"]
    assert "fake-ai-secret" not in str(status)
    assert "fake-access-token" not in str(vault.entries)
    assert oauth.FLOW_SLOT not in vault.entries

    chosen = status["candidates"][1]["selection_id"]
    with pytest.raises(oauth.EnrolmentError) as caught:
        oauth.select(vault, chosen, now=120.0)
    assert caught.value.code == "bybit_live_acknowledgement_required"

    result = oauth.select(
        vault, chosen, acknowledgement=True, now=120.0)
    assert result["pending_device_transfer"] is True
    assert result["selected_name"] == "AI Two"
    assert result["execution_locked"] is True
    assert vault.entries[live.KEY_SLOT] == "fake-ai-key-0002"
    assert testnet.KEY_SLOT not in vault.entries
    assert oauth.CANDIDATES_SLOT not in vault.entries
    assert "fake-ai-secret-0001" not in str(vault.entries)


def test_cloud_access_token_used_once_and_never_stored():
    vault = FakeVault()
    _start(vault)
    calls = []
    status = oauth.submit_access_token(
        vault, "fake-access-token",
        transport=_transport(calls), now=110.0)
    assert status["awaiting_selection"] is True
    assert [c[1] for c in calls] == [oauth.AI_ACCOUNTS_URL]
    assert "fake-access-token" not in str(vault.entries)
    assert "fake-access-token" not in str(status)
    assert oauth.FLOW_SLOT not in vault.entries


def test_cloud_access_token_malformed_refused_without_call():
    vault = FakeVault()
    with pytest.raises(oauth.EnrolmentError) as caught:
        oauth.submit_access_token(
            vault, "short token", transport=_transport([]), now=110.0)
    assert caught.value.code == "bybit_oauth_access_token_invalid"
    assert vault.entries == {}


def test_callback_state_mismatch_and_replay_refused():
    vault = FakeVault()
    _result, query = _start(vault)
    with pytest.raises(oauth.EnrolmentError) as caught:
        oauth.callback(
            vault, "fake-code", "wrong-state",
            transport=_transport([]), now=110.0)
    assert caught.value.code == "bybit_oauth_state_mismatch"

    oauth.callback(
        vault, "fake-code", query["state"],
        transport=_transport([]), now=110.0)
    with pytest.raises(oauth.EnrolmentError) as replay:
        oauth.callback(
            vault, "fake-code", query["state"],
            transport=_transport([]), now=111.0)
    assert replay.value.code == "bybit_oauth_flow_missing"


def test_expired_flow_and_selection_refused():
    vault = FakeVault()
    _result, query = _start(vault)
    with pytest.raises(oauth.EnrolmentError) as caught:
        oauth.callback(
            vault, "fake-code", query["state"],
            transport=_transport([]), now=701.0)
    assert caught.value.code == "bybit_oauth_flow_expired"
    assert vault.entries == {}


@pytest.fixture()
def client(monkeypatch):
    from fastapi.testclient import TestClient

    import core.secrets_vault as vault_mod
    from operations.api import app

    fake = FakeVault()
    monkeypatch.setattr(vault_mod, "vault", fake)
    monkeypatch.setenv("TRADERAIG_AUTH", "0")
    monkeypatch.setenv(
        "TRADERAIG_PUBLIC_API_URL", "https://api.example.test")
    test_client = TestClient(app)
    test_client.fake_vault = fake
    return test_client


def _as_operator(monkeypatch, allowed=True):
    import accounts.isolation as isolation
    import operations.api as api_mod

    monkeypatch.setattr(api_mod, "current_caller", lambda: "operator-1")
    monkeypatch.setattr(
        isolation, "is_operator", lambda caller, service=None: allowed)


def test_oauth_routes_operator_start_and_no_manual_live_submit(
        client, monkeypatch):
    _as_operator(monkeypatch, allowed=False)
    assert client.post(
        "/operator/bybit-live/oauth/start", json={}).status_code == 403

    _as_operator(monkeypatch, allowed=True)
    started = client.post("/operator/bybit-live/oauth/start", json={})
    assert started.status_code == 200, started.text
    assert "code_challenge_method=S256" in started.json()[
        "authorization_url"]
    assert "code_verifier" not in started.text
    assert "redirect_uri=http%3A%2F%2F127.0.0.1%3A9876%2Fcallback" in (
        started.json()["authorization_url"])
    assert client.post(
        "/operator/bybit-live/oauth/token",
        json={"access_token": "short"}).status_code == 400

    # Manual live-key submission was pivoted away entirely.
    manual = client.post("/operator/bybit-live/credentials", json={
        "api_key": "fake", "api_secret": "fake",
        "acknowledgement": True})
    assert manual.status_code == 404

    cancelled = client.post("/operator/bybit-live/oauth/cancel", json={})
    assert cancelled.status_code == 200
    assert client.fake_vault.entries == {}
