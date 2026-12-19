"""Bybit AI-subaccount OAuth (PKCE) enrolment.

Official flow verified 2026-12-19 from Bybit's AI-subaccount guide:
client_id=ai-agent, scope=ai-account, S256 PKCE, token exchange at
api2.bybit.com/oauth/v1/public/access_token, then AI-subaccount
credentials from /oauth/v1/resource/restrict/ai_accounts.

Security shape:
- Operator starts the flow from an authenticated session.
- State is stored only as SHA-256; verifier/candidates live encrypted
  in the cloud vault for at most ten minutes.
- Bybit only allowlists the local callback for this client; cloud
  authorization therefore displays a one-time access token. The
  operator may paste it only into TraderAIG's masked operator form:
  it is used once server-side and never stored, returned or logged.
- Callback validates one-time state, exchanges code server-side, and
  never returns/logs code, access token, key or secret.
- User explicitly selects one AI subaccount; only that pair is queued
  through the existing encrypted cloud->device live handoff.
- Selection grants no clearance, consent or execution.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional

from operations import bybit_live_enrolment as live_enrolment
from operations.bybit_testnet_enrolment import EnrolmentError

AUTH_URL = "https://www.bybit.com/en/oauth"
TOKEN_URL = "https://api2.bybit.com/oauth/v1/public/access_token"
AI_ACCOUNTS_URL = (
    "https://api2.bybit.com/oauth/v1/resource/restrict/ai_accounts")
CLIENT_ID = "ai-agent"
SCOPE = "ai-account"
OFFICIAL_REDIRECT_URI = "http://127.0.0.1:9876/callback"
FLOW_SLOT = "cex.bybit.oauth_flow"
CANDIDATES_SLOT = "cex.bybit.oauth_candidates"
FLOW_TTL_SECONDS = 600

Transport = Callable[[str, str, Dict[str, str], Optional[bytes]], Dict]


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _load(vault, slot: str) -> Dict[str, Any]:
    raw = vault.read(slot)
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _validate_redirect(uri: str) -> str:
    parsed = urllib.parse.urlparse(str(uri or ""))
    local = parsed.hostname in ("127.0.0.1", "localhost")
    if parsed.scheme != "https" and not (local and parsed.scheme == "http"):
        raise EnrolmentError(
            "bybit_oauth_redirect_invalid",
            "OAuth callback must be HTTPS (or loopback for local testing)")
    if not parsed.netloc or parsed.username or parsed.password:
        raise EnrolmentError(
            "bybit_oauth_redirect_invalid",
            "OAuth callback URL is invalid")
    return str(uri)


def start(vault, redirect_uri: str, *,
          now: Optional[float] = None) -> Dict[str, Any]:
    if not vault.is_persistable():
        raise EnrolmentError(
            "vault_not_persistable",
            "the secrets vault cannot persist on this deployment",
            status_code=503)
    redirect_uri = _validate_redirect(redirect_uri)
    created = float(now if now is not None else time.time())
    verifier = _b64(secrets.token_bytes(48))
    state = _b64(secrets.token_bytes(32))
    challenge = _b64(hashlib.sha256(verifier.encode("ascii")).digest())
    flow = {
        "state_hash": _hash(state),
        "code_verifier": verifier,
        "redirect_uri": redirect_uri,
        "created_at": created,
        "expires_at": created + FLOW_TTL_SECONDS,
        "stage": "awaiting_callback",
    }
    vault.delete(CANDIDATES_SLOT)
    vault.set(FLOW_SLOT, json.dumps(flow))
    query = urllib.parse.urlencode({
        "client_id": CLIENT_ID,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": SCOPE,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })
    return {
        "ok": True,
        "authorization_url": f"{AUTH_URL}?{query}",
        "expires_at": flow["expires_at"],
        "environment": "live",
        "account_type": "ai_subaccount",
        "clearance_granted": False,
        "consent_granted": False,
        "execution_locked": True,
    }


def _default_transport(method: str, url: str, headers: Dict[str, str],
                       data: Optional[bytes]) -> Dict:
    request = urllib.request.Request(
        url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            body = response.read(1_000_000)
    except (urllib.error.URLError, TimeoutError) as exc:
        raise EnrolmentError(
            "bybit_oauth_provider_unreachable",
            "Bybit OAuth provider could not be reached",
            status_code=502) from exc
    try:
        parsed = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise EnrolmentError(
            "bybit_oauth_provider_response_invalid",
            "Bybit OAuth provider returned an invalid response",
            status_code=502) from exc
    if not isinstance(parsed, dict):
        raise EnrolmentError(
            "bybit_oauth_provider_response_invalid",
            "Bybit OAuth provider returned an invalid response",
            status_code=502)
    return parsed


def _nested(payload: Dict, keys) -> Any:
    for key in keys:
        value = payload.get(key)
        if value not in (None, ""):
            return value
    for container_key in ("data", "result"):
        container = payload.get(container_key)
        if isinstance(container, dict):
            value = _nested(container, keys)
            if value not in (None, ""):
                return value
    return None


def _candidate_rows(payload: Dict) -> List[Dict]:
    candidates: List[Any] = []
    queue: List[Any] = [payload]
    seen = 0
    while queue and seen < 20:
        item = queue.pop(0)
        seen += 1
        if isinstance(item, list):
            candidates.extend(x for x in item if isinstance(x, dict))
            queue.extend(item)
        elif isinstance(item, dict):
            for key in ("ai_accounts", "aiAccounts", "accounts", "list",
                        "items", "data", "result"):
                if isinstance(item.get(key), (list, dict)):
                    queue.append(item[key])
    rows = []
    used = set()
    for item in candidates:
        api_key = _nested(item, ("api_key", "apiKey", "key"))
        api_secret = _nested(item, ("api_secret", "apiSecret", "secret"))
        if not api_key or not api_secret:
            continue
        try:
            key, secret = live_enrolment.validate_pair(api_key, api_secret)
        except EnrolmentError:
            continue
        account_id = str(_nested(item, (
            "sub_account_id", "subAccountId", "account_id", "accountId",
            "uid", "member_id", "id")) or "")
        # Opaque selection id: never expose provider account id in UI.
        selection_id = _hash(account_id + "\0" + key)[:24]
        if selection_id in used:
            continue
        used.add(selection_id)
        name = str(_nested(item, (
            "account_name", "accountName", "nickname", "name",
            "remark")) or "AI subaccount")[:80]
        rows.append({
            "selection_id": selection_id,
            "account_id": account_id,
            "name": name,
            "api_key": key,
            "api_secret": secret,
            "key_suffix": key[-4:],
        })
    return rows


def callback(vault, code: Any, state: Any, *,
             transport: Optional[Transport] = None,
             now: Optional[float] = None) -> Dict[str, Any]:
    current = float(now if now is not None else time.time())
    flow = _load(vault, FLOW_SLOT)
    if not flow or flow.get("stage") != "awaiting_callback":
        raise EnrolmentError(
            "bybit_oauth_flow_missing",
            "no pending Bybit OAuth flow", status_code=400)
    if current > float(flow.get("expires_at") or 0):
        cancel(vault)
        raise EnrolmentError(
            "bybit_oauth_flow_expired",
            "Bybit OAuth flow expired; start again", status_code=400)
    supplied_hash = _hash(str(state or ""))
    if not hmac.compare_digest(supplied_hash, str(flow.get("state_hash"))):
        raise EnrolmentError(
            "bybit_oauth_state_mismatch",
            "Bybit OAuth state did not match", status_code=400)
    if not str(code or "").strip():
        raise EnrolmentError(
            "bybit_oauth_code_required",
            "Bybit OAuth callback carried no code", status_code=400)

    # One-time flow: erase verifier/state before provider calls so a
    # replay cannot reuse them even if exchange fails.
    redirect_uri = str(flow["redirect_uri"])
    verifier = str(flow["code_verifier"])
    vault.delete(FLOW_SLOT)
    call = transport or _default_transport
    form = urllib.parse.urlencode({
        "client_id": CLIENT_ID,
        "grant_type": "authorization_code",
        "code": str(code).strip(),
        "code_verifier": verifier,
        "redirect_uri": redirect_uri,
    }).encode("utf-8")
    token_payload = call(
        "POST", TOKEN_URL,
        {"Content-Type": "application/x-www-form-urlencoded",
         "Accept": "application/json"}, form)
    access_token = _nested(token_payload, ("access_token", "accessToken"))
    if not access_token:
        raise EnrolmentError(
            "bybit_oauth_token_refused",
            "Bybit OAuth token exchange was refused", status_code=502)
    return _store_candidates(vault, access_token, call, current)


def _store_candidates(vault, access_token, call, current):
    accounts_payload = call(
        "GET", AI_ACCOUNTS_URL,
        {"Authorization": f"Bearer {access_token}",
         "Accept": "application/json"}, None)
    rows = _candidate_rows(accounts_payload)
    if not rows:
        raise EnrolmentError(
            "bybit_oauth_no_ai_subaccounts",
            "Bybit returned no selectable AI subaccount credentials",
            status_code=502)
    vault.set(CANDIDATES_SLOT, json.dumps({
        "expires_at": current + FLOW_TTL_SECONDS,
        "candidates": rows,
    }))
    return status(vault, now=current)


def submit_access_token(vault, access_token: Any, *,
                        transport: Optional[Transport] = None,
                        now: Optional[float] = None) -> Dict[str, Any]:
    """Cloud path: use displayed token once; never persist or return it."""
    if not vault.is_persistable():
        raise EnrolmentError(
            "vault_not_persistable",
            "the secrets vault cannot persist on this deployment",
            status_code=503)
    token = str(access_token or "").strip()
    if not 16 <= len(token) <= 4096 or any(c.isspace() for c in token):
        raise EnrolmentError(
            "bybit_oauth_access_token_invalid",
            "Bybit access token is missing or malformed", status_code=400)
    current = float(now if now is not None else time.time())
    vault.delete(FLOW_SLOT)
    return _store_candidates(
        vault, token, transport or _default_transport, current)

def status(vault, *, now: Optional[float] = None) -> Dict[str, Any]:
    current = float(now if now is not None else time.time())
    flow = _load(vault, FLOW_SLOT)
    stored = _load(vault, CANDIDATES_SLOT)
    candidates = []
    if stored and current <= float(stored.get("expires_at") or 0):
        candidates = [{
            "selection_id": row.get("selection_id"),
            "name": row.get("name"),
            "key_suffix": row.get("key_suffix"),
        } for row in stored.get("candidates") or []]
    elif stored:
        vault.delete(CANDIDATES_SLOT)
    return {
        "ok": True,
        "environment": "live",
        "account_type": "ai_subaccount",
        "oauth_pending": bool(flow and current <= float(
            flow.get("expires_at") or 0)),
        "awaiting_selection": bool(candidates),
        "candidates": candidates,
        "clearance_granted": False,
        "consent_granted": False,
        "execution_locked": True,
        "consent_required": True,
    }


def select(vault, selection_id: Any, *,
           acknowledgement: Any = False,
           now: Optional[float] = None) -> Dict[str, Any]:
    if acknowledgement is not True:
        raise EnrolmentError(
            "bybit_live_acknowledgement_required",
            "confirm enrolment grants no clearance, consent or execution; "
            "nothing was stored")
    current = float(now if now is not None else time.time())
    stored = _load(vault, CANDIDATES_SLOT)
    if not stored or current > float(stored.get("expires_at") or 0):
        vault.delete(CANDIDATES_SLOT)
        raise EnrolmentError(
            "bybit_oauth_selection_expired",
            "AI subaccount selection expired; authorize again")
    row = next((x for x in stored.get("candidates") or []
                if x.get("selection_id") == str(selection_id or "")), None)
    if row is None:
        raise EnrolmentError(
            "bybit_oauth_selection_invalid",
            "selected AI subaccount is not in the authorized list")
    result = live_enrolment.submit(
        vault, row.get("api_key"), row.get("api_secret"),
        acknowledgement=True, now=current)
    vault.delete(CANDIDATES_SLOT)
    vault.delete(FLOW_SLOT)
    return {
        **result,
        "account_type": "ai_subaccount",
        "selected_name": row.get("name"),
        "key_suffix": row.get("key_suffix"),
    }


def cancel(vault) -> Dict[str, Any]:
    vault.delete(FLOW_SLOT)
    vault.delete(CANDIDATES_SLOT)
    return status(vault)
