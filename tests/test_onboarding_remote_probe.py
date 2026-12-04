"""RemoteMT5Probe + verify_mt5_credentials with an injected probe (step 12).

The cloud has no MT5 terminal: the remote probe asks the device read
proxy (query "verify") over SSH instead of running the probe locally.
Transport failures are "the probe could not run", never a rejection.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from accounts.live_authorization import (  # noqa: E402
    LiveAuthorizationError,
    verify_mt5_credentials,
)
from accounts.onboarding import RemoteMT5Probe  # noqa: E402

ACCOUNT = {"venue_login": "12652979", "venue_server": "FivePercentOnline-Experience"}
CREDS = {"login": "12652979", "password": "pw", "server": "FivePercentOnline-Experience"}


def _ok_envelope(login="12652979", server="FivePercentOnline-Experience"):
    return {
        "ok": True,
        "query": "verify",
        "login": login,
        "as_of": "2026-12-04T00:00:00Z",
        "probe": {
            "ok": True,
            "account": {
                "login": login,
                "server": server,
                "trade_mode": 1,
                "trade_allowed": True,
                "name": "T",
                "company": "The5ers",
                "currency": "USD",
                "balance": 100000.0,
                "equity": 100000.0,
                "margin_free": 100000.0,
                "leverage": 100,
                "trade_expert": False,
            },
            "terminal": {
                "company": "MetaQuotes",
                "name": "",
                "path": "",
                "connected": True,
                "trade_allowed": True,
            },
        },
    }


def test_remote_success_maps_the_probe_fields():
    seen = {}

    def transport(payload):
        seen.update(payload)
        return _ok_envelope()

    result = RemoteMT5Probe(transport=transport).verify(venue="mt5", credentials=CREDS)
    assert seen == {"login": "12652979", "password": "pw", "server": "FivePercentOnline-Experience"}
    assert result.ok is True
    assert result.login == "12652979"
    assert result.server == "FivePercentOnline-Experience"
    assert result.trade_mode == 1
    assert result.trade_allowed is True
    assert result.provider == "MetaQuotes"
    assert result.currency == "USD"
    assert "probe:mt5:trade_mode=1" in result.evidence


def test_remote_rejection_keeps_the_probe_reason():
    def transport(payload):
        return {
            "ok": True,
            "probe": {
                "ok": False,
                "error_code": "mt5_initialize_failed",
                "error": "[6] Invalid login",
            },
        }

    result = RemoteMT5Probe(transport=transport).verify(venue="mt5", credentials=CREDS)
    assert result.ok is False
    assert result.probe_available is True
    assert result.reason == "mt5_initialize_failed"


def test_remote_proxy_failure_is_unavailable():
    def transport(payload):
        return {"ok": False, "error": "probe_timeout"}

    result = RemoteMT5Probe(transport=transport).verify(venue="mt5", credentials=CREDS)
    assert result.ok is False
    assert result.probe_available is False
    assert result.reason == "mt5_probe_unavailable"


def test_remote_transport_exception_is_unavailable():
    def transport(payload):
        raise RuntimeError("ssh timeout")

    result = RemoteMT5Probe(transport=transport).verify(venue="mt5", credentials=CREDS)
    assert result.ok is False
    assert result.probe_available is False
    assert result.reason == "mt5_probe_unavailable"


def test_remote_missing_verdict_is_unavailable():
    def transport(payload):
        return {"ok": True, "query": "verify"}

    result = RemoteMT5Probe(transport=transport).verify(venue="mt5", credentials=CREDS)
    assert result.ok is False
    assert result.probe_available is False
    assert result.reason == "mt5_probe_unavailable"


def test_verify_with_remote_success_returns_the_identity():
    probe = RemoteMT5Probe(transport=lambda p: _ok_envelope())
    out = verify_mt5_credentials(ACCOUNT, CREDS, probe=probe)
    assert out["venue_login"] == "12652979"
    assert out["venue_server"] == "FivePercentOnline-Experience"
    assert out["account_environment"] == "contest"
    assert len(out["terminal_identity"]) == 64


def test_verify_with_remote_mismatch_is_a_409():
    probe = RemoteMT5Probe(transport=lambda p: _ok_envelope(login="OTHER-LOGIN"))
    with pytest.raises(LiveAuthorizationError) as excinfo:
        verify_mt5_credentials(ACCOUNT, CREDS, probe=probe)
    assert excinfo.value.code == "mt5_identity_mismatch"
    assert excinfo.value.status_code == 409


def test_verify_with_remote_rejection_is_a_409():
    probe = RemoteMT5Probe(
        transport=lambda p: {
            "ok": True,
            "probe": {
                "ok": False,
                "error_code": "mt5_initialize_failed",
                "error": "[6] Invalid login",
            },
        }
    )
    with pytest.raises(LiveAuthorizationError) as excinfo:
        verify_mt5_credentials(ACCOUNT, CREDS, probe=probe)
    assert excinfo.value.code == "mt5_identity_verification_failed"
    assert excinfo.value.status_code == 409


def test_verify_with_remote_unavailable_is_a_503_with_its_own_code():
    def transport(payload):
        raise RuntimeError("ssh timeout")

    probe = RemoteMT5Probe(transport=transport)
    with pytest.raises(LiveAuthorizationError) as excinfo:
        verify_mt5_credentials(ACCOUNT, CREDS, probe=probe)
    assert excinfo.value.code == "mt5_remote_probe_unavailable"
    assert excinfo.value.status_code == 503


def test_verify_default_still_uses_the_local_probe(monkeypatch):
    seen = {}

    class _LocalProbe:
        def verify(self, **kwargs):
            seen.update(kwargs)
            return SimpleNamespace(
                ok=True,
                probe_available=True,
                login="12652979",
                server="FivePercentOnline-Experience",
                trade_mode=1,
                reason="",
            )

    monkeypatch.setattr("accounts.onboarding.MT5Probe", _LocalProbe)
    out = verify_mt5_credentials(ACCOUNT, CREDS)
    assert seen["venue"] == "mt5"
    assert out["venue_login"] == "12652979"
