"""Attribution models for Skro referral links."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional


@dataclass
class AttributionLink:
    attribution_id: str
    user_id: str
    offer_id: str
    tracking_url: str
    provider: str = "skro"
    status: str = "pending"
    campaign_id: str = ""
    sub1: str = ""
    sub2: str = ""
    sub3: str = ""
    expires_at: float = 0.0
    created_at: str = ""
    updated_at: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "attribution_id": self.attribution_id,
            "user_id": self.user_id,
            "offer_id": self.offer_id,
            "tracking_url": self.tracking_url,
            "provider": self.provider,
            "status": self.status,
            "campaign_id": self.campaign_id,
            "sub1": self.sub1,
            "sub2": self.sub2,
            "sub3": self.sub3,
            "expires_at": self.expires_at,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass
class ConversionResult:
    ok: bool
    reason: str = ""
    grant: Optional[Dict[str, Any]] = None
    attribution_id: str = ""
    conversion_id: str = ""
    details: Dict[str, Any] = field(default_factory=dict)
