"""Sanitized public snapshot of the recommendations register.

The register space cannot read ``GET /mirror/register``: the
endpoint is authenticated and CORS-restricted, and embedding a
token in a display surface would publish the credential with the
page. Instead a publisher (``scripts/publish_register_snapshot.py``,
run on the cloud host every 5 minutes) writes this sanitized
snapshot to the site bucket, and the space reads the snapshot URL.

Sanitization is an allowlist, never a denylist: a field reaches
the snapshot only if it is named here. Account credentials, owner
emails, internal alert ids, runner/source identity, server names,
lot sizes and risk amounts never leave. The account login stays:
it is the grouping key the register displays, totals are per
account and never combined (the December rule), and a login alone
grants nothing. Internal alert ids become a truncated SHA-256
``card_id`` so the space can dedupe/key cards without the raw id.

The snapshot is read-only display data. It governs nothing: no
clearance, promotion, consent or order can be derived from it,
and the cloud that publishes it never governs (standing rule).
``generated_at`` is the feed's own stamp, preserved verbatim;
``published_at`` is when this snapshot was built;
``stale_after_seconds`` tells the reader when to show the data as
stale instead of live. A stale snapshot is shown stale, never
silently presented as fresh.
"""

from __future__ import annotations

import hashlib
import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

SNAPSHOT_SCHEMA = 1

#: The publisher runs every 5 minutes; three missed runs is stale.
STALE_AFTER_SECONDS = 900

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PATH_RE = re.compile(r"(?:[A-Za-z]:\\|/)[^\s\"']*")

#: Payload fields a card may carry into the snapshot. Everything
#: else -- alert_id, key, account (the group key carries it),
#: server, runner, source, lots, risk_usd, commission, volume
#: bounds, bar_window_ref, content_hash, reason -- stays behind.
CARD_FIELDS = (
    "strategy_id", "symbol", "direction", "timeframe", "venue",
    "entry", "entry_range", "entry_bar_time", "issued_at",
    "expires_at", "stop_loss", "take_profit_1", "take_profit_2",
    "status", "condition", "invalidation",
)

#: Outcome fields that may leave. Bars and internal stamps stay.
OUTCOME_FIELDS = (
    "status", "r", "realised_r", "unrealised_r", "entry_price",
    "decided_at",
)

#: Revocation fields that may leave. ``revoked_by`` stays behind:
#: who revoked is governance identity, not display data.
REVOCATION_FIELDS = ("status", "reason", "revoked_at")

#: Under-review fields (already execution-free by construction in
#: the feed; allowlisted again here so a future feed field cannot
#: leak through the snapshot by accident).
UNDER_REVIEW_FIELDS = (
    "strategy_id", "asset", "family", "stage", "venue", "evidence",
)
EVIDENCE_FIELDS = (
    "trades", "win_rate", "ev_r", "profit_factor", "oos_ev",
    "walkforward", "survival", "max_drawdown_r",
)


def _iso_utc(moment: float) -> str:
    return datetime.fromtimestamp(
        float(moment), tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _scrub_text(value: Any) -> Any:
    """Free text with emails and filesystem paths removed."""
    if not isinstance(value, str):
        return value
    text = _EMAIL_RE.sub("[redacted]", value)
    return _PATH_RE.sub("[redacted]", text)


def _card_id(payload: Dict[str, Any]) -> str:
    raw = str(payload.get("alert_id") or payload.get("key") or "")
    if not raw:
        raw = "%s|%s|%s" % (payload.get("strategy_id") or "",
                             payload.get("symbol") or "",
                             payload.get("issued_at") or "")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _allow(source: Dict[str, Any], fields) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for field in fields:
        if field in source and source[field] is not None:
            out[field] = _scrub_text(source[field])
    return out


def sanitize_card(entry: Dict[str, Any]) -> Dict[str, Any]:
    """One register entry -> one snapshot card (allowlist only)."""
    payload = entry.get("payload") if isinstance(entry, dict) else None
    if not isinstance(payload, dict):
        payload = entry if isinstance(entry, dict) else {}
    card = _allow(payload, CARD_FIELDS)
    if "timeframe" not in card:
        ref = payload.get("bar_window_ref")
        if isinstance(ref, dict) and ref.get("timeframe"):
            card["timeframe"] = str(ref["timeframe"])
    card["card_id"] = _card_id(payload)
    outcome = payload.get("outcome")
    if isinstance(outcome, dict):
        card["outcome"] = _allow(outcome, OUTCOME_FIELDS)
    revocation = payload.get("revocation")
    if isinstance(revocation, dict):
        card["revocation"] = _allow(revocation, REVOCATION_FIELDS)
    readiness = entry.get("readiness") if isinstance(entry, dict) else None
    if isinstance(readiness, dict):
        card["readiness"] = {
            "overall": str(readiness.get("overall") or "unknown"),
            "conditions": {
                str(k): str(v) for k, v in
                (readiness.get("conditions") or {}).items()
            },
        }
    countdown = entry.get("countdown") if isinstance(entry, dict) else None
    if isinstance(countdown, dict):
        card["countdown"] = {
            "text": str(countdown.get("text") or "unknown"),
            "expired": bool(countdown.get("expired")),
        }
    return card


def sanitize_under_review(item: Dict[str, Any]) -> Dict[str, Any]:
    out = _allow(item if isinstance(item, dict) else {},
                 UNDER_REVIEW_FIELDS)
    evidence = out.get("evidence")
    if isinstance(evidence, dict):
        out["evidence"] = _allow(evidence, EVIDENCE_FIELDS)
    return out


def build_snapshot(feed: Dict[str, Any], *, now: Optional[float] = None
                   ) -> Dict[str, Any]:
    """The sanitized snapshot of one register feed.

    Per-account groups and counts are preserved exactly as the
    feed built them -- never combined, never recomputed from a
    different source. ``problems`` text stays behind (it can carry
    filesystem paths); only its count leaves.
    """
    moment = float(now) if now is not None else time.time()
    feed = feed if isinstance(feed, dict) else {}
    accounts: Dict[str, Any] = {}
    for acct, group in (feed.get("accounts") or {}).items():
        group = group if isinstance(group, dict) else {}
        new_cards = [sanitize_card(e) for e in group.get("new") or []]
        finished = [sanitize_card(e)
                    for e in group.get("finished") or []]
        accounts[str(acct)] = {
            "new": new_cards,
            "finished": finished,
            "counts": {"new": len(new_cards),
                       "finished": len(finished)},
        }
    return {
        "snapshot_schema": SNAPSHOT_SCHEMA,
        "schema": feed.get("schema"),
        "generated_at": feed.get("generated_at"),
        "published_at": _iso_utc(moment),
        "stale_after_seconds": STALE_AFTER_SECONDS,
        "accounts": accounts,
        "under_review": [sanitize_under_review(i)
                         for i in feed.get("under_review") or []],
        "problems_count": len(feed.get("problems") or []),
    }


def snapshot_is_stale(snapshot: Dict[str, Any], *,
                      now: Optional[float] = None) -> bool:
    """True when the snapshot is older than its stale budget.

    An unparseable or missing ``published_at`` is stale: freshness
    is never guessed (the register's unknown rule).
    """
    moment = float(now) if now is not None else time.time()
    raw = (snapshot or {}).get("published_at")
    if not isinstance(raw, str) or not raw.strip():
        return True
    try:
        published = datetime.fromisoformat(
            raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return True
    if published.tzinfo is None:
        published = published.replace(tzinfo=timezone.utc)
    budget = float((snapshot or {}).get("stale_after_seconds")
                   or STALE_AFTER_SECONDS)
    return (moment - published.timestamp()) > budget
