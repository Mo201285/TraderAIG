"""Secret scrubbing for log lines and error strings.

Venue credentials must never reach a log file, an engine status payload,
or a watch alert. The leak vector that prompted this module (2026-12-13)
was a curl transport timeout: ``subprocess.TimeoutExpired`` stringifies
the full command line, including ``-H X-MBX-APIKEY: ...`` headers, and
that string flowed into engine error logs verbatim. Signed URLs carry
``signature=...`` the same way.

``scrub_secrets`` is the single boundary function: callers pass the text
(and optionally the credential values they already hold, so even short
passphrases are caught literally), and get back text with every secret
replaced by ``<redacted>``. Environment values whose names look like
credentials are also redacted literally, covering bootstrap env keys.
Generic patterns cover labelled values (headers, ``key=value``, JSON),
URL userinfo, and bare long tokens (64-char keys/signatures, base64
signatures) when no label survives.

Fail-safe: any internal error returns the redaction marker alone --
a scrubber failure must never leak the original text, and must never
crash the trading path.
"""
from __future__ import annotations

import os
import re
import urllib.parse
from typing import Iterable, Optional

REDACTED = "<redacted>"

_ENV_CREDENTIAL_NAME = re.compile(
    r"(KEY|SECRET|PASSPHRASE|TOKEN|PASSWORD|CREDENTIAL)", re.IGNORECASE)

# Labelled header values: X-MBX-APIKEY: v, OK-ACCESS-SIGN: v,
# Authorization: Bearer v, api-key: v (also inside a curl command list,
# where the value ends at a quote/comma/bracket).
_HEADER = re.compile(
    r"(?i)\b(X-MBX-APIKEY|OK-ACCESS-(?:KEY|SIGN|PASSPHRASE)"
    r"|X-BAPI-(?:API-KEY|SIGN)|Authorization|api[-_ ]?key)"
    r"(\s*[:=]\s*)(?:Bearer\s+|Basic\s+)?[^\s\"',;\]}]+")

# Labelled key=value / "key": "value" pairs (signed query strings, JSON
# error bodies, form data).
_KEY_VALUE = re.compile(
    r"(?i)\b(signature|api[_-]?key|apikey|secret|passphrase"
    r"|access[_-]?token|refresh[_-]?token|token|password)"
    r"([\"']?\s*[:=]\s*[\"']?)[^\s\"'&,;\]}]+")

# https://user:password@host
_URL_USERINFO = re.compile(r"(://[^/\s:@]+:)[^@\s/]+(@)")

# Bare long tokens with no surviving label: 64-char hex signatures and
# 64-char alphanumeric API keys, plus base64 signatures (43 chars + pad).
_LONG_HEX = re.compile(r"\b[0-9a-fA-F]{64}\b")
_LONG_ALNUM = re.compile(r"\b[A-Za-z0-9]{64}\b")
_B64_SIGNATURE = re.compile(r"\b[A-Za-z0-9+/]{43}={1,2}(?![A-Za-z0-9+/=])")


def _known_values(known_values: Optional[Iterable[str]]) -> list:
    values = []
    for value in known_values or ():
        if value and len(str(value)) >= 4:
            values.append(str(value))
    for name, value in os.environ.items():
        if value and len(value) >= 8 and _ENV_CREDENTIAL_NAME.search(name):
            values.append(value)
    # Longest first so a value containing another is redacted whole.
    return sorted(set(values), key=len, reverse=True)


def scrub_secrets(text, known_values: Optional[Iterable[str]] = None) -> str:
    """Return ``text`` with every recognisable secret redacted.

    ``known_values`` are credential values the caller already holds
    (venue key/secret/passphrase); they are redacted literally wherever
    they appear, including URL-encoded form. Never raises.
    """
    try:
        out = "" if text is None else str(text)
        for value in _known_values(known_values):
            out = out.replace(value, REDACTED)
            quoted = urllib.parse.quote_plus(value)
            if quoted != value:
                out = out.replace(quoted, REDACTED)
        out = _HEADER.sub(r"\1\2" + REDACTED, out)
        out = _KEY_VALUE.sub(r"\1\2" + REDACTED, out)
        out = _URL_USERINFO.sub(r"\1" + REDACTED + r"\2", out)
        out = _LONG_HEX.sub(REDACTED, out)
        out = _LONG_ALNUM.sub(REDACTED, out)
        out = _B64_SIGNATURE.sub(REDACTED, out)
        return out
    except Exception:  # noqa: BLE001 - fail-safe: never leak, never crash
        return REDACTED
