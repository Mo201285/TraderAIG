"""VT-01..VT-08 — product-grant dedupe verification cases.

Designed in `P1_3_VERIFICATION_PROTOCOL_PRODUCT_GRANT_DEDUPE.md` §V3 and written
under the explicit authorization recorded in `NINE_GATES_ACCEPTANCE_REPORT.md`
§24. They were later run under the separate authorization in §25 with `8 passed`.

The suite's conftest already disables persistence and live DB writes. The fixture
below additionally isolates the `products` and `identity` singletons and spies
on `_persist`/`record_audit`, so the cases assert the local dedupe branch without
touching a database.
"""
import time

import pytest

from governance import identity as gov_identity
from governance import products as products_mod
from governance.identity import Entitlement


@pytest.fixture
def isolated_grant(monkeypatch):
    """A fresh user and product cache with spies on audit and persistence."""
    idents = gov_identity.identity
    service = products_mod.products
    saved = (
        idents._users,
        idents._subscriptions,
        idents._audit,
        service._entitlements,
    )
    idents._users = {}
    idents._subscriptions = {}
    idents._audit = []
    service._entitlements = {}

    audits = []
    persists = []
    monkeypatch.setattr(products_mod, "_persist", lambda ent: persists.append(ent))
    monkeypatch.setattr(
        products_mod.identity, "record_audit",
        lambda *args, **kwargs: audits.append((args, kwargs)),
    )

    uid = idents.create_user(
        "grant-dedupe@example.test", "Grant Dedupe").user_id
    # Ignore user-creation bookkeeping; only grant-path calls are under test.
    audits.clear()
    persists.clear()

    yield uid, audits, persists

    (
        idents._users,
        idents._subscriptions,
        idents._audit,
        service._entitlements,
    ) = saved


def _audits_for(audits, action):
    """Details dicts of record_audit calls whose action matches ``action``."""
    return [
        args[4] for args, _ in audits
        if len(args) >= 5 and args[1] == action
    ]


def test_vt01_same_charge_id_is_idempotent(isolated_grant):
    """VT-01: repeating the same charge returns the unchanged record."""
    uid, audits, persists = isolated_grant

    first = products_mod.products.grant(
        uid, "challenge_basic", charge_id="ch1", actor="test")
    second = products_mod.products.grant(
        uid, "challenge_basic", charge_id="ch1", actor="test")

    assert second is first
    assert second.entitlement_id == first.entitlement_id
    assert (
        second.started_at,
        second.expires_at,
        second.grace_until,
        second.state,
        second.charge_id,
    ) == (
        first.started_at,
        first.expires_at,
        first.grace_until,
        first.state,
        first.charge_id,
    )
    assert len(_audits_for(audits, "product.grant")) == 1
    assert _audits_for(audits, "product.grant.duplicate") == []
    assert len(persists) == 1


def test_vt02_different_charge_id_does_not_overwrite(isolated_grant):
    """VT-02: a different charge audits a duplicate and changes nothing."""
    uid, audits, persists = isolated_grant

    first = products_mod.products.grant(
        uid, "challenge_basic", charge_id="ch1", actor="test")
    frozen = (
        first.entitlement_id,
        first.started_at,
        first.expires_at,
        first.grace_until,
        first.state,
        first.price_usd,
        first.charge_id,
        first.note,
    )

    second = products_mod.products.grant(
        uid, "challenge_basic", charge_id="ch2", actor="test",
        note="should not land")

    assert second is first
    assert (
        second.entitlement_id,
        second.started_at,
        second.expires_at,
        second.grace_until,
        second.state,
        second.price_usd,
        second.charge_id,
        second.note,
    ) == frozen

    duplicates = _audits_for(audits, "product.grant.duplicate")
    assert len(duplicates) == 1
    assert duplicates[0]["requested_charge_id"] == "ch2"
    assert duplicates[0]["existing_charge_id"] == "ch1"
    assert len(persists) == 1


def test_vt03_empty_charge_id_with_existing_does_not_overwrite(isolated_grant):
    """VT-03: an empty charge cannot replace a recorded charge."""
    uid, audits, persists = isolated_grant

    first = products_mod.products.grant(
        uid, "challenge_basic", charge_id="ch1", actor="test")
    second = products_mod.products.grant(
        uid, "challenge_basic", charge_id="", actor="test")

    assert second is first
    assert second.charge_id == "ch1"
    duplicates = _audits_for(audits, "product.grant.duplicate")
    assert len(duplicates) == 1
    assert duplicates[0]["requested_charge_id"] == ""
    assert len(persists) == 1


def test_vt04_unknown_product_and_user_still_raise(isolated_grant):
    """VT-04: validation refusals precede any grant or persistence."""
    uid, _, persists = isolated_grant

    with pytest.raises(ValueError):
        products_mod.products.grant(
            uid, "no_such_product", charge_id="ch1", actor="test")
    with pytest.raises(ValueError):
        products_mod.products.grant(
            "missing-user", "challenge_basic", charge_id="ch2", actor="test")

    assert products_mod.products._entitlements == {}
    assert persists == []


def test_vt05_trade_permission_product_still_refused(isolated_grant, monkeypatch):
    """VT-05: the §34.18 refusal is unchanged by the dedupe branch."""
    uid, _, persists = isolated_grant
    fake = products_mod.Product(
        product_id="fake_trade",
        name="Fake trade product",
        price_usd=1.0,
        entitlement=Entitlement.CHALLENGE_MANAGEMENT,
        grants_trade_permission=True,
    )
    monkeypatch.setitem(products_mod.PRODUCTS, "fake_trade", fake)

    with pytest.raises(ValueError, match="claims trade permission"):
        products_mod.products.grant(
            uid, "fake_trade", charge_id="ch1", actor="test")

    assert products_mod.products._entitlements == {}
    assert persists == []


def test_vt06_cancelled_entitlement_is_not_resurrected(isolated_grant):
    """VT-06: a duplicate grant cannot revive an explicitly cancelled record."""
    uid, audits, persists = isolated_grant

    first = products_mod.products.grant(
        uid, "challenge_basic", charge_id="ch1", actor="test")
    products_mod.products.revoke(
        uid, "challenge_basic", reason="test", actor="test")
    assert first.state == "cancelled"

    audits.clear()
    persists.clear()
    second = products_mod.products.grant(
        uid, "challenge_basic", charge_id="ch2", actor="test")

    assert second is first
    assert second.state == "cancelled"
    assert len(persists) == 0
    assert len(_audits_for(audits, "product.grant.duplicate")) == 1


def test_vt07_duplicate_path_writes_nothing_and_audits_once(isolated_grant):
    """VT-07: the duplicate branch has no persistence side effect."""
    uid, audits, persists = isolated_grant
    products_mod.products.grant(
        uid, "challenge_basic", charge_id="ch1", actor="test")

    audits.clear()
    persists.clear()
    products_mod.products.grant(
        uid, "challenge_basic", charge_id="ch2", actor="test")

    assert persists == []
    assert len(audits) == 1
    duplicates = _audits_for(audits, "product.grant.duplicate")
    assert len(duplicates) == 1
    assert "requested_charge_id" in duplicates[0]
    assert "existing_charge_id" in duplicates[0]


def test_vt08_existing_time_roll_still_applies(isolated_grant):
    """VT-08: the pre-existing _roll transition is not removed by dedupe."""
    uid, audits, persists = isolated_grant

    first = products_mod.products.grant(
        uid, "challenge_basic", charge_id="ch1", actor="test")
    now = time.time()
    first.expires_at = now - 10.0
    first.grace_until = now - 20.0
    audits.clear()
    persists.clear()

    second = products_mod.products.grant(
        uid, "challenge_basic", charge_id="ch2", actor="test")

    assert second is first
    assert second.state == "expired"
    assert len(persists) == 1  # only the pre-existing _roll transition
    assert len(_audits_for(audits, "product.grant.duplicate")) == 1


def test_durable_reservation_failure_does_not_publish_grant(
        isolated_grant, monkeypatch):
    uid, audits, persists = isolated_grant

    def fail_reservation(_ent):
        raise RuntimeError("reservation store unavailable")

    monkeypatch.setattr(products_mod, "_reserve", fail_reservation)
    with pytest.raises(RuntimeError, match="reservation store unavailable"):
        products_mod.products.grant(
            uid, "challenge_basic", charge_id="ch1", actor="test",
            source_event_key="payment:evt1")

    assert products_mod.products._entitlements == {}
    assert audits == []
    assert persists == []
