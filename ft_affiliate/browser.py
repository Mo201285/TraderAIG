from __future__ import annotations

import json
import time
from pathlib import Path
from urllib.error import URLError
from urllib.parse import parse_qsl, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .config import Config
from .models import ParsedPage
from .parser import ParseError, parse_visible_page


class BrowserError(RuntimeError):
    """A safe, user-facing Chrome DevTools collection failure."""


_PAGE_URL = ("https", "app.fortraders.com", "/trading/affiliate")
_PAGE_PARAMS = {
    "page",
    "pagenumber",
    "page_number",
    "pageindex",
    "page_index",
    "offset",
    "limit",
}
_EXTRACTOR = Path(__file__).with_name("affiliate_extract.js")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        return None


def _validate_affiliate_url(url: str) -> str:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise BrowserError("Only the authenticated ForTraders affiliate page is allowed") from exc
    if (
        parts.scheme,
        (parts.hostname or "").lower(),
        parts.path,
    ) != _PAGE_URL or parts.username or parts.password or parts.fragment or port not in {None, 443}:
        raise BrowserError("Only the authenticated ForTraders affiliate page is allowed")
    query_keys = [key.casefold() for key, _ in parse_qsl(parts.query)]
    if any(key not in _PAGE_PARAMS for key in query_keys) or len(query_keys) != len(set(query_keys)):
        raise BrowserError("Affiliate page URL contains an unsupported query parameter")
    return url


def _validate_pagination_url(url: str, current: str) -> str:
    candidate = _validate_affiliate_url(url)
    if sorted(parse_qsl(urlsplit(candidate).query)) == sorted(
        parse_qsl(urlsplit(current).query)
    ):
        raise BrowserError("Affiliate pagination did not advance")
    return candidate


def _targets(endpoint: str) -> list[dict[str, object]]:
    try:
        opener = build_opener(ProxyHandler({}), _NoRedirect)
        request = Request(endpoint + "/json/list", method="GET")
        with opener.open(request, timeout=5) as response:
            data = json.loads(response.read(2_000_000))
    except (OSError, URLError, ValueError) as exc:
        raise BrowserError("Cannot reach local Chrome DevTools") from exc
    if not isinstance(data, list):
        raise BrowserError("Chrome DevTools returned an invalid target list")
    return [item for item in data if isinstance(item, dict) and item.get("type") == "page"]


def _cdp_call(connection: object, command_id: int, method: str, params: dict[str, object]) -> dict:
    connection.send(
        json.dumps(
            {"id": command_id, "method": method, "params": params},
            separators=(",", ":"),
        )
    )
    while True:
        try:
            message = json.loads(connection.recv(timeout=15))
        except (OSError, ValueError) as exc:
            raise BrowserError("Chrome DevTools command failed") from exc
        if message.get("id") != command_id:
            continue
        if "error" in message:
            raise BrowserError("Chrome DevTools rejected a visible-page read")
        return message.get("result", {})


def _evaluate(connection: object, command_id: int, expression: str) -> object:
    result = _cdp_call(
        connection,
        command_id,
        "Runtime.evaluate",
        {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": True,
            "userGesture": False,
        },
    )
    value = result.get("result", {}).get("value")
    if value is None:
        exception = result.get("exceptionDetails")
        if exception:
            raise BrowserError("Visible affiliate-page extraction failed")
    return value


def collect_visible_pages(config: Config) -> list[ParsedPage]:
    try:
        from websockets.sync.client import connect
    except ImportError as exc:
        raise BrowserError("The declared websockets dependency is unavailable") from exc

    targets = _targets(config.browser_endpoint)
    matching = []
    for target in targets:
        target_url = target.get("url")
        if isinstance(target_url, str):
            try:
                _validate_affiliate_url(target_url)
            except BrowserError:
                continue
            matching.append((target, target_url))
    if not matching:
        raise BrowserError("Open the authenticated ForTraders affiliate page in Chrome first")
    target, initial_url = matching[0]
    ws_url = target.get("webSocketDebuggerUrl")
    if not isinstance(ws_url, str):
        raise BrowserError("Chrome DevTools target has no debugger connection")
    try:
        ws_parts = urlsplit(ws_url)
        endpoint_parts = urlsplit(config.browser_endpoint)
        ws_port = ws_parts.port or 80
        endpoint_port = endpoint_parts.port or 80
    except ValueError as exc:
        raise BrowserError("Chrome DevTools target is not a local page") from exc
    if (
        ws_parts.scheme != "ws"
        or ws_parts.hostname not in {"127.0.0.1", "localhost", "::1"}
        or ws_parts.username
        or ws_parts.password
        or ws_parts.query
        or ws_parts.fragment
        or ws_port != endpoint_port
        or not ws_parts.path.startswith("/devtools/page/")
    ):
        raise BrowserError("Chrome DevTools target is not a local page")
    try:
        extractor = _EXTRACTOR.read_text(encoding="utf-8")
        with connect(ws_url, open_timeout=5, close_timeout=2, max_size=2_000_000) as connection:
            command_id = 1
            _cdp_call(connection, command_id, "Page.enable", {})
            command_id += 1
            current_url = initial_url
            visited: set[str] = set()
            pages: list[ParsedPage] = []
            while True:
                if current_url in visited or len(visited) >= 100:
                    raise BrowserError("Affiliate pagination contains a loop or exceeds 100 pages")
                visited.add(current_url)
                actual_url = _evaluate(connection, command_id, "location.href")
                command_id += 1
                if not isinstance(actual_url, str) or _validate_affiliate_url(actual_url) != current_url:
                    raise BrowserError("Chrome navigated away from the requested affiliate page")
                deadline = time.monotonic() + 10
                while True:
                    raw = _evaluate(connection, command_id, extractor)
                    command_id += 1
                    if not isinstance(raw, dict):
                        raise BrowserError("Visible affiliate-page extraction returned invalid data")
                    if raw.get("error") != "visible_commission_table_not_recognized":
                        break
                    if time.monotonic() >= deadline:
                        raise ParseError("Visible commission table is missing required columns")
                    time.sleep(0.25)
                if raw.get("error"):
                    raise ParseError("Visible commission table is missing required columns")
                if raw.get("unsupported_next_button"):
                    raise BrowserError("Pagination exposes a Next button without a safe link")
                page = parse_visible_page(raw)
                pages.append(page)
                next_url = page.next_url
                if not next_url:
                    break
                next_url = _validate_pagination_url(next_url, current_url)
                nav = _cdp_call(connection, command_id, "Page.navigate", {"url": next_url})
                command_id += 1
                if nav.get("errorText"):
                    raise BrowserError("Chrome could not open the next affiliate page")
                current_url = next_url
                time.sleep(0.75)
            return pages
    except BrowserError:
        raise
    except ParseError:
        raise
    except Exception as exc:
        raise BrowserError("Chrome DevTools collection failed") from exc
