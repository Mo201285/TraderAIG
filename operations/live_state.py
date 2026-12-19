"""Device -> cloud live-trading state bridge (Phase 1, bundle §3).

The DEVICE is the single source of truth for live-trading state. The
device pushes authorization + readiness snapshots to the cloud, and the
site reads them there. The cloud never derives authorization from its
own tables while a snapshot exists: a missing or stale snapshot means
"unavailable", never "unauthorized".

No inbound exposure: the device backend stays localhost-only on :8000
and the cloud NEVER initiates a connection to the device. The device
pushes snapshots and polls for pending deferred-grant requests with
outbound HTTPS calls only, authenticated by a provisioned env secret
(TRADERAIG_LIVE_STATE_TOKEN). The token value is never generated,
printed, or stored by this code; provisioning is an operator step
(bundle §6).
"""
from __future__ import annotations

import hmac
import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

# A snapshot older than this is "stale": the site shows "unavailable",
# never the last known authorization. The site mirrors this constant
# (src/lib/liveTrading.ts); change both together.
SNAPSHOT_MAX_AGE_SECONDS = 300
LIVE_STATE_SCHEMA = 1
LIVE_STATE_TOKEN_ENV = "TRADERAIG_LIVE_STATE_TOKEN"
LIVE_STATE_CLOUD_URL_ENV = "TRADERAIG_LIVE_STATE_CLOUD_URL"

# The cloud's service token (AUTH_SERVICE_TOKEN on the cloud)
# authenticates mirror reads (GET /mirror/*): the bridge Bearer
# token is refused 401 on those routes, while
# service_token_allowed is true for every GET. The cloud service
# token differs from the device's own AUTH_SERVICE_TOKEN, so it
# has its own env var; enrolment is an operator step, like the
# bridge token -- this code never generates, prints, or stores
# the value.
LIVE_STATE_CLOUD_SERVICE_TOKEN_ENV = "TRADERAIG_CLOUD_SERVICE_TOKEN"

# Durable observability logs (review step 15, C16/C25): the
# scheduled push/poll tasks ignore stdout, so each run appends
# one JSONL line per account / resolved request to logs/.
# Append-only, never truncated; a missing or read-only logs
# directory drops the line silently -- observability must never
# break the bridge.
LIVE_STATE_PUSH_LOG_FILENAME = "live_state_push.jsonl"
LIVE_STATE_POLL_LOG_FILENAME = "live_state_poll.jsonl"


def live_state_log_path(filename: str) -> Path:
    """Repo logs/ path for a live-state JSONL file."""
    return Path(__file__).resolve().parent.parent / "logs" / filename


def _utc_iso(now: Optional[float] = None) -> str:
    """UTC ISO timestamp (Z-suffixed) for a log line."""
    if now is None:
        moment = datetime.now(timezone.utc)
    else:
        moment = datetime.fromtimestamp(float(now), tz=timezone.utc)
    return moment.isoformat().replace("+00:00", "Z")


def _append_jsonl(path, record: Dict[str, Any]) -> None:
    """Append one JSON object line; never raise (see the note above)."""
    try:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False,
                                    sort_keys=True) + "\n")
    except OSError:
        pass


def record_push_outcome(*, account_id: str, login: str = "",
                        outcome: str, received_at=None,
                        error: str = "", log_path=None,
                        now: Optional[float] = None) -> Dict[str, Any]:
    """Append one push line; return the record written.

    Fields: timestamp (UTC ISO), account_id, login ("" when the
    snapshot never built, so the login is unknown), outcome ("ok"
    | "failed"), received_at (the cloud's value for the snapshot,
    as returned), error ("" on success). Carries no secret:
    logins and ids only.
    """
    record = {
        "timestamp": _utc_iso(now),
        "account_id": str(account_id),
        "login": str(login or ""),
        "outcome": str(outcome),
        "received_at": received_at,
        "error": str(error or ""),
    }
    _append_jsonl(log_path or live_state_log_path(
        LIVE_STATE_PUSH_LOG_FILENAME), record)
    return record


def record_poll_outcome(*, request_id: str, login: str = "",
                        kind: str = "", outcome: str, reason: str = "",
                        reported: bool = False, log_path=None,
                        now: Optional[float] = None) -> Dict[str, Any]:
    """Append one poll line; return the record written.

    Fields: timestamp (UTC ISO, when the outcome was logged),
    request_id, login, kind ("grant" | "revoke"), outcome
    ("granted" | "refused"), reason, reported (whether the outcome
    reached the cloud), resolved_at (UTC ISO, when the outcome was
    determined). Carries no secret: request ids, logins and
    reasons only.
    """
    stamp = _utc_iso(now)
    record = {
        "timestamp": stamp,
        "request_id": str(request_id),
        "login": str(login or ""),
        "kind": str(kind or ""),
        "outcome": str(outcome),
        "reason": str(reason or ""),
        "reported": bool(reported),
        "resolved_at": stamp,
    }
    _append_jsonl(log_path or live_state_log_path(
        LIVE_STATE_POLL_LOG_FILENAME), record)
    return record


class LiveStateError(Exception):
    """The bridge could not complete a device<->cloud round trip."""


def snapshot_is_fresh(received_at: Optional[float], *,
                      now: Optional[float] = None,
                      max_age_seconds: float = SNAPSHOT_MAX_AGE_SECONDS) -> bool:
    """Whether a snapshot received at `received_at` is still fresh."""
    if received_at is None:
        return False
    current = time.time() if now is None else float(now)
    try:
        age = current - float(received_at)
    except (TypeError, ValueError):
        return False
    return 0.0 <= age <= float(max_age_seconds)


def snapshot_state(snapshot: Optional[Dict[str, Any]], *,
                   now: Optional[float] = None,
                   max_age_seconds: float = SNAPSHOT_MAX_AGE_SECONDS) -> str:
    """One of "fresh" | "stale" | "missing" for a stored snapshot row."""
    if snapshot is None:
        return "missing"
    return ("fresh" if snapshot_is_fresh(snapshot.get("received_at"), now=now,
                                          max_age_seconds=max_age_seconds)
            else "stale")


def device_token_valid(provided: Optional[str], *,
                       expected: Optional[str] = None) -> bool:
    """Constant-time check of a device bridge token against the env secret.

    `provided` is the full Authorization header value ("Bearer <token>").
    A missing expected secret never validates: an unconfigured bridge
    refuses every device call rather than falling back to open access.
    """
    if expected is None:
        expected = os.getenv(LIVE_STATE_TOKEN_ENV, "")
    if not expected:
        return False
    if not provided:
        return False
    token = str(provided).strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    if not token:
        return False
    return hmac.compare_digest(token, str(expected))


def build_snapshot(account_id: str, *, authorization_service=None,
                   accounts=None, evaluation_store=None,
                   now: Optional[float] = None) -> Dict[str, Any]:
    """Collect the device's authorization + readiness reading for one account.

    Reuses the existing grant/status path (accounts/live_authorization.py)
    and the shared readiness builder (operations/live_engine.py): the
    snapshot is the same payload GET /mt5/engine reports, plus the
    account's authorization record. Raises LiveAuthorizationError for an
    unknown account -- no snapshot is fabricated for one.

    The payload carries the venue identity (venue_login + venue_server)
    alongside the device account_id: device and cloud use DIFFERENT
    account_id namespaces for the same account, so the cloud keys the
    stored snapshot by the venue identity, never by the device id. The
    device account_id travels in the payload for audit only.
    """
    from accounts.live_authorization import (
        LiveAuthorizationError, account_live_authorizations)
    from operations.live_engine import live_engine_readiness
    from persistence.repositories_accounts import AccountRegistryRepository

    service = authorization_service or account_live_authorizations
    status = service.status(str(account_id))
    accounts_repo = accounts or AccountRegistryRepository()
    account = accounts_repo.get(str(account_id))
    if account is None:
        raise LiveAuthorizationError("unknown_account", "unknown account", 404)
    venue_login = str(account.get("venue_login") or "").strip()
    venue_server = str(account.get("venue_server") or "").strip()
    if not venue_login or not venue_server:
        raise LiveAuthorizationError(
            "venue_identity_incomplete",
            "the account has no venue login/server to key the snapshot by",
            409,
        )
    readiness = live_engine_readiness(
        str(account_id), evaluation_store=evaluation_store)
    authz = readiness.get("account_authorization") or {}
    engine_status = readiness.get("status") or {}
    return {
        "schema": LIVE_STATE_SCHEMA,
        "account_id": str(account_id),
        "venue": str(account.get("venue") or "mt5").strip().lower(),
        "venue_login": venue_login,
        "venue_server": venue_server,
        "authorized": bool(status.get("authorized")),
        "account_environment": status.get("account_environment"),
        "consented_at": status.get("consented_at"),
        "authorization_reason": authz.get("reason") or "",
        "armed": bool(readiness.get("armed")),
        "engine_running": bool(engine_status.get("running")),
        "would_start": bool(readiness.get("would_start")),
        "promotion_cleared": list(readiness.get("promotion_cleared") or []),
        "launch_checks": list(readiness.get("launch_checks") or []),
        "refusals": list(readiness.get("refusals") or []),
        "collected_at": time.time() if now is None else float(now),
        "source": "device",
    }


class LiveStateClient:
    """Device-initiated outbound client for the cloud bridge endpoints.

    Stdlib urllib only. All calls carry the provisioned bridge token as
    a Bearer header. `opener` is injectable for tests (a fake opener
    returning canned responses); production uses urllib's default.
    Mirror reads (GET /mirror/*) authenticate with the cloud
    service token (X-Service-Token) instead: the bridge Bearer
    token is refused 401 on those routes, while the service token
    passes every GET. The cloud service token differs from the
    device's own service token, so it arrives as `service_token`,
    never from AUTH_SERVICE_TOKEN.
    """

    def __init__(self, base_url: str, token: str, *, timeout: float = 10.0,
                 opener: Any = None,
                 service_token: Optional[str] = None) -> None:
        self._base_url = str(base_url or "").rstrip("/")
        self._token = str(token or "")
        self._timeout = float(timeout)
        self._opener = opener
        self._service_token = str(service_token or "")

    def _request(self, method: str, path: str,
                 payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        url = f"{self._base_url}{path}"
        body = (json.dumps(payload or {}).encode("utf-8")
                if payload is not None else None)
        request = urllib.request.Request(url, data=body, method=method)
        request.add_header("Content-Type", "application/json")
        clean_path = path.split("?")[0]
        if method.upper() == "GET" and clean_path.startswith("/mirror/"):
            # Mirror reads authenticate with the cloud service token
            # (X-Service-Token): the bridge Bearer token is refused
            # 401 on GET /mirror/*, while service_token_allowed is
            # true for every GET. The token is the CLOUD service
            # token, which differs from the device's own
            # AUTH_SERVICE_TOKEN -- never fall back to the bridge
            # token here: that reproduces the live 401 instead of
            # failing clearly.
            if not self._service_token:
                raise LiveStateError(
                    "mirror read service token is not configured "
                    f"({LIVE_STATE_CLOUD_SERVICE_TOKEN_ENV})")
            request.add_header("X-Service-Token", self._service_token)
        else:
            request.add_header("Authorization", f"Bearer {self._token}")
        try:
            opener = self._opener or urllib.request.build_opener()
            with opener.open(request, timeout=self._timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            raise LiveStateError(
                f"{method} {path} refused with HTTP {exc.code}") from exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise LiveStateError(f"{method} {path} failed: {exc}") from exc
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise LiveStateError(f"{method} {path} returned non-JSON") from exc
        if not isinstance(parsed, dict):
            raise LiveStateError(f"{method} {path} returned a non-object")
        return parsed

    def push_snapshot(self, snapshot: Dict[str, Any]) -> Dict[str, Any]:
        return self._request("POST", "/live-state/snapshots", {
            "account_id": snapshot.get("account_id"),
            "payload": snapshot,
            "received_at": snapshot.get("collected_at"),
            "source": "device",
        })

    def push_lab_summary(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Push a lab summary to the cloud mirror (design §3.1).

        Envelope matches POST /live-state/snapshots: the payload, a
        received_at stamped from the payload's own collected_at, and
        source device. The cloud verifies the content_hash before
        storing anything.
        """
        return self._request("POST", "/mirror/lab-summary", {
            "payload": payload,
            "received_at": payload.get("collected_at"),
            "source": "device",
        })

    def push_venue_candles(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Push a venue window to the cloud mirror (design §3.2b)."""
        return self._request("POST", "/mirror/venue-candles", {
            "payload": payload,
            "received_at": payload.get("collected_at"),
            "source": "device",
        })

    def push_account_trips(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Push a sanitized per-account trips window to the mirror."""
        return self._request("POST", "/mirror/account-trips", {
            "payload": payload,
            "received_at": payload.get("collected_at"),
            "source": "device",
        })

    def push_execution_telemetry(
            self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Push sanitized execution telemetry records to the mirror.

        Alias + opaque hashes + allowlisted metrics only; the
        cloud receiver refuses anything else by name.
        """
        return self._request("POST", "/mirror/execution-telemetry", {
            "payload": payload,
            "received_at": payload.get("collected_at"),
            "source": "device",
        })

    def push_alert_window(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Push one alert's evaluation bar window to the cloud mirror
        (chart-alerts §2.2, step (b)). The window is the alert's own
        bars, written with the alert."""
        return self._request("POST", "/mirror/alert-window", {
            "payload": payload,
            "received_at": payload.get("collected_at"),
            "source": "device",
        })

    def push_alert_record(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Push one alert event to the cloud mirror register
        (chart-alerts §1/§10, step (b)). The record is the
        recommendation as issued, status open."""
        return self._request("POST", "/mirror/alert", {
            "payload": payload,
            "received_at": payload.get("collected_at"),
            "source": "device",
        })

    def fetch_alerts(self, *, statuses: Optional[Sequence[str]] = None
                     ) -> Dict[str, Any]:
        """Fetch alert records from the cloud mirror register
        (chart-alerts §10, step (c)). ``statuses`` filters the
        register (e.g. ("open", "entered") for the outcome job);
        without it the register returns every alert."""
        path = "/mirror/alerts"
        if statuses:
            path += "?status=" + ",".join(statuses)
        return self._request("GET", path)

    def fetch_alert_window(self, alert_id: str) -> Dict[str, Any]:
        """Fetch one alert's stored evaluation window (chart-alerts
        §2.2, step (c)). The window is the alert's own bars plus
        the post-issue bars appended since; a missing window is
        ``{"state": "missing"}``, never an exception."""
        return self._request(
            "GET", f"/mirror/alert-window?alert_id={alert_id}")

    def append_alert_window(self, alert_id: str,
                            bars: Sequence[Dict[str, Any]]
                            ) -> Dict[str, Any]:
        """Append post-issue venue bars to an alert's stored window
        (chart-alerts §2.2, step (c)). The append is idempotent
        and refuses past 1000 bars, never truncates."""
        return self._request("POST", "/mirror/alert-window/append", {
            "payload": {"alert_id": alert_id, "bars": list(bars)},
            "source": "device",
        })

    def push_alert_outcome(self, payload: Dict[str, Any]
                           ) -> Dict[str, Any]:
        """Push a settled alert record to the cloud mirror register
        (chart-alerts §10, step (c)). The record carries the
        measured outcome; the cloud refuses a re-settle (409) and
        a tampered identity (400)."""
        return self._request("POST", "/mirror/alert/outcome", {
            "payload": payload,
            "received_at": payload.get("collected_at"),
            "source": "device",
        })

    def fetch_pending_requests(self) -> List[Dict[str, Any]]:
        result = self._request("GET", "/live-state/grant-requests/pending")
        requests = result.get("requests")
        if not isinstance(requests, list):
            raise LiveStateError("pending requests response has no list")
        return requests

    def resolve_request(self, request_id: str, status: str,
                        reason: str = "") -> Dict[str, Any]:
        return self._request(
            "POST", f"/live-state/grant-requests/{request_id}/resolve",
            {"status": status, "reason": reason, "resolved_by": "device"})

    def fetch_pending_link_sync(self) -> List[Dict[str, Any]]:
        """Pending cloud->device link-sync rows (entry step 5).

        The response is the ONE place a queued credential travels:
        device-authenticated, over the bridge, straight into the
        unified entry on the device. Callers must never log it.
        """
        result = self._request("GET", "/live-state/link-sync/pending")
        requests = result.get("requests")
        if not isinstance(requests, list):
            raise LiveStateError("pending link-sync response has no list")
        return requests

    def resolve_link_sync(self, request_id: str, status: str,
                          reason: str = "", *,
                          device_account_id: str = "",
                          terminal_identity: str = "",
                          account_environment: Any = None
                          ) -> Dict[str, Any]:
        """Report one link-sync outcome; carries no credential, ever."""
        return self._request(
            "POST", f"/live-state/link-sync/{request_id}/resolve",
            {"status": status, "reason": reason,
             "device_account_id": device_account_id,
             "terminal_identity": terminal_identity,
             "account_environment": account_environment,
             "resolved_by": "device"})


    def fetch_pending_identity_requests(self) -> List[Dict[str, Any]]:
        """Pending cloud->device identity-provisioning rows.

        Owner definitions only -- no credential, no consent, no
        clearance ever travels in this response.
        """
        result = self._request(
            "GET", "/live-state/device-identity/pending")
        requests = result.get("requests")
        if not isinstance(requests, list):
            raise LiveStateError(
                "pending identity response has no list")
        return requests

    def resolve_identity_request(self, request_id: str,
                                 status: str, *,
                                 outcome_code: str = ""
                                 ) -> Dict[str, Any]:
        """Report one identity-provisioning outcome."""
        return self._request(
            "POST",
            f"/live-state/device-identity/{request_id}/resolve",
            {"status": status, "outcome_code": outcome_code,
             "resolved_by": "device"})

    def fetch_bybit_testnet_pending(self) -> Dict[str, Any]:
        """Pending operator-submitted Bybit testnet pair, if any.

        The response is the ONE place the pair travels: device-token
        authenticated, straight into the device vault. Callers must
        never log it.
        """
        result = self._request("GET", "/live-state/bybit-testnet/pending")
        if not isinstance(result.get("pending"), bool):
            raise LiveStateError(
                "bybit testnet pending response has no pending flag")
        return result

    def resolve_bybit_testnet(self, status: str, *,
                              reason: str = "") -> Dict[str, Any]:
        """Report the enrolment outcome; carries no credential, ever."""
        return self._request(
            "POST", "/live-state/bybit-testnet/resolve",
            {"status": status, "reason": reason,
             "resolved_by": "device"})


    def fetch_bybit_live_pending(self) -> Dict[str, Any]:
        """Pending operator-submitted Bybit live pair, if any.

        Separate from testnet; device-token authenticated and never
        logged by callers. Storage alone grants no consent/execution.
        """
        result = self._request("GET", "/live-state/bybit-live/pending")
        if not isinstance(result.get("pending"), bool):
            raise LiveStateError(
                "bybit live pending response has no pending flag")
        return result

    def resolve_bybit_live(self, status: str, *,
                           reason: str = "") -> Dict[str, Any]:
        """Report live enrolment outcome; carries no credential."""
        return self._request(
            "POST", "/live-state/bybit-live/resolve",
            {"status": status, "reason": reason,
             "resolved_by": "device"})


def process_pending_grant_requests(client: "LiveStateClient", *,
                                   authorization_service=None,
                                   accounts=None,
                                   resolved_by: str = "device") -> List[Dict[str, Any]]:
    """One device poll cycle: carry out pending deferred requests.

    Each request carries the venue identity (venue_login + venue_server)
    the cloud attached from its own accounts table. The device resolves
    its OWN account via get_by_identity -- device and cloud use different
    account_id namespaces for the same account, so the cloud id and the
    cloud owner id are never passed to grant()/revoke(). The device
    account's own registered owner is used instead: the cloud endpoint
    verified the requester's ownership of the cloud account before
    recording the request, and the bridge token authenticates the cloud
    to the device; the device then enforces ownership from its own
    registry. The cloud owner id stays on the row for audit only.

    For each pending request the device reuses the existing probe + grant
    path (grant) or the revoke path (revoke, which stops the engine
    first per §5.7), then reports the outcome back to the cloud. A grant
    NEVER completes without the device probe: a probe failure refuses
    the request with the probe's reason. An identity that resolves to no
    device account refuses with "unknown venue identity" -- never a
    guess. A registry failure (as opposed to a decision failure) is not
    caught per request: it aborts the cycle and the request stays pending
    for the next cycle instead of being refused for an infrastructure
    fault. Outcomes are idempotent -- re-processing a request whose
    outcome report was lost re-runs the same grant/revoke, which is a
    no-op on an already-granted/revoked account -- so a failed report
    leaves the request pending for the next cycle instead of being dropped.
    """
    from accounts.live_authorization import (
        LiveAuthorizationError, account_live_authorizations)
    from persistence.repositories_accounts import AccountRegistryRepository

    service = authorization_service or account_live_authorizations
    accounts_repo = accounts or AccountRegistryRepository()
    outcomes: List[Dict[str, Any]] = []
    for request in client.fetch_pending_requests():
        request_id = str(request.get("request_id") or "")
        account_id = str(request.get("account_id") or "")
        kind = str(request.get("kind") or "grant").strip().lower()
        status = "refused"
        reason = ""
        device_account_id = ""
        venue_login = ""
        if kind not in ("grant", "revoke"):
            reason = f"unknown request kind: {kind}"
        else:
            venue_login = str(request.get("venue_login") or "").strip()
            venue_server = str(request.get("venue_server") or "").strip()
            if not venue_login or not venue_server:
                reason = "missing venue identity"
            else:
                device_account = accounts_repo.get_by_identity(
                    "mt5", venue_login, venue_server)
                if device_account is None:
                    reason = "unknown venue identity"
                else:
                    device_account_id = str(
                        device_account.get("account_id") or "")
                    device_owner = str(
                        device_account.get("owner_user_id") or "")
                    if kind == "grant":
                        try:
                            result = service.grant(
                                device_account_id, device_owner)
                        except LiveAuthorizationError as exc:
                            reason = f"{exc.code}: {exc}"
                        except Exception as exc:  # noqa: BLE001 - probe/registry failure refuses
                            reason = f"grant_failed: {exc}"
                        else:
                            status = "granted"
                            environment = result.get("account_environment")
                            reason = (f"granted for {environment} environment"
                                      if environment else "")
                    else:  # revoke
                        try:
                            result = service.revoke(
                                device_account_id, device_owner)
                        except LiveAuthorizationError as exc:
                            reason = f"{exc.code}: {exc}"
                        except Exception as exc:  # noqa: BLE001 - revoke failure refuses
                            reason = f"revoke_failed: {exc}"
                        else:
                            status = "granted"
                            reason = ("engine stopped before revocation"
                                      if result.get("engine_stopped") else "")
        reported = False
        try:
            client.resolve_request(request_id, status, reason)
            reported = True
        except LiveStateError:
            reported = False
        outcomes.append({
            "request_id": request_id,
            "account_id": account_id,
            "device_account_id": device_account_id,
            "login": venue_login,
            "kind": kind,
            "status": status,
            "reason": reason,
            "reported": reported,
        })
    return outcomes
