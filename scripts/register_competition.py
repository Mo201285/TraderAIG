"""Managed-list helpers for the Host's `competitions.json` (cloud port).

CLOUD-ONLY STUB -- NOT the operator script. The full operator script
`scripts/register_competition.py` (the `register()` CLI the operator runs
on the Windows live stack) lives on main; the cloud backend never runs
it, has no Host and no worker to supervise, so the CLI is deliberately
not ported here.

Only the two pure helpers below are ported, verbatim from main, because
`accounts/mt5_registration.py` (ported verbatim from main @ e186046)
imports them for step 7 of `POST /accounts/mt5/register`. Keeping the
import -- and the service file -- byte-identical to main matters more
than the file's name: a future merge from main replaces this stub with
the real script without touching the service.

On this deployment the managed list is inert bookkeeping: the file is
written under the repo root (`/opt/traderaig/competitions.json`) and no
Host reads it here. The registration report still names the file and
the action, so the step stays visible rather than silently skipped.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict


def _load_managed_list(path: Path) -> Dict[str, Any]:
    """The managed list, or an empty one when the file is absent."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        return {"version": 1, "accounts": []}
    if not isinstance(data, dict):
        raise SystemExit(f"{path} is not a JSON object")
    if not isinstance(data.get("accounts"), list):
        data["accounts"] = []
    return data


def _upsert_managed_entry(data: Dict[str, Any], entry: Dict[str, Any],
                          path: Path) -> str:
    """Add or replace one entry in the managed list, and save it.

    Returns "added" or "updated". The Host reads this file every
    cycle, so a registration here is picked up without a restart.
    """
    accounts = data["accounts"]
    for i, existing in enumerate(accounts):
        if not isinstance(existing, dict):
            continue
        if str(existing.get("account_id") or "") == entry["account_id"]:
            accounts[i] = entry
            action = "updated"
            break
    else:
        accounts.append(entry)
        action = "added"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)
    return action
