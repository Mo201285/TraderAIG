"""Click-only tracking for the operator's public ForTraders affiliate link."""
from __future__ import annotations

import time
from typing import Any, Dict
from urllib.parse import quote, urlsplit

from persistence.repositories_accounts import ExternalProviderRepository
from persistence.repositories_attribution import (
    ForTradersAffiliateClickRepository,
)


class ForTradersAffiliateTrackingError(ValueError):
    """The provider registry cannot supply a safe ForTraders destination."""


class ForTradersAffiliateTrackingService:
    PROVIDER_ID = "fortraders"

    def __init__(self) -> None:
        self.providers = ExternalProviderRepository()
        self.clicks = ForTradersAffiliateClickRepository()

    def summary(self) -> Dict[str, Any]:
        provider, _ = self._destination()
        return {
            "provider_id": self.PROVIDER_ID,
            "affiliate_code": str(provider["affiliate_code"]).strip(),
            "redirect_path": "/r/fortraders",
            **self.clicks.summary(self.PROVIDER_ID),
            "click_tracking_only": True,
            "conversion_tracking": False,
            "is_authorisation": False,
            "read_only": True,
        }

    def record_redirect(self) -> str:
        _, destination = self._destination()
        self.clicks.record_redirect(self.PROVIDER_ID, time.time())
        return destination

    def _destination(self) -> tuple[Dict[str, Any], str]:
        provider = self.providers.get(self.PROVIDER_ID)
        if not provider or provider.get("status") != "active":
            raise ForTradersAffiliateTrackingError("provider_unavailable")

        code = str(provider.get("affiliate_code") or "").strip()
        template = str(provider.get("tracking_url") or "").strip()
        if not code:
            raise ForTradersAffiliateTrackingError(
                "provider_affiliate_code_missing")
        if "{affiliate_code}" not in template:
            raise ForTradersAffiliateTrackingError(
                "provider_tracking_template_missing")

        destination = template.replace(
            "{affiliate_code}", quote(code, safe=""))
        try:
            parsed = urlsplit(destination)
            port = parsed.port
        except ValueError as exc:
            raise ForTradersAffiliateTrackingError(
                "provider_tracking_url_invalid") from exc
        expected_query = f"affiliateCode={quote(code, safe='')}"
        if (
            parsed.scheme != "https"
            or parsed.hostname != "app.fortraders.com"
            or parsed.path != "/trading/new-challenge"
            or parsed.query != expected_query
            or parsed.username is not None
            or parsed.password is not None
            or port is not None
            or parsed.fragment
        ):
            raise ForTradersAffiliateTrackingError(
                "provider_tracking_url_invalid")
        return provider, destination


fortraders_affiliate_tracking = ForTradersAffiliateTrackingService()
