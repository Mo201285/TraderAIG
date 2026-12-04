"""Phase 1 bridge: staleness, device auth, snapshot build, client, poller.

Everything is mocked or in-memory: no live DB, no network, no tokens.
The in-memory test engine is shared across the process, so repository
tests use unique ids and assert account-scoped queries, never global
counts.
"""
import json
import sys
import urllib.error
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from accounts.live_authorization import LiveAuthorizationError  # noqa: E402
from operations.live_state import (  # noqa: E402
    LiveStateClient,
    LiveStateError,
    build_snapshot,
    device_token_valid,
    process_pending_grant_requests,
    snapshot_is_fresh,
    snapshot_state,
)
from persistence.db import bind_test_session  # noqa: E402
from persistence.repositories import (  # noqa: E402
    LiveGrantRequestRepository,
    LiveStateRepository,
)

NOW = 1_800_000_000.0


def _unique(prefix):
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


# -- staleness -------------------------------------------------------------

def test_snapshot_is_fresh_within_the_window():
    assert snapshot_is_fresh(NOW, now=NOW) is True
    assert snapshot_is_fresh(NOW - 299, now=NOW) is True


def test_snapshot_is_stale_past_the_window():
    assert snapshot_is_fresh(NOW - 301, now=NOW) is False
    assert snapshot_is_fresh(NOW - 3600, now=NOW) is False


def test_snapshot_is_fresh_never_trusts_a_future_or_missing_timestamp():
    assert snapshot_is_fresh(NOW + 60, now=NOW) is False
    assert snapshot_is_fresh(None, now=NOW) is False
    assert snapshot_is_fresh("not-a-time", now=NOW) is False


def test_snapshot_state_reports_missing_stale_and_fresh():
    assert snapshot_state(None, now=NOW) == "missing"
    assert snapshot_state({"received_at": NOW}, now=NOW) == "fresh"
    assert snapshot_state({"received_at": NOW - 301}, now=NOW) == "stale"
    assert snapshot_state({}, now=NOW) == "stale"


# -- device token ----------------------------------------------------------

def test_device_token_valid_accepts_bearer_and_bare_tokens():
    assert device_token_valid("Bearer secret-token",
                              expected="secret-token") is True
    assert device_token_valid("secret-token", expected="secret-token") is True


def test_device_token_valid_refuses_wrong_missing_and_unconfigured():
    assert device_token_valid("Bearer wrong", expected="secret-token") is False
    assert device_token_valid("", expected="secret-token") is False
    assert device_token_valid(None, expected="secret-token") is False
    assert device_token_valid("Bearer ", expected="secret-token") is False
    assert device_token_valid("Bearer secret-token", expected="") is False
    assert device_token_valid("Bearer secret-token", expected=None) is False


# -- repositories (in-memory) ----------------------------------------------

def test_snapshot_round_trips_and_upserts():
    repo = LiveStateRepository(bind_test_session())
    account_id = _unique("acct")
    payload = {"authorized": True, "would_start": False}

    saved = repo.save_snapshot(account_id, payload, received_at=NOW)
    assert saved["account_id"] == account_id
    assert saved["payload"] == payload
    assert saved["received_at"] == NOW
    assert saved["source"] == "device"

    assert repo.get_snapshot(account_id)["payload"] == payload

    repo.save_snapshot(account_id, {"authorized": False}, received_at=NOW + 10)
    assert repo.get_snapshot(account_id)["payload"] == {"authorized": False}
    assert repo.get_snapshot(account_id)["received_at"] == NOW + 10
    assert repo.get_snapshot(_unique("acct")) is None


def test_grant_request_lifecycle():
    repo = LiveGrantRequestRepository(bind_test_session())
    account_id = _unique("acct")
    request_id = _unique("lgr")

    created = repo.create_request(
        request_id=request_id, account_id=account_id,
        owner_user_id="owner-1", kind="grant",
        venue_login="123456", venue_server="Broker-Demo",
        requested_at=NOW)
    assert created["status"] == "pending"
    assert created["kind"] == "grant"
    assert created["venue_login"] == "123456"
    assert created["venue_server"] == "Broker-Demo"
    assert created["resolved_at"] is None

    assert [r["request_id"]
            for r in repo.pending_for_account(account_id)] == [request_id]
    assert repo.pending_for_account(account_id, kind="revoke") == []
    assert request_id in [r["request_id"] for r in repo.list_pending()]
    assert repo.list_for_account(account_id)[0]["request_id"] == request_id

    resolved = repo.resolve(request_id, status="granted", reason="",
                            resolved_by="device", resolved_at=NOW + 5)
    assert resolved["status"] == "granted"
    assert resolved["resolved_at"] == NOW + 5
    assert repo.pending_for_account(account_id) == []
    # a second resolve is a no-op, not a second outcome
    assert repo.resolve(request_id, status="refused", reason="x",
                        resolved_by="device", resolved_at=NOW + 6) is None
    assert repo.get_request(request_id)["status"] == "granted"
    assert repo.resolve(_unique("lgr"), status="granted", reason="",
                        resolved_by="device", resolved_at=NOW) is None
    assert repo.get_request(_unique("lgr")) is None


# -- snapshot build ----------------------------------------------------------

class _FakeAuthorizationService:
    def __init__(self, status_payload):
        self._status = status_payload

    def status(self, account_id):
        if self._status is None:
            raise LiveAuthorizationError("unknown_account", "unknown account",
                                         404)
        return dict(self._status)


def _readiness(**overrides):
    payload = {
        "armed": True,
        "would_start": True,
        "promotion_cleared": ["nzdusd:ict_liquidity_sweep_reversal:v7"],
        "launch_checks": [{"id": "mt5_evaluation_open", "ok": True,
                           "detail": "no open real-account evaluation"}],
        "refusals": [],
        "account_authorization": {"authorized": True, "reason": "",
                                  "account_environment": "demo"},
        "status": {"running": False},
    }
    payload.update(overrides)
    return payload


class _FakeAccounts:
    """Device registry for build_snapshot: keyed by device account id."""

    def __init__(self, account):
        self._account = account

    def get(self, account_id):
        if self._account is None:
            return None
        return dict(self._account)


def _device_account_record(account_id="acct-1", owner="owner-1",
                           login="123456", server="Broker-Demo"):
    return {"account_id": account_id, "venue": "mt5",
            "venue_login": login, "venue_server": server,
            "owner_user_id": owner, "status": "active"}


def test_build_snapshot_combines_authorization_and_readiness(monkeypatch):
    import operations.live_engine as live_engine_module

    monkeypatch.setattr(live_engine_module, "live_engine_readiness",
                        lambda account_id, **kwargs: _readiness())
    service = _FakeAuthorizationService({
        "authorized": True, "account_environment": "demo",
        "consented_at": "2026-12-01T10:00:00+00:00"})
    accounts = _FakeAccounts(_device_account_record())

    snapshot = build_snapshot("acct-1", authorization_service=service,
                              accounts=accounts, now=NOW)

    assert snapshot["schema"] == 1
    assert snapshot["account_id"] == "acct-1"
    # The venue identity is what the cloud keys the snapshot by: the
    # device account_id alone never matches a cloud account.
    assert snapshot["venue"] == "mt5"
    assert snapshot["venue_login"] == "123456"
    assert snapshot["venue_server"] == "Broker-Demo"
    assert snapshot["authorized"] is True
    assert snapshot["account_environment"] == "demo"
    assert snapshot["consented_at"] == "2026-12-01T10:00:00+00:00"
    assert snapshot["armed"] is True
    assert snapshot["engine_running"] is False
    assert snapshot["would_start"] is True
    assert snapshot["promotion_cleared"] == [
        "nzdusd:ict_liquidity_sweep_reversal:v7"]
    assert snapshot["refusals"] == []
    assert snapshot["collected_at"] == NOW
    assert snapshot["source"] == "device"


def test_build_snapshot_refuses_an_unknown_account(monkeypatch):
    import operations.live_engine as live_engine_module

    monkeypatch.setattr(live_engine_module, "live_engine_readiness",
                        lambda account_id, **kwargs: _readiness())
    service = _FakeAuthorizationService(None)

    with pytest.raises(LiveAuthorizationError):
        build_snapshot("no-such-account", authorization_service=service)


def test_build_snapshot_refuses_an_account_with_no_registry_row(monkeypatch):
    import operations.live_engine as live_engine_module

    monkeypatch.setattr(live_engine_module, "live_engine_readiness",
                        lambda account_id, **kwargs: _readiness())
    service = _FakeAuthorizationService({"authorized": True})

    with pytest.raises(LiveAuthorizationError) as excinfo:
        build_snapshot("acct-1", authorization_service=service,
                       accounts=_FakeAccounts(None))
    assert excinfo.value.code == "unknown_account"


def test_build_snapshot_refuses_an_account_without_a_venue_identity(
        monkeypatch):
    import operations.live_engine as live_engine_module

    monkeypatch.setattr(live_engine_module, "live_engine_readiness",
                        lambda account_id, **kwargs: _readiness())
    service = _FakeAuthorizationService({"authorized": True})
    account = _device_account_record(login="", server="")

    with pytest.raises(LiveAuthorizationError) as excinfo:
        build_snapshot("acct-1", authorization_service=service,
                       accounts=_FakeAccounts(account))
    assert excinfo.value.code == "venue_identity_incomplete"


# -- client (fake opener) ----------------------------------------------------

class _FakeResponse:
    def __init__(self, payload):
        self._payload = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeOpener:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def open(self, request, timeout=None):
        self.requests.append(request)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return _FakeResponse(response)


def _client(responses):
    opener = _FakeOpener(responses)
    return LiveStateClient("https://cloud.example", "secret-token",
                           opener=opener), opener


def test_client_push_snapshot_posts_the_payload_with_a_bearer_token():
    client, opener = _client([{"ok": True, "received_at": NOW}])
    snapshot = {"account_id": "acct-1", "authorized": True,
                "collected_at": NOW}

    result = client.push_snapshot(snapshot)

    assert result == {"ok": True, "received_at": NOW}
    request = opener.requests[0]
    assert request.full_url == "https://cloud.example/live-state/snapshots"
    assert request.get_method() == "POST"
    assert request.get_header("Authorization") == "Bearer secret-token"
    assert json.loads(request.data)["payload"] == snapshot


def test_client_fetch_pending_requests_returns_the_list():
    client, opener = _client([{"requests": [
        {"request_id": "lgr-1", "kind": "grant"}]}])

    requests = client.fetch_pending_requests()

    assert requests == [{"request_id": "lgr-1", "kind": "grant"}]
    assert opener.requests[0].full_url == (
        "https://cloud.example/live-state/grant-requests/pending")
    assert opener.requests[0].get_method() == "GET"


def test_client_resolve_request_posts_the_outcome():
    client, opener = _client([{"request_id": "lgr-1", "status": "granted"}])

    result = client.resolve_request("lgr-1", "granted", "ok")

    assert result["status"] == "granted"
    request = opener.requests[0]
    assert request.full_url == (
        "https://cloud.example/live-state/grant-requests/lgr-1/resolve")
    assert json.loads(request.data) == {
        "status": "granted", "reason": "ok", "resolved_by": "device"}


def test_client_refusals_and_bad_bodies_become_live_state_errors():
    http_error = urllib.error.HTTPError(
        "https://cloud.example/x", 401, "Unauthorized", {}, None)
    client, _ = _client([http_error])
    with pytest.raises(LiveStateError):
        client.fetch_pending_requests()

    client, _ = _client([{"requests": "not-a-list"}])
    with pytest.raises(LiveStateError):
        client.fetch_pending_requests()


# -- poller ------------------------------------------------------------------

class _FakePollClient:
    def __init__(self, pending, resolve_raises=False):
        self._pending = pending
        self.resolve_raises = resolve_raises
        self.resolved = []

    def fetch_pending_requests(self):
        return list(self._pending)

    def resolve_request(self, request_id, status, reason=""):
        if self.resolve_raises:
            raise LiveStateError("cloud unreachable")
        self.resolved.append({"request_id": request_id, "status": status,
                              "reason": reason})
        return {"request_id": request_id, "status": status}


class _FakeGrantService:
    def __init__(self, grant_result=None, grant_error=None,
                 revoke_result=None, revoke_error=None):
        self._grant_result = grant_result
        self._grant_error = grant_error
        self._revoke_result = revoke_result
        self._revoke_error = revoke_error
        self.calls = []

    def grant(self, account_id, owner_user_id):
        self.calls.append(("grant", account_id, owner_user_id))
        if self._grant_error is not None:
            raise self._grant_error
        return self._grant_result or {"account_environment": "demo"}

    def revoke(self, account_id, owner_user_id):
        self.calls.append(("revoke", account_id, owner_user_id))
        if self._revoke_error is not None:
            raise self._revoke_error
        return self._revoke_result or {}


class _FakeDeviceAccounts:
    """Device registry keyed by venue identity, never by cloud account id."""

    def __init__(self, accounts):
        self._by_identity = {
            (str(a["venue_login"]), str(a["venue_server"])): a
            for a in accounts}

    def get_by_identity(self, venue, login, server):
        if str(venue or "").lower() != "mt5":
            return None
        account = self._by_identity.get((str(login), str(server)))
        return dict(account) if account else None


def test_poller_grants_through_the_service_and_reports_back():
    client = _FakePollClient([{
        "request_id": "lgr-1", "account_id": "acct-1",
        "owner_user_id": "owner-1", "kind": "grant",
        "venue_login": "123456", "venue_server": "Broker-Demo"}])
    service = _FakeGrantService()
    accounts = _FakeDeviceAccounts([_device_account_record()])

    outcomes = process_pending_grant_requests(
        client, authorization_service=service, accounts=accounts)

    assert outcomes == [{
        "request_id": "lgr-1", "account_id": "acct-1",
        "device_account_id": "acct-1", "login": "123456",
        "kind": "grant",
        "status": "granted", "reason": "granted for demo environment",
        "reported": True}]
    assert client.resolved == [{
        "request_id": "lgr-1", "status": "granted",
        "reason": "granted for demo environment"}]
    assert service.calls == [("grant", "acct-1", "owner-1")]


def test_poller_refuses_when_the_probe_fails_and_records_the_reason():
    client = _FakePollClient([{
        "request_id": "lgr-2", "account_id": "acct-1",
        "owner_user_id": "owner-1", "kind": "grant",
        "venue_login": "123456", "venue_server": "Broker-Demo"}])
    service = _FakeGrantService(grant_error=LiveAuthorizationError(
        "mt5_identity_mismatch", "terminal identity does not match", 409))
    accounts = _FakeDeviceAccounts([_device_account_record()])

    outcomes = process_pending_grant_requests(
        client, authorization_service=service, accounts=accounts)

    assert outcomes[0]["status"] == "refused"
    assert outcomes[0]["device_account_id"] == "acct-1"
    assert outcomes[0]["reason"] == (
        "mt5_identity_mismatch: terminal identity does not match")
    assert outcomes[0]["reported"] is True
    assert client.resolved[0]["status"] == "refused"


def test_poller_revokes_through_the_revoke_path():
    client = _FakePollClient([{
        "request_id": "lgr-3", "account_id": "acct-1",
        "owner_user_id": "owner-1", "kind": "revoke",
        "venue_login": "123456", "venue_server": "Broker-Demo"}])
    service = _FakeGrantService(revoke_result={"engine_stopped": True})
    accounts = _FakeDeviceAccounts([_device_account_record()])

    outcomes = process_pending_grant_requests(
        client, authorization_service=service, accounts=accounts)

    assert outcomes[0]["status"] == "granted"
    assert outcomes[0]["device_account_id"] == "acct-1"
    assert outcomes[0]["reason"] == "engine stopped before revocation"
    assert service.calls == [("revoke", "acct-1", "owner-1")]


def test_poller_refuses_an_unknown_kind_and_keeps_a_failed_report_pending():
    client = _FakePollClient([{
        "request_id": "lgr-4", "account_id": "acct-1",
        "owner_user_id": "owner-1", "kind": "explode"}], resolve_raises=True)
    service = _FakeGrantService()

    outcomes = process_pending_grant_requests(
        client, authorization_service=service)

    assert outcomes[0]["status"] == "refused"
    assert outcomes[0]["device_account_id"] == ""
    assert outcomes[0]["reason"] == "unknown request kind: explode"
    assert outcomes[0]["reported"] is False
    assert service.calls == []
