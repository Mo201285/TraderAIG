"""Read-only adapters over canonical authorities -- no decision, no state.

An adapter renders an EXISTING authority's read surface into a bounded, honest
dictionary. It keeps no balances, no entitlements, no sessions and no events;
it names the canonical owner as the source and travels with
``is_authorisation: False``. The caller must still ask the canonical service to
decide anything -- an adapter is a view, never a proxy with write power.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Any, Callable, Dict, Mapping

from research.evidence_plane import IS_AUTHORISATION, TRADE_AUTHORITY

# Descriptive ownership map. The canonical module decides; this layer only
# reports where the decision lives. No agent_runtime module may appear here.
AUTHORITY_MAP: Mapping[str, str] = MappingProxyType({
    "identity": "governance/identity.py",
    "session": "governance/auth.py",
    "product_catalogue": "governance/products.py",
    "effective_entitlement": "operations/api.py:/entitlements/status",
    "wallet_ledger": "governance/payments.py",
    "payment_providers": "governance/payments.py",
    "trade_decision": "risk/governor.py",
    "agent_action_gate": "research/workforce/gateway.py",
    "agent_roster": "research/workforce/registry.py",
    "event_bus": "core/events.py",
    "api_catalogue": "operations/api.py:/system/routes",
    "governed_changes": "governance/change_requests.py",
})

DEPARTMENT_IDS = (
    "investment_trading", "economy_finance", "marketing_growth",
    "commercial_offers", "xtaig_economy", "engineering_ai",
    "governance_audit",
)


def authority_map() -> Dict[str, Any]:
    return {
        "owners": dict(AUTHORITY_MAP),
        "read_only": True,
        "orchestrator_is_authority": False,
        "is_authorisation": IS_AUTHORISATION,
        "trade_authority": TRADE_AUTHORITY,
    }


class EntitlementAdapter:
    """Reports the canonical effective rule: identity.can OR products.has.

    The two callables are injected from the canonical services. This adapter
    does not cache, grant or revoke anything; it mirrors the existing report at
    ``operations/api.py:/entitlements/status`` and says so.
    """

    def __init__(self, can: Callable[[Any, str], bool],
                 has: Callable[[Any, str], bool]) -> None:
        self._can = can
        self._has = has

    def effective(self, principal: Any, capability: str) -> Dict[str, Any]:
        cap = str(capability or "").strip()
        if not cap:
            raise ValueError("a capability is required")
        by_subscription = bool(self._can(principal, cap))
        by_product = bool(self._has(principal, cap))
        return {
            "capability": cap,
            "effective": by_subscription or by_product,
            "sources": {"subscription": by_subscription, "product": by_product},
            "rule": "identity.can OR products.has",
            "source": "governance/identity.py + governance/products.py",
            "grants_what": None,
            "is_authorisation": IS_AUTHORISATION,
            "trade_authority": TRADE_AUTHORITY,
        }


class WalletReadAdapter:
    """Renders the single wallet's status; exposes no credit or transfer."""

    def __init__(self, status: Callable[[Any], Dict[str, Any]]) -> None:
        self._status = status

    def status(self, principal: Any) -> Dict[str, Any]:
        payload = self._status(principal)
        if not isinstance(payload, dict):
            raise ValueError("wallet status must be a mapping")
        return {
            "status": dict(payload),
            "source": "governance/payments.py",
            "writes_allowed": False,
            "is_authorisation": IS_AUTHORISATION,
            "trade_authority": TRADE_AUTHORITY,
        }


__all__ = [
    "AUTHORITY_MAP",
    "DEPARTMENT_IDS",
    "EntitlementAdapter",
    "WalletReadAdapter",
    "authority_map",
]
