"""TTL on the cloud /device last-known cache (review step 11, C17).

A 503 must never serve an arbitrarily old payload: entries older than
_DEVICE_LAST_KNOWN_TTL_SECONDS are dropped (lazy eviction) instead of
rendered. Everything here is in-memory with a mocked clock: no live DB,
no network, no SSH.
"""
import json
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.api import (  # noqa: E402
    _DEVICE_LAST_KNOWN,
    _DEVICE_LAST_KNOWN_TTL_SECONDS,
    _device_cache_store,
    _device_unreachable_response,
)

ACCOUNT_ID = "acct-ttl-1"
LOGIN = "1556265"
QUERY = "round-trips"
PAYLOAD = {"ok": True, "round_trips": [{"ticket": 1}], "totals": {}}
NOW = 1_800_000_000.0


def _body(resp):
    return json.loads(resp.body.decode("utf-8"))


@pytest.fixture(autouse=True)
def _clean_cache():
    _DEVICE_LAST_KNOWN.clear()
    yield
    _DEVICE_LAST_KNOWN.clear()


def _frozen_clock(now):
    clock = mock.Mock()
    clock.time.return_value = now
    return mock.patch("operations.api.time", clock)


def test_ttl_constant_is_fifteen_minutes():
    assert _DEVICE_LAST_KNOWN_TTL_SECONDS == 900


def test_missing_entry_returns_none_and_none():
    with _frozen_clock(NOW):
        resp = _device_unreachable_response(ACCOUNT_ID, LOGIN, QUERY)
    assert resp.status_code == 503
    body = _body(resp)
    assert body["ok"] is False
    assert body["error"] == "device_unreachable"
    assert body["account_id"] == ACCOUNT_ID
    assert body["account_login"] == LOGIN
    assert body["last_known"] is None
    assert "last_known_age_seconds" in body
    assert body["last_known_age_seconds"] is None


def test_fresh_entry_served_with_age():
    with _frozen_clock(NOW):
        _device_cache_store(ACCOUNT_ID, QUERY, PAYLOAD)
    with _frozen_clock(NOW + 5):
        resp = _device_unreachable_response(ACCOUNT_ID, LOGIN, QUERY)
    body = _body(resp)
    assert body["last_known"] == PAYLOAD
    assert body["last_known_age_seconds"] == 5


def test_entry_just_inside_ttl_still_served():
    with _frozen_clock(NOW):
        _device_cache_store(ACCOUNT_ID, QUERY, PAYLOAD)
    with _frozen_clock(NOW + _DEVICE_LAST_KNOWN_TTL_SECONDS):
        resp = _device_unreachable_response(ACCOUNT_ID, LOGIN, QUERY)
    body = _body(resp)
    assert body["last_known"] == PAYLOAD
    assert body["last_known_age_seconds"] == _DEVICE_LAST_KNOWN_TTL_SECONDS


def test_expired_entry_dropped_and_second_call_sees_nothing():
    with _frozen_clock(NOW):
        _device_cache_store(ACCOUNT_ID, QUERY, PAYLOAD)
    with _frozen_clock(NOW + _DEVICE_LAST_KNOWN_TTL_SECONDS + 1):
        resp = _device_unreachable_response(ACCOUNT_ID, LOGIN, QUERY)
    body = _body(resp)
    assert body["last_known"] is None
    assert body["last_known_age_seconds"] is None
    assert "%s:%s" % (ACCOUNT_ID, QUERY) not in _DEVICE_LAST_KNOWN
    with _frozen_clock(NOW + _DEVICE_LAST_KNOWN_TTL_SECONDS + 2):
        resp2 = _device_unreachable_response(ACCOUNT_ID, LOGIN, QUERY)
    body2 = _body(resp2)
    assert body2["last_known"] is None
    assert body2["last_known_age_seconds"] is None


def test_re_store_refreshes_age():
    with _frozen_clock(NOW):
        _device_cache_store(ACCOUNT_ID, QUERY, PAYLOAD)
    refreshed = {"ok": True, "round_trips": [], "totals": {}}
    with _frozen_clock(NOW + 500):
        _device_cache_store(ACCOUNT_ID, QUERY, refreshed)
    with _frozen_clock(NOW + 500 + 800):
        resp = _device_unreachable_response(ACCOUNT_ID, LOGIN, QUERY)
    body = _body(resp)
    assert body["last_known"] == refreshed
    assert body["last_known_age_seconds"] == 800
