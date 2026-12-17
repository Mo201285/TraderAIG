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
    validate_snapshot_contract,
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
                   "1556265", "1848210",
                   "bar_window_ref", "content_hash", "owner_email"):
        assert leaked not in text, leaked
    card = snapshot["accounts"]["حساب-أ"]["new"][0]
    assert card["symbol"] == "BTCUSD"
    assert card["timeframe"] == "M15"
    assert card["entry_range"] == [89990.0, 90010.0]
    assert len(card["card_id"]) == 16
    outcome = snapshot["accounts"]["حساب-أ"]["finished"][0]["outcome"]
    assert outcome["r"] == -1.0
    assert "entry_bar" not in outcome
    assert snapshot["problems_count"] == 1
    assert "problems" not in snapshot


def test_snapshot_preserves_per_account_counts_never_combined():
    snapshot = build_snapshot(_feed(), now=BASE)
    assert snapshot["accounts"]["حساب-أ"]["counts"] == {
        "new": 1, "finished": 1}
    assert snapshot["accounts"]["حساب-ب"]["counts"] == {
        "new": 0, "finished": 1}
    assert "total" not in json.dumps(snapshot).lower()
    # Logins never leave; groups are keyed by alias only.
    assert set(snapshot["accounts"]) == {"حساب-أ", "حساب-ب"}
    text = json.dumps(snapshot, ensure_ascii=False)
    assert "1556265" not in text
    assert "1848210" not in text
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


def test_login_aliases_stable_distinct_and_counts_preserved():
    first = build_snapshot(_feed(), now=BASE)
    second = build_snapshot(_feed(), now=BASE + 300)
    assert list(first["accounts"]) == list(second["accounts"])
    assert len(set(first["accounts"])) == 2
    for alias in first["accounts"]:
        assert (first["accounts"][alias]["counts"]
                == second["accounts"][alias]["counts"])


def test_login_in_free_text_replaced_by_alias_everywhere():
    feed = _feed()
    feed["accounts"]["1556265"]["new"][0]["payload"]["condition"] = (
        "account 1556265 waits; mirror 1848210 flat")
    feed["accounts"]["1556265"]["new"][0]["readiness"] = {
        "overall": "1556265 ready",
        "conditions": {"login 1556265": "1848210 not required"},
    }
    feed["accounts"]["1556265"]["new"][0]["countdown"] = {
        "text": "1556265 expires soon", "expired": False}
    feed["under_review"][0]["family"] = "ict 1556265"
    snapshot = build_snapshot(feed, now=BASE)
    text = json.dumps(snapshot, ensure_ascii=False)
    assert "1556265" not in text
    assert "1848210" not in text
    card = snapshot["accounts"]["حساب-أ"]["new"][0]
    assert "حساب-أ" in card["condition"]
    assert "حساب-ب" in card["condition"]
    assert card["readiness"]["overall"] == "حساب-أ ready"
    assert card["countdown"]["text"] == "حساب-أ expires soon"


def test_sanitize_card_direct_call_hides_own_login():
    entry = _entry("1556265", condition="login 1556265 thin margin")
    card = sanitize_card(entry)
    assert "1556265" not in json.dumps(card, ensure_ascii=False)
    assert card["condition"] == "login حساب-أ thin margin"


def test_card_carries_alias_clearance_and_readiness_reasons():
    entry = _entry("1848210", reason={"decision": "cleared"})
    entry["readiness"] = {
        "overall": "unknown",
        "conditions": {"risk_lines_green": "unknown"},
        "reasons": {
            "risk_lines_green": "account_not_covered_by_live_read"},
    }
    feed = _feed()
    feed["accounts"]["1848210"]["new"] = [entry]
    snapshot = build_snapshot(feed, now=BASE)
    card = snapshot["accounts"]["حساب-ب"]["new"][0]
    assert card["account_alias"] == "حساب-ب"
    assert card["clearance_decision"] == "cleared"
    assert card["readiness"]["reasons"]["risk_lines_green"] == \
        "account_not_covered_by_live_read"
    # Lots/risk stay in the device record, never the public bucket.
    assert "lots" not in card and "risk_usd" not in card
    assert "1848210" not in json.dumps(snapshot, ensure_ascii=False)


def test_missing_clearance_and_reason_are_named_not_absent():
    entry = _entry("1848210")
    entry["readiness"] = {
        "overall": "unknown",
        "conditions": {"risk_lines_green": "unknown"},
        "reasons": {},
    }
    feed = _feed()
    feed["accounts"]["1848210"]["new"] = [entry]
    snapshot = build_snapshot(feed, now=BASE)
    card = snapshot["accounts"]["حساب-ب"]["new"][0]
    assert card["clearance_decision"] == "unknown"
    assert card["readiness"]["reasons"]["risk_lines_green"] == \
        "readiness_reason_unavailable"
    assert validate_snapshot_contract(snapshot) == []


def test_contract_names_stale_publisher_cards():
    snapshot = build_snapshot(_feed(), now=BASE)
    card = snapshot["accounts"]["حساب-أ"]["finished"][0]
    del card["account_alias"]
    del card["clearance_decision"]
    card["lots"] = 1.0
    problems = validate_snapshot_contract(snapshot)
    assert "account_alias_missing:حساب-أ" in problems
    assert "clearance_decision_missing:حساب-أ" in problems
    assert "forbidden_field:حساب-أ:lots" in problems
