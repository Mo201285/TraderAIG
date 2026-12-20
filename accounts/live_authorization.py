"""Account-scoped, persisted authorization for live MT5 order execution."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from typing import Any, Dict, Optional

from persistence.repositories_accounts import AccountRegistryRepository


class LiveAuthorizationError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def _environment(trade_mode: Any) -> Optional[str]:
    try:
        mode = int(trade_mode)
    except (TypeError, ValueError):
        return None
    return {0: "demo", 1: "contest", 2: "real"}.get(mode)


def _terminal_fingerprint(login: str, server: str, environment: str) -> str:
    identity = {
        "venue": "mt5",
        "login": str(login).strip(),
        "server": str(server).strip().casefold(),
        "environment": str(environment).strip().lower(),
    }
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def verify_mt5_credentials(account: Dict[str, Any],
                           credentials: Dict[str, Any], *,
                           require_environment: bool = False,
                           terminal_path: str = "") -> Dict[str, Any]:
    """Verify that credentials resolve to the exact registered MT5 identity.

    ``terminal_path`` pins the probe to the account's dedicated
    terminal copy; when empty, the probe resolves the one dedicated
    copy for the login (``mt5-<label><login>``) itself, so a
    BrightFunded/December/GoatFunded account is never verified
    through a default or another account's terminal.
    """
    from accounts.onboarding import MT5Probe

    probe = MT5Probe().verify(
        venue="mt5",
        credentials=credentials,
        server=str(account.get("venue_server") or ""),
        terminal_path=terminal_path,
    )
    if not probe.ok:
        reason = str(probe.reason or "")
        if reason == "mt5_probe_disabled":
            # Distinct from a probe fault: verification is switched off by
            # configuration on this deployment. Callers that may store
            # unverified (the credential enrolment route) branch on this
            # code; callers that must verify (the live-authorization
            # grant) treat it as the failure it is for them.
            raise LiveAuthorizationError(
                "mt5_identity_probe_disabled",
                "MT5 identity verification is disabled on this deployment "
                "(TRADERAIG_MT5_PROBE is off), so the credentials cannot "
                "be independently verified",
                503,
            )
        unavailable = (
            probe.probe_available is False
            or reason.startswith("mt5_probe_")
        )
        raise LiveAuthorizationError(
            "mt5_identity_probe_unavailable" if unavailable
            else "mt5_identity_verification_failed",
            "MT5 credentials were not stored because the account identity "
            "could not be independently verified",
            503 if unavailable else 409,
        )

    expected_login = str(account.get("venue_login") or "").strip()
    expected_server = str(account.get("venue_server") or "").strip()
    actual_login = str(probe.login or "").strip()
    actual_server = str(probe.server or "").strip()
    if actual_login != expected_login or \
            actual_server.casefold() != expected_server.casefold():
        raise LiveAuthorizationError(
            "mt5_identity_mismatch",
            "verified MT5 login and server do not match the registered account",
            409,
        )

    environment = _environment(probe.trade_mode)
    if require_environment and environment is None:
        raise LiveAuthorizationError(
            "mt5_environment_unknown",
            "MT5 account environment could not be verified",
            409,
        )
    return {
        "venue_login": actual_login,
        "venue_server": actual_server,
        "account_environment": environment,
        "terminal_identity": (
            _terminal_fingerprint(actual_login, actual_server, environment)
            if environment else ""
        ),
        "terminal_path": str(getattr(probe, "terminal_path", "") or ""),
        "terminal_connected": getattr(probe, "terminal_connected", None),
    }


class AccountLiveAuthorizationService:
    """Grant, revoke, and verify persisted live consent for one account."""

    def __init__(self, accounts=None, credentials=None) -> None:
        self._accounts = accounts or AccountRegistryRepository()
        if credentials is None:
            from accounts.registry import CredentialService

            credentials = CredentialService()
        self._credentials = credentials

    @staticmethod
    def _checked_account(account: Dict[str, Any], account_id: str,
                         owner_user_id: str) -> None:
        if str(account.get("owner_user_id") or "") != str(owner_user_id or ""):
            raise LiveAuthorizationError(
                "account_owner_mismatch", "account owner does not match", 403)
        if str(account.get("venue") or "").lower() != "mt5":
            raise LiveAuthorizationError(
                "unsupported_venue", "live authorization currently supports MT5 only",
                400)
        if str(account.get("status") or "").lower() != "active":
            raise LiveAuthorizationError(
                "account_not_active", "only an active account can be authorized",
                409)
        if not account_id:
            raise LiveAuthorizationError(
                "account_id_required", "account_id is required", 400)

    @staticmethod
    def _require_not_stored_unverified(account: Dict[str, Any]) -> None:
        """Declared stored_unverified blocks consent until re-verified.

        Legacy rows with no declared state are not retroactively
        blocked (step-3 migration tags them); only the explicit
        state refuses, by name, pointing at the re-verify path.
        """
        from accounts.verification import is_stored_unverified

        if is_stored_unverified(account):
            raise LiveAuthorizationError(
                "account_stored_unverified",
                "account credentials are stored unverified; re-verify "
                "the account identity on the device before live "
                "consent or worker start",
                409,
            )

    def reverify(self, account_id: str,
                 owner_user_id: str) -> Dict[str, Any]:
        """Re-verify stored credentials through the identity probe.

        The declared-state exit path: resolves the vault credentials,
        probe-verifies the exact login/server with environment, and
        on success flips the persisted state to ``verified`` and
        releases the Host managed-list hold. A disabled probe (503)
        or a mismatch (409) leaves ``stored_unverified`` untouched --
        verification is mandatory where the probe is available and
        never faked where it is not. Grants no consent and starts
        no worker; those remain their own separate steps.
        """
        from accounts import verification as verification_state

        account = self._accounts.get(account_id)
        if account is None:
            raise LiveAuthorizationError("unknown_account", "unknown account", 404)
        self._checked_account(account, account_id, owner_user_id)
        try:
            credentials = self._credentials.resolve_for_account(
                "mt5", account_id)
        except (RuntimeError, ValueError) as exc:
            raise LiveAuthorizationError(
                "mt5_credentials_unavailable",
                "complete MT5 credentials are required before "
                "re-verification",
                409,
            ) from exc
        verified = verify_mt5_credentials(
            account, credentials, require_environment=True)
        record = verification_state.verified_record(
            terminal_identity=str(verified.get("terminal_identity") or ""),
            environment=verified.get("account_environment"))
        persisted = verification_state.persist(
            self._accounts, account_id, record)
        managed = verification_state.update_managed_entry(
            account_id, verification_state.VERIFIED)
        return {
            "ok": True,
            "account_id": account_id,
            "verification": record,
            "persisted": persisted,
            "managed_list": managed,
            "account_environment": verified.get("account_environment"),
            "is_authorisation": False,
            "trade_authority": "risk/governor.py",
        }

    def grant(self, account_id: str, owner_user_id: str) -> Dict[str, Any]:
        account = self._accounts.get(account_id)
        if account is None:
            raise LiveAuthorizationError("unknown_account", "unknown account", 404)
        self._checked_account(account, account_id, owner_user_id)
        self._require_not_stored_unverified(account)
        try:
            credentials = self._credentials.resolve_for_account("mt5", account_id)
        except (RuntimeError, ValueError) as exc:
            raise LiveAuthorizationError(
                "mt5_credentials_unavailable",
                "complete MT5 credentials are required before live consent",
                409,
            ) from exc
        verified = verify_mt5_credentials(
            account, credentials, require_environment=True)
        record = {
            "schema": 1,
            "consent": True,
            "account_id": account_id,
            "owner_user_id": owner_user_id,
            **verified,
            "consented_by": owner_user_id,
            "consented_at": datetime.now(timezone.utc).isoformat(),
        }
        if not self._accounts.set_live_authorization(account_id, record):
            raise LiveAuthorizationError("unknown_account", "unknown account", 404)
        # The grant just probe-verified the identity: declare it, so a
        # legacy row leaves the unknown state through a real check.
        from accounts import verification as verification_state

        verification_state.persist(
            self._accounts, account_id,
            verification_state.verified_record(
                terminal_identity=str(
                    verified.get("terminal_identity") or ""),
                environment=verified.get("account_environment")))
        return self.status(account_id, owner_user_id=owner_user_id)

    def revoke(self, account_id: str, owner_user_id: str) -> Dict[str, Any]:
        """Clear the live authorization record.

        Bundle §5.7: when the account's engine is running it is stopped
        FIRST and the record is cleared only after the stop succeeds. A
        failed stop refuses the revocation (409) and leaves the record
        intact, so a live engine can never outlive its authorization.
        """
        account = self._accounts.get(account_id)
        if account is None:
            raise LiveAuthorizationError("unknown_account", "unknown account", 404)
        self._checked_account(account, account_id, owner_user_id)
        engine_stopped = self._stop_account_engine(account_id)
        if not self._accounts.set_live_authorization(account_id, {}):
            raise LiveAuthorizationError("unknown_account", "unknown account", 404)
        result = self.status(account_id, owner_user_id=owner_user_id)
        result["engine_stopped"] = engine_stopped
        return result

    @staticmethod
    def _stop_account_engine(account_id: str) -> bool:
        """Stop the account's own engine if it is running.

        Returns True when an engine was stopped, False when no engine is
        registered for the account or it is already stopped. Raises
        LiveAuthorizationError(409) when a running engine cannot be
        stopped, so the caller can refuse the revocation. The lookup is
        exact-match only (``get_engine``): revoking one account must
        never stop another account's engine, so the singleton fallback
        (``resolve_live_engine``) is deliberately NOT used here.

        A worker-hosted engine (Phase 3) is not in this process's
        registry, so it is stopped through its worker as well. A
        worker that is recorded but unreachable may still be running
        its engine, so the revocation is refused (409) rather than
        clearing the record under a live engine; a dead worker (no
        live process) has no running engine and does not block the
        revocation.
        """
        stopped = False
        try:
            from operations.live_engine import get_engine
        except Exception:  # noqa: BLE001 - no engine module, nothing to stop
            get_engine = None
        if get_engine is not None:
            try:
                engine = get_engine(account_id)
            except Exception:  # noqa: BLE001 - registry failure, nothing to stop
                engine = None
            if engine is not None:
                try:
                    running = bool(engine.status().get("running"))
                except Exception:  # noqa: BLE001 - unreadable status, do not stop blind
                    running = False
                if running:
                    try:
                        engine.stop(reason="live authorization revoked",
                                    caller="accounts/live_authorization.py:revoke")
                    except Exception as exc:  # noqa: BLE001 - stop failed, refuse revoke
                        raise LiveAuthorizationError(
                            "engine_stop_failed",
                            "live engine could not be stopped before revocation",
                            409,
                        ) from exc
                    stopped = True
        try:
            from operations.live_engine import managed_account_row
        except Exception:  # noqa: BLE001 - no engine module, nothing to stop
            return stopped
        try:
            managed = managed_account_row(account_id)
        except Exception:  # noqa: BLE001 - registry failure, nothing to stop
            return stopped
        if managed is None:
            return stopped
        try:
            from execution.worker_client import (
                WorkerClient,
                WorkerError,
                endpoint_for,
            )

            endpoint = endpoint_for(account_id)
        except WorkerError:
            # A dead worker cannot be running an engine; anything else
            # is a live-but-unreachable worker, which refuses.
            try:
                from accounts.supervisor import AccountSupervisor

                view = AccountSupervisor().runtime(account_id)
            except Exception as exc:  # noqa: BLE001 - unreadable runtime, refuse blind
                raise LiveAuthorizationError(
                    "engine_stop_failed",
                    "the account worker runtime could not be read before "
                    "revocation",
                    409,
                ) from exc
            if view.get("process_alive") is False:
                return stopped
            raise LiveAuthorizationError(
                "engine_stop_failed",
                "the account worker could not be reached to stop its "
                "engine before revocation",
                409,
            ) from None
        if endpoint is None:
            return stopped
        try:
            result = WorkerClient(endpoint).engine_stop(
                reason="live authorization revoked",
                caller="accounts/live_authorization.py:revoke")
        except WorkerError as exc:
            raise LiveAuthorizationError(
                "engine_stop_failed",
                "the account worker engine could not be stopped before "
                "revocation",
                409,
            ) from exc
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise LiveAuthorizationError(
                "engine_stop_failed",
                "the account worker engine could not be stopped before "
                "revocation",
                409,
            )
        return bool(stopped or result.get("stopped"))

    def status(self, account_id: str, *,
               owner_user_id: Optional[str] = None) -> Dict[str, Any]:
        account = self._accounts.get(account_id)
        if account is None:
            raise LiveAuthorizationError("unknown_account", "unknown account", 404)
        if owner_user_id is not None and \
                str(account.get("owner_user_id") or "") != str(owner_user_id):
            raise LiveAuthorizationError(
                "account_owner_mismatch", "account owner does not match", 403)
        record = self._accounts.get_live_authorization(account_id) or {}
        from accounts.verification import is_stored_unverified, status_of

        stored_unverified = is_stored_unverified(account)
        authorized = (self._record_matches_account(record, account)
                      and not stored_unverified)
        return {
            "ok": True,
            "account_id": account_id,
            "authorized": authorized,
            "verification_status": status_of(account),
            "stored_unverified": stored_unverified,
            "account_environment": (
                record.get("account_environment") if authorized else None),
            "consented_at": record.get("consented_at") if authorized else None,
            "is_authorisation": False,
            "trade_authority": "risk/governor.py",
        }

    def require_for_start(self, account_id: str, owner_user_id: str, *,
                          login: Any, server: Any) -> None:
        self.require_for_account(account_id, owner_user_id)
        account = self._accounts.get(account_id)
        if account is None:
            raise LiveAuthorizationError("unknown_account", "unknown account", 404)
        if str(login or "").strip() != str(account.get("venue_login") or "").strip() \
                or str(server or "").strip().casefold() != \
                str(account.get("venue_server") or "").strip().casefold():
            raise LiveAuthorizationError(
                "mt5_session_account_mismatch",
                "configured MT5 login/server do not match the selected account",
                409,
            )

    def require_for_account(self, account_id: str,
                            owner_user_id: str) -> None:
        account = self._accounts.get(account_id)
        if account is None:
            raise LiveAuthorizationError("unknown_account", "unknown account", 404)
        self._checked_account(account, account_id, owner_user_id)
        self._require_record(account_id, account)

    def require_for_account_id(self, account_id: str) -> None:
        account = self._accounts.get(account_id)
        if account is None:
            raise LiveAuthorizationError("unknown_account", "unknown account", 404)
        self._checked_account(
            account, account_id, str(account.get("owner_user_id") or ""))
        self._require_record(account_id, account)

    def _require_record(self, account_id: str,
                        account: Dict[str, Any]) -> None:
        # Credentials rotated into stored_unverified after a grant
        # suspend the consent's effect until re-verified.
        self._require_not_stored_unverified(account)
        record = self._accounts.get_live_authorization(account_id) or {}
        if not self._record_matches_account(record, account):
            raise LiveAuthorizationError(
                "account_live_authorization_required",
                "explicit live authorization is required for this account",
                403,
            )

    def configured_status(self, *, login: Any, server: Any) -> Dict[str, Any]:
        account = self._accounts.get_by_identity(
            "mt5", str(login or "").strip(), str(server or "").strip())
        if account is None:
            return {"authorized": False,
                    "reason": "configured MT5 identity is not a registered account"}
        from accounts.verification import is_stored_unverified

        if is_stored_unverified(account):
            return {"authorized": False,
                    "reason": "account credentials are stored unverified; "
                              "re-verify before live trading"}
        record = self._accounts.get_live_authorization(account["account_id"]) or {}
        if not self._record_matches_account(record, account):
            return {"authorized": False,
                    "reason": "explicit per-account live authorization is required"}
        # The consented environment travels with the authorization so the
        # launch checks (bundle §5.6) can refuse a start while a
        # real-account evaluation is open. Additive: existing callers
        # ignore the extra key.
        return {"authorized": True, "reason": "",
                "account_environment": record.get("account_environment")}

    def session_status(self, session_identity: Optional[Dict[str, Any]]) \
            -> Dict[str, Any]:
        if not isinstance(session_identity, dict):
            return {"authorized": False,
                    "reason": "current MT5 account identity is unavailable"}
        login = str(session_identity.get("venue_login") or "").strip()
        server = str(session_identity.get("venue_server") or "").strip()
        environment = _environment(session_identity.get("trade_mode"))
        if not login or not server or not environment:
            return {"authorized": False,
                    "reason": "current MT5 account identity is incomplete"}
        account = self._accounts.get_by_identity("mt5", login, server)
        if account is None or str(account.get("status") or "").lower() != "active":
            return {"authorized": False,
                    "reason": "current MT5 identity is not an active registered account"}
        from accounts.verification import is_stored_unverified

        if is_stored_unverified(account):
            return {"authorized": False,
                    "reason": "account credentials are stored unverified; "
                              "re-verify before live trading"}
        record = self._accounts.get_live_authorization(account["account_id"]) or {}
        if not self._record_matches_account(record, account):
            return {"authorized": False,
                    "reason": "explicit per-account live authorization is required"}
        actual_terminal = _terminal_fingerprint(login, server, environment)
        if record.get("account_environment") != environment \
                or record.get("terminal_identity") != actual_terminal:
            return {"authorized": False,
                    "reason": "current MT5 environment does not match account consent"}
        return {"authorized": True, "reason": "",
                "account_id": account["account_id"]}

    @staticmethod
    def _record_matches_account(record: Dict[str, Any],
                                account: Dict[str, Any]) -> bool:
        return (
            record.get("consent") is True
            and record.get("account_id") == account.get("account_id")
            and record.get("owner_user_id") == account.get("owner_user_id")
            and record.get("consented_by") == account.get("owner_user_id")
            and str(record.get("venue_login") or "").strip()
            == str(account.get("venue_login") or "").strip()
            and str(record.get("venue_server") or "").strip().casefold()
            == str(account.get("venue_server") or "").strip().casefold()
            and record.get("account_environment") in ("demo", "contest", "real")
            and bool(record.get("terminal_identity"))
        )


account_live_authorizations = AccountLiveAuthorizationService()
