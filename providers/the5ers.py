"""The5ers: the second External Provider adapter, read-only.

The5ers enters the platform as a registry row plus this adapter, the same
shape as ForTraders. Everything here is a probe of the provider's
*contract* -- what The5ers contest accounts look like, which venues they
live on, and how a contest registration is verified. There is deliberately
no network code, no credential handling and no trade authority in this
file: the adapter's job in Phase A is to make provider facts *readable*,
not to act on them.

The `policy_adapter` slot on the registry row names this class
("providers.the5ers:The5ersProviderAdapter"); a later phase may let the
Policy Registry resolve that name to translate a provider contract into
policy rules. A The5ers contest account stays monitoring-only until the
Phase C gates are met (EA question answered in writing, a Forex strategy
promoted, the one-position guard built, the allow-list recorded, and an
explicit live consent from that account's owner).
"""

from __future__ import annotations

from typing import Any, Dict, List

PROVIDER_ID = "the5ers"
PROVIDER_NAME = "The5ers"
PROVIDER_TYPE = "funded-prop"
REFERRAL_PROGRAM = None
TRACKING_METHOD = None
VERIFICATION_METHOD = "hub-contest-registration"
SUPPORTED_VENUES = ["mt5"]
SUPPORTED_ACCOUNTS = ["contest", "demo", "funded"]


class The5ersProviderAdapter:
    """Read-only contract probe for the The5ers provider."""

    provider_id = PROVIDER_ID
    name = PROVIDER_NAME
    provider_type = PROVIDER_TYPE
    referral_program = REFERRAL_PROGRAM
    tracking_method = TRACKING_METHOD
    verification_method = VERIFICATION_METHOD
    _supported_venues = list(SUPPORTED_VENUES)
    _supported_accounts = list(SUPPORTED_ACCOUNTS)
    policy_adapter = f"{__name__}:The5ersProviderAdapter"

    def descriptor(self) -> Dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "name": self.name,
            "provider_type": self.provider_type,
            "referral_program": self.referral_program,
            "tracking_method": self.tracking_method,
            "verification_method": self.verification_method,
            "supported_venues": list(self._supported_venues),
            "supported_accounts": list(self._supported_accounts),
            "policy_adapter": self.policy_adapter,
            "is_authorisation": False,
            "read_only": True,
            "trade_authority": "risk/governor.py",
        }

    def supported_venues(self) -> List[str]:
        return list(self._supported_venues)

    def supported_accounts(self) -> List[str]:
        return list(self._supported_accounts)

    def verification_requirements(self) -> Dict[str, Any]:
        return {
            "verification_method": self.verification_method,
            "required_evidence": (
                "a Hub contest registration for a Top 100 weekly round, "
                "with the MT5 contest credentials collected from the Hub "
                "dashboard on the contest start day (Wednesday)"),
            "verified_by": "operator adoption step (Phase A read-only probe; "
                           "never this adapter)",
            "is_verification_result": False,
        }
