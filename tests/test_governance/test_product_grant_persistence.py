"""Durable product-grant idempotency across SQLite sessions."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker

from governance.products import ProductEntitlement
from persistence.models import ProductEntitlementDB
from persistence.repositories import ProductRepository


def _entitlement(source_event_key: str, charge_id: str) -> ProductEntitlement:
    return ProductEntitlement(
        user_id="durable-user",
        product_id="challenge_basic",
        entitlement="challenge_management",
        charge_id=charge_id,
        source_event_key=source_event_key,
        started_at=100.0,
        expires_at=200.0,
        grace_until=200.0,
    )


def _store(tmp_path):
    engine = create_engine(
        URL.create("sqlite", database=str(tmp_path / "entitlements.db")),
        connect_args={"timeout": 5},
    )
    ProductEntitlementDB.__table__.create(engine)
    return engine, sessionmaker(
        bind=engine, autoflush=False, expire_on_commit=False)


def test_concurrent_same_event_reserves_one_unchanged_row(tmp_path):
    engine, session_factory = _store(tmp_path)
    barrier = Barrier(2)

    def reserve(charge_id):
        session = session_factory()
        try:
            barrier.wait(timeout=5)
            return ProductRepository(session).reserve(
                _entitlement("payment:evt-concurrent", charge_id))
        finally:
            session.close()

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(reserve, "charge-a"),
                executor.submit(reserve, "charge-b"),
            ]
            results = [future.result(timeout=10) for future in futures]

        assert sum(result["created"] for result in results) == 1
        assert len({result["record"]["entitlement_id"]
                    for result in results}) == 1
        winner = next(result["record"] for result in results if result["created"])
        duplicate = next(result for result in results if not result["created"])
        assert duplicate["conflict"] == "source_event_key"
        assert duplicate["record"]["charge_id"] == winner["charge_id"]

        with session_factory() as session:
            assert session.scalar(
                select(func.count()).select_from(ProductEntitlementDB)) == 1
    finally:
        engine.dispose()


def test_new_event_cannot_implicitly_replace_same_user_product(tmp_path):
    engine, session_factory = _store(tmp_path)
    try:
        with session_factory() as session:
            repository = ProductRepository(session)
            first = repository.reserve(
                _entitlement("payment:evt-first", "charge-first"))
            second = repository.reserve(
                _entitlement("payment:evt-second", "charge-second"))

            assert first["created"] is True
            assert second["created"] is False
            assert second["conflict"] == "user_product"
            assert second["record"]["entitlement_id"] == (
                first["record"]["entitlement_id"])
            assert second["record"]["source_event_key"] == "payment:evt-first"
            assert session.scalar(
                select(func.count()).select_from(ProductEntitlementDB)) == 1
    finally:
        engine.dispose()
