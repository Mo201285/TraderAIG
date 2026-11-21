"""Model registry & LLM provider adapter (dspy-free, read-only, offline-safe).

The DSPy layer is deliberately provider-agnostic. ``lm.py`` is the *adapter*: it
resolves the active provider + model from env-driven settings so TrederAIG can
run the same school programs against Llama 3.2 (local Ollama on the repo's own
``_llm`` copy),
Qwen / Gemma / Mistral, or a cloud provider without rebuilding the programs.
This module is the *observable half* of that contract:

  providers  -> adapters available right now (key / local-endpoint presence)
  models     -> models actually available (probed from the local Ollama server)
  configured -> what is selected right now (provider + model or auto-model)

Nothing here imports ``dspy``, and every network probe is bound to a short
timeout so status/API surfaces stay fast (and honest) offline.
"""

from __future__ import annotations

import json
import os
import urllib.request
from typing import Any, Dict, List

from .lm import LM_API_KEY_ENV, LM_BASE_URL_ENV, LM_ENV, _provider

OLLAMA_TAGS_URL = "http://127.0.0.1:11434/api/tags"
GATEWAY_BASE_URL_ENV = "TRADERAIG_GATEWAY_BASE_URL"
GATEWAY_API_KEY_ENV = "TRADERAIG_GATEWAY_API_KEY"
GATEWAY_MODEL_ENV = "TRADERAIG_GATEWAY_MODEL"

# auto-models lm.py would fall back to per provider (provider swap contract).
DEFAULT_MODELS = {
    "openai": "openai/gpt-4o",
    "anthropic": "anthropic/claude-sonnet-4-5",
    "local": LM_ENV,
    "gateway": GATEWAY_MODEL_ENV,
}

CLOUD_KEYS = (("openai", "OPENAI_API_KEY"), ("anthropic", "ANTHROPIC_API_KEY"))


def _read_openai_compatible_models(url: str, timeout: float, *, api_key: str | None = None) -> Dict[str, Any]:
    """Read model IDs from an OpenAI-compatible /v1/models endpoint."""
    try:
        headers = {"Accept": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return {"reachable": False, "models": []}
    return {
        "reachable": True,
        "models": _normalise_openai_compatible_payload(payload),
    }


def _normalise_openai_compatible_payload(payload: Any) -> List[Dict[str, Any]]:
    if isinstance(payload, dict):
        data = payload.get("data") or payload.get("models") or []
    elif isinstance(payload, list):
        data = payload
    else:
        return []
    models = []
    for item in data:
        if isinstance(item, dict):
            name = item.get("id") or item.get("name") or ""
            if not name:
                continue
            size_value = item.get("size_gb") or item.get("size") or 0
            size_gb = 0.0
            try:
                size_gb = round(float(size_value) / 1024 ** 3, 2)
            except (TypeError, ValueError):
                size_gb = 0.0
            models.append({
                "name": name,
                "size_gb": size_gb,
                "digest": str(item.get("digest") or "")[:12],
            })
        elif isinstance(item, str):
            models.append({"name": item, "size_gb": 0.0, "digest": ""})
    return models


def probe_local_models(timeout: float = 4.0) -> Dict[str, Any]:
    """List models served by the configured local provider (best-effort).

    Returns ``reachable: False`` (and no models) when the server is down / slow,
    never raises. The base URL is environment-driven, so the same contract works
    with Ollama, LM Studio, vLLM, and OmniRoute-backed OpenAI-compatible routes.
    """
    base_url = (os.environ.get(LM_BASE_URL_ENV) or "").strip()
    if base_url:
        url = base_url.rstrip("/")
        if "/v1" in url:
            url = url.rstrip("/") + "/models"
        elif "/api" in url:
            return {"reachable": False, "models": []}
        else:
            url = url.rstrip("/") + "/api/tags"
        headers = {"Accept": "application/json"}
        api_key = os.environ.get(LM_API_KEY_ENV)
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except Exception:
            return {"reachable": False, "models": []}
        if isinstance(payload, dict) and payload.get("data"):
            return {
                "reachable": True,
                "models": _normalise_openai_compatible_payload(payload),
            }
        if not isinstance(payload, dict):
            return {"reachable": False, "models": []}
        models = []
        for m in payload.get("models", []):
            if not isinstance(m, dict):
                continue
            name = m.get("name") or m.get("id") or ""
            if not name:
                continue
            models.append({
                "name": name,
                "size_gb": round((m.get("size") or 0) / 1024 ** 3, 2),
                "digest": (m.get("digest") or "")[:12],
            })
        return {"reachable": True, "models": models}
    try:
        req = urllib.request.Request(
            OLLAMA_TAGS_URL, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return {"reachable": False, "models": []}
    models = []
    for m in payload.get("models", []):
        if not isinstance(m, dict):
            continue
        name = m.get("name") or m.get("id") or ""
        if not name:
            continue
        models.append({
            "name": name,
            "size_gb": round((m.get("size") or 0) / 1024 ** 3, 2),
            "digest": (m.get("digest") or "")[:12],
        })
    return {"reachable": True, "models": models}


def probe_gateway_models(timeout: float = 2.0) -> Dict[str, Any]:
    """Best-effort probe of the OmniRoute/OpenAI-compatible gateway."""
    base_url = (os.environ.get(GATEWAY_BASE_URL_ENV) or "").strip()
    if not base_url:
        return {"reachable": False, "models": [], "base_url": None}
    gateway_url = base_url.rstrip("/") + "/models"
    api_key = os.environ.get(GATEWAY_API_KEY_ENV)
    result = _read_openai_compatible_models(
        gateway_url, timeout, api_key=api_key)
    return {**result, "base_url": base_url}


def catalog() -> Dict[str, Any]:
    """Full model-registry snapshot (read-only; never imports dspy)."""
    import importlib.util
    local = probe_local_models()
    gateway_base_url = os.environ.get(GATEWAY_BASE_URL_ENV, "").strip()
    gateway = (probe_gateway_models() if gateway_base_url else
               {"reachable": False, "models": [], "base_url": None})

    dspy_ok = importlib.util.find_spec("dspy") is not None

    provider_entry = []
    base_url = os.environ.get(LM_BASE_URL_ENV, "") or ""
    provider_entry.append({
        "provider": "local",
        "kind": "openai-compatible endpoint (Ollama / LM Studio / vLLM)",
        "key_present": bool(os.environ.get(LM_API_KEY_ENV)),
        "base_url": base_url or None,
        "reachable": local["reachable"],
        "model_count": len(local["models"]),
    })
    if gateway_base_url:
        provider_entry.append({
            "provider": "gateway",
            "kind": "OpenAI-compatible gateway (OmniRoute)",
            "key_present": bool(os.environ.get(GATEWAY_API_KEY_ENV)),
            "base_url": gateway_base_url,
            "reachable": gateway.get("reachable"),
            "model_count": len(gateway.get("models", [])),
        })
    for provider, key in CLOUD_KEYS:
        provider_entry.append({
            "provider": provider,
            "kind": "cloud",
            "key_present": bool(os.environ.get(key)),
            "base_url": None,
            "reachable": None,
            "model_count": 0,
        })

    configured = _provider()
    return {
        "ok": True,
        "dspy_installed": dspy_ok,
        "providers": provider_entry,
        "models": local["models"],
        "gateway_models": gateway.get("models", []),
        "local_reachable": local["reachable"],
        "configured": {
            "provider": configured,
            "model": (os.environ.get(GATEWAY_MODEL_ENV)
                      if configured == "gateway" else os.environ.get(LM_ENV)) or None,
            "api_key_present": bool(os.environ.get(LM_API_KEY_ENV)
                                    or os.environ.get("OPENAI_API_KEY")
                                    or os.environ.get("ANTHROPIC_API_KEY")
                                    or os.environ.get(GATEWAY_API_KEY_ENV)),
            "auto_model": DEFAULT_MODELS.get(configured),
        },
        "adapter": {
            "note": "switch provider by env, not by code (TRADERAIG_DSPY_LM_BASE_URL / "
                    "TRADERAIG_GATEWAY_BASE_URL / TRADERAIG_GATEWAY_MODEL / "
                    "OPENAI_API_KEY / ANTHROPIC_API_KEY)",
            "priority": "gateway(OmniRoute) > local(base_url) > anthropic(no openai key) > openai > dspy",
        },
    }


__all__ = ["catalog", "probe_local_models", "probe_gateway_models", "DEFAULT_MODELS"]
