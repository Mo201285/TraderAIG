"""Skro link builder and webhook helpers."""
from __future__ import annotations

import hmac
import os
from hashlib import sha256
from typing import Any, Dict
from urllib.parse import urlencode


class SkroClient:
    secret = ""

    def __init__(self) -> None:
        self.base_url = os.getenv("SKRO_BASE_URL", "").rstrip("/")
        self.campaign_id = os.getenv("SKRO_CAMPAIGN_ID", "")
        self.secret = getattr(self.__class__, "secret", "") or os.getenv("SKRO_WEBHOOK_SECRET", "")

    def build_url(self, attribution_id: str, user_id: str, offer_id: str) -> str:
        if self.base_url and self.campaign_id:
            params = {
                "campaign": self.campaign_id,
                "sub1": user_id,
                "sub2": offer_id,
                "sub3": attribution_id,
            }
            return f"{self.base_url}/?{urlencode(params)}"
        params = {
            "sub1": user_id,
            "sub2": offer_id,
            "sub3": attribution_id,
        }
        base = self.base_url or "https://app.skro.eu/track"
        return f"{base}/?{urlencode(params)}"

    def verify_signature(self, payload: bytes, signature: str) -> bool:
        secret = self.secret or os.getenv("SKRO_WEBHOOK_SECRET", "")
        if not secret or not signature:
            return False
        expected = hmac.new(secret.encode("utf-8"), payload, sha256).hexdigest()
        try:
            return hmac.compare_digest(expected, signature.strip())
        except Exception:
            return False


def extract_skro_event(payload: Dict[str, Any]) -> Dict[str, Any]:
    def get(d: Any, *keys: str) -> Any:
        for k in keys:
            if isinstance(d, dict) and k in d:
                return d[k]
        return None

    conversion_id = get(payload, "conversion_id", "id", "transaction_id") or ""
    click_id = get(payload, "click_id", "clickId") or ""
    sub1 = get(payload, "sub1", "s1", "user_id") or ""
    sub2 = get(payload, "sub2", "s2", "offer_id") or ""
    sub3 = get(payload, "sub3", "s3", "attribution_id") or ""
    event = get(payload, "event", "event_type", "status") or ""
    status = get(payload, "status", "conversion_status") or ""
    return {
        "conversion_id": str(conversion_id),
        "click_id": str(click_id),
        "user_id": str(sub1),
        "offer_id": str(sub2),
        "attribution_id": str(sub3),
        "event": str(event),
        "status": str(status),
    }
