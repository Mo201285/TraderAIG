"""The managed account list (``competitions.json``), shared readers.

The list lives in ``competitions.json`` in the repo root (written by
``scripts/register_competition.py --apply``) and is re-read on every
use, so a registration is picked up without a restart. A missing,
unreadable, or malformed file is not a failure: the caller gets an
empty list, and a single bad entry is skipped, not fatal -- so a bad
config can never take the live desk down. This is the same contract
as ``HostSupervisor._load_managed_accounts``; the difference is that
this reader preserves the entry's ``symbols`` (the worker engine's
configured universe), which the Host's loader drops.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

COMPETITIONS_FILENAME = "competitions.json"


def managed_accounts_path() -> Path:
    """Where the managed account list lives."""
    override = os.getenv("TRADERAIG_COMPETITIONS_FILE", "").strip()
    if override:
        return Path(override)
    repo_root = Path(__file__).resolve().parent.parent
    return repo_root / COMPETITIONS_FILENAME


def symbols_from(value: Any) -> List[str]:
    """A symbol list from a list or a comma-separated string."""
    if value is None:
        return []
    if isinstance(value, str):
        return [s.strip().upper() for s in value.split(",") if s.strip()]
    if isinstance(value, (list, tuple)):
        return [str(s).strip().upper() for s in value if str(s).strip()]
    return []


def load_managed_accounts(
        path: Optional[Any] = None) -> List[Dict[str, Any]]:
    """The managed account list, validated, or [] when absent.

    Each entry carries ``account_id`` / ``login`` / ``server`` /
    ``status`` / ``program`` / ``competition_type`` /
    ``terminal_path`` / ``enabled`` / ``symbols`` (a list, possibly
    empty). Entries without an account id, login, or server are
    skipped.
    """
    file_path = Path(path) if path is not None else managed_accounts_path()
    try:
        raw = json.loads(file_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(raw, dict):
        return []
    entries = raw.get("accounts")
    if not isinstance(entries, list):
        return []
    accounts: List[Dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        account_id = str(entry.get("account_id") or "").strip()
        login = str(entry.get("login") or "").strip()
        server = str(entry.get("server") or "").strip()
        if not account_id or not login or not server:
            continue
        accounts.append({
            "account_id": account_id,
            "login": login,
            "server": server,
            "status": str(entry.get("status") or "active"),
            "program": str(entry.get("program") or ""),
            "competition_type": str(entry.get("competition_type") or ""),
            "terminal_path": str(entry.get("terminal_path") or "").strip(),
            "enabled": bool(entry.get("enabled", True)),
            "symbols": symbols_from(entry.get("symbols")),
        })
    return accounts


def managed_account_entry(account_id: str,
                          path: Optional[Any] = None
                          ) -> Optional[Dict[str, Any]]:
    """One managed entry by its full id or its 8-char prefix, or None."""
    wanted = str(account_id or "").strip()
    if not wanted:
        return None
    for entry in load_managed_accounts(path):
        full = str(entry["account_id"])
        if wanted == full or wanted == full[:8]:
            return entry
    return None


__all__ = ["COMPETITIONS_FILENAME", "load_managed_accounts",
           "managed_account_entry", "managed_accounts_path",
           "symbols_from"]
