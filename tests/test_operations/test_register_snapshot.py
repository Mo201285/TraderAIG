"""Sanitized register snapshot: allowlist, per-account counts,
stale handling. The snapshot is what the register space reads;
nothing sensitive may ride along, and totals stay per account.
"""

import json

from operations.register_snapshot import (
    STALE_AFTER_SECONDS,
    build_snapshot,
    sanitize_card,
    snapshot_is_stale,
)

BASE = 1796000000.0


def _entry(account, status="open", **payload_overrides):
    payload = {
        "alert_id": "btcusd:ict:v3:long:12345",
        "key": "btcusd:ict:v3:long:12345",
        "account": account,
        "owner_email": "owner@example.com",
        "password": "never-leaves",
        "server": "FTTrading-Server",
        "runner": "evaluator-chain:december",
        "source": "device",
        "content_hash": "abc123",
        "strategy_id": "btcusd:ict_liquidity_sweep_reversal:v3",
        "symbol": "BTCUSD",
        "direction": "long",
        "timeframe": "M15",
        "venue": "mt5",
        "entry": 90000.0,
        "entry_range": [89990.0, 90010.0],
        "entry_bar_time": "2026-12-14T00:00:00Z",
        "issued_at": "2026-12-14T00:15:00Z",
        "expires_at": "2026-12-14T04:15:00Z",
        "stop_loss": 89500.0,
        "take_profit_1": 90500.0,
        "take_profit_2": 91000.0,
        "lots": 1.25,
        "risk_usd": 1000.0,
        "commission_usd": 7.0,
        "status": status,
        "condition": "thin margin",
        "invalidation": "a candle close beyond the stop loss",
        "bar_window_ref": {"venue": "mt5", "symbol": "BTCUSD",
                           "timeframe": "M15", "bars": 300},
        "reason": {"strategy": "btcusd:ict:v3"},
    }
    payload.update(payload_overrides)
    return {"alert_id": payload["alert_id"], "account": account,
            "received_at": BASE, "payload": payload}


def _feed():
    finished = _entry("1556265", status="lost", outcome={
        "status": "lost", "r": -1.0, "realised_r": -1.0,
        "entry_price": 90000.0, "entry_bar": 42, "exit_bar": 99,
        "decided_at": "2026-12-14T01:00:00Z",
    })
    return {
        "schema": 1,
        "generated_at": "2026-12-14T02:00:00Z",
        "accounts": {
            "1556265": {"new": [_entry("1556265")],
                        "finished": [finished],
                        "counts": {"new": 1, "finished": 1}},
            "1848210": {"new": [],
                        "finished": [_entry("1848210",
                                            status="expired_open")],
                        "counts": {"new": 0, "finished": 1}},
        },
        "under_review": [{
            "strategy_id": "nzdusd:ict:v0", "asset": "nzdusd",
            "family": "ict", "stage": "validated", "venue": "mt5",
            "evidence": {"trades": 37, "win_rate": 0.5,
                         "ev_r": 0.1, "internal_note": "drop me"},
            "fingerprint": "drop-me-too",
        }],
        "problems": ["registry file not found: C:\\secret\\registry.json"],
    }


def test_snapshot_strips_sensitive_fields():
    snapshot = build_snapshot(_feed(), now=BASE)
    text = json.dumps(snapshot)
    for leaked in ("owner@example.com", "never-leaves",
                   "FTTrading-Server", "evaluator-chain",
                   "abc123", "btcusd:ict:v3:long:12345",
                   "drop me", "drop-me-too", "registry.json",
                   "risk_usd", "lots", "commission_usd",
                   "bar_window_ref", "content_hash", "owner_email"):
        assert leaked not in text, leaked
    card = snapshot["accounts"]["1556265"]["new"][0]
    assert card["symbol"] == "BTCUSD"
    assert card["timeframe"] == "M15"
    assert card["entry_range"] == [89990.0, 90010.0]
    assert len(card["card_id"]) == 16
    outcome = snapshot["accounts"]["1556265"]["finished"][0]["outcome"]
    assert outcome["r"] == -1.0
    assert "entry_bar" not in outcome
    assert snapshot["problems_count"] == 1
    assert "problems" not in snapshot


def test_snapshot_preserves_per_account_counts_never_combined():
    snapshot = build_snapshot(_feed(), now=BASE)
    assert snapshot["accounts"]["1556265"]["counts"] == {
        "new": 1, "finished": 1}
    assert snapshot["accounts"]["1848210"]["counts"] == {
        "new": 0, "finished": 1}
    assert "total" not in json.dumps(snapshot).lower()
    # One account's cards never carry the other account's login.
    assert "1848210" not in json.dumps(
        snapshot["accounts"]["1556265"])
    assert snapshot["generated_at"] == "2026-12-14T02:00:00Z"
    assert snapshot["stale_after_seconds"] == STALE_AFTER_SECONDS


def test_card_id_is_stable_and_not_the_raw_id():
    first = sanitize_card(_entry("1556265"))
    second = sanitize_card(_entry("1556265"))
    assert first["card_id"] == second["card_id"]
    assert first["card_id"] != "btcusd:ict:v3:long:12345"


def test_revocation_drops_revoked_by():
    entry = _entry("1556265", status="revoked", revocation={
        "status": "revoked", "reason": "clearance withdrawn",
        "revoked_at": "2026-12-14T01:00:00Z",
        "revoked_by": "owner@example.com",
    })
    card = sanitize_card(entry)
    assert card["revocation"]["reason"] == "clearance withdrawn"
    assert "revoked_by" not in card["revocation"]


def test_free_text_scrubs_emails_and_paths():
    entry = _entry(
        "1556265",
        condition="ask owner@example.com see C:\\projac\\secret.json")
    card = sanitize_card(entry)
    assert "owner@example.com" not in card["condition"]
    assert "secret.json" not in card["condition"]


def test_snapshot_stale_handling():
    snapshot = build_snapshot(_feed(), now=BASE)
    assert snapshot_is_stale(snapshot, now=BASE + 60) is False
    assert snapshot_is_stale(
        snapshot, now=BASE + STALE_AFTER_SECONDS + 1) is True
    # Freshness is never guessed.
    assert snapshot_is_stale({}, now=BASE) is True
    assert snapshot_is_stale(
        {"published_at": "not-a-date"}, now=BASE) is True
    assert snapshot_is_stale(
        {"published_at": None}, now=BASE) is True


def test_empty_feed_snapshot_is_honest():
    snapshot = build_snapshot(
        {"schema": 1, "generated_at": None, "accounts": {},
         "under_review": [], "problems": ["persistence unavailable"]},
        now=BASE)
    assert snapshot["accounts"] == {}
    assert snapshot["generated_at"] is None
    assert snapshot["problems_count"] == 1
