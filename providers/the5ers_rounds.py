"""Read-only The5ers rounds feed: the public contests page, parsed.

Fetches https://the5ers.com/trading-competition/ on demand (trusted host
only, same discipline as the public contest reference), parses the listed
competitions, and reports the current + next Top 100 weekly round. A failed
fetch serves the last-known payload flagged stale; it never invents a
round.

The running round is not listed on the page once it starts (the page lists
rounds open for sign-up), so it is derived from the listed next round using
the provider's published weekly cadence (a new round every Wednesday 10:00
server time, round id = start date YYMMDD): the running round is the one
that started exactly one week before the listed next round. The derivation
is labelled on the payload; if no next round is listed, there is no current
round either. The running round's registrant count is not published on the
page, so it is reported as null rather than guessed.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from http.client import IncompleteRead
from urllib.request import Request

from providers.the5ers_reference import (
    SOURCE_URL,
    _MAX_RESPONSE_BYTES,
    _VisibleText,
    _open_public_url,
)

_PROGRAM_TOP100 = "Top 100 Weekly"
_FIELD_CAPACITY_TOP100 = 20_000

_SECTION_START = "Latest competitions"
_ENTRY_RE = re.compile(
    r"Start\s+(?P<start>\d{1,2}/\d{1,2}/\d{4})\s+Duration\s+"
    r"(?P<duration>\d+)\s+(?P<unit>days?|hours?)\s+Participants\s+"
    r"(?P<registrants>[\d,]+)/(?P<capacity>[\d,]+)"
)
_ROUND_ID_RE = re.compile(r"Contest\s+(?P<round_id>\d{6})")

_LAST_KNOWN: dict | None = None
_LAST_SUCCESS_AT: str | None = None


def reset_rounds_cache() -> None:
    """Test hook: forget the last-known payload."""
    global _LAST_KNOWN, _LAST_SUCCESS_AT
    _LAST_KNOWN = None
    _LAST_SUCCESS_AT = None


def _server_utc_offset_hours(on: datetime) -> int:
    # Provider FAQ: server time is GMT+2 in winter, GMT+3 in summer.
    return 2 if on.month in (11, 12, 1, 2, 3) else 3


def _window(start_date: datetime, duration_value: int,
            duration_unit: str) -> dict:
    """Round window in server time, UTC and Cairo.

    Rounds start 10:00 server time (provider FAQ). Cairo is UTC+2 in
    December, so the Cairo wall-clock matches the server wall-clock in
    winter; both are reported explicitly rather than assumed equal.
    Underscore keys are datetimes for classification and are stripped from
    the public payload.
    """
    offset = _server_utc_offset_hours(start_date)
    server_tz = timezone(timedelta(hours=offset))
    start_server = datetime(
        start_date.year, start_date.month, start_date.day, 10, 0,
        tzinfo=server_tz)
    if duration_unit.startswith("hour"):
        end_server = start_server + timedelta(hours=duration_value)
    else:
        end_server = start_server + timedelta(days=duration_value)
    cairo_tz = timezone(timedelta(hours=2))
    return {
        "start_server": start_server.isoformat(),
        "end_server": end_server.isoformat(),
        "start_utc": start_server.astimezone(timezone.utc).isoformat().replace(
            "+00:00", "Z"),
        "end_utc": end_server.astimezone(timezone.utc).isoformat().replace(
            "+00:00", "Z"),
        "start_cairo": start_server.astimezone(cairo_tz).isoformat(),
        "end_cairo": end_server.astimezone(cairo_tz).isoformat(),
        "server_utc_offset_hours": offset,
        "_start_dt": start_server,
        "_end_dt": end_server,
    }


def _parse_listed_competitions(text: str) -> list[dict]:
    start = text.find(_SECTION_START)
    if start < 0:
        raise ValueError("public contests page did not list competitions")
    section = text[start + len(_SECTION_START):]
    entries: list[dict] = []
    for chunk in section.split(" Sign up "):
        chunk = chunk.strip()
        if not chunk:
            continue
        match = _ENTRY_RE.search(chunk)
        if match is None:
            continue
        name = chunk[:match.start()].strip()
        start_date = datetime.strptime(match.group("start"), "%m/%d/%Y")
        duration_value = int(match.group("duration"))
        duration_unit = match.group("unit")
        registrants = int(match.group("registrants").replace(",", ""))
        capacity = int(match.group("capacity").replace(",", ""))
        round_match = _ROUND_ID_RE.search(name)
        round_id = round_match.group("round_id") if round_match else None
        entries.append({
            "name": name,
            "round_id": round_id,
            "program": _PROGRAM_TOP100 if round_id else "special",
            "duration_value": duration_value,
            "duration_unit": duration_unit,
            "registrants": registrants,
            "capacity": capacity,
            "registration_open": registrants < capacity,
            "window": _window(start_date, duration_value, duration_unit),
        })
    return entries


def _status_for(entry: dict, now: datetime) -> str:
    if now < entry["window"]["_start_dt"]:
        return "open"
    if now < entry["window"]["_end_dt"]:
        return "running"
    return "ended"


def _public_window(window: dict) -> dict:
    return {key: value for key, value in window.items()
            if not key.startswith("_")}


def _entry_public(entry: dict, *, status: str,
                  derived: bool = False) -> dict:
    public = {key: value for key, value in entry.items()
              if not key.startswith("_")}
    public["window"] = _public_window(entry["window"])
    public["start"] = entry["window"]["_start_dt"].strftime("%Y-%m-%d")
    public["status"] = status
    if derived:
        public["derived"] = True
        public["derivation"] = (
            "weekly Wednesday cadence: the running round started exactly "
            "one week before the listed next round")
    return public


def _build_payload(listed: list[dict], now: datetime) -> dict:
    top100 = sorted(
        (entry for entry in listed if entry["round_id"]),
        key=lambda entry: entry["window"]["_start_dt"])
    next_round = None
    for entry in top100:
        if entry["window"]["_start_dt"] > now:
            next_round = entry
            break
    current_round = None
    if next_round is not None:
        current_start = (
            next_round["window"]["_start_dt"] - timedelta(days=7))
        if current_start <= now < next_round["window"]["_start_dt"]:
            current_round = {
                "name": "Top 100 | Contest "
                        + current_start.strftime("%y%m%d"),
                "round_id": current_start.strftime("%y%m%d"),
                "program": _PROGRAM_TOP100,
                "duration_value": next_round["duration_value"],
                "duration_unit": next_round["duration_unit"],
                "registrants": None,
                "capacity": _FIELD_CAPACITY_TOP100,
                "registration_open": False,
                "window": _window(
                    current_start, next_round["duration_value"],
                    next_round["duration_unit"]),
            }
    fetched_at = now.isoformat().replace("+00:00", "Z")
    return {
        "ok": True,
        "provider": "The5ers",
        "program": _PROGRAM_TOP100,
        "source_url": SOURCE_URL,
        "fetched_at": fetched_at,
        "last_successful_fetch_at": fetched_at,
        "stale": False,
        "current": (_entry_public(current_round, status="running",
                                  derived=True)
                    if current_round is not None else None),
        "next": (_entry_public(next_round, status="open")
                 if next_round is not None else None),
        "listed": [_entry_public(entry, status=_status_for(entry, now))
                   for entry in listed],
        "is_authorisation": False,
        "policy_imported": False,
        "trade_authority": "risk/governor.py",
    }


def _fetch_rounds_live(at: datetime) -> dict:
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
                "public contests page response was incomplete"
            ) from exc
    if len(raw) > _MAX_RESPONSE_BYTES:
        raise ValueError("public contests page exceeded the response size limit")
    parser = _VisibleText()
    parser.feed(raw.decode("utf-8", errors="replace"))
    text = " ".join(" ".join(parser.parts).split())
    if "contest" not in text.casefold():
        raise ValueError("response did not match the public contests page")
    listed = _parse_listed_competitions(text)
    if not listed:
        raise ValueError("public contests page listed no competitions")
    return _build_payload(listed, at)


def fetch_rounds(now: datetime | None = None) -> dict:
    """Fetch the rounds feed; serve the last-known payload flagged stale.

    On a failed fetch, the cached payload is returned with `stale: true`
    and `last_error`; with no cached payload the failure is raised so the
    route can answer 503. A round is never invented.
    """
    global _LAST_KNOWN, _LAST_SUCCESS_AT
    at = now or datetime.now(timezone.utc)
    try:
        payload = _fetch_rounds_live(at)
    except (OSError, TimeoutError, ValueError) as exc:
        if _LAST_KNOWN is not None:
            stale = dict(_LAST_KNOWN)
            stale["stale"] = True
            stale["last_error"] = str(exc)
            return stale
        raise
    _LAST_KNOWN = payload
    _LAST_SUCCESS_AT = payload["fetched_at"]
    return payload
