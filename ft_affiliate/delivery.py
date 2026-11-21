from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .config import Config, validate_api_url
from .models import Entitlement


class DeliveryError(RuntimeError):
    """A delivery error with no payload, secret, or customer data attached."""


def signed_headers(
    payload: dict[str, str],
    secret: str,
    timestamp: int | str | None = None,
) -> tuple[bytes, dict[str, str]]:
    if not secret:
        raise DeliveryError("FT_AFFILIATE_WEBHOOK_SECRET is not configured")
    stamp = str(int(time.time()) if timestamp is None else timestamp)
    if not stamp.isascii() or not stamp.isdigit():
        raise DeliveryError("Webhook timestamp must be Unix seconds")
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    digest = hmac.new(secret.encode("utf-8"), stamp.encode("ascii") + b"." + body, hashlib.sha256)
    key = str(payload["entitlement_id"])
    return body, {
        "Content-Type": "application/json",
        "Idempotency-Key": key,
        "X-FT-Event": "affiliate.entitlement",
        "X-FT-Timestamp": stamp,
        "X-FT-Signature": f"sha256={digest.hexdigest()}",
    }


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        return None


class WebhookClient:
    def __init__(self, config: Config, secret: str | None = None):
        self.config = config
        self.secret = secret if secret is not None else os.environ.get(
            "FT_AFFILIATE_WEBHOOK_SECRET", ""
        )

    def send(self, entitlement: Entitlement) -> None:
        base = validate_api_url(self.config.api_url)
        url = base + "/webhooks/fortraders/affiliate-entitlement"
        parts = urlsplit(url)
        if parts.scheme not in {"https", "http"}:
            raise DeliveryError("Webhook URL is not safe")
        body, headers = signed_headers(entitlement.payload(), self.secret)
        request = Request(url, data=body, headers=headers, method="POST")
        opener = build_opener(_NoRedirect)
        try:
            with opener.open(request, timeout=self.config.timeout_seconds) as response:
                status = response.status
                response.read(4096)
        except HTTPError as exc:
            raise DeliveryError(f"http_{exc.code}") from exc
        except (URLError, OSError, TimeoutError) as exc:
            raise DeliveryError(type(exc).__name__.casefold()) from exc
        if not 200 <= status < 300:
            raise DeliveryError(f"http_{status}")
