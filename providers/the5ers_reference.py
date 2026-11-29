"""Read-only public The5ers contest guidance.

This source describes the public weekly Top 100 contest, not the terms of
a specific round or account. It is returned for operator review and is
never imported into the challenge policy registry.
"""

from __future__ import annotations

from datetime import datetime, timezone
from http.client import IncompleteRead
from html.parser import HTMLParser
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import (
    HTTPRedirectHandler,
    Request,
    build_opener,
)

SOURCE_URL = "https://the5ers.com/trading-competition/"
_TRUSTED_HOST = "the5ers.com"
_MAX_RESPONSE_BYTES = 512_000
_MAX_TEXT_CHARS = 12_000


class _TrustedHostRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if (target.scheme != "https" or target.hostname != _TRUSTED_HOST
                or target.port not in (None, 443)):
            raise HTTPError(
                newurl, code, "redirect outside trusted The5ers host",
                headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _VisibleText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._ignored_depth = 0

    def handle_starttag(self, tag: str, _attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "noscript"}:
            self._ignored_depth += 1
        elif tag in {"br", "p", "div", "li", "h1", "h2", "h3"}:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript"} and self._ignored_depth:
            self._ignored_depth -= 1
        elif tag in {"br", "p", "div", "li", "h1", "h2", "h3"}:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if not self._ignored_depth:
            self.parts.append(data)


def _open_public_url(request: Request, timeout: int):
    opener = build_opener(_TrustedHostRedirectHandler())
    return opener.open(request, timeout=timeout)


def fetch_public_contest_reference() -> dict[str, object]:
    request = Request(
        SOURCE_URL,
        headers={
            "Accept": "text/html",
            "User-Agent": "TraderAIG-public-reference/1.0",
        },
    )
    with _open_public_url(request, timeout=8) as response:
        try:
            raw = response.read(_MAX_RESPONSE_BYTES + 1)
        except (IncompleteRead, OSError) as exc:
            raise ValueError(
                "public contest reference response was incomplete"
            ) from exc
    if len(raw) > _MAX_RESPONSE_BYTES:
        raise ValueError("public reference exceeded the response size limit")

    parser = _VisibleText()
    parser.feed(raw.decode("utf-8", errors="replace"))
    content = " ".join(" ".join(parser.parts).split())[:_MAX_TEXT_CHARS]
    if "contest" not in content.casefold():
        raise ValueError("response did not match the public contest guide")
    return {
        "ok": True,
        "source_url": SOURCE_URL,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "content": content,
        "reference_scope": "generic_public_contest_guidance",
        "is_authorisation": False,
        "policy_imported": False,
        "trade_authority": "risk/governor.py",
    }
