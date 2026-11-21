"""Read-only Economy & Finance model over TraderAIG's canonical services.

Gate 2026-11-20 (enterprise slice P1): render an honest revenue / cost /
treasury *view* over the existing payment ledger and product/PnL services.

Hard rules for this module:

* It holds **no** balances, ledger rows, entitlements, sessions or events. The
  only state is the injected read callables; nothing is cached.
* It exposes **no** write surface (no ``credit``/``transfer``/``charge``/
  ``refund``/``grant``/``issue``/``approve``). The canonical services remain
  the sole financial and decision authority.
* It never turns wallet credits, sandbox amounts, declared catalogue prices or
  trading PnL into audited revenue, cost or treasury figures. Those are
  reported as separate, heavily caveated OBSERVATIONS, never as money earned.
* Every unmeasured metric is ``measured: False, value: None, reason: ...``.
  A missing source is never silently rendered as zero.
* ``xtaig`` is a strictly separate namespace: today it is wallet credit
  entries, not a token supply; ``XT`` does not exist; no conversion to or from
  the dollar ledger is performed.

Defaults resolve lazily to the canonical singletons, so importing this module
performs no I/O, opens no database and needs no credential.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Any, Callable, Dict, Mapping, Optional

from research.evidence_plane import IS_AUTHORISATION, TRADE_AUTHORITY

ReadFn = Callable[[], Dict[str, Any]]
ReadFn1 = Callable[[str], Dict[str, Any]]

SOURCE_PAYMENTS = "governance/payments.py:status"
SOURCE_WALLET = "governance/payments.py:wallet"
SOURCE_PRODUCTS = "governance/products.py:catalog"
SOURCE_ENTITLEMENTS = "governance/products.py:status"
SOURCE_PNL = "company/pnl_attribution.py:report"

# Metrics with NO implementation anywhere in the codebase (verified by the
# P1 read-only inventory, 2026-11-20). They stay unavailable rather than being
# guessed from adjacent data.
UNAVAILABLE_METRICS: Mapping[str, str] = MappingProxyType({
    "company_revenue_usd": (
        "No recognised-revenue accounting exists. Wallet credits are issued "
        "credits, sandbox amounts are simulated, declared catalogue prices are "
        "not charges, and realised trading PnL is not billing revenue."
    ),
    "company_costs_usd": (
        "No expense/cost ledger exists (infrastructure, model usage, fees, "
        "salaries). Model usage is an unpersisted passthrough, not spend."
    ),
    "treasury_balance_usd": (
        "No treasury, reserve or cash-on-hand account is implemented."
    ),
    "net_income_usd": (
        "Requires both recognised revenue and accounted costs; neither exists."
    ),
    "gross_margin": (
        "Requires recognised revenue and cost of goods; neither is measured."
    ),
    "cashflow_usd": "No cash-flow event source is implemented.",
    "burn_rate_usd": (
        "Requires an accounted cost time series; no expense ledger exists."
    ),
    "runway_days": "Requires a cash balance and a burn rate; neither exists.",
    "customer_acquisition_cost_usd": (
        "No acquisition-attribution or cost source is implemented."
    ),
    "customer_lifetime_value_usd": (
        "No recognised-revenue time series per customer exists."
    ),
    "unit_economics": "Requires CAC, LTV and marginal cost; none are measured.",
    "outstanding_credit_liability_usd": (
        "Wallet credits are tracked, but no accounting valuation or liability "
        "policy exists."
    ),
    "invoice_count": "No invoicing implementation exists.",
})

CAVEAT_PAYMENTS = (
    "Processor/gate state only. In sandbox mode all amounts are simulated; "
    "live_armed is a gate fact, not an authorisation."
)
CAVEAT_CATALOGUE = (
    "Declared server-side list prices, NOT charges, sales or recognised revenue."
)
CAVEAT_PNL = (
    "Realised trading PnL by strategy/desk/owner. This is trading performance; "
    "it is NOT billing revenue, has no currency field, and is not a cash balance."
)
CAVEAT_WALLET = (
    "Single canonical wallet only. USD is implicit (no per-row currency). "
    "earned_usd includes issued credits and inbound P2P transfers, neither of "
    "which is company revenue. Sandbox amounts are simulated. details is "
    "free-text metadata, not an accounting taxonomy."
)
CAVEAT_ENTITLEMENTS = (
    "owner_override is not a purchase. Grants, promotions and zero-price "
    "referral rewards are not revenue, and effective status is not a charge record."
)


def _fact(name: str, value: Any, source: str, caveat: str) -> Dict[str, Any]:
    return {
        "name": name,
        "measured": True,
        "value": value,
        "source": source,
        "caveat": caveat,
        "is_authorisation": IS_AUTHORISATION,
        "trade_authority": TRADE_AUTHORITY,
    }


def _unmeasured(name: str, reason: str, source: str) -> Dict[str, Any]:
    return {
        "name": name,
        "measured": False,
        "value": None,
        "reason": reason,
        "source": source,
        "caveat": "not measured; no value is fabricated or inferred",
        "is_authorisation": IS_AUTHORISATION,
        "trade_authority": TRADE_AUTHORITY,
    }


class EconomyModel:
    """A view over canonical read surfaces. No state, no authority, no writes."""

    def __init__(self, *, payment_status: Optional[ReadFn] = None,
                 product_catalog: Optional[ReadFn] = None,
                 product_status: Optional[ReadFn1] = None,
                 pnl_report: Optional[ReadFn] = None,
                 wallet: Optional[ReadFn1] = None) -> None:
        # Injected callables are the only inputs. No canonical singleton is
        # imported until the corresponding read is actually requested.
        self._payment_status = payment_status
        self._product_catalog = product_catalog
        self._product_status = product_status
        self._pnl_report = pnl_report
        self._wallet = wallet

    # -- lazy canonical defaults ---------------------------------------------
    @staticmethod
    def _default_payment_status() -> Dict[str, Any]:
        from governance.payments import payments_service
        return payments_service.status()

    @staticmethod
    def _default_wallet(user_id: str) -> Dict[str, Any]:
        from governance.payments import payments_service
        return payments_service.wallet(user_id)

    @staticmethod
    def _default_product_catalog() -> Dict[str, Any]:
        from governance.products import products
        return {"catalog": products.catalog()}

    @staticmethod
    def _default_product_status(user_id: str) -> Dict[str, Any]:
        from governance.products import products
        return products.status(user_id)

    @staticmethod
    def _default_pnl_report() -> Dict[str, Any]:
        from company.pnl_attribution import pnl_attribution
        return pnl_attribution.report()

    @staticmethod
    def _observe(name: str, reader: Callable[[], Any], source: str,
                 caveat: str) -> Dict[str, Any]:
        try:
            value = reader()
        except Exception as exc:  # a failed read is unmeasured, never zero
            # Only the exception TYPE is reported: no message that might carry
            # a URL/credential is ever echoed into a report.
            return _unmeasured(
                name, f"source read failed ({type(exc).__name__})", source)
        return _fact(name, value, source, caveat)

    # -- measured observations -----------------------------------------------
    def _payment_processor(self) -> Dict[str, Any]:
        return self._observe(
            "payment_processor",
            self._payment_status or self._default_payment_status,
            SOURCE_PAYMENTS, CAVEAT_PAYMENTS)

    def _catalogue_prices(self) -> Dict[str, Any]:
        return self._observe(
            "catalogue_prices",
            self._product_catalog or self._default_product_catalog,
            SOURCE_PRODUCTS, CAVEAT_CATALOGUE)

    def _trading_pnl(self) -> Dict[str, Any]:
        return self._observe(
            "realised_trading_pnl",
            self._pnl_report or self._default_pnl_report,
            SOURCE_PNL, CAVEAT_PNL)

    def _wallet_fact(self, user_id: str) -> Dict[str, Any]:
        reader = self._wallet or self._default_wallet
        return self._observe(
            "wallet", lambda: reader(user_id), SOURCE_WALLET, CAVEAT_WALLET)

    def _entitlement_fact(self, user_id: str) -> Dict[str, Any]:
        reader = self._product_status or self._default_product_status
        return self._observe(
            "entitlements", lambda: reader(user_id),
            SOURCE_ENTITLEMENTS, CAVEAT_ENTITLEMENTS)

    # -- unmeasured namespaces -----------------------------------------------
    @staticmethod
    def unavailable_metrics() -> Dict[str, Dict[str, Any]]:
        """Every finance metric with no implementation, with an honest reason."""
        return {
            name: _unmeasured(name, reason, "not implemented in this repository")
            for name, reason in UNAVAILABLE_METRICS.items()
        }

    @staticmethod
    def xtaig() -> Dict[str, Any]:
        """Separate XTAIG namespace. No dollar-ledger mixing, ever."""
        return {
            "namespace": "xtaig",
            "separate_from_dollar_ledger": True,
            "xt_absent": True,
            "issuance_authority": None,
            "measured": False,
            "value": None,
            "reason": (
                "XTAIG today is wallet credit entries from research rewards, "
                "not a managed token supply; XT does not exist. No approved "
                "deterministic issuance rules, budget, protected keys, "
                "auditable token ledger or legal/financial/tax review exist. "
                "Raw biometric data is forbidden."
            ),
            "caveat": (
                "No conversion, settlement or implicit netting against the "
                "dollar wallet ledger is performed."
            ),
            "source": "accounts/research_rewards.py (credit entries only)",
            "is_authorisation": IS_AUTHORISATION,
            "trade_authority": TRADE_AUTHORITY,
        }

    # -- public read surface -------------------------------------------------
    def observations(self, *, user_id: str = "") -> Dict[str, Dict[str, Any]]:
        """Only what can actually be read today, each with source and caveat."""
        result = {
            "payment_processor": self._payment_processor(),
            "catalogue_prices": self._catalogue_prices(),
            "realised_trading_pnl": self._trading_pnl(),
        }
        uid = str(user_id or "").strip()
        if uid:
            result["wallet"] = self._wallet_fact(uid)
            result["entitlements"] = self._entitlement_fact(uid)
        return result

    def report(self, *, user_id: str = "") -> Dict[str, Any]:
        """The complete read-only economy/finance fact sheet."""
        return {
            "generated_by": "company/economy.py",
            "read_only": True,
            "no_second_ledger": True,
            "no_financial_authority": True,
            "is_authorisation": IS_AUTHORISATION,
            "trade_authority": TRADE_AUTHORITY,
            "observations": self.observations(user_id=user_id),
            "unavailable": self.unavailable_metrics(),
            "xtaig": self.xtaig(),
        }

    @staticmethod
    def surface() -> tuple:
        """Public attribute names, so guard tests can prove no write surface."""
        return tuple(n for n in dir(EconomyModel) if not n.startswith("_"))


economy = EconomyModel()

__all__ = [
    "CAVEAT_CATALOGUE",
    "CAVEAT_ENTITLEMENTS",
    "CAVEAT_PAYMENTS",
    "CAVEAT_PNL",
    "CAVEAT_WALLET",
    "SOURCE_ENTITLEMENTS",
    "SOURCE_PAYMENTS",
    "SOURCE_PNL",
    "SOURCE_PRODUCTS",
    "SOURCE_WALLET",
    "UNAVAILABLE_METRICS",
    "EconomyModel",
    "economy",
]
