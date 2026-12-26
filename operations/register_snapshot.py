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
lot sizes and risk amounts never leave. Account logins never
leave either: the site bucket is CloudFront-public, so anyone
with the snapshot URL can read it, and a short numeric login
would be trivially recoverable even as a truncated hash (the
candidate space is tiny). Each account group is keyed by a
deterministic alias (``حساب-أ``, ``حساب-ب``, ... in sorted-login
order) instead, totals stay per account and never combined
(the December rule), and any login string appearing in free
text is replaced by its alias. An alias is stable while the
account set is unchanged; a new account that sorts earlier
renumbers later aliases, which is display-only. Internal alert
ids become a truncated SHA-256
``card_id`` so the space can dedupe/key cards without the raw id.

Schema 3 (2026-12-25, Mohamed phase-0 decision): the public
snapshot carries counts and status tallies only, per alias. Card
detail (entry/stop/target/outcome/R) no longer leaves in the
public object; it stays in the authenticated register. The
``new``/``finished`` keys remain as empty lists so older readers
degrade to counts instead of crashing.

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

SNAPSHOT_SCHEMA = 3

#: The publisher runs every 5 minutes; three missed runs is stale.
STALE_AFTER_SECONDS = 900

_ALIAS_LETTERS = "أبجدهوزحطيكلمنسعفصقرشتثخذضظغ"


def account_alias(index: int) -> str:
    """Deterministic display alias for the index-th account."""
    if 0 <= index < len(_ALIAS_LETTERS):
        return "حساب-" + _ALIAS_LETTERS[index]
    return "حساب-%d" % (index + 1)


def _alias_map(logins) -> Dict[str, str]:
    return {str(login): account_alias(i)
            for i, login in enumerate(logins)}


def alias_by_sorted_login(pairs) -> Dict[str, str]:
    """{key: alias} with aliases assigned in sorted-login order.

    ``pairs`` is an iterable of ``(key, login)``. The alias order
    is defined over logins (the register snapshot contract), so a
    producer keyed by an opaque account id must sort by the login
    it resolved, never by the id itself: device account ids are
    uuids whose sort order is arbitrary against the logins, which
    inverted حساب-أ/حساب-ب in the trips mirror (proven live
    2026-12-18). Ties break on the key for determinism.
    """
    ordered = sorted(
        {(str(key), str(login)) for key, login in pairs if key},
        key=lambda pair: (pair[1], pair[0]))
    return {key: account_alias(i) for i, (key, _login)
            in enumerate(ordered)}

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


def _scrub_text(value: Any,
                aliases: Optional[Dict[str, str]] = None) -> Any:
    """Free text with emails, paths and account logins removed.

    Logins are replaced by their alias wherever they appear as a
    standalone token, so a login quoted in a condition, reason or
    readiness note cannot ride along. Nested lists/dicts are
    scrubbed recursively; numbers pass through untouched.
    """
    if isinstance(value, dict):
        return {_scrub_text(k, aliases): _scrub_text(v, aliases)
                for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub_text(v, aliases) for v in value]
    if not isinstance(value, str):
        return value
    text = _EMAIL_RE.sub("[redacted]", value)
    text = _PATH_RE.sub("[redacted]", text)
    for login, alias in sorted((aliases or {}).items(),
                               key=lambda kv: -len(kv[0])):
        if not login:
            continue
        text = re.sub(
            r"(?<![0-9A-Za-z_-])" + re.escape(login) +
            r"(?![0-9A-Za-z_-])", alias, text)
    return text


def _card_id(payload: Dict[str, Any]) -> str:
    raw = str(payload.get("alert_id") or payload.get("key") or "")
    if not raw:
        raw = "%s|%s|%s" % (payload.get("strategy_id") or "",
                             payload.get("symbol") or "",
                             payload.get("issued_at") or "")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _allow(source: Dict[str, Any], fields,
           aliases: Optional[Dict[str, str]] = None
           ) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for field in fields:
        if field in source and source[field] is not None:
            out[field] = _scrub_text(source[field], aliases)
    return out


def _entry_logins(entry: Any) -> list:
    """Account identifiers an entry carries (group key, payload)."""
    found = []
    if isinstance(entry, dict):
        for holder in (entry, entry.get("payload")):
            if isinstance(holder, dict):
                acct = holder.get("account")
                if acct is not None and str(acct) not in found:
                    found.append(str(acct))
    return found


def sanitize_card(entry: Dict[str, Any],
                  aliases: Optional[Dict[str, str]] = None,
                  account_alias: Optional[str] = None
                  ) -> Dict[str, Any]:
    """One register entry -> one snapshot card (allowlist only).

    ``aliases`` maps every login in the feed to its display
    alias; without it the entry's own account is aliased alone,
    so a direct call still never emits a login.
    """
    if aliases is None:
        aliases = _alias_map(_entry_logins(entry))
    payload = entry.get("payload") if isinstance(entry, dict) else None
    if not isinstance(payload, dict):
        payload = entry if isinstance(entry, dict) else {}
    card = _allow(payload, CARD_FIELDS, aliases)
    if "timeframe" not in card:
        ref = payload.get("bar_window_ref")
        if isinstance(ref, dict) and ref.get("timeframe"):
            card["timeframe"] = _scrub_text(
                str(ref["timeframe"]), aliases)
    card["card_id"] = _card_id(payload)
    # The alias rides on every card itself, not only the group
    # heading: a card lifted out of its section must still say
    # which account it belongs to. Lots/risk amounts stay behind
    # (public bucket); the authenticated register shows them from
    # the device record.
    if account_alias:
        card["account_alias"] = account_alias
    else:
        for login in _entry_logins(entry):
            if login in aliases:
                card["account_alias"] = aliases[login]
                break
    reason = payload.get("reason")
    decision = reason.get("decision") if isinstance(reason, dict) else None
    # Always named: a missing source decision is "unknown", never
    # an absent field the reader must guess at.
    card["clearance_decision"] = _scrub_text(
        str(decision or "unknown"), aliases)
    outcome = payload.get("outcome")
    if isinstance(outcome, dict):
        card["outcome"] = _allow(outcome, OUTCOME_FIELDS, aliases)
    revocation = payload.get("revocation")
    if isinstance(revocation, dict):
        card["revocation"] = _allow(
            revocation, REVOCATION_FIELDS, aliases)
    readiness = entry.get("readiness") if isinstance(entry, dict) else None
    if isinstance(readiness, dict):
        card["readiness"] = {
            "overall": _scrub_text(
                str(readiness.get("overall") or "unknown"), aliases),
            "conditions": {
                _scrub_text(str(k), aliases):
                _scrub_text(str(v), aliases) for k, v in
                (readiness.get("conditions") or {}).items()
            },
            "reasons": {
                _scrub_text(str(k), aliases):
                _scrub_text(str(v), aliases) for k, v in
                (readiness.get("reasons") or {}).items()
            },
        }
        for code, state in card["readiness"]["conditions"].items():
            if state == "unknown" and not card["readiness"]["reasons"].get(code):
                card["readiness"]["reasons"][code] = (
                    "readiness_reason_unavailable")
    countdown = entry.get("countdown") if isinstance(entry, dict) else None
    if isinstance(countdown, dict):
        card["countdown"] = {
            "text": _scrub_text(
                str(countdown.get("text") or "unknown"), aliases),
            "expired": bool(countdown.get("expired")),
        }
    return card


def sanitize_under_review(item: Dict[str, Any],
                          aliases: Optional[Dict[str, str]] = None
                          ) -> Dict[str, Any]:
    out = _allow(item if isinstance(item, dict) else {},
                 UNDER_REVIEW_FIELDS, aliases)
    evidence = out.get("evidence")
    if isinstance(evidence, dict):
        out["evidence"] = _allow(evidence, EVIDENCE_FIELDS, aliases)
    return out


#: Feed problem text -> public reason code. Raw problem text can
#: carry filesystem paths, so only these named codes leave.
_PROBLEM_REASON_RULES = (
    ("registry file not found", "under_review_registry_unavailable"),
    ("registry unreadable", "under_review_registry_unreadable"),
    ("clearance index unreadable", "clearance_index_unavailable"),
    ("persistence is unavailable", "persistence_unavailable"),
)


def problem_reasons(problems) -> list:
    """Sanitized reason codes for feed problems (never raw text)."""
    reasons = []
    for problem in problems or []:
        text = str(problem)
        code = "feed_problem"
        for needle, mapped in _PROBLEM_REASON_RULES:
            if needle in text:
                code = mapped
                break
        if code not in reasons:
            reasons.append(code)
    return reasons


def _status_tally(entries) -> Dict[str, int]:
    """{status: count} for one section; outcome status wins."""
    tally: Dict[str, int] = {}
    for entry in entries or []:
        payload = entry.get("payload") if isinstance(entry, dict) else None
        if not isinstance(payload, dict):
            payload = entry if isinstance(entry, dict) else {}
        outcome = payload.get("outcome")
        status = None
        if isinstance(outcome, dict):
            status = outcome.get("status")
        status = status or payload.get("status") or "unknown"
        key = re.sub(r"[^A-Za-z0-9_.-]", "_", str(status))[:64]
        tally[key] = tally.get(key, 0) + 1
    return dict(sorted(tally.items()))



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
    groups = feed.get("accounts") or {}
    # Group keys first (sorted: alias order is deterministic and
    # independent of feed ordering), then any stray account id an
    # entry carries, so its login is scrubbed from free text too
    # without renumbering the real groups.
    ordered = sorted(str(acct) for acct in groups)
    extras = set()
    for group in groups.values():
        if isinstance(group, dict):
            for entry in (group.get("new") or []) + \
                    (group.get("finished") or []):
                extras.update(_entry_logins(entry))
    ordered += sorted(extras.difference(ordered))
    aliases = _alias_map(ordered)
    accounts: Dict[str, Any] = {}
    for acct in sorted(str(a) for a in groups):
        group = groups.get(acct)
        if group is None:
            group = next((g for k, g in groups.items()
                          if str(k) == acct), {})
        group = group if isinstance(group, dict) else {}
        new_entries = group.get("new") or []
        finished_entries = group.get("finished") or []
        accounts[aliases[acct]] = {
            # Schema 3: counts/status only. Empty card lists keep
            # older readers on counts instead of crashing them.
            "new": [],
            "finished": [],
            "counts": {"new": len(new_entries),
                       "finished": len(finished_entries)},
            "status_counts": {
                "new": _status_tally(new_entries),
                "finished": _status_tally(finished_entries),
            },
        }
    return {
        "snapshot_schema": SNAPSHOT_SCHEMA,
        "schema": feed.get("schema"),
        "generated_at": _scrub_text(feed.get("generated_at"),
                                     aliases),
        "published_at": _iso_utc(moment),
        "stale_after_seconds": STALE_AFTER_SECONDS,
        "accounts": accounts,
        "under_review": [],
        "under_review_count": len(feed.get("under_review") or []),
        "problems_count": len(feed.get("problems") or []),
        "problems_reasons": problem_reasons(feed.get("problems")),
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


#: Keys that must never appear on a public snapshot card.
FORBIDDEN_CARD_KEYS = ("account", "login", "lots", "risk_usd",
                       "server", "alert_id")

#: Card-detail keys that must never appear anywhere in the public
#: schema-3 snapshot (counts/status only, Mohamed 2026-12-25).
FORBIDDEN_DETAIL_KEYS = (
    "entry", "entry_range", "entry_price", "stop_loss",
    "take_profit_1", "take_profit_2", "outcome", "invalidation",
    "realised_r", "unrealised_r",
)


def validate_snapshot_contract(snapshot: Dict[str, Any]) -> list:
    """Named contract problems; empty means publishable.

    The publisher runs on the cloud host on its own deploy cadence,
    so a stale cloud copy once kept emitting pre-fix cards while
    device+site were current. This contract makes that class of
    drift fail loudly at publish time instead of silently serving
    cards with missing account/clearance/readiness fields.
    """
    problems = []
    if not isinstance(snapshot, dict):
        return ["snapshot_not_an_object"]
    if snapshot.get("snapshot_schema") != SNAPSHOT_SCHEMA:
        problems.append("snapshot_schema_mismatch")
    accounts = snapshot.get("accounts")
    if not isinstance(accounts, dict):
        return problems + ["accounts_missing"]
    def _detail_keys(node):
        found = []
        if isinstance(node, dict):
            for key, value in node.items():
                if key in FORBIDDEN_DETAIL_KEYS:
                    found.append(key)
                found.extend(_detail_keys(value))
        elif isinstance(node, list):
            for value in node:
                found.extend(_detail_keys(value))
        return found

    for key in sorted(set(_detail_keys(accounts))):
        problems.append("public_detail_field:%s" % key)
    if snapshot.get("under_review"):
        problems.append("under_review_detail_present")
    for alias, group in accounts.items():
        if not isinstance(group, dict):
            problems.append("group_not_an_object:%s" % alias)
            continue
        counts = group.get("counts") or {}
        status_counts = group.get("status_counts") or {}
        for section in ("new", "finished"):
            tally = status_counts.get(section)
            if not isinstance(tally, dict):
                problems.append(
                    "status_counts_missing:%s:%s" % (alias, section))
            elif sum(int(v or 0) for v in tally.values()) != int(
                    counts.get(section) or 0):
                problems.append(
                    "status_counts_mismatch:%s:%s" % (alias, section))
            if group.get(section):
                problems.append(
                    "public_cards_present:%s:%s" % (alias, section))
            for card in group.get(section) or []:
                if not isinstance(card, dict):
                    problems.append("card_not_an_object:%s" % alias)
                    continue
                if card.get("account_alias") != alias:
                    problems.append("account_alias_missing:%s" % alias)
                if not card.get("clearance_decision"):
                    problems.append(
                        "clearance_decision_missing:%s" % alias)
                for key in FORBIDDEN_CARD_KEYS:
                    if key in card:
                        problems.append(
                            "forbidden_field:%s:%s" % (alias, key))
                readiness = card.get("readiness")
                if section == "new" and isinstance(readiness, dict):
                    reasons = readiness.get("reasons") or {}
                    for code, state in (
                            readiness.get("conditions") or {}).items():
                        if state == "unknown" and not reasons.get(code):
                            problems.append(
                                "readiness_reason_missing:%s:%s"
                                % (alias, code))
    return problems
