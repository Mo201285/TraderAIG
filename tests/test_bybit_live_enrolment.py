"""Operator web enrolment for Bybit LIVE keys: fake values only.

Live and testnet slots/handoffs must stay separate, acknowledgement is
mandatory, cloud copy is erased on device confirmation, and enrolment
grants no clearance, consent or execution.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from operations import bybit_live_enrolment as enrolment  # noqa: E402
from operations import bybit_testnet_enrolment as testnet  # noqa: E402

FAKE_KEY = "fake-live-key-0001"
FAKE_SECRET = "fake-live-secret-0001"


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

    def fetch_bybit_live_pending(self):
        return self.payload

    def resolve_bybit_live(self, status, *, reason=""):
        self.resolved.append((status, reason))
        return {"ok": True}


def test_submit_requires_acknowledgement_and_stores_nothing():
    vault = FakeVault()
    with pytest.raises(enrolment.EnrolmentError) as caught:
        enrolment.submit(vault, FAKE_KEY, FAKE_SECRET)
    assert caught.value.code == "bybit_live_acknowledgement_required"
    assert vault.entries == {}


def test_submit_queues_live_pair_without_touching_testnet_or_echoing():
    vault = FakeVault()
    result = enrolment.submit(
        vault, FAKE_KEY, FAKE_SECRET, acknowledgement=True, now=100.0)
    assert result["environment"] == "live"
    assert result["pending_device_transfer"] is True
    assert result["clearance_granted"] is False
    assert result["consent_granted"] is False
    assert result["execution_locked"] is True
    assert result["consent_required"] is True
    assert FAKE_KEY not in str(result)
    assert FAKE_SECRET not in str(result)
    assert vault.entries[enrolment.KEY_SLOT] == FAKE_KEY
    assert testnet.KEY_SLOT not in vault.entries
    assert testnet.SECRET_SLOT not in vault.entries
    assert testnet.PENDING_SLOT not in vault.entries


@pytest.mark.parametrize("key,secret,code", [
    ("", FAKE_SECRET, "bybit_live_credentials_required"),
    (FAKE_KEY, FAKE_KEY, "bybit_live_credentials_identical"),
    ("short", FAKE_SECRET, "bybit_live_credential_length"),
])
def test_submit_refuses_bad_pairs_by_name(key, secret, code):
    vault = FakeVault()
    with pytest.raises(enrolment.EnrolmentError) as caught:
        enrolment.submit(vault, key, secret, acknowledgement=True)
    assert caught.value.code == code
    assert vault.entries == {}


def test_enrolled_resolve_erases_cloud_copy_only_live():
    vault = FakeVault(entries={testnet.KEY_SLOT: "testnet-stays"})
    enrolment.submit(
        vault, FAKE_KEY, FAKE_SECRET, acknowledgement=True, now=100.0)
    result = enrolment.resolve(vault, "enrolled", now=200.0)
    assert result["credential_erased"] is True
    assert result["key_set"] is False and result["secret_set"] is False
    assert vault.entries[testnet.KEY_SLOT] == "testnet-stays"
    assert FAKE_KEY not in str(vault.entries)
    assert FAKE_SECRET not in str(vault.entries)


def test_device_poll_writes_live_slots_and_confirms_locked():
    cloud = FakeVault()
    enrolment.submit(
        cloud, FAKE_KEY, FAKE_SECRET, acknowledgement=True, now=100.0)
    client = FakeClient(enrolment.pending_payload(cloud))
    device = FakeVault()
    outcome = enrolment.process_pending_enrolment(client, vault=device)
    assert outcome["outcome"] == "enrolled"
    assert outcome["environment"] == "live"
    assert outcome["execution_locked"] is True
    assert outcome["consent_granted"] is False
    assert device.entries[enrolment.KEY_SLOT] == FAKE_KEY
    assert testnet.KEY_SLOT not in device.entries
    assert client.resolved == [("enrolled", "")]
    assert FAKE_SECRET not in str(outcome)

