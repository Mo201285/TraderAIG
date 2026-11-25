"""Server-side verification of Firebase ID tokens.

Why this module exists
----------------------
The dashboard can ask Firebase to sign a user in, but the browser's claim that it
did so is worth nothing to this API. A token is only evidence once *this process*
has checked Google's signature over it, the audience it was minted for, the
issuer, and its lifetime. This module is that check and nothing else: it does not
create users, issue local sessions or read the database. `firebase_login` does
the account linking, and `operations/api.py` exchanges a verified identity for
the same `v1.<body>.<sig>` session every other route already understands.

Fail-closed by construction
---------------------------
There is no "unverified mode". If `FIREBASE_PROJECT_ID` is absent the verifier
refuses every token with `firebase_not_configured` instead of guessing a project
from the App ID -- an App ID identifies an app, not the security-token audience,
and guessing would mean accepting tokens minted for a different project. If
PyJWT is missing the verifier says so. If Google's signing certificates cannot be
fetched and none are cached, the token is refused rather than accepted on trust.

What is checked
---------------
* RS256 signature against Google's rotating certificate for the token's ``kid``;
* ``aud`` equals the configured project id (the value Firebase puts in every ID
  token it mints for a web app of that project);
* ``iss`` equals ``https://securetoken.google.com/<project id>``;
* ``exp``/``iat`` presence and validity (PyJWT, with a small clock leeway);
* a non-empty ``sub`` -- the Firebase UID the token is about;
* a non-empty ``email`` claim, because this deployment links Firebase identities
  to local users by email;
* ``email_verified`` unless the operator explicitly relaxes it with
  ``FIREBASE_ALLOW_UNVERIFIED_EMAIL=1``. Unverified by default: linking an
  unverified address to a pre-existing local account would let anyone who can
  type an address claim that account.

The App ID is deliberately *not* an input here. Firebase ID tokens do not carry
it, and treating it as one would look like a check without being one.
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
except Exception:  # noqa: BLE001
    jwt = None  # type: ignore[assignment]
    InvalidTokenError = Exception  # type: ignore[assignment,misc]

try:  # cryptography is PyJWT[crypto]'s backend; absent means certs stay raw
    from cryptography import x509 as _x509
    from cryptography.hazmat.primitives import serialization as _serialization
except Exception:  # noqa: BLE001
    _x509 = None  # type: ignore[assignment]
    _serialization = None  # type: ignore[assignment]


def _public_key_pem(pem: str) -> str:
    """Return a usable public-key PEM for a value that may be an X.509 cert.

    Google publishes its Firebase signing keys as X.509 certificates, but
    this deployment's PyJWT cannot parse a certificate PEM as a public key
    (``jwt.decode`` raises ``InvalidKeyError``, which is not an
    ``InvalidTokenError``, so the failure escaped the verifier as an
    unhandled 500 instead of a refusal). Extract the public key from the
    certificate. A value that is already a public key, or that cannot be
    parsed, is returned unchanged so verification still fails closed.
    """
    if not isinstance(pem, str) or "BEGIN CERTIFICATE" not in pem:
        return pem
    if _x509 is None or _serialization is None:
        return pem
    try:
        cert = _x509.load_pem_x509_certificate(pem.encode("utf-8"))
        return cert.public_key().public_bytes(
            _serialization.Encoding.PEM,
            _serialization.PublicFormat.SubjectPublicKeyInfo,
        ).decode("utf-8")
    except Exception:  # noqa: BLE001
        return pem

# Google publishes the keys Firebase uses to sign ID tokens here. This is the
# authoritative endpoint named by the Firebase Admin SDK documentation.
CERTIFICATES_URL = (
    "https://www.googleapis.com/robot/v1/metadata/x509/"
    "securetoken@system.gserviceaccount.com"
)
ISSUER_PREFIX = "https://securetoken.google.com/"
ALGORITHM = "RS256"
CLOCK_LEEWAY_SECONDS = 60
MAX_TOKEN_LENGTH = 16 * 1024
DEFAULT_CERT_TTL_SECONDS = 3600

_certs_lock = threading.Lock()
_certs: Dict[str, str] = {}
_certs_expire_at: float = 0.0
_certs_fetched_at: float = 0.0


class FirebaseAuthError(Exception):
    """A refused ID token. `detail` is a stable machine-readable code.

    Never carries the token or any part of it: the detail lands in audit rows and
    HTTP responses, and a partially echoed credential is still a credential.
    """

    def __init__(self, detail: str, status_code: int = 401) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


@dataclass(frozen=True)
class FirebaseIdentity:
    """The verified facts from one ID token. No raw token is retained."""

    uid: str
    email: str
    email_verified: bool
    display_name: str
    sign_in_provider: str
    issued_at: float
    expires_at: float
    auth_time: Optional[float] = None

    def as_dict(self) -> Dict:
        return {
            "uid": self.uid,
            "email": self.email,
            "email_verified": self.email_verified,
            "sign_in_provider": self.sign_in_provider,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
        }


def _env_flag(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def project_id() -> str:
    """The Firebase project whose ID tokens this deployment accepts.

    Two names are honoured so an operator can either use Firebase's own name or
    keep the project's `TRADERAIG_` prefix convention. The first non-empty one
    wins; there is no default, because a default would be a guess.
    """
    for name in ("FIREBASE_PROJECT_ID", "TRADERAIG_FIREBASE_PROJECT_ID"):
        value = os.getenv(name, "").strip()
        if value:
            return value
    return ""


def allow_unverified_email() -> bool:
    return _env_flag("FIREBASE_ALLOW_UNVERIFIED_EMAIL", False)


def link_by_email() -> bool:
    """Whether a verified Firebase email may attach to an existing local user.

    On by default because the local identities predate Firebase: the operator's
    own account must be able to sign in through Firebase without an out-of-band
    re-keying step. The safety condition is the verified-email requirement above.
    Set `FIREBASE_LINK_BY_EMAIL=0` to require an explicit operator link instead.
    """
    return _env_flag("FIREBASE_LINK_BY_EMAIL", True)


def verifier_available() -> bool:
    return jwt is not None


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
    return DEFAULT_CERT_TTL_SECONDS


def _fetch_certificates(timeout: float = 5.0) -> tuple[Dict[str, str], int]:
    request = urllib.request.Request(
        CERTIFICATES_URL, headers={"Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        raw = response.read()
        max_age = _parse_max_age(dict(response.headers.items()))
    parsed = json.loads(raw.decode("utf-8"))
    if not isinstance(parsed, dict) or not parsed:
        raise ValueError("certificate endpoint returned no keys")
    certs = {str(kid): _public_key_pem(str(pem)) for kid, pem in parsed.items() if pem}
    if not certs:
        raise ValueError("certificate endpoint returned no usable keys")
    return certs, max_age


def signing_certificates(*, force: bool = False) -> Dict[str, str]:
    """Google's current signing certificates, cached until ``max-age`` expires.

    A stale cache is preferred to a hard failure when the network is briefly
    unavailable: the cached keys still verify signatures, and a token signed by a
    key we do not hold is refused as an unknown ``kid`` -- which is fail-closed.
    An empty cache is a refusal, never a bypass.
    """
    global _certs, _certs_expire_at, _certs_fetched_at
    now = time.time()
    with _certs_lock:
        fresh = _certs and now < _certs_expire_at
        if fresh and not force:
            return dict(_certs)
        try:
            fetched, max_age = _fetch_certificates()
        except (urllib.error.URLError, OSError, ValueError, json.JSONDecodeError) as exc:
            if _certs:
                log.warning(
                    "firebase certificate refresh failed (%s); using %d cached "
                    "key(s)", type(exc).__name__, len(_certs))
                return dict(_certs)
            log.error("firebase certificate refresh failed with no cache: %s",
                      type(exc).__name__)
            raise FirebaseAuthError(
                "firebase_certificates_unavailable", status_code=503) from None
        _certs = fetched
        _certs_expire_at = now + max_age
        _certs_fetched_at = now
        log.info("firebase signing certificates refreshed (%d keys, ttl=%ss)",
                 len(fetched), max_age)
        return dict(_certs)


def reset_certificate_cache() -> None:
    """Drop the cached keys. Used by tests; never needed by a running API."""
    global _certs, _certs_expire_at, _certs_fetched_at
    with _certs_lock:
        _certs = {}
        _certs_expire_at = 0.0
        _certs_fetched_at = 0.0


def verify_id_token(
    token: Optional[str],
    *,
    certificates: Optional[Mapping[str, str]] = None,
    now: Optional[float] = None,
    expected_project: Optional[str] = None,
) -> FirebaseIdentity:
    """Verify one Firebase ID token and return the identity it proves.

    ``certificates`` and ``now`` exist so tests can verify real RS256 tokens
    against a locally generated key without reaching Google. Production callers
    pass neither, and the certificate set comes from Google's published endpoint.
    """
    if jwt is None:
        raise FirebaseAuthError("firebase_verifier_unavailable", status_code=503)
    if not isinstance(token, str) or not token.strip():
        raise FirebaseAuthError("id_token_required", status_code=400)
    token = token.strip()
    if len(token) > MAX_TOKEN_LENGTH:
        raise FirebaseAuthError("id_token_too_large", status_code=400)

    expected_project = (expected_project if expected_project is not None
                        else project_id()).strip()
    if not expected_project:
        # Not a 401: the caller did nothing wrong, the deployment is incomplete.
        raise FirebaseAuthError("firebase_not_configured", status_code=503)

    keys = certificates if certificates is not None else signing_certificates()
    try:
        header = jwt.get_unverified_header(token)
    except InvalidTokenError:
        raise FirebaseAuthError("id_token_malformed") from None
    if str(header.get("alg", "")) != ALGORITHM:
        raise FirebaseAuthError("id_token_algorithm_not_accepted")
    kid = str(header.get("kid", "") or "")
    if not kid:
        raise FirebaseAuthError("id_token_key_id_missing")

    key = keys.get(kid) if isinstance(keys, Mapping) else None
    if key is None and certificates is None:
        # Google rotates its keys. One refresh on an unknown kid is the
        # documented behaviour; a second miss is a refusal, not a retry loop.
        # An injected certificate set is authoritative for the caller (tests),
        # so it is never supplemented from the network.
        try:
            key = signing_certificates(force=True).get(kid)
        except FirebaseAuthError:
            key = None
    if key is None:
        raise FirebaseAuthError("id_token_signing_key_unknown")

    issuer = f"{ISSUER_PREFIX}{expected_project}"
    key = _public_key_pem(key) if isinstance(key, str) else key
    try:
        claims = jwt.decode(
            token,
            key=key,
            algorithms=[ALGORITHM],
            audience=expected_project,
            issuer=issuer,
            leeway=CLOCK_LEEWAY_SECONDS,
            options={"require": ["exp", "iat", "sub", "aud", "iss"]},
        )
    except Exception:
        # Deliberately one message for expiry, audience, issuer, signature
        # and key problems: the caller already holds the token, and naming
        # which check failed only helps someone probing how the deployment
        # is configured. Any failure to verify is a refusal, never a 500.
        raise FirebaseAuthError("id_token_not_accepted") from None

    if not isinstance(claims, dict):
        raise FirebaseAuthError("id_token_not_accepted")
    uid = str(claims.get("sub", "") or "").strip()
    if not uid:
        raise FirebaseAuthError("id_token_subject_missing")
    email = str(claims.get("email", "") or "").strip()
    if not email:
        raise FirebaseAuthError("id_token_email_missing")
    verified = bool(claims.get("email_verified", False))
    if not verified and not allow_unverified_email():
        raise FirebaseAuthError("email_not_verified", status_code=403)

    current = time.time() if now is None else float(now)
    issued_at = float(claims.get("iat", 0) or 0)
    expires_at = float(claims.get("exp", 0) or 0)
    raw_auth_time = claims.get("auth_time")
    try:
        auth_time = float(raw_auth_time) if raw_auth_time is not None else None
    except (TypeError, ValueError):
        auth_time = None
    if issued_at > current + CLOCK_LEEWAY_SECONDS:
        raise FirebaseAuthError("id_token_not_accepted")
    if expires_at <= current - CLOCK_LEEWAY_SECONDS:
        raise FirebaseAuthError("id_token_not_accepted")

    firebase_claim = claims.get("firebase")
    provider = ""
    if isinstance(firebase_claim, dict):
        provider = str(firebase_claim.get("sign_in_provider", "") or "")

    return FirebaseIdentity(
        uid=uid,
        email=email,
        email_verified=verified,
        display_name=str(claims.get("name", "") or "").strip(),
        sign_in_provider=provider,
        issued_at=issued_at,
        expires_at=expires_at,
        auth_time=auth_time,
    )


def policy() -> Dict:
    """What this deployment will accept, stated rather than assumed.

    Read-only and safe to serve anonymously: it names configuration, never a
    project secret, a signing key or a token.
    """
    configured = bool(project_id())
    return {
        "provider": "firebase",
        "configured": configured,
        "project_id": project_id() or None,
        "verifier_available": verifier_available(),
        "email_required": True,
        "email_must_be_verified": not allow_unverified_email(),
        "link_by_email": link_by_email(),
        "audience": project_id() or None,
        "issuer": f"{ISSUER_PREFIX}{project_id()}" if configured else None,
        "algorithms": [ALGORITHM],
        "certificates_url": CERTIFICATES_URL,
        "certificates_cached": len(_certs),
        "certificates_fetched_at": _certs_fetched_at or None,
        "certificates_expire_at": _certs_expire_at or None,
        "note": (
            "an ID token is accepted only after Google's RS256 signature, the "
            "project audience, the securetoken issuer, expiry and the email "
            "claims are all checked; the browser's claim alone is never enough"
        ),
    }
