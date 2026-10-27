"""Webhook handlers for referral attribution."""
from __future__ import annotations

from typing import Any, Dict

from fastapi import Request

from .service import attribution_service


async def handle_skro_webhook(request: Request) -> Dict[str, Any]:
    raw = await request.body()
    sig = request.headers.get("X-Skro-Signature") or request.headers.get("x-skro-signature") or ""
    try:
        payload = await request.json()
    except Exception:
        return {"ok": False, "error": "invalid_json"}
    res = attribution_service.process_skro_webhook(payload, raw_bytes=raw, signature=sig)
    return {"ok": res.ok, "reason": res.reason, "conversion_id": res.conversion_id}
