"""The unified read-only clearance index (step 1 of the approved design).

One reader that loads the clearance files and answers "what strategies are
cleared now, across all venues?" -- with per-venue / per-account
attribution, and with the gaps stated explicitly instead of papered over.

Read-only: this module never writes a file, never migrates a document, and
never changes a clearance decision. A file that fails the unified schema
(``operations/recommendation_schema.py``) contributes zero entries and is
listed in ``problems`` -- fail-closed, never silently dropped.

The two files (repo-relative)::

    files/cex-venue-retest/cleared_strategies.json
    files/december-competition/cleared_strategies.json

December's file was created in step 6 (``files/december-competition``):
BTCUSD v1/v3 active, USDCAD v7 revoked under the owner block. Its
clearance used to live only in the lab registry (paper stage), read as
``promotion_cleared`` via
``operations.live_engine.promotion_cleared_strategies()``. The index
reports the December gap (``DECEMBER_GAP``) only when the December
file cannot be read -- a missing or invalid file brings the gap back
(fail-closed), it never silently counts nothing. The file carries
both December accounts (``accounts``); the index annotates each entry
with ``_accounts`` and ``entries_for_account`` matches membership, so
both accounts resolve while December contributes 2 active entries
(and 1 revoked), not 4/2 by account.

The universe (design §2.2) is the pairs provider's 31 symbols
(``operations/pairs.yaml`` v3) plus the CEX rail (BTCUSDT, ETHUSDT), which
the pairs file itself declares out of scope for MT5. ``USDCNH`` stays
listed in ``pairs.yaml``; whether it is recommendable is decided by the
venue intersection (``recommendable_symbols``), mechanically: a venue that
does not offer it excludes it, a venue that does includes it. There is no
hardcoded exclusion list -- the intersection is the decision.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from operations import pairs_provider as pairs_provider
from operations.recommendation_schema import (
    ClearanceFileError,
    load_clearance_file,
)

#: The clearance files the index reads, repo-relative, in adoption order.
#: Paths resolve from the repo root (``Path(__file__).parents[1]``), never
#: from the working directory, so the index works from any checkout or
#: worktree -- the same convention as ``pairs_provider.pairs_config_path``.
DEFAULT_CLEARANCE_FILES = (
    "files/cex-venue-retest/cleared_strategies.json",
    "files/december-competition/cleared_strategies.json",
)

#: The December clearance file (step 6). Its gap (``DECEMBER_GAP``)
#: is reported only when this file is not successfully read.
DECEMBER_CLEARANCE_FILE = (
    "files/december-competition/cleared_strategies.json")

#: The CEX rail (design §2.2). Sourced from the CEX retest's cleared
#: assets (``files/cex-venue-retest/cleared_strategies.json``); the MT5
#: pairs file declares this rail out of scope for itself.
CEX_RAIL_SYMBOLS = ("BTCUSDT", "ETHUSDT")

#: December: reported as a gap only when its clearance file cannot be
#: read (missing, unreadable, or schema-invalid). ``registry_cleared``
#: names the strategies only as an audit-trail citation of the approved
#: design §2.2 -- the index does not compute them and does not count
#: them.
DECEMBER_GAP = {
    "program": "december",
    "accounts": ["1556265", "1848210"],
    "venue": "mt5",
    "broker": "FTTrading",
    "server": "FTTrading-Server",
    "status": "missing",
    "reason": (
        "The December clearance file (files/december-competition/"
        "cleared_strategies.json, step 6) could not be read: its "
        "clearance is recorded only in the lab registry (paper stage) "
        "and read as promotion_cleared via "
        "operations.live_engine.promotion_cleared_strategies(). The "
        "index counts no December entries until the file reads."
    ),
    "registry_cleared": [
        "btcusd:ict_liquidity_sweep_reversal:v1",
        "btcusd:ict_liquidity_sweep_reversal:v3",
        "usdcad:ict_liquidity_sweep_reversal:v7",
    ],
    "registry_cleared_note": (
        "Per the approved design §2.2. Named here for the audit trail only; "
        "these are NOT counted as file entries."
    ),
    "governor_blocked": ["usdcad:ict_liquidity_sweep_reversal:v7"],
    "governor_blocked_note": (
        "config/governance_blocks.json: owner block, 2026-12-10, no expiry "
        "(USDCAD v7 loss, ticket 62248004). Since the 2026-12-23 "
        "single-source repair, promotion_cleared_strategies() excludes "
        "actively blocked ids, so the registry-stage label and the "
        "governor veto can no longer contradict each other; this index "
        "still only reports the block, it does not apply it. "
        "config/clearance/*.json provisioning files (empty at linking) "
        "and account_strategy_bindings (empty) are not clearance "
        "sources: clearance truth is registry stage minus active "
        "governance blocks, mirrored in the December/CEX files."
    ),
}


def repo_root() -> Path:
    """The repo root (``operations/`` is one level below it)."""
    return Path(__file__).resolve().parents[1]


def sha256_file(path: Any) -> str:
    """Hex SHA-256 of a file, for the audit trail of what was read."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass
class ClearanceFileResult:
    """One file's read: its entries (if valid) or its problems (if not)."""

    source_path: str
    account: Optional[str] = None
    accounts: Optional[List[str]] = None
    venue: Optional[str] = None
    broker: Optional[str] = None
    server: Optional[str] = None
    sha256: Optional[str] = None
    ok: bool = False
    problems: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    entries: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class ClearanceIndex:
    """The aggregated view: every active/revoked entry, every problem,
    every gap. ``active_entries`` / ``revoked_entries`` carry the index
    annotations ``_source_file``, ``_account``, ``_accounts``, ``_venue``,
    ``_broker`` and ``_server`` (underscore keys are index provenance,
    never part of the file). ``_accounts`` is the file's ``accounts``
    list when present, else ``[_account]``."""

    files: List[ClearanceFileResult] = field(default_factory=list)
    active_entries: List[Dict[str, Any]] = field(default_factory=list)
    revoked_entries: List[Dict[str, Any]] = field(default_factory=list)
    problems: List[str] = field(default_factory=list)
    gaps: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def active_count(self) -> int:
        """Active entries across all files."""
        return len(self.active_entries)

    @property
    def revoked_count(self) -> int:
        """Revoked entries across all files."""
        return len(self.revoked_entries)

    def entries_for_account(self, account: Any) -> List[Dict[str, Any]]:
        """Active entries adopted for one account (login or profile id).

        A file may adopt one entry for several accounts (December:
        ``accounts``); membership in ``_accounts`` is the match, so
        both December accounts resolve while the entry is counted
        once."""
        account = str(account)
        out = []
        for entry in self.active_entries:
            accounts = entry.get("_accounts")
            if accounts is None:
                accounts = [entry.get("_account")]
            if account in [str(a) for a in accounts]:
                out.append(entry)
        return out

    def entries_for_venue(self, venue: Any) -> List[Dict[str, Any]]:
        """Active entries on one venue (``mt5`` / ``match-trader`` /
        ``cex``)."""
        venue = str(venue)
        return [e for e in self.active_entries
                if str(e.get("_venue")) == venue]

    def active_strategy_ids(self) -> List[str]:
        """Strategy ids of the active entries, in index order."""
        return [str(e.get("strategy_id")) for e in self.active_entries]


def load_clearance_index(
        paths: Optional[List[str]] = None,
        root: Any = None) -> ClearanceIndex:
    """Load the clearance files and aggregate them into one index.

    ``paths`` are repo-relative (default ``DEFAULT_CLEARANCE_FILES``);
    ``root`` is the repo root (default ``repo_root()``). A file that is
    missing, unreadable, or schema-invalid contributes zero entries and
    its problem is recorded in ``index.problems`` -- the index never
    raises for one bad file, and never hides it. The December gap is
    reported only when the December file is not successfully read
    (not in ``paths``, or its read failed): fail-closed, never silent.
    """
    base = Path(root) if root is not None else repo_root()
    index = ClearanceIndex(gaps=[])
    for rel in (list(paths) if paths is not None
                else list(DEFAULT_CLEARANCE_FILES)):
        path = base / rel
        result = ClearanceFileResult(source_path=str(rel))
        try:
            data, notes = load_clearance_file(path)
        except ClearanceFileError as exc:
            result.problems = [f"{rel}: {exc}"]
            index.problems.extend(result.problems)
            index.files.append(result)
            continue
        result.ok = True
        result.account = data.get("account")
        accounts = data.get("accounts")
        if isinstance(accounts, list) and accounts:
            result.accounts = [str(a) for a in accounts]
        result.venue = data.get("venue")
        result.broker = data.get("broker")
        result.server = data.get("server")
        result.notes = list(notes)
        try:
            result.sha256 = sha256_file(path)
        except OSError:
            result.sha256 = None
        for entry in data.get("cleared", []):
            annotated = dict(entry)
            annotated["_source_file"] = str(rel)
            annotated["_account"] = data.get("account")
            annotated["_accounts"] = (
                list(result.accounts) if result.accounts
                else [data.get("account")])
            annotated["_venue"] = data.get("venue")
            annotated["_broker"] = data.get("broker")
            annotated["_server"] = data.get("server")
            result.entries.append(annotated)
            if entry.get("status") == "active":
                index.active_entries.append(annotated)
            elif entry.get("status") == "revoked":
                index.revoked_entries.append(annotated)
        index.files.append(result)
    december_ok = any(
        result.ok and result.source_path == DECEMBER_CLEARANCE_FILE
        for result in index.files)
    if not december_ok:
        index.gaps.append(dict(DECEMBER_GAP))
    return index


def load_universe() -> List[str]:
    """The recommendation universe (design §2.2): 33 symbols.

    The pairs provider's 31 (``operations/pairs.yaml`` v3, file order)
    plus the CEX rail (BTCUSDT, ETHUSDT). Listing here is a research
    ceiling only: a symbol in the universe is not recommendable until a
    strategy is cleared for it on a venue that offers it.
    """
    symbols = list(pairs_provider.provider_symbols())
    for sym in CEX_RAIL_SYMBOLS:
        if sym not in symbols:
            symbols.append(sym)
    return symbols


def recommendable_symbols(universe: Any, offered: Any) -> List[str]:
    """The universe a venue actually offers: ``universe ∩ offered``.

    ``offered`` is the venue's offered set (e.g. from ``symbols_get``).
    A symbol the venue does not offer is excluded mechanically -- that is
    how USDCNH, which stays listed in ``pairs.yaml`` v3, is excluded on a
    venue that does not offer it, and included on one that does. The
    function never raises and never guesses: an empty offered set yields
    no symbols.
    """
    offered_set = {str(sym or "").strip().upper()
                   for sym in (offered or [])}
    offered_set.discard("")
    out: List[str] = []
    for sym in (universe or []):
        cleaned = str(sym or "").strip().upper()
        if cleaned and cleaned in offered_set and cleaned not in out:
            out.append(cleaned)
    return out
