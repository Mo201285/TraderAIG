import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.canonical_ledger import CanonicalLedger


def _filled(led):
    r = led.record_intent(strategy_id="s1", intent_id="i1", symbol="BTCUSD",
                          side="buy", quantity=0.1)
    key = r["key"]
    led.apply_event(event_id="e1", key=key, state="submitted")
    led.apply_event(event_id="e2", key=key, state="acknowledged",
                    venue_order_id="V1")
    led.apply_event(event_id="e3", key=key, state="filled",
                    filled_quantity=0.1, fee=0.5)
    return key


def test_duplicate_intent_is_noop_and_conflict_is_named():
    led = CanonicalLedger("acct-a")
    a = led.record_intent(strategy_id="s1", intent_id="i1", symbol="BTCUSD",
                          side="buy", quantity=0.1)
    b = led.record_intent(strategy_id="s1", intent_id="i1", symbol="BTCUSD",
                          side="buy", quantity=0.1)
    assert a["recorded"] and b["duplicate"] and a["key"] == b["key"]
    assert len(led.orders) == 1
    c = led.record_intent(strategy_id="s1", intent_id="i1", symbol="BTCUSD",
                          side="buy", quantity=0.2)
    assert c["reason"] == "idempotency_conflict"


def test_event_replay_idempotent_and_conflict_named():
    led = CanonicalLedger("acct-a")
    key = _filled(led)
    again = led.apply_event(event_id="e3", key=key, state="filled",
                            filled_quantity=0.1, fee=0.5)
    assert again["duplicate"] and led.orders[key].fees == 0.5
    bad = led.apply_event(event_id="e3", key=key, state="filled",
                          filled_quantity=0.2, fee=0.5)
    assert bad["reason"] == "event_id_conflict"


def test_illegal_transition_and_terminal_never_regresses():
    led = CanonicalLedger("acct-a")
    key = _filled(led)
    r = led.apply_event(event_id="e9", key=key, state="partial",
                        filled_quantity=0.05)
    assert r["reason"] == "illegal_state_transition"
    assert led.orders[key].state == "filled"


def test_unknown_and_partial_states():
    led = CanonicalLedger("acct-a")
    r = led.record_intent(strategy_id="s1", intent_id="i1", symbol="EURUSD",
                          side="sell", quantity=1.0)
    led.apply_event(event_id="e1", key=r["key"], state="submitted")
    led.apply_event(event_id="e2", key=r["key"], state="unknown")
    assert led.unknown_orders() == [r["key"]]
    assert led.new_risk_verdict("open")["would_block"] is True
    led.apply_event(event_id="e3", key=r["key"], state="partial",
                    filled_quantity=0.4, venue_order_id="V9")
    assert led.unknown_orders() == []
    assert led.positions_by_strategy() == {"s1": {"EURUSD": -0.4}}


def test_reconcile_clean_and_breaks_named():
    led = CanonicalLedger("acct-a")
    _filled(led)
    ok = led.reconcile([{"venue_order_id": "V1", "symbol": "BTCUSD",
                         "side": "buy", "filled_quantity": 0.1,
                         "state": "filled"}])
    assert ok["reconciled"] and not ok["would_block_new_risk"]
    bad = led.reconcile([{"venue_order_id": "V1", "symbol": "BTCUSD",
                          "side": "buy", "filled_quantity": 0.09,
                          "state": "filled"},
                         {"venue_order_id": "VX", "symbol": "XAUUSD",
                          "side": "buy", "filled_quantity": 1.0,
                          "state": "filled"}])
    names = {b["break"] for b in bad["breaks"]}
    assert names == {"filled_quantity_mismatch", "venue_fill_without_intent"}
    assert bad["would_block_new_risk"] and bad["allowed"] is True
    assert bad["live_effect"] == "none"


def test_break_would_block_new_risk_never_risk_reducing():
    led = CanonicalLedger("acct-a")
    _filled(led)
    led.reconcile([])
    assert led.new_risk_verdict("open")["would_block"] is True
    for action in ("close", "reduce", "cancel", "edit_sl_tp"):
        v = led.new_risk_verdict(action)
        assert v["would_block"] is False and v["allowed"] is True


def test_manual_separate_and_accounts_never_combined():
    a, b = CanonicalLedger("acct-a"), CanonicalLedger("acct-b")
    r = a.record_intent(strategy_id="s1", intent_id="m1", symbol="BTCUSD",
                        side="buy", quantity=0.1, manual=True)
    a.apply_event(event_id="e1", key=r["key"], state="submitted")
    a.apply_event(event_id="e2", key=r["key"], state="filled",
                  filled_quantity=0.1)
    assert a.positions_by_strategy() == {"manual": {"BTCUSD": 0.1}}
    assert b.positions_by_strategy() == {} and b.orders == {}


def test_deterministic_replay_fingerprint():
    def build():
        led = CanonicalLedger("acct-a")
        _filled(led)
        return led.fingerprint()
    assert build() == build()
