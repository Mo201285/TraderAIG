"""Operator web enrolment for Bybit testnet keys: fake values only.

The pair must travel exactly once (cloud vault -> device vault over
the device-token bridge), the cloud copy must be erased on device
confirmation, no response/outcome may echo a value, and the live
slots must never be touched.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from operations import bybit_testnet_enrolment as enrolment  # noqa: E402

FAKE_KEY = "fake-testnet-key-0001"
FAKE_SECRET = "fake-testnet-secret-0001"


class FakeVault:
    def __init__(self, entries=None, persistable=True, fail_on=None):
        self.entries = dict(entries or {})
        self._persistable = persistable
        self.fail_on = fail_on

    def is_persistable(self):
        return self._persistable

    def exists(self, slot):
        return slot in self.entries

    def read(self, slot):
        return self.entries.get(slot)

    def set(self, slot, value):
        if slot == self.fail_on:
            raise RuntimeError("simulated write failure")
        self.entries[slot] = value
        return True

    def delete(self, slot):
        return self.entries.pop(slot, None) is not None


class FakeClient:
    def __init__(self, payload):
        self.payload = payload
        self.resolved = []

    def fetch_bybit_testnet_pending(self):
        return self.payload

    def resolve_bybit_testnet(self, status, *, reason=""):
        self.resolved.append((status, reason))
        return {"ok": True}


def test_submit_queues_pair_without_echoing_values():
    vault = FakeVault()
    result = enrolment.submit(vault, FAKE_KEY, FAKE_SECRET, now=100.0)
    assert result["pending_device_transfer"] is True
    assert result["key_set"] and result["secret_set"]
    assert FAKE_KEY not in str(result)
    assert FAKE_SECRET not in str(result)
    assert vault.entries[enrolment.KEY_SLOT] == FAKE_KEY
    assert "cex.bybit.api_key" not in vault.entries
    assert "cex.bybit.api_secret" not in vault.entries


@pytest.mark.parametrize("key,secret,code", [
    ("", FAKE_SECRET, "bybit_testnet_credentials_required"),
    (FAKE_KEY, "", "bybit_testnet_credentials_required"),
    (FAKE_KEY, FAKE_KEY, "bybit_testnet_credentials_identical"),
    ("short", FAKE_SECRET, "bybit_testnet_credential_length"),
])
def test_submit_refuses_bad_pairs_by_name(key, secret, code):
    vault = FakeVault()
    with pytest.raises(enrolment.EnrolmentError) as caught:
        enrolment.submit(vault, key, secret)
    assert caught.value.code == code
    assert vault.entries == {}


def test_submit_refuses_non_persistable_vault():
    vault = FakeVault(persistable=False)
    with pytest.raises(enrolment.EnrolmentError) as caught:
        enrolment.submit(vault, FAKE_KEY, FAKE_SECRET)
    assert caught.value.code == "vault_not_persistable"
    assert vault.entries == {}


def test_submit_rolls_back_on_partial_write():
    vault = FakeVault(
        entries={enrolment.KEY_SLOT: "previous-key-0001"},
        fail_on=enrolment.SECRET_SLOT)
    with pytest.raises(enrolment.EnrolmentError) as caught:
        enrolment.submit(vault, FAKE_KEY, FAKE_SECRET)
    assert caught.value.code == "vault_write_failed"
    assert vault.entries == {enrolment.KEY_SLOT: "previous-key-0001"}


def test_pending_payload_only_when_queued():
    vault = FakeVault()
    assert enrolment.pending_payload(vault) == {
        "pending": False, "environment": "testnet"}
    enrolment.submit(vault, FAKE_KEY, FAKE_SECRET, now=100.0)
    payload = enrolment.pending_payload(vault)
    assert payload["pending"] is True
    assert payload["credentials"] == {
        "api_key": FAKE_KEY, "api_secret": FAKE_SECRET}


def test_enrolled_resolve_erases_cloud_copy():
    vault = FakeVault()
    enrolment.submit(vault, FAKE_KEY, FAKE_SECRET, now=100.0)
    result = enrolment.resolve(vault, "enrolled", now=200.0)
    assert result["credential_erased"] is True
    assert result["pending_device_transfer"] is False
    assert result["key_set"] is False and result["secret_set"] is False
    assert result["enrolled_at"] == "200.0"
    assert FAKE_KEY not in str(vault.entries)
    assert FAKE_SECRET not in str(vault.entries)
    # Idempotent: a second resolve returns state, erases nothing new.
    again = enrolment.resolve(vault, "enrolled", now=300.0)
    assert again["already_resolved"] is True
    assert again["enrolled_at"] == "200.0"


def test_refused_resolve_keeps_pair_queued_with_reason():
    vault = FakeVault()
    enrolment.submit(vault, FAKE_KEY, FAKE_SECRET, now=100.0)
    result = enrolment.resolve(
        vault, "refused", reason="device_vault_not_persistable", now=200.0)
    assert result["pending_device_transfer"] is True
    assert result["last_refusal"] == "device_vault_not_persistable"
    assert enrolment.pending_payload(vault)["pending"] is True


def test_device_poll_writes_device_vault_and_confirms():
    cloud = FakeVault()
    enrolment.submit(cloud, FAKE_KEY, FAKE_SECRET, now=100.0)
    client = FakeClient(enrolment.pending_payload(cloud))
    device = FakeVault()
    outcome = enrolment.process_pending_enrolment(client, vault=device)
    assert outcome == {"pending": True, "outcome": "enrolled",
                       "environment": "testnet",
                       "key_set": True, "secret_set": True,
                       "clearance_granted": False,
                       "consent_granted": False,
                       "execution_locked": False}
    assert device.entries[enrolment.KEY_SLOT] == FAKE_KEY
    assert device.entries[enrolment.SECRET_SLOT] == FAKE_SECRET
    assert client.resolved == [("enrolled", "")]
    assert FAKE_KEY not in str(outcome)


def test_device_poll_refuses_when_vault_cannot_persist():
    client = FakeClient({"pending": True, "credentials": {
        "api_key": FAKE_KEY, "api_secret": FAKE_SECRET}})
    device = FakeVault(persistable=False)
    outcome = enrolment.process_pending_enrolment(client, vault=device)
    assert outcome["outcome"] == "refused"
    assert outcome["reason"] == "device_vault_not_persistable"
    assert device.entries == {}
    assert client.resolved == [("refused", "device_vault_not_persistable")]


def test_device_poll_no_pending_is_quiet():
    client = FakeClient({"pending": False})
    outcome = enrolment.process_pending_enrolment(
        client, vault=FakeVault())
    assert outcome == {"pending": False, "outcome": "none",
                       "environment": "testnet"}
    assert client.resolved == []


# --- routes ---------------------------------------------------------------

@pytest.fixture()
def client(monkeypatch):
    from fastapi.testclient import TestClient

    import core.secrets_vault as vault_mod
    from operations.api import app

    fake = FakeVault()
    monkeypatch.setattr(vault_mod, "vault", fake)
    monkeypatch.setenv("TRADERAIG_AUTH", "0")
    monkeypatch.setenv("TRADERAIG_LIVE_STATE_TOKEN", "bridge-test-token")
    test_client = TestClient(app)
    test_client.fake_vault = fake
    return test_client


def _as_operator(monkeypatch, allowed=True):
    import accounts.isolation as isolation
    import operations.api as api_mod

    monkeypatch.setattr(api_mod, "current_caller", lambda: "operator-1")
    monkeypatch.setattr(
        isolation, "is_operator", lambda caller, service=None: allowed)


def test_operator_routes_refuse_non_operator(client, monkeypatch):
    _as_operator(monkeypatch, allowed=False)
    status = client.get("/operator/bybit-testnet/credentials/status")
    assert status.status_code == 403
    assert status.json()["detail"]["code"] == "operator_required"
    submit = client.post("/operator/bybit-testnet/credentials", json={
        "api_key": FAKE_KEY, "api_secret": FAKE_SECRET})
    assert submit.status_code == 403
    assert client.fake_vault.entries == {}


def test_operator_submit_then_device_pull_and_erase(client, monkeypatch):
    _as_operator(monkeypatch, allowed=True)
    submit = client.post("/operator/bybit-testnet/credentials", json={
        "api_key": FAKE_KEY, "api_secret": FAKE_SECRET})
    assert submit.status_code == 200, submit.text
    assert submit.json()["pending_device_transfer"] is True
    assert FAKE_KEY not in submit.text
    assert FAKE_SECRET not in submit.text

    status = client.get("/operator/bybit-testnet/credentials/status")
    assert status.status_code == 200
    assert FAKE_SECRET not in status.text

    # Device routes refuse without / with a wrong bridge token.
    assert client.get(
        "/live-state/bybit-testnet/pending").status_code == 401
    wrong = client.get(
        "/live-state/bybit-testnet/pending",
        headers={"Authorization": "Bearer wrong-token"})
    assert wrong.status_code == 401

    pending = client.get(
        "/live-state/bybit-testnet/pending",
        headers={"Authorization": "Bearer bridge-test-token"})
    assert pending.status_code == 200
    assert pending.json()["credentials"]["api_key"] == FAKE_KEY

    resolved = client.post(
        "/live-state/bybit-testnet/resolve",
        json={"status": "enrolled"},
        headers={"Authorization": "Bearer bridge-test-token"})
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["credential_erased"] is True
    assert FAKE_SECRET not in resolved.text
    assert enrolment.KEY_SLOT not in client.fake_vault.entries
    assert enrolment.SECRET_SLOT not in client.fake_vault.entries

    after = client.get("/operator/bybit-testnet/credentials/status")
    assert after.json()["pending_device_transfer"] is False
    assert after.json()["enrolled_at"] is not None
