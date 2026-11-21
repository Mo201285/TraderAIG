"""Read-mostly client for the local OmniRoute gateway (research tier only)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import urllib.error
import urllib.request
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env", override=False)

BASE = os.environ.get("TRADERAIG_GATEWAY_BASE_URL", "http://127.0.0.1:20128/v1")
KEY = os.environ.get("TRADERAIG_GATEWAY_API_KEY", "")
MODEL = os.environ.get("TRADERAIG_GATEWAY_MODEL", "")
TIMEOUT = float(os.environ.get("TRADERAIG_GATEWAY_TIMEOUT", "60"))


def _req(path: str, payload: dict | None = None, timeout: float = TIMEOUT):
    url = BASE.rstrip("/") + path
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if KEY:
        headers["Authorization"] = f"Bearer {KEY}"
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def status() -> dict:
    """Probe the gateway without raising: return an honest unavailable result."""
    try:
        payload = _req("/models", timeout=2.0)
        models = [
            str((m.get("id") or m.get("name") or "")).strip()
            for m in (payload.get("data") or [])
            if isinstance(m, dict)
        ]
        return {
            "ok": True,
            "reachable": True,
            "model": MODEL,
            "model_present": MODEL in models or os.environ.get("TRADERAIG_GATEWAY_ALLOW_UNLISTED") == "1",
            "model_count": len(models),
            "models": models,
            "key_present": bool(KEY),
        }
    except (urllib.error.URLError, urllib.error.HTTPError, ValueError, OSError) as exc:
        return {
            "ok": False,
            "reachable": False,
            "reason": f"{type(exc).__name__}: {exc}",
            "model": MODEL,
            "model_count": 0,
            "models": [],
            "key_present": bool(KEY),
        }


def complete(task_class: str, prompt: str, *, json_mode: bool = False,
             max_tokens: int = 800, timeout: float = TIMEOUT) -> dict:
    if not KEY:
        return {"ok": False, "error": "TRADERAIG_GATEWAY_API_KEY is not configured"}
    if not MODEL:
        return {"ok": False, "error": "TRADERAIG_GATEWAY_MODEL is not configured"}
    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0.2,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    payload["metadata"] = {"traig_task_class": task_class}
    data = _req("/chat/completions", payload, timeout=timeout)
    text = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
    return {
        "ok": True,
        "task_class": task_class,
        "model": data.get("model"),
        "text": text,
        "usage": data.get("usage"),
        "is_authorisation": False,
        "trade_authority": "risk/governor.py",
    }
