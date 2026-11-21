import hashlib
import hmac
import json
import sqlite3
from decimal import Decimal

from ft_affiliate.config import Config
from ft_affiliate.delivery import DeliveryError, signed_headers
from ft_affiliate.models import Rule
from ft_affiliate.parser import parse_visible_page
from ft_affiliate.service import collect_and_store, provision
from ft_affiliate.store import AffiliateStore


def _config(path, *, enabled=False, dry_run=True, max_attempts=5):
    return Config(
        database_path=path,
        browser_endpoint="http://127.0.0.1:9222",
        api_url="https://api.example.test",
        enabled=enabled,
        dry_run=dry_run,
        max_attempts=max_attempts,
        timeout_seconds=2,
        rules=(
            Rule(
                name="first-purchase",
                commission_type="first",
                product="*",
                product_id="challenge_basic",
                minimum_commission=Decimal("0.01"),
            ),
        ),
    )


def _store_with_claimed_first(path):
    store = AffiliateStore(path)
    page = {
        "headers": [
            "Customer ID",
            "Commission Type",
            "Amount",
            "Purchase Price",
            "Product",
            "Date",
        ],
        "rows": [
            ["1042", "first", "12.50", "250.00", "Challenge Basic", "2026-10-28"],
            ["1043", "sub-affiliate", "20.00", "250.00", "Challenge Basic", "2026-10-28"],
        ],
    }
    store.record_collection([parse_visible_page(page)])
    store.claim_customer("1042", "trader-user-7")
    store.claim_customer("1043", "trader-user-8")
    return store


class FakeClient:
    def __init__(self, fail_count=0):
        self.fail_count = fail_count
        self.sent = []

    def send(self, entitlement):
        self.sent.append(entitlement)
        if self.fail_count:
            self.fail_count -= 1
            raise DeliveryError("http_503")


def test_signature_uses_exact_compact_json_body_and_signed_timestamp():
    payload = {"event": "affiliate.entitlement", "entitlement_id": "ent:ftc_123"}
    body, headers = signed_headers(payload, "test-secret", timestamp=1700000000)
    expected = hmac.new(
        b"test-secret",
        b"1700000000." + body,
        hashlib.sha256,
    ).hexdigest()
    assert json.loads(body) == payload
    assert headers["X-FT-Signature"] == f"sha256={expected}"
    assert headers["Idempotency-Key"] == "ent:ftc_123"
    try:
        signed_headers(payload, "", timestamp=1700000000)
    except DeliveryError as exc:
        assert "not configured" in str(exc)
    else:
        raise AssertionError("missing secret should fail")


def test_apply_enable_and_dry_run_gates_and_entitlement_idempotence(tmp_path):
    store = _store_with_claimed_first(tmp_path / "queue.sqlite3")
    preview = provision(_config(store.path), store, apply=False)
    assert preview.eligible == 1
    assert store.queue_counts() == {}

    gated = provision(
        _config(store.path, enabled=False, dry_run=False),
        store,
        apply=True,
    )
    assert gated.created == 1
    assert gated.attempted == 0
    assert store.queue_counts() == {"pending": 1}

    dry_run_gate = provision(
        _config(store.path, enabled=True, dry_run=True),
        store,
        apply=True,
    )
    assert dry_run_gate.attempted == 0

    client = FakeClient()
    enabled_config = _config(store.path, enabled=True, dry_run=False)
    no_apply = provision(enabled_config, store, apply=False, client=client)
    assert no_apply.attempted == 0
    assert client.sent == []
    delivered = provision(enabled_config, store, apply=True, client=client)
    assert delivered.created == 0
    assert delivered.delivered == 1
    assert store.queue_counts() == {"delivered": 1}
    assert client.sent[0].entitlement_id == f"ent:{client.sent[0].commission_id}"
    assert client.sent[0].product_id == "challenge_basic"
    again = provision(enabled_config, store, apply=True, client=client)
    assert again.created == 0
    assert again.delivered == 0
    assert len(client.sent) == 1


def test_collect_records_data_but_never_creates_entitlements(tmp_path, monkeypatch):
    store = AffiliateStore(tmp_path / "collect.sqlite3")
    config = _config(store.path)
    page = parse_visible_page(
        {
            "headers": [
                "Customer ID",
                "Commission Type",
                "Amount",
                "Purchase Price",
                "Product",
                "Date",
            ],
            "rows": [["1042", "first", "12.50", "250.00", "Challenge Basic", "2026-10-28"]],
        }
    )
    monkeypatch.setattr("ft_affiliate.browser.collect_visible_pages", lambda _config: [page])
    snapshot_id, count = collect_and_store(config, store)
    assert snapshot_id.startswith("fts_")
    assert count == 1
    assert store.queue_counts() == {}


def test_failed_delivery_retries_with_same_idempotency_then_dead_letters(tmp_path):
    store = _store_with_claimed_first(tmp_path / "retry.sqlite3")
    config = _config(store.path, enabled=True, dry_run=False, max_attempts=2)
    first_client = FakeClient(fail_count=1)
    first = provision(config, store, apply=True, client=first_client)
    assert first.failed == 1
    assert store.queue_counts() == {"pending": 1}
    original_id = first_client.sent[0].entitlement_id

    with sqlite3.connect(store.path) as connection:
        connection.execute(
            "UPDATE entitlement_queue SET next_attempt_at = '2000-01-01T00:00:00+00:00'"
        )
    second_client = FakeClient(fail_count=1)
    second = provision(config, store, apply=True, client=second_client)
    assert second.failed == 1
    assert store.queue_counts() == {"dead": 1}
    assert second_client.sent[0].entitlement_id == original_id
    assert second_client.sent[0].commission_id == first_client.sent[0].commission_id


def test_stuck_provisioning_is_recovered_after_ten_minutes(tmp_path):
    store = _store_with_claimed_first(tmp_path / "stuck.sqlite3")
    config = _config(store.path)
    provision(config, store, apply=True)
    with sqlite3.connect(store.path) as connection:
        connection.execute(
            "UPDATE entitlement_queue SET status = 'provisioning', "
            "updated_at = '2000-01-01T00:00:00+00:00'"
        )
    assert store.recover_stuck() == 1
    assert store.queue_counts() == {"pending": 1}
