"""The lab-cycle hook (recommendations step 6, design §6).

When the lab registry changes a strategy's stage, the clearance
index/register reflects it -- a cleared strategy becomes recommendable;
a withdrawn/blocked strategy leaves the register immediately through
the ``revoked`` state (step 3's ``apply_alert_revocation``; this module
never rebuilds revocation).

TRIGGER -- explicit and deterministic: the lab cycle calls
``sync_registry_stage`` after every stage change, in its own process,
with the entry the registry just wrote (after ``promote`` /
``demote`` / ``step_down`` / ``reinstate``). Nothing watches the
registry file, no cron, no background thread, no polling: the hook
runs exactly once per stage change and returns a result dict the
cycle logs. The hook never calls the registry and never changes a
registry stage; it only mirrors a stage the lab already decided into
the clearance file (and, on withdrawal, into the register).

ADOPT (stage ``paper`` / ``production`` + passing validation): the
entry is written/updated ``active`` in the clearance file. The caller
supplies the evidence core (registry validation + the sensitivity
measurement, same shape as the December file's evidence); adoption
without it is refused. A ``revoked`` entry is NEVER silently
re-activated -- that is a governance decision, and the hook refuses
it. Writes are atomic (temp file in the same directory, schema
validated, ``os.replace``) and read back through the step-1 loader.

LEGACY GUARD (lab-live ICT alignment 2026-12-14): a strategy with
no tagged generation frame in its identity (``...:v3:m15`` /
``...:v3:h1``) is a legacy M1-trigger entry; becoming cleared on
that evidence is refused by name
(``legacy_m1_trigger_clearance_blocked``) until a tagged M15/H1
revalidation exists as a new entry. An entry already active in
the file before the alignment (December v1/v3) may still be
updated or withdrawn -- the guard blocks becoming cleared, it
never touches an existing clearance.

LIVE-STREAM SIMULATION GATE (design adopted 2026-12-15): a NEW
entry (no stored entry in the file) is refused unless its evidence
carries a passing, current, unweakened live-stream simulation for
this exact strategy (``operations.live_stream_simulation``).
December's already-active entries are protected -- updating one
in place needs no simulation; the gate blocks becoming cleared,
never an existing clearance.

WITHDRAW (stage ``quarantined``, or stepped down below ``paper``
while the file holds the entry active): the entry is marked
``revoked`` in the file (``revoked_at`` + ``revocation_reason``) AND
the auto-cascade revokes every open/entered recommendation for that
strategy on the accounts the file covers (step 3's
``apply_alert_revocation`` + ``MirrorRepository.save_alert_record``).
Settled records are final and untouched; other accounts and other
strategies are untouched. Order is cascade first, file second: a
failed cascade leaves the file unchanged and reports the partial
revocations, so a re-run is safe (already-revoked alerts are not
open and are skipped). A withdrawal with ``cascade=True`` refuses
when no session can be opened (fail-closed); pass ``cascade=False``
explicitly only for a file-only revocation, and run the cascade
after.

The hook never touches the evaluator chain, the engine, governance
decisions, or the outcome job; it uses only their public interfaces
(the schema validator, ``apply_alert_revocation``, ``MirrorRepository``).
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from operations.clearance_index import (
    DECEMBER_CLEARANCE_FILE,
    repo_root,
)
from operations.mirror import (
    OPEN_ALERT_STATUSES,
    apply_alert_revocation,
)
from operations.recommendation_schema import (
    ClearanceFileError,
    load_clearance_file,
    validate_clearance_file,
)

#: Stages the lab promotes a strategy INTO recommendability.
ADOPT_STAGES = ("paper", "production")

#: Stages that end recommendability (quarantine, or a step down below
#: paper after the strategy was cleared).
WITHDRAW_STAGES = ("quarantined", "validated", "candidate", "research")

#: The December programme's clearance file (the hook is generic; the
#: caller passes any file, this is only the default for December).
DEFAULT_CLEARANCE_FILE = DECEMBER_CLEARANCE_FILE


def utc_now_iso() -> str:
    """Current UTC time as ISO-8601 with a ``Z`` suffix."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_clearance_entry(*, strategy_id: str, asset: str, family: str,
                          decision: str, cleared_at: str, cleared_by: str,
                          evidence: Dict[str, Any], condition: Any = None,
                          venue: Optional[str] = None) -> Dict[str, Any]:
    """One active clearance entry (the step-1 schema shape)."""
    return {
        "strategy_id": str(strategy_id),
        "asset": str(asset).upper(),
        "family": str(family),
        "decision": str(decision),
        "status": "active",
        "cleared_at": str(cleared_at),
        "cleared_by": str(cleared_by),
        "condition": condition,
        "revocation_reason": None,
        "revoked_at": None,
        "venue": str(venue) if venue else None,
        "evidence": dict(evidence),
    }


def _resolve(path: Any, root: Any) -> str:
    base = root if root is not None else repo_root()
    return str(base / str(path))


def _load_doc(path: str) -> Dict[str, Any]:
    data, _notes = load_clearance_file(path)
    return data


def _write_doc_atomic(path: str, doc: Dict[str, Any]) -> None:
    """Validate, then write atomically (temp file + ``os.replace``).

    The schema validator runs on the in-memory document BEFORE any
    byte is written; a problem refuses the write. The written file is
    then read back through the step-1 loader to prove it on disk.
    """
    problems, _notes = validate_clearance_file(doc)
    if problems:
        raise ValueError("clearance document invalid: %s"
                         % "; ".join(problems))
    directory = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix=".clearance-",
                               suffix=".json", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            json.dump(doc, handle, ensure_ascii=False)
            handle.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _load_doc(path)  # prove the file on disk reads back valid


def _file_accounts(doc: Dict[str, Any]) -> List[str]:
    accounts = doc.get("accounts")
    if isinstance(accounts, list) and accounts:
        return [str(a) for a in accounts]
    if doc.get("account"):
        return [str(doc.get("account"))]
    return []


def adopt_clearance_entry(*, clearance_file: Any,
                          entry: Dict[str, Any],
                          root: Any = None) -> Dict[str, Any]:
    """Write/update one entry ``active`` in a clearance file.

    Returns ``{"ok", "action", "strategy_id", "path"}`` where action
    is ``added`` / ``updated`` / ``unchanged`` / ``refused``. A
    ``revoked`` entry is refused, never re-activated. An active entry
    with identical evidence is ``unchanged`` (idempotent); with new
    evidence it is ``updated`` (``cleared_at``/``cleared_by`` kept --
    the clearance date does not move, the evidence does).
    """
    path = _resolve(clearance_file, root)
    strategy_id = str(entry.get("strategy_id") or "")
    try:
        doc = _load_doc(path)
    except ClearanceFileError as exc:
        return {"ok": False, "action": "refused", "strategy_id": strategy_id,
                "path": str(clearance_file),
                "reason": "clearance file unreadable: %s" % exc}
    cleared = doc.get("cleared") or []
    stored = None
    for item in cleared:
        if str(item.get("strategy_id") or "") == strategy_id:
            stored = item
            break
    if stored is not None and stored.get("status") == "revoked":
        return {"ok": False, "action": "refused",
                "strategy_id": strategy_id, "path": str(clearance_file),
                "reason": ("entry is revoked (revoked_at %s); "
                           "re-activation needs a governance decision, "
                           "the hook never re-activates"
                           % stored.get("revoked_at"))}
    # Legacy guard: only a tagged M15/H1 identity may become
    # cleared. An already-active entry (pre-alignment clearance,
    # e.g. December v1/v3) may still be updated in place.
    from research.strategy_lab.cost_model import (
        LEGACY_CLEARANCE_BLOCK_REASON, timeframe_of_strategy_id)
    if (timeframe_of_strategy_id(strategy_id) is None
            and not (stored is not None
                     and stored.get("status") == "active")):
        return {"ok": False, "action": "refused",
                "strategy_id": strategy_id, "path": str(clearance_file),
                "reason": ("%s: %s has no tagged M15/H1 generation "
                           "frame; clearance needs a tagged "
                           "revalidation, not legacy M1-trigger "
                           "evidence"
                           % (LEGACY_CLEARANCE_BLOCK_REASON,
                              strategy_id))}
    # Live-stream simulation gate: becoming cleared (a NEW entry)
    # needs a passing simulation in the evidence. An already-active
    # entry (December v1/v3) is protected and may be updated.
    if stored is None:
        from operations.live_stream_simulation import (
            validate_simulation_evidence)
        verdict = validate_simulation_evidence(
            entry.get("evidence"), strategy_id)
        if not verdict["ok"]:
            return {"ok": False, "action": "refused",
                    "strategy_id": strategy_id,
                    "path": str(clearance_file),
                    "reason": ("%s: new clearance for %s needs a "
                               "passing live-stream simulation in "
                               "its evidence (design 2026-12-15); "
                               "governance decides after the gate, "
                               "never instead of it"
                               % (verdict["reason"], strategy_id))}
    new_entry = dict(entry)
    new_entry["status"] = "active"
    new_entry["revocation_reason"] = None
    new_entry["revoked_at"] = None
    if stored is not None:
        if stored.get("evidence") == new_entry.get("evidence"):
            return {"ok": True, "action": "unchanged",
                    "strategy_id": strategy_id,
                    "path": str(clearance_file)}
        new_entry["cleared_at"] = stored.get("cleared_at")
        new_entry["cleared_by"] = stored.get("cleared_by")
        cleared = [new_entry if item is stored else item
                   for item in cleared]
        action = "updated"
    else:
        cleared = list(cleared) + [new_entry]
        action = "added"
    doc["cleared"] = cleared
    doc["updated_at"] = utc_now_iso()
    try:
        _write_doc_atomic(path, doc)
    except Exception as exc:  # noqa: BLE001 - the cycle logs the result
        return {"ok": False, "action": "refused",
                "strategy_id": strategy_id, "path": str(clearance_file),
                "reason": str(exc)}
    return {"ok": True, "action": action, "strategy_id": strategy_id,
            "path": str(clearance_file)}


def _cascade_revoke(*, strategy_id: str, accounts: List[str],
                    reason: str, revoked_by: str, revoked_at: str,
                    session: Any) -> Dict[str, Any]:
    """Revoke every open/entered alert for one strategy (the accounts
    the file covers). Returns ``{"revoked": [alert_id...],
    "skipped": [alert_id...]}``; settled records are never listed
    (the query reads open/entered only) and a record that settled
    between list and revoke is skipped, not forced."""
    from persistence.repositories import MirrorRepository

    repo = MirrorRepository(session)
    entries = repo.list_alert_records(statuses=list(OPEN_ALERT_STATUSES),
                                      limit=500)
    block = {"status": "revoked", "reason": reason,
             "revoked_at": revoked_at, "revoked_by": revoked_by}
    revoked: List[str] = []
    skipped: List[str] = []
    received_at = time.time()
    for item in entries:
        payload = item.get("payload") or {}
        if str(payload.get("strategy_id") or "") != strategy_id:
            continue
        if accounts and str(payload.get("account") or "") not in accounts:
            continue
        alert_id = str(item.get("alert_id") or "")
        try:
            new_payload = apply_alert_revocation(payload, block)
        except ValueError:
            skipped.append(alert_id)
            continue
        repo.save_alert_record(alert_id, new_payload,
                               received_at=received_at)
        revoked.append(alert_id)
    return {"revoked": revoked, "skipped": skipped}


def withdraw_clearance_entry(*, clearance_file: Any, strategy_id: str,
                             reason: str, revoked_by: str,
                             revoked_at: Optional[str] = None,
                             session: Any = None,
                             cascade: bool = True,
                             root: Any = None) -> Dict[str, Any]:
    """Mark one entry ``revoked`` in a clearance file (+ cascade).

    Returns ``{"ok", "action", "strategy_id", "path", "cascade"}``.
    ``no_action`` when the file has no entry, or it is already
    revoked (idempotent re-run). Order is cascade first, file second:
    a failed cascade leaves the file unchanged and reports the
    partial revocations. ``cascade=True`` with no usable session
    refuses (fail-closed); ``cascade=False`` is a file-only
    revocation -- the register still holds the open alerts until the
    cascade runs."""
    path = _resolve(clearance_file, root)
    strategy_id = str(strategy_id)
    revoked_at = revoked_at or utc_now_iso()
    try:
        doc = _load_doc(path)
    except ClearanceFileError as exc:
        return {"ok": False, "action": "refused", "strategy_id": strategy_id,
                "path": str(clearance_file),
                "reason": "clearance file unreadable: %s" % exc}
    cleared = doc.get("cleared") or []
    stored = None
    for item in cleared:
        if str(item.get("strategy_id") or "") == strategy_id:
            stored = item
            break
    if stored is None:
        return {"ok": True, "action": "no_action",
                "strategy_id": strategy_id, "path": str(clearance_file),
                "reason": "no clearance entry for this strategy",
                "cascade": {"revoked": [], "skipped": []}}
    if stored.get("status") == "revoked":
        return {"ok": True, "action": "no_action",
                "strategy_id": strategy_id, "path": str(clearance_file),
                "reason": "entry already revoked (%s)"
                          % stored.get("revoked_at"),
                "cascade": {"revoked": [], "skipped": []}}
    accounts = _file_accounts(doc)
    cascade_result: Dict[str, Any] = {"revoked": [], "skipped": []}
    opened_session = None
    if cascade:
        try:
            if session is None:
                from persistence.db import (
                    make_live_session,
                    persistence_enabled,
                )
                if not persistence_enabled():
                    return {"ok": False, "action": "refused",
                            "strategy_id": strategy_id,
                            "path": str(clearance_file),
                            "reason": ("persistence unavailable: the "
                                       "cascade cannot run, the file is "
                                       "left unchanged"),
                            "cascade": cascade_result}
                opened_session = make_live_session()
                session = opened_session
            cascade_result = _cascade_revoke(
                strategy_id=strategy_id, accounts=accounts, reason=reason,
                revoked_by=revoked_by, revoked_at=revoked_at,
                session=session)
        except Exception as exc:  # noqa: BLE001 - report, do not write
            return {"ok": False, "action": "cascade_failed",
                    "strategy_id": strategy_id,
                    "path": str(clearance_file),
                    "reason": "cascade failed: %s" % exc,
                    "cascade": cascade_result}
        finally:
            if opened_session is not None:
                try:
                    opened_session.close()
                except Exception:  # noqa: BLE001 - close is best effort
                    pass
    new_entry = dict(stored)
    new_entry["status"] = "revoked"
    new_entry["revocation_reason"] = str(reason)
    new_entry["revoked_at"] = revoked_at
    doc["cleared"] = [new_entry if item is stored else item
                      for item in cleared]
    doc["updated_at"] = utc_now_iso()
    try:
        _write_doc_atomic(path, doc)
    except Exception as exc:  # noqa: BLE001 - the cycle logs the result
        return {"ok": False, "action": "refused",
                "strategy_id": strategy_id, "path": str(clearance_file),
                "reason": str(exc), "cascade": cascade_result}
    return {"ok": True, "action": "withdrawn", "strategy_id": strategy_id,
            "path": str(clearance_file), "cascade": cascade_result}


def sync_registry_stage(*, strategy_id: str, stage: str,
                        evidence: Optional[Dict[str, Any]] = None,
                        asset: Optional[str] = None,
                        family: Optional[str] = None,
                        venue: Optional[str] = None,
                        decision: str = "cleared",
                        condition: Any = None,
                        cleared_at: Optional[str] = None,
                        cleared_by: str = "governance (user decision)",
                        reason: Optional[str] = None,
                        revoked_by: str = "lab cycle",
                        clearance_file: Any = DEFAULT_CLEARANCE_FILE,
                        session: Any = None,
                        cascade: bool = True,
                        root: Any = None) -> Dict[str, Any]:
    """The hook itself: mirror one lab-registry stage change.

    Called by the lab cycle after ``promote`` / ``demote`` /
    ``step_down`` / ``reinstate`` writes the registry, with the
    strategy's new stage and (for adoption) the evidence core. The
    result dict carries ``trigger`` (``lab cycle``), ``stage`` and the
    adopt/withdraw result; the cycle logs it. Unknown stages are
    refused, never guessed."""
    stage = str(stage or "").strip().lower()
    strategy_id = str(strategy_id)
    base: Dict[str, Any] = {"trigger": "lab cycle", "stage": stage,
                            "strategy_id": strategy_id,
                            "path": str(clearance_file)}
    if stage in ADOPT_STAGES:
        if not isinstance(evidence, dict) or not evidence:
            return dict(base, ok=False, action="refused",
                        reason=("adoption requires the evidence core "
                                "(registry validation + sensitivity); "
                                "none supplied"))
        parts = strategy_id.split(":")
        # Legacy id: asset:family:vN. Tagged id: asset:family:vN:m15.
        asset = asset or (parts[0] if len(parts) in (3, 4) else None)
        family = family or (parts[1] if len(parts) in (3, 4) else None)
        if not asset or not family:
            return dict(base, ok=False, action="refused",
                        reason=("asset/family could not be derived from "
                                "strategy_id %s" % strategy_id))
        try:
            file_venue = _load_doc(
                _resolve(clearance_file, root)).get("venue")
        except ClearanceFileError as exc:
            return dict(base, ok=False, action="refused",
                        reason="clearance file unreadable: %s" % exc)
        entry = build_clearance_entry(
            strategy_id=strategy_id, asset=asset, family=family,
            decision=decision,
            cleared_at=cleared_at or utc_now_iso(), cleared_by=cleared_by,
            evidence=evidence, condition=condition,
            venue=venue or file_venue)
        result = adopt_clearance_entry(clearance_file=clearance_file,
                                       entry=entry, root=root)
        return dict(base, **result)
    if stage in WITHDRAW_STAGES:
        reason = reason or (
            "Lab registry stage moved to %s; clearance withdrawn by the "
            "lab cycle." % stage)
        result = withdraw_clearance_entry(
            clearance_file=clearance_file, strategy_id=strategy_id,
            reason=reason, revoked_by=revoked_by, session=session,
            cascade=cascade, root=root)
        return dict(base, **result)
    return dict(base, ok=False, action="refused",
                reason="unknown registry stage %r" % stage)
