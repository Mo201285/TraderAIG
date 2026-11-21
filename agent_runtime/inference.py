"""Advisory model provider seam -- OmniRoute primary, Suparagent documented alternative.

Explicit gate 2026-11-20: the executive coordination layer may use the local
OmniRoute gateway to DRAFT advisory text for proposals. This is not a decision
surface. Model output never grants an entitlement, places a trade, promotes a
strategy, changes risk, or bypasses ``research/workforce/gateway.py``.

The alternative, Suparagent, is documented only: its OpenAI-compatible engine
uses the SAME OmniRoute upstream, it is chat-only, it needs an app sign-in, and
it exposes no runtime API. There is therefore no auto-fallback to invent -- a
failed OmniRoute call fails closed and reports the alternative honestly.

No key value is ever read into a log or a result; only a boolean presence flag
is exposed. The real client is imported lazily, following the established
pattern in ``research/missions/runner.py``, so importing this module performs
no network call and needs no credential.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Tuple

from research.evidence_plane import IS_AUTHORISATION, TRADE_AUTHORITY

PRIMARY_PROVIDER = "omniroute"
ALTERNATIVE_PROVIDER = "suparagent"

# Honest description of the alternative; NOT an executable client.
ALTERNATIVE_STATUS: Dict[str, Any] = {
    "name": ALTERNATIVE_PROVIDER,
    "active": False,
    "reason": ("chat-only desktop app; uses the same OmniRoute upstream; "
               "requires app sign-in; no runtime API is exposed"),
    "is_authorisation": IS_AUTHORISATION,
    "trade_authority": TRADE_AUTHORITY,
}

_DRAFT_PREFIX = "[OmniRoute advisory draft]"


class InferenceUnavailable(RuntimeError):
    """Fail-closed error when no configured advisory model can be reached."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class AdvisoryDraft:
    text: str
    provider: str
    model: str
    advisory_only: bool = True

    def as_dict(self) -> Dict[str, Any]:
        return {
            "text": self.text,
            "provider": self.provider,
            "model": self.model,
            "advisory_only": self.advisory_only,
            "prefix": _DRAFT_PREFIX,
            "is_authorisation": IS_AUTHORISATION,
            "trade_authority": TRADE_AUTHORITY,
        }


class AdvisoryProvider:
    """OmniRoute-backed drafter with an injectable client for offline tests."""

    def __init__(self,
                 model_complete: Optional[Callable[..., Dict[str, Any]]] = None,
                 provider_model: Optional[str] = None,
                 provider_key_present: Optional[bool] = None) -> None:
        self._model_complete = model_complete
        self._provider_model = provider_model
        self._provider_key_present = provider_key_present

    def _resolve(self) -> Tuple[Callable[..., Dict[str, Any]], str]:
        if self._model_complete is not None:
            model = str(self._provider_model or "").strip()
            if not model or self._provider_key_present is False:
                raise InferenceUnavailable(
                    "provider_unconfigured",
                    "A configured advisory model is required.")
            return self._model_complete, model

        from ai.gateway import omniroute  # lazy: no import-time network or key use

        if not omniroute.MODEL or not omniroute.KEY:
            raise InferenceUnavailable(
                "provider_unconfigured",
                "The configured advisory model is unavailable.")
        return omniroute.complete, omniroute.MODEL

    def status(self) -> Dict[str, Any]:
        """Read-only provider status. Never exposes a key value."""
        result: Dict[str, Any] = {
            "primary": PRIMARY_PROVIDER,
            "alternative": dict(ALTERNATIVE_STATUS),
            "key_present": None,
            "model": "",
            "configured": False,
            "is_authorisation": IS_AUTHORISATION,
            "trade_authority": TRADE_AUTHORITY,
        }
        if self._model_complete is not None:
            result.update({
                "model": str(self._provider_model or ""),
                "key_present": self._provider_key_present is not False,
                "configured": bool(self._provider_model)
                and self._provider_key_present is not False,
            })
            return result
        try:
            from ai.gateway import omniroute
        except Exception as exc:  # an import failure is an honest unavailable
            result["reason"] = f"{type(exc).__name__}: {exc}"
            return result
        result.update({
            "model": omniroute.MODEL,
            "key_present": bool(omniroute.KEY),
            "configured": bool(omniroute.MODEL and omniroute.KEY),
        })
        return result

    def draft(self, *, task_class: str, brief: str) -> Dict[str, Any]:
        """Return an advisory draft or an honest failure. Never decides."""
        value = str(brief or "").strip()
        if not value:
            raise ValueError("an empty brief is refused")
        try:
            complete, model = self._resolve()
        except InferenceUnavailable as exc:
            return {"ok": False, "code": exc.code, "reason": exc.detail,
                    "provider": PRIMARY_PROVIDER, "draft": None,
                    "is_authorisation": IS_AUTHORISATION,
                    "trade_authority": TRADE_AUTHORITY}

        prompt = (
            "Draft advisory analysis only. Do not authorise, approve, grant, "
            "promote or trade. Return bounded text for review.\n"
            f"Task class: {task_class}\nBrief: {value}"
        )
        try:
            payload = complete(task_class, prompt)
        except Exception as exc:
            return {"ok": False, "code": "provider_call_failed",
                    "reason": f"{type(exc).__name__}: {exc}",
                    "provider": PRIMARY_PROVIDER, "model": model,
                    "draft": None,
                    "is_authorisation": IS_AUTHORISATION,
                    "trade_authority": TRADE_AUTHORITY}
        if not isinstance(payload, dict) or not payload.get("ok"):
            reason = payload.get("error", "provider returned no draft") \
                if isinstance(payload, dict) else "provider returned no draft"
            return {"ok": False, "code": "provider_no_draft", "reason": str(reason),
                    "provider": PRIMARY_PROVIDER, "model": model,
                    "draft": None,
                    "is_authorisation": IS_AUTHORISATION,
                    "trade_authority": TRADE_AUTHORITY}

        draft = AdvisoryDraft(
            text=str(payload.get("text") or "").strip(),
            provider=PRIMARY_PROVIDER,
            model=str(payload.get("model") or model),
        )
        return {"ok": bool(draft.text), "provider": PRIMARY_PROVIDER,
                "model": draft.model, "draft": draft.as_dict(),
                "reason": "" if draft.text else "provider returned empty text",
                "is_authorisation": IS_AUTHORISATION,
                "trade_authority": TRADE_AUTHORITY}


__all__ = [
    "ALTERNATIVE_PROVIDER",
    "ALTERNATIVE_STATUS",
    "PRIMARY_PROVIDER",
    "AdvisoryDraft",
    "AdvisoryProvider",
    "InferenceUnavailable",
]
