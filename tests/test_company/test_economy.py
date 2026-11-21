"""Slice P1 guard tests for the read-only Economy & Finance model.

No test touches a database, the network, a real key or a canonical singleton.
Every read callable is injected. The hard rules pinned here:

* the model holds no balance and exposes no write/approval surface;
* unmeasured finance metrics are ``measured: False, value: None`` with a reason;
* observations keep source + caveat and are never relabelled as revenue/cost/
  treasury;
* XTAIG is a separate namespace with no dollar-ledger conversion;
* a failed read becomes "unmeasured", never zero, and leaks no exception text.
"""

import sys
from pathlib import Path
from types import MappingProxyType

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from company.economy import (  # noqa: E402
    UNAVAILABLE_METRICS,
    EconomyModel,
)
from research.evidence_plane import IS_AUTHORISATION, TRADE_AUTHORITY  # noqa: E402

FORBIDDEN_METHODS = {
    "charge", "charge_product", "refund", "credit", "transfer", "grant",
    "revoke", "suspend", "reinstate", "issue", "mint", "mine", "promote",
    "approve", "authorise", "authorize", "settle", "pay", "withdraw",
    "set_balance", "update", "delete", "write", "commit", "reset",
}


def _payment_status():
    return {"mode": "sandbox", "provider": "sandbox", "live_armed": False,
            "ledger_succeeded": 3, "ledger_total": 5}


def _catalog():
    return {"catalog": [{"product_id": "challenge_basic", "price_usd": 9.99}]}


def _pnl():
    return {"company": {"net_pnl": 123.45, "trades": 7}}


def _wallet(user_id):
    return {"user_id": user_id, "balance_usd": 50.0, "earned_usd": 100.0,
            "spent_usd": 50.0, "succeeded": 2, "entries": []}


def _product_status(user_id):
    return {"user_id": user_id, "owner_override": False,
            "entitlements": [{"price_usd": 9.99}]}


def _model():
    return EconomyModel(
        payment_status=_payment_status, product_catalog=_catalog,
        product_status=_product_status, pnl_report=_pnl, wallet=_wallet)


# ---------------------------------------------------------------------------
# 1. no write surface, no local state
# ---------------------------------------------------------------------------
def test_no_write_or_authority_method_exists():
    surface = set(EconomyModel.surface())
    assert surface.isdisjoint(FORBIDDEN_METHODS)
    assert surface == {
        "observations", "report", "surface", "unavailable_metrics", "xtaig",
    }


def test_instance_holds_only_injected_readers():
    model = _model()
    assert set(vars(model)) == {
        "_payment_status", "_product_catalog", "_product_status",
        "_pnl_report", "_wallet",
    }
    serialised = repr(vars(model))
    for word in ("balance", "ledger", "revenue", "treasury", "supply"):
        assert word not in serialised


def test_construction_does_not_call_readers(monkeypatch):
    for name in ("_default_payment_status", "_default_wallet",
                 "_default_product_catalog", "_default_product_status",
                 "_default_pnl_report"):
        monkeypatch.setattr(
            EconomyModel, name,
            staticmethod(lambda *_a, **_k: pytest.fail("reader called early")))
    model = EconomyModel()
    assert isinstance(model, EconomyModel)


def test_each_injected_reader_called_exactly_once():
    calls = []

    def count(name, fn):
        def inner(*args):
            calls.append(name)
            return fn(*args)
        return inner

    model = EconomyModel(
        payment_status=count("status", _payment_status),
        product_catalog=count("catalog", _catalog),
        product_status=count("pstatus", _product_status),
        pnl_report=count("pnl", _pnl),
        wallet=count("wallet", _wallet))
    model.report(user_id="u1")
    assert sorted(calls) == ["catalog", "pnl", "pstatus", "status", "wallet"]


# ---------------------------------------------------------------------------
# 2. honest unmeasured metrics
# ---------------------------------------------------------------------------
def test_unavailable_mapping_is_immutable():
    assert isinstance(UNAVAILABLE_METRICS, MappingProxyType)
    with pytest.raises(TypeError):
        UNAVAILABLE_METRICS["company_revenue_usd"] = "0"


def test_every_unavailable_metric_is_null_with_a_reason():
    metrics = EconomyModel.unavailable_metrics()
    assert set(metrics) == set(UNAVAILABLE_METRICS)
    for name, item in metrics.items():
        assert item["name"] == name
        assert item["measured"] is False
        assert item["value"] is None
        assert item["reason"], name
        assert item["source"]
        assert item["caveat"]
        assert item["is_authorisation"] is IS_AUTHORISATION is False
        assert item["trade_authority"] == TRADE_AUTHORITY


def test_no_numeric_revenue_cost_or_treasury_anywhere_in_report():
    names = set(UNAVAILABLE_METRICS)

    def walk(obj):
        if isinstance(obj, dict):
            if obj.get("name") in names:
                assert obj["measured"] is False
                assert obj["value"] is None
            for value in obj.values():
                walk(value)
        elif isinstance(obj, list):
            for value in obj:
                walk(value)

    walk(_model().report(user_id="u1"))


def test_core_finance_metrics_are_explicitly_unavailable():
    unavailable = _model().report()["unavailable"]
    for name in ("company_revenue_usd", "company_costs_usd",
                 "treasury_balance_usd", "net_income_usd", "cashflow_usd",
                 "burn_rate_usd", "runway_days", "gross_margin",
                 "customer_acquisition_cost_usd",
                 "customer_lifetime_value_usd"):
        assert unavailable[name]["value"] is None


# ---------------------------------------------------------------------------
# 3. observations keep their provenance and caveats
# ---------------------------------------------------------------------------
def test_observations_have_source_and_caveat():
    observations = _model().observations()
    assert set(observations) == {
        "payment_processor", "catalogue_prices", "realised_trading_pnl",
    }
    for name, item in observations.items():
        assert item["name"] == name
        assert item["measured"] is True
        assert item["source"]
        assert item["caveat"]
        assert item["is_authorisation"] is False


def test_sandbox_amounts_are_qualified_and_not_promoted():
    report = _model().report()
    payment = report["observations"]["payment_processor"]
    assert payment["value"]["mode"] == "sandbox"
    assert "simulated" in payment["caveat"]
    assert "not an authorisation" in payment["caveat"]


def test_trading_pnl_is_not_billing_revenue():
    pnl = _model().report()["observations"]["realised_trading_pnl"]
    assert pnl["value"]["company"]["net_pnl"] == 123.45
    assert "NOT billing revenue" in pnl["caveat"]
    assert "not a cash balance" in pnl["caveat"]
    assert _model().report()["unavailable"]["company_revenue_usd"]["value"] is None


def test_declared_prices_are_not_charges():
    catalogue = _model().report()["observations"]["catalogue_prices"]
    assert catalogue["value"]["catalog"][0]["price_usd"] == 9.99
    assert "NOT charges" in catalogue["caveat"]


def test_wallet_credits_are_not_revenue():
    wallet = _model().report(user_id="u1")["observations"]["wallet"]
    assert wallet["value"]["earned_usd"] == 100.0
    assert "neither of which is company revenue" in wallet["caveat"]
    assert "USD is implicit" in wallet["caveat"]


def test_entitlement_override_is_not_a_purchase():
    ent = _model().report(user_id="u1")["observations"]["entitlements"]
    assert "owner_override is not a purchase" in ent["caveat"]


def test_user_scoped_observations_are_opt_in():
    assert "wallet" not in _model().observations()
    scoped = _model().observations(user_id="  u1  ")
    assert set(scoped) >= {"wallet", "entitlements"}
    assert scoped["wallet"]["value"]["user_id"] == "u1"


# ---------------------------------------------------------------------------
# 4. fail closed, no fabrication, no leakage
# ---------------------------------------------------------------------------
def test_failed_read_becomes_unmeasured_not_zero():
    def boom():
        raise OSError("offline")

    model = EconomyModel(payment_status=boom, product_catalog=_catalog,
                         pnl_report=_pnl)
    item = model.observations()["payment_processor"]
    assert item["measured"] is False
    assert item["value"] is None
    assert "OSError" in item["reason"]


def test_exception_message_is_not_echoed():
    secret = "Bearer-never-print-this-key"

    def boom():
        raise OSError(secret)

    model = EconomyModel(payment_status=boom)
    assert secret not in repr(model.observations()["payment_processor"])


# ---------------------------------------------------------------------------
# 5. XTAIG separation
# ---------------------------------------------------------------------------
def test_xtaig_is_separate_unmeasured_and_has_no_authority():
    xt = _model().report()["xtaig"]
    assert xt["namespace"] == "xtaig"
    assert xt["separate_from_dollar_ledger"] is True
    assert xt["xt_absent"] is True
    assert xt["issuance_authority"] is None
    assert xt["measured"] is False
    assert xt["value"] is None
    assert "not a managed token supply" in xt["reason"]
    assert "No conversion" in xt["caveat"]
    assert "biometric" in xt["reason"]
    assert xt["is_authorisation"] is False


def test_xtaig_and_dollar_metrics_are_disjoint_namespaces():
    report = _model().report()
    assert "xtaig_supply" not in report["unavailable"]
    assert report["xtaig"]["namespace"] == "xtaig"
    for item in report["unavailable"].values():
        assert "XTAIG" not in item["reason"]
