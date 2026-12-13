"""Engine-log secret scrubbing tests (all credentials below are fake)."""
import logging
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest

from core.log_scrub import REDACTED, scrub_secrets
from core.logging import SecretScrubFilter
from execution.cex import venues

FAKE_KEY = "FAKEKEY" + "a1B2" * 14 + "x"            # 64 chars, Binance-shaped
FAKE_SIG = "0123456789abcdef" * 4                    # 64 hex chars
FAKE_PASSPHRASE = "fake-pass-phrase-123"
FAKE_B64_SIG = "Ab3+" * 10 + "Ab3" + "="             # 43 chars + pad


def test_curl_command_line_header_is_redacted():
    cmd = (f"Command '['curl', '-H', 'X-MBX-APIKEY: {FAKE_KEY}', "
           f"'https://api.binance.com/api/v3/account']' timed out")
    out = scrub_secrets(cmd)
    assert FAKE_KEY not in out
    assert REDACTED in out
    assert "api.binance.com" in out  # non-secret context preserved


def test_signed_url_signature_is_redacted():
    url = (f"https://api.binance.com/api/v3/account?timestamp=123"
           f"&signature={FAKE_SIG}")
    out = scrub_secrets(url)
    assert FAKE_SIG not in out
    assert "timestamp=123" in out


def test_okx_headers_and_bearer_are_redacted():
    text = (f"OK-ACCESS-KEY: {FAKE_KEY} OK-ACCESS-PASSPHRASE: "
            f"{FAKE_PASSPHRASE} Authorization: Bearer {FAKE_SIG}")
    out = scrub_secrets(text)
    assert FAKE_KEY not in out
    assert FAKE_PASSPHRASE not in out
    assert FAKE_SIG not in out


def test_json_and_kv_secrets_are_redacted():
    text = ('{"api_key": "fake-json-key-999", "secret": "fake-json-secret",'
            ' "msg": "Signature for this request is not valid."}')
    out = scrub_secrets(text)
    assert "fake-json-key-999" not in out
    assert "fake-json-secret" not in out
    assert "Signature for this request is not valid." in out


def test_known_short_passphrase_is_redacted_literally():
    out = scrub_secrets(f"login failed for {FAKE_PASSPHRASE} retry",
                        known_values=[FAKE_PASSPHRASE])
    assert FAKE_PASSPHRASE not in out
    assert "login failed" in out


def test_env_credential_value_is_redacted(monkeypatch):
    monkeypatch.setenv("CEX_FAKE_API_SECRET", "env-fake-secret-value")
    out = scrub_secrets("error echoing env-fake-secret-value here")
    assert "env-fake-secret-value" not in out


def test_bare_long_tokens_are_redacted():
    out = scrub_secrets(f"key {FAKE_KEY} sig {FAKE_B64_SIG} end")
    assert FAKE_KEY not in out
    assert FAKE_B64_SIG not in out
    assert out.endswith("end")


def test_plain_text_is_preserved():
    text = ("balance_seed:HTTP 400: {\"code\":-1022,\"msg\":"
            "\"Signature for this request is not valid.\"}")
    assert scrub_secrets(text) == text


def test_scrub_never_raises():
    assert scrub_secrets(None) == ""
    assert scrub_secrets(12345) == "12345"


def test_logging_filter_scrubs_msg_args_and_traceback():
    record = logging.LogRecord(
        "t", logging.ERROR, "f", 1,
        f"curl failed X-MBX-APIKEY: {FAKE_KEY} %s",
        (f"signature={FAKE_SIG}",), None)
    try:
        raise RuntimeError(f"transport died with {FAKE_KEY}")
    except RuntimeError:
        record.exc_info = sys.exc_info()
    assert SecretScrubFilter().filter(record) is True
    rendered = logging.Formatter("%(message)s").format(record)
    assert FAKE_KEY not in rendered
    assert FAKE_SIG not in rendered
    assert record.exc_text is not None
    assert FAKE_KEY not in record.exc_text


def test_curl_timeout_does_not_leak_command_line(monkeypatch):
    cmd = ["curl", "-H", f"X-MBX-APIKEY: {FAKE_KEY}",
           "https://api.binance.com/api/v3/account"]

    def fake_run(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=25)

    monkeypatch.setattr(venues, "_CURL", "curl")
    monkeypatch.setattr(venues.subprocess, "run", fake_run)
    with pytest.raises(OSError) as excinfo:
        venues._request_curl("https://api.binance.com/api/v3/account",
                             "GET", {"X-MBX-APIKEY": FAKE_KEY}, None)
    assert FAKE_KEY not in str(excinfo.value)


def test_venue_last_error_is_scrubbed(monkeypatch):
    venue = venues.BinanceVenue(mode="paper", api_key=FAKE_KEY,
                                api_secret="fake-secret-value-456")
    monkeypatch.setattr(venues, "_CURL", "curl")
    monkeypatch.setattr(
        venues, "_request_curl",
        lambda *a, **k: {"error": f"HTTP 400 echo {FAKE_KEY} "
                                  f"fake-secret-value-456"})
    out = venue._request("GET", "https://api.binance.com/api/v3/account")
    assert FAKE_KEY not in venue._last_error
    assert "fake-secret-value-456" not in venue._last_error
    assert FAKE_KEY not in str(out)
