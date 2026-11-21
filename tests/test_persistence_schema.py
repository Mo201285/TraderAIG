"""Schema compatibility tests for persistence safety."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine, inspect, text  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402

import persistence.db as db_mod  # noqa: E402


def test_sqlite_schema_patch_adds_missing_metadata_json(monkeypatch):
    engine = create_engine("sqlite:///:memory:")

    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE experiences (
                record_id VARCHAR(64) PRIMARY KEY,
                decision_id VARCHAR(64),
                timestamp FLOAT DEFAULT 0.0,
                thesis_id VARCHAR(64),
                candidate_id VARCHAR(64),
                market_snapshot_json TEXT DEFAULT '{}',
                risk_decision_json TEXT DEFAULT '{}',
                actual_result_json TEXT DEFAULT '{}',
                error_classification VARCHAR(32),
                slippage FLOAT DEFAULT 0.0,
                fees FLOAT DEFAULT 0.0,
                lessons_json TEXT DEFAULT '[]'
            )
        """))

    monkeypatch.setattr(db_mod, "engine", engine)
    db_mod._patch_sqlite_schema()

    cols = {c["name"] for c in inspect(engine).get_columns("experiences")}
    assert "metadata_json" in cols


def test_sqlite_schema_patch_adds_missing_tournament_template_id(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE accounts (
                account_id VARCHAR(64) PRIMARY KEY,
                risk_policy_json TEXT DEFAULT '{}',
                provider_product_type TEXT DEFAULT '',
                live_authorization_json TEXT DEFAULT '{}'
            )
        """))

    monkeypatch.setattr(db_mod, "engine", engine)
    db_mod._patch_sqlite_schema()

    columns = {column["name"] for column in inspect(engine).get_columns("accounts")}
    assert "tournament_template_id" in columns


def test_sqlite_schema_patch_adds_missing_external_provider_reward_product(monkeypatch):
    """A DB created before the referral reward contract existed must gain the
    column additively -- otherwise /partner-network 503s on a real deployment."""
    engine = create_engine("sqlite:///:memory:")

    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE external_providers (
                provider_id VARCHAR(64) PRIMARY KEY,
                name VARCHAR(128),
                provider_type VARCHAR(32),
                referral_program VARCHAR(32),
                tracking_method VARCHAR(32),
                verification_method VARCHAR(32),
                supported_venues TEXT,
                supported_accounts TEXT,
                policy_adapter VARCHAR(64),
                status VARCHAR(16),
                created_at FLOAT,
                updated_at FLOAT
            )
        """))

    monkeypatch.setattr(db_mod, "engine", engine)
    db_mod._patch_sqlite_schema()

    cols = {c["name"] for c in inspect(engine).get_columns("external_providers")}
    assert "referral_reward_product" in cols


def test_sqlite_schema_patch_adds_market_candidate_metadata(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE research_queue_items (
                item_id VARCHAR(64) PRIMARY KEY,
                problem TEXT NOT NULL DEFAULT ''
            )
        """))

    monkeypatch.setattr(db_mod, "engine", engine)
    db_mod._patch_sqlite_schema()

    cols = {c["name"] for c in inspect(engine).get_columns(
        "research_queue_items")}
    assert {"market_type", "candidate_type", "symbol", "timeframe",
            "origin_ref"} <= cols
    indexes = {index["name"] for index in inspect(engine).get_indexes(
        "research_queue_items")}
    assert "uq_research_queue_origin_ref" in indexes


def _create_legacy_product_entitlements(engine, *, include_source_event_key=False):
    source_event_column = (
        ", source_event_key VARCHAR(128)" if include_source_event_key else "")
    with engine.begin() as conn:
        conn.execute(text(f"""
            CREATE TABLE product_entitlements (
                entitlement_id VARCHAR(64) PRIMARY KEY,
                user_id VARCHAR(64),
                product_id VARCHAR(64),
                entitlement VARCHAR(64),
                state VARCHAR(32),
                price_usd FLOAT,
                currency VARCHAR(8),
                charge_id VARCHAR(64){source_event_column},
                started_at FLOAT,
                expires_at FLOAT,
                grace_until FLOAT,
                note TEXT,
                updated_at FLOAT
            )
        """))


def test_sqlite_schema_patch_adds_product_entitlement_indexes(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    _create_legacy_product_entitlements(engine)
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO product_entitlements (
                entitlement_id, user_id, product_id, charge_id
            ) VALUES ('legacy', 'user-1', 'product-1', 'charge-1')
        """))

    monkeypatch.setattr(db_mod, "engine", engine)
    db_mod._patch_sqlite_schema()
    db_mod._patch_sqlite_schema()

    inspector = inspect(engine)
    columns = {column["name"] for column in inspector.get_columns(
        "product_entitlements")}
    assert "source_event_key" in columns
    indexes = {index["name"]: index for index in inspector.get_indexes(
        "product_entitlements")}
    assert indexes["uq_product_entitlement_source_event_key"]["unique"]
    assert indexes["uq_product_entitlement_user_product"]["unique"]

    with engine.begin() as conn:
        legacy = conn.execute(text("""
            SELECT user_id, product_id, charge_id, source_event_key
            FROM product_entitlements WHERE entitlement_id = 'legacy'
        """)).one()
        assert tuple(legacy) == ("user-1", "product-1", "charge-1", None)
        conn.execute(text("""
            INSERT INTO product_entitlements (
                entitlement_id, user_id, product_id
            ) VALUES ('keyless-2', 'user-2', 'product-1')
        """))

    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(text("""
                INSERT INTO product_entitlements (
                    entitlement_id, user_id, product_id
                ) VALUES ('duplicate-pair', 'user-1', 'product-1')
            """))

    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO product_entitlements (
                entitlement_id, user_id, product_id, source_event_key
            ) VALUES ('event-1', 'user-3', 'product-1', 'payment:evt-1')
        """))
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(text("""
                INSERT INTO product_entitlements (
                    entitlement_id, user_id, product_id, source_event_key
                ) VALUES ('event-2', 'user-4', 'product-1', 'payment:evt-1')
            """))


def test_ensure_schema_migrates_legacy_product_entitlements(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    _create_legacy_product_entitlements(engine)
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO product_entitlements (
                entitlement_id, user_id, product_id
            ) VALUES ('legacy', 'user-1', 'product-1')
        """))

    monkeypatch.setattr(db_mod, "engine", engine)
    monkeypatch.setattr(db_mod, "_schema_ready", False)
    db_mod.ensure_schema()

    inspector = inspect(engine)
    assert "source_event_key" in {
        column["name"] for column in inspector.get_columns(
            "product_entitlements")
    }
    assert {
        index["name"] for index in inspector.get_indexes(
            "product_entitlements")
    } >= {
        "uq_product_entitlement_source_event_key",
        "uq_product_entitlement_user_product",
    }


def test_sqlite_schema_patch_refuses_duplicate_entitlement_pairs(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    _create_legacy_product_entitlements(engine)
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO product_entitlements (
                entitlement_id, user_id, product_id
            ) VALUES ('duplicate-1', 'user-1', 'product-1'),
                     ('duplicate-2', 'user-1', 'product-1')
        """))

    monkeypatch.setattr(db_mod, "engine", engine)
    with pytest.raises(RuntimeError, match="duplicate product entitlement rows"):
        db_mod._patch_sqlite_schema()

    with engine.connect() as conn:
        assert conn.execute(text(
            "SELECT COUNT(*) FROM product_entitlements")).scalar_one() == 2
    assert "source_event_key" not in {
        column["name"] for column in inspect(engine).get_columns(
            "product_entitlements")
    }


def test_sqlite_schema_patch_refuses_duplicate_source_event_keys(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    _create_legacy_product_entitlements(engine, include_source_event_key=True)
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO product_entitlements (
                entitlement_id, user_id, product_id, source_event_key
            ) VALUES ('duplicate-1', 'user-1', 'product-1', 'payment:evt-1'),
                     ('duplicate-2', 'user-2', 'product-1', 'payment:evt-1')
        """))

    monkeypatch.setattr(db_mod, "engine", engine)
    with pytest.raises(RuntimeError, match="duplicate product entitlement rows"):
        db_mod._patch_sqlite_schema()

    with engine.connect() as conn:
        assert conn.execute(text(
            "SELECT COUNT(*) FROM product_entitlements")).scalar_one() == 2
