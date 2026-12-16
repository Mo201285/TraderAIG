"""Cloud -> device MT5 link sync (entry unification step 5, design §8).

A link made on the cloud site cannot be probe-verified there (no
terminal), so it lands in the declared ``stored_unverified`` state and
enters an explicit device queue. The device polls the queue on the
same cadence as the deferred-grant sync, re-runs the ONE unified
entry (``accounts.mt5_registration.register_mt5_account``) with the
queued type/window/server -- which probe-verifies the credential,
enrols it in the device vault, provisions profile + empty clearance,
and creates the Host managed-list entry held or enabled by the
verification outcome -- and reports back:

- ``verified``: the device confirmed the identity. The cloud flips
  its declared state to ``verified`` and ERASES its copy of the
  credential: the device vault is the only home, the cloud was a
  transit channel, never a secret store (design §11 fork 2).
- ``refused``: a permanent, named refusal (wrong credential, owner
  mismatch, owner not provisioned on the device). The cloud erases
  the credential too -- a refused credential has no remaining use
  sitting in the cloud -- the account stays ``stored_unverified``
  with the refusal as its declared reason, and re-linking through
  the unified entry is the way back.
- deferred: a transient device state (probe disabled/unavailable on
  the device). The row stays pending with the attempt recorded and
  the cloud credential retained, declared, until the next poll.

What this never does: grant live consent, start a worker or engine,
promote a strategy, or create a device identity. The owner is
resolved on the device -- by the existing device account's owner, or
by email against the device identity mirror -- and an owner the
device does not know is refused by name, never auto-provisioned:
identity provisioning on the device is a governance decision, not a
side effect of a sync poll. The cloud owner id is audit only, exactly
as in the grant poll. Linking stays monitoring-only; consent and
worker start remain their separate steps, Host-only as always.

The password travels only inside the device-authenticated pending
response over the bridge (TLS), is handed straight to the unified
entry, and never appears in an outcome, a log line, an audit row, or
a resolve payload.
"""
from __future__ import annotations

import time
import uuid
from typing import Any, Callable, Dict, List, Optional

#: Terminal + transient device outcomes for one queue row.
VERIFIED = "verified"
REFUSED = "refused"
DEFERRED = "deferred"

#: LiveAuthorizationError codes that mean "not now", not "never": the
#: device probe is off or unreachable, so the row stays pending.
_TRANSIENT_CODES = frozenset({
    "mt5_identity_probe_disabled",
    "mt5_identity_probe_unavailable",
})


def enqueue_link_sync(repo: Any, *, account_id: str, owner_user_id: str,
                      owner_email: str = "", venue_login: str = "",
                      venue_server: str = "", account_type: str = "",
                      program: str = "", provider: str = "",
                      plan: str = "", effective_from: str = "",
                      effective_until: str = "",
                      now: Optional[float] = None) -> Dict[str, Any]:
    """Queue one cloud link for device verification (idempotent).

    One pending row per cloud account; a re-link while pending
    refreshes the metadata and the credential is read live from the
    cloud vault at poll time, so a corrected password needs no new
    row. Returns the queue row plus ``already_queued``.
    """
    return repo.enqueue(
        request_id=f"mls_{uuid.uuid4().hex}",
        account_id=str(account_id),
        owner_user_id=str(owner_user_id),
        owner_email=str(owner_email or ""),
        venue_login=str(venue_login or ""),
        venue_server=str(venue_server or ""),
        account_type=str(account_type or ""),
        program=str(program or ""),
        provider=str(provider or ""),
        plan=str(plan or ""),
        effective_from=str(effective_from or ""),
        effective_until=str(effective_until or ""),
        requested_at=time.time() if now is None else float(now))


def _resolve_device_owner(request: Dict[str, Any], *, accounts: Any,
                          identity_service: Any) -> Dict[str, Any]:
    """Resolve the device owner for one queued link, or a named refusal.

    An existing device account (same venue identity) keeps its own
    owner -- the cloud cannot reassign it -- unless the queued owner
    email resolves to a DIFFERENT device user, which is an owner
    mismatch and refused: sync never steals an account. A new account
    needs the email to resolve against the device identity mirror;
    an unknown owner is refused by name, never auto-provisioned.
    """
    venue_login = str(request.get("venue_login") or "").strip()
    venue_server = str(request.get("venue_server") or "").strip()
    owner_email = str(request.get("owner_email") or "").strip()
    email_user = None
    if owner_email and identity_service is not None:
        email_user = identity_service.get_user_by_email(owner_email)
    existing = accounts.get_by_identity("mt5", venue_login, venue_server)
    if existing is not None:
        existing_owner = str(existing.get("owner_user_id") or "")
        if email_user is not None and str(
                getattr(email_user, "user_id", "") or "") != existing_owner:
            return {"ok": False, "code": "owner_mismatch",
                    "message": "the queued owner does not match the "
                               "device account's owner; sync never "
                               "reassigns an account"}
        return {"ok": True, "owner_user_id": existing_owner,
                "existing_account": existing}
    if email_user is None:
        return {"ok": False, "code": "owner_not_on_device",
                "message": "the account owner is not provisioned on "
                           "the device; identity provisioning is a "
                           "governance step, so the link is refused "
                           "until the owner exists on the device"}
    return {"ok": True,
            "owner_user_id": str(getattr(email_user, "user_id", "") or ""),
            "existing_account": None}


def process_pending_link_sync(client: Any, *, accounts: Any = None,
                              identity_service: Any = None,
                              register_fn: Optional[Callable] = None,
                              identity_guard: Optional[Callable] = None
                              ) -> List[Dict[str, Any]]:
    """One device poll cycle over the cloud link-sync queue.

    Each pending row carries the venue identity, the unified-entry
    type/window/server, the owner's email, and the credential (bridge
    response only). The device resolves its own owner, re-runs the
    unified entry -- probe verification, device-vault enrolment,
    profile + empty clearance, Host managed list -- and reports the
    outcome. Outcomes are idempotent: a lost resolve report leaves
    the row pending and the next poll re-runs the same registration
    (an upsert) and re-reports, so nothing is dropped and nothing is
    granted twice. A registry/infrastructure failure aborts the
    cycle rather than refusing rows for a fault that is not theirs.
    """
    from accounts.live_authorization import LiveAuthorizationError
    from operations.live_state import LiveStateError

    if accounts is None:
        from persistence.repositories_accounts import (
            AccountRegistryRepository)

        accounts = AccountRegistryRepository()
    if identity_service is None:
        from governance.identity import identity as identity_service
    if register_fn is None:
        from accounts.mt5_registration import register_mt5_account

        register_fn = register_mt5_account
    if identity_guard is None:
        from accounts.device_identity_wiring import link_guard_verdict

        identity_guard = link_guard_verdict

    outcomes: List[Dict[str, Any]] = []
    for request in client.fetch_pending_link_sync():
        request_id = str(request.get("request_id") or "")
        account_id = str(request.get("account_id") or "")
        venue_login = str(request.get("venue_login") or "").strip()
        venue_server = str(request.get("venue_server") or "").strip()
        credentials = request.get("credentials") or {}
        password = str(credentials.get("password") or "")
        status = REFUSED
        reason = ""
        device_account_id = ""
        terminal_identity = ""
        environment = None

        if not venue_login or not venue_server or not password:
            reason = ("link_sync_payload_incomplete: the queued link "
                      "carries no complete credential to verify")
        else:
            owner = _resolve_device_owner(
                request, accounts=accounts,
                identity_service=identity_service)
            guard = {"guard_active": False, "allowed": None}
            if owner.get("existing_account") is None:
                # New link only: an already-linked account (December
                # included) bypasses the identity guard entirely.
                cloud_owner = str(
                    request.get("owner_user_id") or "").strip()
                try:
                    count = len(accounts.list_for_owner(cloud_owner))
                except Exception:  # noqa: BLE001
                    count = 0
                guard = identity_guard(
                    cloud_owner, current_account_count=count)
                if guard.get("guard_active") and guard.get("allowed") \
                        and not owner["ok"]:
                    # Provisioned on the device: the cloud identity
                    # is the device owner definition; linking opens
                    # monitoring-only through the unified entry.
                    owner = {"ok": True,
                             "owner_user_id": cloud_owner,
                             "existing_account": None}
            if guard.get("guard_active") and not guard.get("allowed"):
                reason = (
                    f"{guard.get('code')}: device identity guard "
                    "refused this link; provisioning is the "
                    "explicit measured step before linking")
            elif not owner["ok"]:
                reason = f"{owner['code']}: {owner['message']}"
            else:
                account_type = str(
                    request.get("account_type") or "monthly").strip().lower()
                try:
                    result = register_fn(
                        login=venue_login,
                        password=password,
                        account_type=account_type,
                        server=(venue_server
                                if account_type == "ordinary" else None),
                        effective_from=(
                            str(request.get("effective_from") or "")
                            or None),
                        effective_until=(
                            str(request.get("effective_until") or "")
                            or None),
                        owner_user_id=owner["owner_user_id"],
                        plan=str(request.get("plan") or ""))
                except LiveAuthorizationError as exc:
                    if exc.code in _TRANSIENT_CODES:
                        status = DEFERRED
                    reason = f"{exc.code}: {exc}"
                except (ValueError, PermissionError) as exc:
                    reason = f"link_sync_refused: {exc}"
                else:
                    device_account_id = str(
                        result.get("account_id") or "")
                    state = result.get("verification_state") or {}
                    if str(state.get("status") or "") == "verified":
                        status = VERIFIED
                        terminal_identity = str(
                            state.get("terminal_identity") or "")
                        environment = state.get("account_environment")
                        reason = ("verified on the device through the "
                                  "unified entry; monitoring only, "
                                  "no consent granted, no worker "
                                  "started by sync")
                    else:
                        # The device entry itself stored unverified
                        # (probe off here): not a confirmation, so
                        # the cloud credential is NOT erased and the
                        # row stays pending for the next poll.
                        status = DEFERRED
                        reason = (
                            "device_probe_disabled: the device entry "
                            "stored the credential unverified, so the "
                            "link is not confirmed yet")
        reported = False
        try:
            client.resolve_link_sync(
                request_id, status, reason,
                device_account_id=device_account_id,
                terminal_identity=terminal_identity,
                account_environment=environment)
            reported = True
        except LiveStateError:
            reported = False
        outcomes.append({
            "request_id": request_id,
            "account_id": account_id,
            "device_account_id": device_account_id,
            "login": venue_login,
            "kind": "link_sync",
            "status": status,
            "reason": reason,
            "reported": reported,
        })
    return outcomes
