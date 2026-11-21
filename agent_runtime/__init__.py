"""AI Executive Orchestrator -- P0 coordination layer (DESIGN / PLANNED origin).

This package is the coordination layer described in
``TRADERAIG_AI_ENTERPRISE_AND_DIGITAL_ECONOMY_ARCHITECTURE.md``. It sits ABOVE
the existing TraderAIG modules and docks onto their canonical seams:

* roster        -> :mod:`research.workforce.registry` (the ten named seats)
* action gate   -> :mod:`research.workforce.gateway` (only ``propose`` is allowed)
* proposals     -> :mod:`research.workforce.service` (the governed worker loop)

It is deliberately NOT a second identity, entitlement, trading, ledger, event or
API system. The orchestrator orders and reports bounded proposals; it has no
approval, grant, wallet, issuance or trade surface. Authority stays with the
existing canonical modules named in ``adapters.AUTHORITY_MAP``.

Nothing here starts a process, opens a terminal, places an order or touches the
database. Creation of any further directory, runtime agent, token ledger, API
route or implementation requires a new explicit gate.
"""

from .adapters import (
    AUTHORITY_MAP,
    DEPARTMENT_IDS,
    EntitlementAdapter,
    WalletReadAdapter,
    authority_map,
)
from .inference import (
    ALTERNATIVE_PROVIDER,
    ALTERNATIVE_STATUS,
    PRIMARY_PROVIDER,
    AdvisoryDraft,
    AdvisoryProvider,
    InferenceUnavailable,
)
from .orchestrator import (
    DEPARTMENTS,
    AgentOrchestrator,
    CoordinationRequest,
    CoordinationResult,
)

__all__ = [
    "ALTERNATIVE_PROVIDER",
    "ALTERNATIVE_STATUS",
    "AUTHORITY_MAP",
    "DEPARTMENTS",
    "DEPARTMENT_IDS",
    "PRIMARY_PROVIDER",
    "AdvisoryDraft",
    "AdvisoryProvider",
    "AgentOrchestrator",
    "CoordinationRequest",
    "CoordinationResult",
    "EntitlementAdapter",
    "InferenceUnavailable",
    "WalletReadAdapter",
    "authority_map",
]
