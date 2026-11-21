BEGIN;

ALTER TABLE product_entitlements
    ADD COLUMN IF NOT EXISTS source_event_key VARCHAR(128);

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM product_entitlements
        WHERE source_event_key IS NOT NULL
        GROUP BY source_event_key
        HAVING COUNT(*) > 1
    ) THEN
        RAISE EXCEPTION
            'cannot add product entitlement source-event uniqueness: duplicate keys exist';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM product_entitlements
        WHERE user_id IS NOT NULL AND product_id IS NOT NULL
        GROUP BY user_id, product_id
        HAVING COUNT(*) > 1
    ) THEN
        RAISE EXCEPTION
            'cannot add product entitlement user-product uniqueness: duplicate rows exist';
    END IF;
END;
$$;

CREATE UNIQUE INDEX IF NOT EXISTS uq_product_entitlement_source_event_key
    ON product_entitlements (source_event_key);

CREATE UNIQUE INDEX IF NOT EXISTS uq_product_entitlement_user_product
    ON product_entitlements (user_id, product_id);

COMMIT;
