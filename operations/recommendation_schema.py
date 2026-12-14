"""The unified recommendation schema (step 1 of the approved design).

Step 1 is definition and read-only validation only: one binding schema for
the ``Recommendation`` object (design §2.6) and one binding schema for the
clearance file (design §1.2/§2.4). Nothing in this module evaluates, executes,
watches, or writes anything live; it only answers "does this document match
the shape every producer and consumer agreed on?".

The form follows the repo's established validation idiom (cf.
``operations/evaluator_chain.py`` ``validate_cleared`` / ``load_cleared``):
``validate_*`` returns ``(problems, notes)`` -- problems fail the document,
notes record tolerated variation -- and ``load_*`` raises a named error on a
failed read. No new framework, no pydantic: plain functions + explicit
checks, fail-closed (an unreadable or invalid document is an error, never
an empty result).

Two tiers, by design:

* **Enforced now.** The fields the step-10 chain already produces
  (``operations/evaluator_chain.py`` ``Recommendation.to_dict()``) and the
  fields all four real clearance files carry. A document missing one of
  these, or carrying a value outside its domain, is a problem.
* **Named, not yet enforced.** The §2.6 fields no producer emits yet
  (``broker``, ``family``, ``version``, ``variant_hash``, ``status``,
  ``source`` on a recommendation). Their absence is a note, not a problem;
  when present they are validated against their domain. They become
  required in step 2, when the evaluator chain is generalised. The schema
  names the full shape today so step 2 has something to bind to, without
  failing the producers that exist today.

Unknown keys are notes, never problems: the four clearance files already
differ in their per-venue extras (FundedNext repeats ``ev_r``/``pf`` at
entry level; CEX carries ``exchange``; FundingPips states no broker or
server), and the schema must accept the real files as they are. A typo in
a *required* key still fails, because the required key is then missing.

One deliberate exception, found by the first test run (2026-12-10):
per-entry ``venue`` is OPTIONAL, not required. The real FundedNext file
omits it on its entry; the top-level venue binds. That is the rule
``evaluator_chain.validate_cleared`` already documents, and the live
evaluator reads that file every 10 minutes -- calling it invalid would
be false. When an entry does state a venue, it must match the file's.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple

RECOMMENDATION_SCHEMA_VERSION = 1
CLEARANCE_SCHEMA_VERSION = 1

DIRECTIONS = ("long", "short")

#: Recommendation lifecycle (design §2.6). ``revoked`` is the state the
#: unified system adds: when a clearance is withdrawn or blocked, every
#: open/entered recommendation from that strategy on that account is
#: marked revoked with the reason and time, and is never measured after.
RECOMMENDATION_STATUSES = (
    "open", "entered", "won", "lost", "expired_open",
    "expired_untouched", "indeterminate", "revoked",
)

#: Fields the step-10 chain already produces today
#: (``operations/evaluator_chain.py`` ``Recommendation.to_dict()``). The key
#: must be present; ``condition`` and ``competition_max_lots`` may be null.
RECOMMENDATION_REQUIRED_FIELDS = (
    "strategy_id", "symbol", "direction", "entry", "entry_range",
    "entry_bar_time", "expires_at", "stop_loss", "sl_distance",
    "sl_distance_usd_per_lot", "risk_usd", "risk_pct_equity",
    "take_profit_1", "take_profit_2", "lots", "volume_min",
    "volume_max", "volume_step", "competition_max_lots",
    "commission_usd", "net_ev_usd", "reason", "invalidation",
    "condition", "key", "alert_id", "issued_at", "bar_window_ref",
    "account", "venue", "server",
)
RECOMMENDATION_NULLABLE_FIELDS = ("condition", "competition_max_lots")

#: Design §2.6 fields: optional in step 1, REQUIRED from step 2
#: (generalised evaluator chain). ``variant_hash`` may be null;
#: the rest must be non-empty strings when present.
RECOMMENDATION_STEP2_FIELDS = (
    "broker", "family", "version", "variant_hash", "status", "source",
)

#: Clearance-file top level (design §1.2/§2.4). ``venue`` is one of the
#: three rails; ``account`` is the login (or profile id) the clearance was
#: adopted for.
CLEARANCE_VENUES = ("mt5", "match-trader", "cex")
CLEARANCE_DECISIONS = ("cleared", "cleared_with_conditions")
CLEARANCE_STATUSES = ("active", "revoked")

#: Entry fields every real clearance file carries. ``condition``,
#: ``revocation_reason`` and ``revoked_at`` may be null; the rest may not.
# Per-entry ``venue`` is deliberately NOT required: the real FundedNext
# file omits it (the top-level venue binds). See the module docstring.
CLEARANCE_ENTRY_REQUIRED_FIELDS = (
    "strategy_id", "asset", "family", "decision", "status",
    "cleared_at", "cleared_by", "condition", "revocation_reason",
    "revoked_at", "evidence",
)
CLEARANCE_ENTRY_NULLABLE_FIELDS = (
    "condition", "revocation_reason", "revoked_at",
)

#: Optional entry fields: per-entry venue (when present it must match
#: the file venue; the FundedNext file omits it) and the FundedNext
#: entry-level ev_r / pf repeats.
CLEARANCE_ENTRY_OPTIONAL_FIELDS = ("venue", "ev_r", "pf")

#: Evidence fields every real clearance file carries. The per-venue extras
#: (``registry_stage``, ``mt5_leg`` / ``matchtrader_leg`` / ``cross_leg``)
#: are optional; anything else in ``evidence`` is a note, not a problem.
EVIDENCE_REQUIRED_FIELDS = (
    "bars_m1", "trades", "win_rate", "ev_r", "pf", "max_drawdown_r",
    "oos_ev", "walkforward", "survival", "gates_passed", "sensitivity",
    "variant_hash_match", "verdicts_file", "verdicts_sha256", "window_utc",
)

# Legacy id asset:family:vN; tagged generation id
# asset:family:vN:m15|h1 (lab-live ICT alignment 2026-12-14).
_STRATEGY_ID_RE = re.compile(
    r"^[a-z0-9]+:[a-z0-9_]+:v[0-9]+(:(m15|h1))?$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_FRACTION_RE = re.compile(r"^[0-9]+/[0-9]+$")
_SYMBOL_RE = re.compile(r"^[A-Z0-9]+$")


class ClearanceFileError(ValueError):
    """A clearance file could not be read or failed schema validation.

    ``reason`` is one of ``missing`` (no such file), ``unreadable`` (an
    OS/JSON failure) or ``invalid`` (the document fails the schema).
    """

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_iso8601(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


# ---------------------------------------------------------------------------
# Recommendation (§2.6)
# ---------------------------------------------------------------------------

_STR_FIELDS = (
    "strategy_id", "symbol", "direction", "entry_bar_time", "expires_at",
    "invalidation", "key", "alert_id", "issued_at", "account", "venue",
    "server",
)
_NUMBER_FIELDS = (
    "entry", "stop_loss", "sl_distance", "sl_distance_usd_per_lot",
    "risk_usd", "risk_pct_equity", "take_profit_1", "take_profit_2",
    "lots", "volume_min", "volume_max", "volume_step", "commission_usd",
    "net_ev_usd",
)


def validate_recommendation(data: Any) -> Tuple[List[str], List[str]]:
    """Validate one recommendation dict against the §2.6 canonical shape.

    Returns ``(problems, notes)``. A problem means the document does not
    match the schema; a note records a tolerated variation (an unknown key,
    or a step-2 field not produced yet). Business gates (signal freshness,
    net-EV positivity, the step-8 check) are NOT re-implemented here: the
    schema binds structure, the chain decides.
    """
    problems: List[str] = []
    notes: List[str] = []
    if not isinstance(data, dict):
        return ["recommendation is not an object"], notes
    for key in RECOMMENDATION_REQUIRED_FIELDS:
        if key not in data:
            problems.append(f"missing {key!r}")
    for key in _STR_FIELDS:
        if key in data and not _non_empty_str(data[key]):
            problems.append(f"{key!r} must be a non-empty string")
    for key in _NUMBER_FIELDS:
        if key in data and not _is_number(data[key]):
            problems.append(f"{key!r} must be a number")
    if "competition_max_lots" in data:
        value = data["competition_max_lots"]
        if value is not None and not _is_number(value):
            problems.append("'competition_max_lots' must be a number or null")
    if "condition" in data:
        value = data["condition"]
        if value is not None and not isinstance(value, str):
            problems.append("'condition' must be a string or null")
    if "reason" in data:
        if not isinstance(data["reason"], dict):
            problems.append("'reason' must be an object")
        elif not data["reason"]:
            problems.append("'reason' is empty: a recommendation carries "
                            "its clearance evidence")
    if "bar_window_ref" in data:
        if not isinstance(data["bar_window_ref"], dict):
            problems.append("'bar_window_ref' must be an object")
        elif not data["bar_window_ref"]:
            problems.append("'bar_window_ref' is empty: a recommendation "
                            "carries the bar window it was measured on")
    direction = data.get("direction")
    if isinstance(direction, str) and direction not in DIRECTIONS:
        problems.append(f"direction {direction!r} is not one of {DIRECTIONS}")
    symbol = data.get("symbol")
    if isinstance(symbol, str) and symbol != symbol.upper():
        problems.append(f"symbol {symbol!r} is not uppercase")
    entry_range = data.get("entry_range")
    if entry_range is not None:
        if (not isinstance(entry_range, (list, tuple))
                or len(entry_range) != 2
                or not all(_is_number(v) for v in entry_range)):
            problems.append("'entry_range' must be two numbers")
        elif entry_range[0] > entry_range[1]:
            problems.append("'entry_range' low is above high")
        elif _is_number(data.get("entry")) and not (
                entry_range[0] <= data["entry"] <= entry_range[1]):
            problems.append("'entry' is outside 'entry_range'")
    if _is_number(data.get("sl_distance")) and data["sl_distance"] <= 0:
        problems.append("'sl_distance' must be positive")
    if (_is_number(data.get("sl_distance_usd_per_lot"))
            and data["sl_distance_usd_per_lot"] <= 0):
        problems.append("'sl_distance_usd_per_lot' must be positive")
    if _is_number(data.get("lots")) and data["lots"] <= 0:
        problems.append("'lots' must be positive")
    if _is_number(data.get("risk_usd")) and data["risk_usd"] < 0:
        problems.append("'risk_usd' must not be negative")
    if (_is_number(data.get("risk_pct_equity"))
            and data["risk_pct_equity"] < 0):
        problems.append("'risk_pct_equity' must not be negative")
    if (_is_number(data.get("commission_usd"))
            and data["commission_usd"] < 0):
        problems.append("'commission_usd' must not be negative")
    if (_is_number(data.get("volume_min"))
            and _is_number(data.get("volume_max"))
            and data["volume_min"] > data["volume_max"]):
        problems.append("'volume_min' is above 'volume_max'")
    if _is_number(data.get("volume_step")) and data["volume_step"] <= 0:
        problems.append("'volume_step' must be positive")
    entry = data.get("entry")
    stop_loss = data.get("stop_loss")
    tp1 = data.get("take_profit_1")
    tp2 = data.get("take_profit_2")
    if (direction in DIRECTIONS and _is_number(entry)
            and _is_number(stop_loss) and _is_number(tp1)
            and _is_number(tp2)):
        if direction == "long":
            if stop_loss >= entry:
                problems.append("'stop_loss' must be below 'entry' "
                                "for a long")
            if tp1 <= entry:
                problems.append("'take_profit_1' must be above 'entry' "
                                "for a long")
            if tp2 <= tp1:
                problems.append("'take_profit_2' must be above "
                                "'take_profit_1'")
        else:
            if stop_loss <= entry:
                problems.append("'stop_loss' must be above 'entry' "
                                "for a short")
            if tp1 >= entry:
                problems.append("'take_profit_1' must be below 'entry' "
                                "for a short")
            if tp2 >= tp1:
                problems.append("'take_profit_2' must be below "
                                "'take_profit_1'")
    for key in ("entry_bar_time", "expires_at", "issued_at"):
        if key in data and not _is_iso8601(data[key]):
            problems.append(f"{key!r} is not an ISO-8601 timestamp")
    if (_non_empty_str(data.get("key"))
            and _non_empty_str(data.get("alert_id"))
            and data["alert_id"] != data["key"]):
        problems.append("'alert_id' must equal 'key' (chart-alerts §1)")
    for key in RECOMMENDATION_STEP2_FIELDS:
        if key not in data:
            # Step 2: the six fields are mandatory in every
            # Recommendation the generalised chain produces.
            # (``variant_hash`` may be null, but the field
            # itself must be present.) A record missing one
            # is a problem, not a note.
            problems.append(
                f"field {key!r} is missing; required from step 2")
            continue
        value = data[key]
        if key == "status":
            if value not in RECOMMENDATION_STATUSES:
                problems.append(
                    f"status {value!r} is not one of "
                    f"{RECOMMENDATION_STATUSES}")
        elif key == "variant_hash":
            if value is not None and not isinstance(value, str):
                problems.append("'variant_hash' must be a string or null")
        elif not _non_empty_str(value):
            problems.append(f"{key!r} must be a non-empty string")
    known = set(RECOMMENDATION_REQUIRED_FIELDS) | set(
        RECOMMENDATION_STEP2_FIELDS)
    for key in sorted(data):
        if key not in known:
            notes.append(f"unknown key {key!r} noted; not part of the "
                         "step-1 schema")
    return problems, notes


# ---------------------------------------------------------------------------
# Clearance file (§1.2/§2.4)
# ---------------------------------------------------------------------------

def _validate_evidence(evidence: Any,
                       prefix: str) -> Tuple[List[str], List[str]]:
    problems: List[str] = []
    notes: List[str] = []
    if not isinstance(evidence, dict):
        return [f"{prefix} 'evidence' must be an object"], notes
    for key in EVIDENCE_REQUIRED_FIELDS:
        if key not in evidence:
            problems.append(f"{prefix} evidence missing {key!r}")
    if "bars_m1" in evidence:
        if not _is_int(evidence["bars_m1"]) or evidence["bars_m1"] <= 0:
            problems.append(f"{prefix} evidence 'bars_m1' must be a "
                            "positive integer")
    if "trades" in evidence:
        if not _is_int(evidence["trades"]) or evidence["trades"] < 0:
            problems.append(f"{prefix} evidence 'trades' must be a "
                            "non-negative integer")
    for key in ("win_rate", "survival"):
        if key in evidence:
            value = evidence[key]
            if not _is_number(value) or not 0 <= value <= 1:
                problems.append(f"{prefix} evidence {key!r} must be a "
                                "number between 0 and 1")
    for key in ("ev_r", "pf", "max_drawdown_r", "oos_ev"):
        if key in evidence and not _is_number(evidence[key]):
            problems.append(f"{prefix} evidence {key!r} must be a number")
    for key in ("walkforward", "gates_passed"):
        if key in evidence:
            value = evidence[key]
            if not isinstance(value, str) or not _FRACTION_RE.match(value):
                problems.append(f"{prefix} evidence {key!r} must look like "
                                "'4/4'")
    sensitivity = evidence.get("sensitivity")
    if "sensitivity" in evidence:
        if not isinstance(sensitivity, dict):
            problems.append(f"{prefix} evidence 'sensitivity' must be an "
                            "object")
        else:
            for key in ("core_ok", "ev_r", "pf"):
                if key not in sensitivity:
                    problems.append(f"{prefix} evidence sensitivity "
                                    f"missing {key!r}")
            if ("core_ok" in sensitivity
                    and not isinstance(sensitivity["core_ok"], bool)):
                problems.append(f"{prefix} evidence sensitivity 'core_ok' "
                                "must be a boolean")
            for key in ("ev_r", "pf", "cost_r"):
                if (key in sensitivity
                        and not _is_number(sensitivity[key])):
                    problems.append(f"{prefix} evidence sensitivity "
                                    f"{key!r} must be a number")
    if "variant_hash_match" in evidence:
        value = evidence["variant_hash_match"]
        if value is not None and not isinstance(value, bool):
            problems.append(f"{prefix} evidence 'variant_hash_match' must "
                            "be a boolean or null")
    if "verdicts_file" in evidence:
        if not _non_empty_str(evidence["verdicts_file"]):
            problems.append(f"{prefix} evidence 'verdicts_file' must be a "
                            "non-empty string")
    if "verdicts_sha256" in evidence:
        value = evidence["verdicts_sha256"]
        if not isinstance(value, str) or not _SHA256_RE.match(value):
            problems.append(f"{prefix} evidence 'verdicts_sha256' must be "
                            "64 hex characters")
    if "window_utc" in evidence:
        if not _non_empty_str(evidence["window_utc"]):
            problems.append(f"{prefix} evidence 'window_utc' must be a "
                            "non-empty string")
    for key in ("registry_stage", "cross_leg"):
        if key in evidence and not isinstance(evidence[key], str):
            problems.append(f"{prefix} evidence {key!r} must be a string")
    if "mt5_leg" in evidence:
        value = evidence["mt5_leg"]
        if not isinstance(value, (str, dict)):
            problems.append(f"{prefix} evidence 'mt5_leg' must be a string "
                            "or an object")
    if "matchtrader_leg" in evidence:
        if not isinstance(evidence["matchtrader_leg"], dict):
            problems.append(f"{prefix} evidence 'matchtrader_leg' must be "
                            "an object")
    known = set(EVIDENCE_REQUIRED_FIELDS) | {
        "registry_stage", "mt5_leg", "matchtrader_leg", "cross_leg"}
    for key in sorted(evidence):
        if key not in known:
            notes.append(f"{prefix} evidence unknown key {key!r} noted; "
                         "not part of the step-1 schema")
    return problems, notes


def validate_clearance_file(data: Any) -> Tuple[List[str], List[str]]:
    """Validate one clearance file against the unified schema.

    Returns ``(problems, notes)``. This is the standalone (account-free)
    schema check: it binds the document's shape -- required fields, value
    domains, entry/file venue agreement, revoked/active consistency -- and
    does NOT scope the file to one account. The evaluator chain's
    ``validate_cleared`` remains the account-scoped check used at
    evaluation time; the two agree on the shared fields (strategy_id,
    asset, family, status, cleared_at, cleared_by, evidence) and this
    schema additionally binds ``decision``, ``condition``,
    ``revocation_reason`` / ``revoked_at`` and the evidence core, which all
    four real files carry.
    """
    problems: List[str] = []
    notes: List[str] = []
    if not isinstance(data, dict):
        return ["clearance file is not an object"], notes
    if not _non_empty_str(data.get("account")):
        problems.append("'account' must be a non-empty string")
    venue = data.get("venue")
    if not isinstance(venue, str) or venue not in CLEARANCE_VENUES:
        problems.append(f"'venue' must be one of {CLEARANCE_VENUES}")
    cleared = data.get("cleared")
    if not isinstance(cleared, list):
        problems.append("'cleared' must be a list")
        return problems, notes
    if not cleared:
        notes.append("'cleared' is empty: the file clears nothing")
    for key in ("broker", "server", "exchange"):
        if key in data:
            value = data[key]
            if value is not None and not isinstance(value, str):
                problems.append(f"{key!r} must be a string or null")
    if "draft" in data and not isinstance(data["draft"], bool):
        problems.append("'draft' must be a boolean")
    if "updated_at" in data and not isinstance(data["updated_at"], str):
        problems.append("'updated_at' must be a string")
    for i, entry in enumerate(cleared):
        prefix = f"cleared[{i}]"
        if not isinstance(entry, dict):
            problems.append(f"{prefix} must be an object")
            continue
        for key in CLEARANCE_ENTRY_REQUIRED_FIELDS:
            if key not in entry:
                problems.append(f"{prefix} missing {key!r}")
        strategy_id = entry.get("strategy_id")
        if (strategy_id is not None
                and (not isinstance(strategy_id, str)
                     or not _STRATEGY_ID_RE.match(strategy_id))):
            problems.append(f"{prefix} 'strategy_id' must look like "
                            "'asset:family:v1' or "
                            "'asset:family:v1:m15'")
        asset = entry.get("asset")
        if (asset is not None
                and (not isinstance(asset, str)
                     or not _SYMBOL_RE.match(asset))):
            problems.append(f"{prefix} 'asset' must be an uppercase symbol")
        if not _non_empty_str(entry.get("family")):
            problems.append(f"{prefix} 'family' must be a non-empty string")
        decision = entry.get("decision")
        if (decision is not None
                and decision not in CLEARANCE_DECISIONS):
            problems.append(f"{prefix} decision {decision!r} is not one of "
                            f"{CLEARANCE_DECISIONS}")
        status = entry.get("status")
        if status is not None and status not in CLEARANCE_STATUSES:
            problems.append(f"{prefix} status {status!r} is not one of "
                            f"{CLEARANCE_STATUSES}")
        if "cleared_at" in entry and not _is_iso8601(entry["cleared_at"]):
            problems.append(f"{prefix} 'cleared_at' is not an ISO-8601 "
                            "timestamp")
        if not _non_empty_str(entry.get("cleared_by")):
            problems.append(f"{prefix} 'cleared_by' must be a non-empty "
                            "string")
        for key in CLEARANCE_ENTRY_NULLABLE_FIELDS:
            if key in entry:
                value = entry[key]
                if value is not None and not isinstance(value, str):
                    problems.append(f"{prefix} {key!r} must be a string "
                                    "or null")
        if status == "revoked":
            if entry.get("revoked_at") is None:
                problems.append(f"{prefix} is revoked but 'revoked_at' "
                                "is null")
            if entry.get("revocation_reason") is None:
                problems.append(f"{prefix} is revoked but "
                                "'revocation_reason' is null")
        if status == "active":
            if entry.get("revoked_at") is not None:
                problems.append(f"{prefix} is active but 'revoked_at' is "
                                "set")
            if entry.get("revocation_reason") is not None:
                problems.append(f"{prefix} is active but "
                                "'revocation_reason' is set")
        entry_venue = entry.get("venue")
        if entry_venue is not None:
            if not isinstance(entry_venue, str):
                problems.append(f"{prefix} 'venue' must be a string")
            elif (isinstance(venue, str) and venue in CLEARANCE_VENUES
                    and entry_venue != venue):
                problems.append(f"{prefix} venue {entry_venue!r} does not "
                                f"match the file venue {venue!r}")
        for key in ("ev_r", "pf"):
            if key in entry:
                value = entry[key]
                if value is not None and not _is_number(value):
                    problems.append(f"{prefix} {key!r} must be a number "
                                    "or null")
        if "evidence" in entry:
            ev_problems, ev_notes = _validate_evidence(entry["evidence"],
                                                       prefix)
            problems.extend(ev_problems)
            notes.extend(ev_notes)
        known = (set(CLEARANCE_ENTRY_REQUIRED_FIELDS)
                 | set(CLEARANCE_ENTRY_OPTIONAL_FIELDS))
        for key in sorted(entry):
            if key not in known:
                notes.append(f"{prefix} unknown key {key!r} noted; not "
                             "part of the step-1 schema")
    known_top = {"account", "venue", "cleared", "updated_at", "broker",
                 "server", "exchange", "draft"}
    for key in sorted(data):
        if key not in known_top:
            notes.append(f"unknown top-level key {key!r} noted; not part "
                         "of the step-1 schema")
    return problems, notes


def load_clearance_file(path: Any) -> Tuple[Dict[str, Any], List[str]]:
    """Read one clearance file and return ``(document, notes)``.

    A missing, unreadable, corrupt, or schema-invalid file raises
    ``ClearanceFileError`` -- never an empty document: an unreadable
    clearance must never read as "nothing is cleared".
    """
    path = Path(str(path))
    if not path.exists():
        raise ClearanceFileError(
            "missing", f"clearance file {path} does not exist")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ClearanceFileError(
            "unreadable", f"clearance file unreadable: {exc}") from exc
    except ValueError as exc:
        raise ClearanceFileError(
            "invalid", f"clearance file corrupt: {exc}") from exc
    problems, notes = validate_clearance_file(data)
    if problems:
        raise ClearanceFileError(
            "invalid",
            f"clearance file {path} is invalid: {problems}")
    return data, notes
