"""Phase-1 operator panels: counts/status only, closed payload schema.

Design: hidden_files/site-integration/phase1-operator-design-2026-12-26.md
(approved 2026-12-26). Seven read-only panels behind a server-verified
Cognito ``operator`` claim (the claim check itself lives in
``operations/api.py`` + ``governance/cognito_auth.py``; this module only
builds payloads).

Rules enforced here, structurally rather than by review:

* **Snapshot-count pattern.** Dynamic panels read count/status JSON snapshot
  files from ``TRADERAIG_OPERATOR_PANELS_DIR`` (one ``<panel>.json`` per
  panel) published internally by existing collectors. This module never
  connects to a trading device, an orders database, or MT5. A missing or
  unreadable snapshot is ``unavailable`` with a named reason -- never zero,
  never the last value dressed as current.
* **Closed schema.** Every payload carries only its panel's allowlisted
  fields. A snapshot file containing a forbidden key (identifiers on every
  panel; performance keys on the flow-split panel, whose interim-outcome
  blindness is sealed) fails that panel closed as ``unavailable`` instead of
  leaking the field. The simulation panel is the one deliberate exception:
  its PF figures are a published, finished verdict (design section 5.2),
  not an interim outcome.
* **Freshness is server-computed** from the source ``as_of`` and the
  panel's ``stale_after_seconds``: ``fresh|stale|unavailable|fixed``.
  Old data never looks live.
* **Aliases only.** No account number, balance, order id, or position price
  exists in any payload shape here.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

PANEL_IDS = (
    "flow-split",
    "simulation",
    "dec28-readouts",
    "generation-loops",
    "bf1-shadow",
    "scalping-collector",
    "register-snapshot",
)

# Identifier keys forbidden in EVERY panel payload, at any depth.
FORBIDDEN_IDENTIFIER_KEYS = frozenset({
    "account_id", "account_number", "login", "balance", "equity",
    "order_id", "ticket", "position_id", "deal_id",
})

# Performance keys additionally forbidden on the flow-split panel: the
# sealed study design (990d552c) bans interim outcome peeking, so the API
# payload itself must not carry them -- UI hiding would be a leak waiting
# for browser devtools.
FLOW_SPLIT_FORBIDDEN_KEYS = frozenset({
    "pnl", "pf", "profit_factor", "expectancy", "net", "result",
    "entry_price", "stop_price", "target_price", "r_multiple",
})

# Per-panel stale thresholds (design section 5) and snapshot file names.
_STALE_AFTER = {
    "flow-split": 900,            # collector 5m; stale after 15m
    "simulation": None,           # fixed document
    "dec28-readouts": None,       # fixed until verdicts publish
    "generation-loops": 86400,    # dated counts; stale after 24h
    "bf1-shadow": 1800,           # collector 15m; stale after 30m
    "scalping-collector": 300,    # collector 60s; stale after 5m
    "register-snapshot": 900,     # snapshot stale_after_seconds=900
}

# Allowlisted snapshot fields per dynamic panel. Anything else in a
# snapshot file is dropped; a forbidden key fails the panel closed.
_SNAPSHOT_FIELDS = {
    "flow-split": (
        "window_start", "candidates_v3", "candidates_v1", "vetoes",
        "venue_rejected", "taken_p1_records", "closes_count",
        "eligible_days_completed", "chain_records", "chain_ok",
        "last_cycle_at", "gaps_count", "version_stop",
        "minimums", "cap_days",
    ),
    "bf1-shadow": (
        "closed_virtual_trades", "net_r_price_only", "open_virtual",
        "measuring_since", "gate_days_required", "gate_trades_required",
        "gate_completes_around", "validity_review_around",
        "last_record_at", "gap_minutes",
    ),
    "scalping-collector": (
        "tick_records_total", "records_by_venue_symbol", "chain_ok",
        "chain_records", "last_run_at", "gaps_count", "storage_bytes",
        "schedule_seconds", "okx_records_total", "okx_chain_ok",
    ),
    "register-snapshot": (
        "accounts", "problems_count", "problem_reasons",
        "under_review_count", "snapshot_schema",
    ),
    "generation-loops": (
        "bf_registry", "template_index", "bf_slots_empty", "bf_slots_total",
        "nc_registry", "nc_slots_empty", "nc_slots_total",
        "production_strategies", "survivors", "holdout_opened", "note",
    ),
}

# Fixed panels: published documents, dated, never refreshed in place.
_FIXED_PANELS: Dict[str, Dict[str, Any]] = {
    "simulation": {
        "as_of": "2026-12-25T20:36:00+02:00",
        "source": "v3 bleed simulation results 2026-12-25 (sealed protocol "
                  "d7ddbfeb)",
        "data": {
            "verdict": "P1_dead",
            "protocol_sha256_prefix": "d7ddbfeb",
            "pf_by_alias": {"حساب-أ": 0.891, "حساب-ب": 0.742},
            "split_24_25_pf_by_alias": {"حساب-أ": 0.589, "حساب-ب": 0.579},
            "baseline_reproduced": True,
            "variants_reported": 15,
            "frame": "in_sample_consistency_only",
            "note": "finished document; a new simulation is a new sealed "
                    "document, never a threshold retry on the same data",
        },
    },
    "dec28-readouts": {
        "as_of": "2026-12-25T13:08:42+02:00",
        "source": "sealed readout criteria 7c4f5e42 (2026-12-25)",
        "data": {
            "criteria_sha256_prefix": "7c4f5e42",
            "guards_readout_at": "2026-12-28T22:06:16+02:00",
            "brightfunded_readout_at": "2026-12-28T22:25:00+02:00",
            "verdict_vocabulary": [
                "PASS_integrity", "INCONCLUSIVE_sample",
                "FAIL_integrity", "MATERIAL_deviation",
            ],
            "guards_sample_gate": {
                "min_high_impact_events": 3,
                "min_entry_add_decisions_in_window": 20,
            },
            "verdict": None,
            "verdict_state": "not_due_yet",
            "note": "no live blocking or automation is authorized by the "
                    "seal; post-numbers criteria edits are post-hoc",
        },
    },
}


def _panels_dir() -> str:
    return os.getenv("TRADERAIG_OPERATOR_PANELS_DIR", "").strip()


def _parse_as_of(value: Any) -> Optional[float]:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value.strip():
        text = value.strip().replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    return None


def _forbidden_key(panel: str, node: Any) -> Optional[str]:
    forbidden = FORBIDDEN_IDENTIFIER_KEYS
    if panel == "flow-split":
        forbidden = forbidden | FLOW_SPLIT_FORBIDDEN_KEYS
    if isinstance(node, dict):
        for key, value in node.items():
            if str(key).lower() in forbidden:
                return str(key)
            found = _forbidden_key(panel, value)
            if found:
                return found
    elif isinstance(node, list):
        for item in node:
            found = _forbidden_key(panel, item)
            if found:
                return found
    return None


def validate_payload(panel: str, payload: Dict[str, Any]) -> Optional[str]:
    """Return the first forbidden key in a payload, or None if clean.

    Used by the route as a last structural gate and by tests as the
    pre-publish schema check (design section 6).
    """
    return _forbidden_key(panel, payload)


def _freshness(panel: str, as_of_epoch: Optional[float],
               now: float) -> str:
    stale_after = _STALE_AFTER.get(panel)
    if stale_after is None:
        return "fixed"
    if as_of_epoch is None:
        return "unavailable"
    return "stale" if now - as_of_epoch > stale_after else "fresh"


def _envelope(panel: str, *, as_of: Any, source: str,
              data: Optional[Dict[str, Any]], now: float,
              unavailable_reason: Optional[str] = None) -> Dict[str, Any]:
    as_of_epoch = _parse_as_of(as_of)
    freshness = ("unavailable" if unavailable_reason
                 else _freshness(panel, as_of_epoch, now))
    payload: Dict[str, Any] = {
        "panel": panel,
        "as_of": as_of,
        "source": source,
        "freshness": freshness,
        "stale_after_seconds": _STALE_AFTER.get(panel),
        "data": data,
    }
    if unavailable_reason:
        payload["unavailable_reason"] = unavailable_reason
    return payload


def _snapshot_panel(panel: str, now: float) -> Dict[str, Any]:
    directory = _panels_dir()
    if not directory:
        return _envelope(
            panel, as_of=None,
            source="operator panel snapshot file (not configured)",
            data=None, now=now,
            unavailable_reason="snapshot_dir_not_configured")
    path = os.path.join(directory, f"{panel}.json")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except FileNotFoundError:
        return _envelope(
            panel, as_of=None, source=f"snapshot file {panel}.json",
            data=None, now=now,
            unavailable_reason="snapshot_file_missing")
    except (OSError, ValueError):
        return _envelope(
            panel, as_of=None, source=f"snapshot file {panel}.json",
            data=None, now=now,
            unavailable_reason="snapshot_file_unreadable")
    if not isinstance(raw, dict):
        return _envelope(
            panel, as_of=None, source=f"snapshot file {panel}.json",
            data=None, now=now,
            unavailable_reason="snapshot_not_an_object")
    bad = _forbidden_key(panel, raw)
    if bad:
        # Fail closed by name: a snapshot carrying a forbidden field is a
        # producer bug to fix, not a field to silently strip and serve.
        return _envelope(
            panel, as_of=raw.get("as_of"),
            source=str(raw.get("source") or f"snapshot file {panel}.json"),
            data=None, now=now,
            unavailable_reason=f"snapshot_forbidden_key:{bad}")
    allowed = _SNAPSHOT_FIELDS.get(panel, ())
    data = {key: raw[key] for key in allowed if key in raw}
    return _envelope(
        panel, as_of=raw.get("as_of"),
        source=str(raw.get("source") or f"snapshot file {panel}.json"),
        data=data, now=now)


def panel_payload(panel: str, *, now: Optional[float] = None
                  ) -> Optional[Dict[str, Any]]:
    """One panel's closed-schema payload, or None for an unknown panel."""
    if panel not in PANEL_IDS:
        return None
    current = time.time() if now is None else float(now)
    fixed = _FIXED_PANELS.get(panel)
    if fixed is not None:
        return _envelope(panel, as_of=fixed["as_of"],
                         source=fixed["source"],
                         data=dict(fixed["data"]), now=current)
    return _snapshot_panel(panel, current)
