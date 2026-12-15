"""Declared MT5 identity-verification state (entry unification step 2).

One explicit state per account, persisted on the registry row
(``accounts.verification_json``) and shown in the UI as a badge:

- ``verified`` -- the read-only MT5 identity probe confirmed the exact
  login/server (terminal fingerprint recorded).
- ``stored_unverified`` -- credentials (or a bare identity assertion)
  were stored without probe verification because the probe was
  disabled/absent on that deployment. This state BLOCKS every later
  step -- live consent and worker start -- until the device
  re-verifies the stored credentials through the probe.
- no record (``{}``) -- a legacy row written before this state
  existed. Unknown, never silently verified, and never
  retroactively blocked: existing live accounts keep running, and
  the step-3 migration tags them. Only an explicit
  ``stored_unverified`` blocks.

The probe switch (``TRADERAIG_MT5_PROBE``) is a deployment switch,
not a truth switch: turning it off never turns unverified into
verified, it forces the declared ``stored_unverified`` state.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

VERIFIED = "verified"
STORED_UNVERIFIED = "stored_unverified"

REASON_PROBE_DISABLED = "probe_disabled"
REASON_DIRECT_REGISTRATION = "direct_registration_no_credentials"


def verified_record(*, terminal_identity: str = "",
                    environment: Optional[str] = None) -> Dict[str, Any]:
    return {
        "schema": 1,
        "status": VERIFIED,
        "reason": "",
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "terminal_identity": str(terminal_identity or ""),
        "account_environment": environment,
    }


def stored_unverified_record(reason: str) -> Dict[str, Any]:
    return {
        "schema": 1,
        "status": STORED_UNVERIFIED,
        "reason": str(reason or REASON_PROBE_DISABLED),
        "verified_at": None,
        "terminal_identity": "",
        "account_environment": None,
        "declared_at": datetime.now(timezone.utc).isoformat(),
    }


def status_of(account: Optional[Dict[str, Any]]) -> str:
    """The declared status on an account dict ("" = legacy/unknown)."""
    if not isinstance(account, dict):
        return ""
    record = account.get("verification")
    if isinstance(record, dict):
        return str(record.get("status") or "")
    return ""


def is_stored_unverified(account: Optional[Dict[str, Any]]) -> bool:
    return status_of(account) == STORED_UNVERIFIED


def persist(repo: Any, account_id: str, record: Dict[str, Any]) -> bool:
    """Write the state through the registry repo when it supports it.

    Test fakes that predate the state simply have no setter; the
    production repository always does. Returns whether it persisted.
    """
    setter = getattr(repo, "set_verification", None)
    if setter is None or not account_id:
        return False
    return bool(setter(account_id, record))


def update_managed_entry(account_id: str, status: str, *,
                         competitions_file: Optional[Path] = None
                         ) -> Dict[str, Any]:
    """Reflect the state in the Host's managed list, preserving fields.

    A ``stored_unverified`` entry is held down (``enabled: False``);
    a later ``verified`` re-enables it only when the hold was the
    verification hold -- an operator's own disable is never undone
    by a re-verification. No entry (ordinary account, cloud) is a
    truthful no-op.
    """
    from accounts.mt5_registration import DEFAULT_COMPETITIONS_FILE

    path = (Path(competitions_file) if competitions_file is not None
            else DEFAULT_COMPETITIONS_FILE)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"action": "absent", "enabled": None}
    if not isinstance(data, dict) or not isinstance(
            data.get("accounts"), list):
        return {"action": "absent", "enabled": None}
    for entry in data["accounts"]:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("account_id") or "") != str(account_id):
            continue
        previous = str(entry.get("verification") or "")
        entry["verification"] = status
        if status == STORED_UNVERIFIED:
            entry["enabled"] = False
        elif status == VERIFIED and previous == STORED_UNVERIFIED:
            entry["enabled"] = True
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(path)
        return {"action": "updated", "enabled": bool(entry.get("enabled"))}
    return {"action": "absent", "enabled": None}
