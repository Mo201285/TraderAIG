"""The unified read-only clearance index (step 1 of the approved design).

One reader that loads the clearance files and answers "what strategies are
cleared now, across all venues?" -- with per-venue / per-account
attribution, and with the gaps stated explicitly instead of papered over.

Read-only: this module never writes a file, never migrates a document, and
never changes a clearance decision. A file that fails the unified schema
(``operations/recommendation_schema.py``) contributes zero entries and is
listed in ``problems`` -- fail-closed, never silently dropped.

The four files (repo-relative, cf. the Wednesday precedent committed in
``634e32a``)::

    files/fundingpips-monthly-competition/cleared_strategies.json
    files/fundednext-december-competition/cleared_strategies.json
    files/wednesday-day-of-checklist/cleared_strategies.json
    files/cex-venue-retest/cleared_strategies.json

December has NO clearance file (its clearance lives in the lab registry,
paper stage, read as ``promotion_cleared`` via
``operations.live_engine.promotion_cleared_strategies()``). The index
reports that as a gap (``DECEMBER_GAP``) and counts no December entries --
it never invents them. The unified December file is created in step 6.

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
    "files/fundingpips-monthly-competition/cleared_strategies.json",
    "files/fundednext-december-competition/cleared_strategies.json",
    "files/wednesday-day-of-checklist/cleared_strategies.json",
    "files/cex-venue-retest/cleared_strategies.json",
)

#: The CEX rail (design §2.2). Sourced from the CEX retest's cleared
#: assets (``files/cex-venue-retest/cleared_strategies.json``); the MT5
#: pairs file declares this rail out of scope for itself.
CEX_RAIL_SYMBOLS = ("BTCUSDT", "ETHUSDT")

#: December: the program with clearance but no clearance file. Reported,
#: never counted. ``registry_cleared`` names the strategies only as an
#: audit-trail citation of the approved design §2.2 -- the index does not
#: compute them and does not count them.
DECEMBER_GAP = {
    "program": "december",
    "accounts": ["1556265", "1848210"],
    "venue": "mt5",
    "broker": "FTTrading",
    "server": "FTTrading-Server",
    "status": "missing",
    "reason": (
        "December has no clearance file: its clearance lives in the lab "
        "registry (paper stage) and is read as promotion_cleared via "
        "operations.live_engine.promotion_cleared_strategies(). The unified "
        "file is created in step 6; until then the index counts no December "
        "entries."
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
        "(USDCAD v7 loss, ticket 62248004). The block is a governor gate, "
        "not a clearance state; the index does not apply it."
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
    annotations ``_source_file``, ``_account``, ``_venue``, ``_broker``
    and ``_server`` (underscore keys are index provenance, never part of
    the file)."""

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
        """Active entries adopted for one account (login or profile id)."""
        account = str(account)
        return [e for e in self.active_entries
                if str(e.get("_account")) == account]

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
    always reported: step 1 has no December file to read.
    """
    base = Path(root) if root is not None else repo_root()
    index = ClearanceIndex(gaps=[dict(DECEMBER_GAP)])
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
            annotated["_venue"] = data.get("venue")
            annotated["_broker"] = data.get("broker")
            annotated["_server"] = data.get("server")
            result.entries.append(annotated)
            if entry.get("status") == "active":
                index.active_entries.append(annotated)
            elif entry.get("status") == "revoked":
                index.revoked_entries.append(annotated)
        index.files.append(result)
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
