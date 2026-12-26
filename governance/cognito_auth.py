"""Server-side verification of Amazon Cognito ID tokens.

Why this module exists
----------------------
The dashboard can ask Cognito to sign a user in, but the browser's claim that it
did so is worth nothing to this API. A token is only evidence once *this process*
has checked Amazon's signature over it, the audience it was minted for, the
issuer, the token type, and its lifetime. This module is that check and nothing
else: it does not create users, issue local sessions or read the database.
`cognito_login` does the account linking, and `operations/api.py` exchanges a
verified identity for the same `v1.<body>.<sig>` session every other route
already understands.

This is the Cognito twin of `governance.firebase_auth`, kept deliberately
parallel in structure and failure behaviour so a reader who knows one knows
both. The differences are the ones Cognito itself forces:

* the signing keys come from the user pool's JWKS endpoint, not Google's X.509
  certificate endpoint, and arrive as JWKs (``n``/``e``), not certificates;
* the audience is the app client id, not a project id;
* the issuer is ``https://cognito-idp.<region>.amazonaws.com/<pool id>``;
* the token must be an **ID token** (``token_use == "id"``). An access token
  carries no email and no ``aud`` -- it is never accepted for login, even
  though it is a perfectly valid Cognito token for calling AWS APIs.

Fail-closed by construction
---------------------------
There is no "unverified mode". If `COGNITO_USER_POOL_ID` or `COGNITO_CLIENT_ID`
is absent the verifier refuses every token with `cognito_not_configured` instead
of guessing a pool or a client from anything else -- a guess would mean
accepting tokens minted for a different pool. If PyJWT is missing the verifier
says so. If the pool's JWKS cannot be fetched and none are cached, the token is
refused rather than accepted on trust.

What is checked
---------------
* RS256 signature against the pool's JWKS key for the token's ``kid``;
* ``aud`` equals the configured app client id (the value Cognito puts in every
  ID token it mints for that client);
* ``iss`` equals ``https://cognito-idp.<region>.amazonaws.com/<pool id>``;
* ``token_use`` equals ``"id"`` (an access token is refused outright);
* ``exp``/``iat`` presence and validity (PyJWT, with a small clock leeway);
* a non-empty ``sub`` -- the Cognito subject the token is about;
* a non-empty ``email`` claim, because this deployment links Cognito identities
  to local users by email;
* ``email_verified`` unless the operator explicitly relaxes it with
  ``COGNITO_ALLOW_UNVERIFIED_EMAIL=1``. Unverified by default: linking an
  unverified address to a pre-existing local account would let anyone who can
  type an address claim that account.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Dict, Mapping, Optional

log = logging.getLogger(__name__)

try:  # pragma: no cover - the import failure path is exercised by monkeypatch
    import jwt
    from jwt import InvalidTokenError
    from jwt.algorithms import RSAAlgorithm
except Exception:  # noqa: BLE001
    jwt = None  # type: ignore[assignment]
    InvalidTokenError = Exception  # type: ignore[assignment,misc]
    RSAAlgorithm = None  # type: ignore[assignment]


ALGORITHM = "RS256"
CLOCK_LEEWAY_SECONDS = 60
MAX_TOKEN_LENGTH = 16 * 1024
DEFAULT_JWKS_TTL_SECONDS = 3600
DEFAULT_REGION = "eu-north-1"

_jwks_lock = threading.Lock()
_jwks: Dict[str, object] = {}
_jwks_expire_at: float = 0.0
_jwks_fetched_at: float = 0.0


class CognitoAuthError(Exception):
    """A refused ID token. `detail` is a stable machine-readable code.

    Never carries the token or any part of it: the detail lands in audit rows and
    HTTP responses, and a partially echoed credential is still a credential.
    """

    def __init__(self, detail: str, status_code: int = 401) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


@dataclass(frozen=True)
class CognitoIdentity:
    """The verified facts from one ID token. No raw token is retained."""

    sub: str
    email: str
    email_verified: bool
    display_name: str
    sign_in_provider: str
    issued_at: float
    expires_at: float
    auth_time: Optional[float] = None
    groups: tuple = ()
    operator_claim: bool = False

    def as_dict(self) -> Dict:
        return {
            "sub": self.sub,
            "email": self.email,
            "email_verified": self.email_verified,
            "sign_in_provider": self.sign_in_provider,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "groups": list(self.groups),
            "operator_claim": self.operator_claim,
        }


def _env_flag(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def user_pool_id() -> str:
    """The Cognito user pool whose ID tokens this deployment accepts.

    Two names are honoured so an operator can either use Cognito's own name or
    keep the project's `TRADERAIG_` prefix convention. The first non-empty one
    wins; there is no default, because a default would be a guess.
    """
    for name in ("COGNITO_USER_POOL_ID", "TRADERAIG_COGNITO_USER_POOL_ID"):
        value = os.getenv(name, "").strip()
        if value:
            return value
    return ""


def client_id() -> str:
    """The app client id this deployment accepts as the token audience.

    The client is a public client (no secret) for the browser SPA. There is no
    default, for the same reason as the pool id: a guess would accept tokens
    minted for a different client.
    """
    for name in ("COGNITO_CLIENT_ID", "TRADERAIG_COGNITO_CLIENT_ID"):
        value = os.getenv(name, "").strip()
        if value:
            return value
    return ""


def region() -> str:
    """The AWS region of the user pool. Defaults to eu-north-1.

    Unlike the pool and client ids, the region has a safe default: it only
    scopes where the JWKS and issuer live, and the pool id already names the
    pool. A wrong region still fails closed, because the issuer will not match.
    """
    for name in ("COGNITO_REGION", "TRADERAIG_COGNITO_REGION"):
        value = os.getenv(name, "").strip()
        if value:
            return value
    return DEFAULT_REGION


def issuer() -> str:
    """The expected `iss` for ID tokens of the configured pool."""
    pool = user_pool_id()
    if not pool:
        return ""
    return f"https://cognito-idp.{region()}.amazonaws.com/{pool}"


def jwks_url() -> str:
    """The pool's JWKS endpoint. Empty when the pool is not configured."""
    base = issuer()
    return f"{base}/.well-known/jwks.json" if base else ""


def allow_unverified_email() -> bool:
    return _env_flag("COGNITO_ALLOW_UNVERIFIED_EMAIL", False)


def link_by_email() -> bool:
    """Whether a verified Cognito email may attach to an existing local user.

    On by default because the local identities predate Cognito: the operator's
    own account must be able to sign in through Cognito without an out-of-band
    re-keying step. The safety condition is the verified-email requirement above.
    Set `COGNITO_LINK_BY_EMAIL=0` to require an explicit operator link instead.
    """
    return _env_flag("COGNITO_LINK_BY_EMAIL", True)


def verifier_available() -> bool:
    return jwt is not None and RSAAlgorithm is not None


def _parse_max_age(headers: Mapping[str, str]) -> int:
    raw = ""
    for key, value in headers.items():
        if key.lower() == "cache-control":
            raw = value
            break
    for part in raw.split(","):
        part = part.strip()
        if part.lower().startswith("max-age="):
            try:
                return max(60, int(part.split("=", 1)[1].strip()))
            except (TypeError, ValueError):
                break
    return DEFAULT_JWKS_TTL_SECONDS


def _key_from_jwk(jwk: Mapping) -> Optional[object]:
    """Build a usable RSA public key from one JWK, or None if unusable.

    Cognito publishes RS256 keys as JWKs (``kty`` RSA, ``n``/``e``). A key of
    another type or algorithm is skipped, never coerced: a token signed with it
    is refused as an unknown ``kid``.
    """
    if RSAAlgorithm is None:
        return None
    if str(jwk.get("kty", "")) != "RSA":
        return None
    if str(jwk.get("alg", ALGORITHM)) != ALGORITHM:
        return None
    try:
        return RSAAlgorithm.from_jwk(json.dumps(dict(jwk)))
    except Exception:  # noqa: BLE001
        return None


def _fetch_jwks(timeout: float = 5.0) -> tuple[Dict[str, object], int]:
    url = jwks_url()
    if not url:
        raise ValueError("cognito pool is not configured")
    request = urllib.request.Request(
        url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        raw = response.read()
        max_age = _parse_max_age(dict(response.headers.items()))
    parsed = json.loads(raw.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError("jwks endpoint returned no keys")
    raw_keys = parsed.get("keys")
    if not isinstance(raw_keys, list) or not raw_keys:
        raise ValueError("jwks endpoint returned no keys")
    keys: Dict[str, object] = {}
    for jwk in raw_keys:
        if not isinstance(jwk, dict):
            continue
        kid = str(jwk.get("kid", "") or "")
        if not kid:
            continue
        key = _key_from_jwk(jwk)
        if key is not None:
            keys[kid] = key
    if not keys:
        raise ValueError("jwks endpoint returned no usable keys")
    return keys, max_age


def signing_keys(*, force: bool = False) -> Dict[str, object]:
    """The pool's current JWKS signing keys, cached until ``max-age`` expires.

    A stale cache is preferred to a hard failure when the network is briefly
    unavailable: the cached keys still verify signatures, and a token signed by
    a key we do not hold is refused as an unknown ``kid`` -- which is fail-closed.
    An empty cache is a refusal, never a bypass.
    """
    global _jwks, _jwks_expire_at, _jwks_fetched_at
    now = time.time()
    with _jwks_lock:
        fresh = _jwks and now < _jwks_expire_at
        if fresh and not force:
            return dict(_jwks)
        try:
            fetched, max_age = _fetch_jwks()
        except (urllib.error.URLError, OSError, ValueError, json.JSONDecodeError) as exc:
            if _jwks:
                log.warning(
                    "cognito jwks refresh failed (%s); using %d cached "
                    "key(s)", type(exc).__name__, len(_jwks))
                return dict(_jwks)
            log.error("cognito jwks refresh failed with no cache: %s",
                      type(exc).__name__)
            raise CognitoAuthError(
                "cognito_jwks_unavailable", status_code=503) from None
        _jwks = fetched
        _jwks_expire_at = now + max_age
        _jwks_fetched_at = now
        log.info("cognito signing keys refreshed (%d keys, ttl=%ss)",
                 len(fetched), max_age)
        return dict(_jwks)


def reset_key_cache() -> None:
    """Drop the cached keys. Used by tests; never needed by a running API."""
    global _jwks, _jwks_expire_at, _jwks_fetched_at
    with _jwks_lock:
        _jwks = {}
        _jwks_expire_at = 0.0
        _jwks_fetched_at = 0.0


def verify_id_token(
    token: Optional[str],
    *,
    keys: Optional[Mapping[str, object]] = None,
    now: Optional[float] = None,
    expected_pool: Optional[str] = None,
    expected_client: Optional[str] = None,
) -> CognitoIdentity:
    """Verify one Cognito ID token and return the identity it proves.

    ``keys`` and ``now`` exist so tests can verify real RS256 tokens against a
    locally generated key without reaching Amazon. Production callers pass
    neither, and the key set comes from the pool's published JWKS endpoint.
    """
    if jwt is None or RSAAlgorithm is None:
        raise CognitoAuthError("cognito_verifier_unavailable", status_code=503)
    if not isinstance(token, str) or not token.strip():
        raise CognitoAuthError("id_token_required", status_code=400)
    token = token.strip()
    if len(token) > MAX_TOKEN_LENGTH:
        raise CognitoAuthError("id_token_too_large", status_code=400)

    expected_pool = (expected_pool if expected_pool is not None
                     else user_pool_id()).strip()
    expected_client = (expected_client if expected_client is not None
                       else client_id()).strip()
    if not expected_pool or not expected_client:
        # Not a 401: the caller did nothing wrong, the deployment is incomplete.
        raise CognitoAuthError("cognito_not_configured", status_code=503)

    key_map = keys if keys is not None else signing_keys()
    try:
        header = jwt.get_unverified_header(token)
    except InvalidTokenError:
        raise CognitoAuthError("id_token_malformed") from None
    if str(header.get("alg", "")) != ALGORITHM:
        raise CognitoAuthError("id_token_algorithm_not_accepted")
    kid = str(header.get("kid", "") or "")
    if not kid:
        raise CognitoAuthError("id_token_key_id_missing")

    key = key_map.get(kid) if isinstance(key_map, Mapping) else None
    if key is None and keys is None:
        # Amazon rotates its keys. One refresh on an unknown kid is the
        # documented behaviour; a second miss is a refusal, not a retry loop.
        # An injected key set is authoritative for the caller (tests), so it is
        # never supplemented from the network.
        try:
            key = signing_keys(force=True).get(kid)
        except CognitoAuthError:
            key = None
    if key is None:
        raise CognitoAuthError("id_token_signing_key_unknown")

    expected_issuer = (
        f"https://cognito-idp.{region()}.amazonaws.com/{expected_pool}")
    try:
        claims = jwt.decode(
            token,
            key=key,
            algorithms=[ALGORITHM],
            audience=expected_client,
            issuer=expected_issuer,
            leeway=CLOCK_LEEWAY_SECONDS,
            options={"require": ["exp", "iat", "sub", "aud", "iss"]},
        )
    except Exception:
        # Deliberately one message for expiry, audience, issuer, signature
        # and key problems: the caller already holds the token, and naming
        # which check failed only helps someone probing how the deployment
        # is configured. Any failure to verify is a refusal, never a 500.
        raise CognitoAuthError("cognito_id_token_not_accepted") from None

    if not isinstance(claims, dict):
        raise CognitoAuthError("cognito_id_token_not_accepted")
    # An access token is a valid Cognito token for calling AWS APIs, but it
    # carries no email and no `aud` -- it is never a login proof. This check
    # runs after the signature so a forged `token_use` cannot pass.
    if str(claims.get("token_use", "") or "") != "id":
        raise CognitoAuthError("cognito_token_use_not_id")
    sub = str(claims.get("sub", "") or "").strip()
    if not sub:
        raise CognitoAuthError("id_token_subject_missing")
    email = str(claims.get("email", "") or "").strip()
    if not email:
        raise CognitoAuthError("id_token_email_missing")
    verified = bool(claims.get("email_verified", False))
    if not verified and not allow_unverified_email():
        raise CognitoAuthError("email_not_verified", status_code=403)

    current = time.time() if now is None else float(now)
    issued_at = float(claims.get("iat", 0) or 0)
    expires_at = float(claims.get("exp", 0) or 0)
    raw_auth_time = claims.get("auth_time")
    try:
        auth_time = float(raw_auth_time) if raw_auth_time is not None else None
    except (TypeError, ValueError):
        auth_time = None
    if issued_at > current + CLOCK_LEEWAY_SECONDS:
        raise CognitoAuthError("cognito_id_token_not_accepted")
    if expires_at <= current - CLOCK_LEEWAY_SECONDS:
        raise CognitoAuthError("cognito_id_token_not_accepted")

    provider = ""
    identities = claims.get("identities")
    if isinstance(identities, list) and identities:
        first = identities[0]
        if isinstance(first, dict):
            provider = str(first.get("providerName", "") or "")
    if not provider:
        # A native user-pool sign-in has no federated identity; name it plainly
        # rather than leaving the field blank.
        provider = "cognito"

    # Operator claim (phase-1 panels): the Cognito `operator` group or an
    # explicit custom:operator claim, read only AFTER signature/audience/
    # issuer/expiry verification above -- a forged claim cannot pass. The
    # claim grants read-only operator panels and nothing else.
    raw_groups = claims.get("cognito:groups")
    groups = tuple(
        str(g).strip() for g in raw_groups if str(g).strip()
    ) if isinstance(raw_groups, list) else ()
    custom_operator = str(
        claims.get("custom:operator", "") or "").strip().lower()
    operator_claim = (
        "operator" in groups
        or custom_operator in ("true", "1", "operator"))

    return CognitoIdentity(
        sub=sub,
        email=email,
        email_verified=verified,
        display_name=str(claims.get("name", "") or "").strip(),
        sign_in_provider=provider,
        issued_at=issued_at,
        expires_at=expires_at,
        auth_time=auth_time,
        groups=groups,
        operator_claim=operator_claim,
    )


def policy() -> Dict:
    """What this deployment will accept, stated rather than assumed.

    Read-only and safe to serve anonymously: it names configuration, never a
    pool secret, a signing key or a token.
    """
    pool = user_pool_id()
    client = client_id()
    configured = bool(pool and client)
    return {
        "provider": "cognito",
        "configured": configured,
        "user_pool_id": pool or None,
        "client_id": client or None,
        "region": region(),
        "verifier_available": verifier_available(),
        "email_required": True,
        "email_must_be_verified": not allow_unverified_email(),
        "link_by_email": link_by_email(),
        "audience": client or None,
        "issuer": issuer() if configured else None,
        "algorithms": [ALGORITHM],
        "jwks_url": jwks_url() if configured else None,
        "jwks_cached": len(_jwks),
        "jwks_fetched_at": _jwks_fetched_at or None,
        "jwks_expire_at": _jwks_expire_at or None,
        "note": (
            "an ID token is accepted only after Amazon's RS256 signature, the "
            "client audience, the pool issuer, the id token_use, expiry and "
            "the email claims are all checked; the browser's claim alone is "
            "never enough"
        ),
    }
