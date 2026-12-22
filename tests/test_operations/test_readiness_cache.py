"""Readiness cache: TTL hit, single-flight dedupe, honest age.

The 2026-12-22 backend-queue investigation found concurrent
/mt5/engine readiness computations queueing behind each other for
10-123s under memory pressure, starving unrelated routes.  These
tests pin the collapse: one computation per account per TTL window,
deep-copy isolation, and an evaluation_store bypass.
"""
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import operations.live_engine as le


def _install_counter(monkeypatch, delay=0.0):
    calls = {"n": 0}
    lock = threading.Lock()

    def fake_uncached(account_id=None, *, evaluation_store=None):
        with lock:
            calls["n"] += 1
            n = calls["n"]
        if delay:
            time.sleep(delay)
        return {"would_start": False, "n": n, "nested": {"x": [1]}}

    monkeypatch.setattr(le, "_live_engine_readiness_uncached", fake_uncached)
    le._readiness_cache_clear()
    return calls


def test_second_call_within_ttl_is_a_named_hit(monkeypatch):
    calls = _install_counter(monkeypatch)
    first = le.live_engine_readiness("acct-1")
    second = le.live_engine_readiness("acct-1")
    assert calls["n"] == 1
    assert first["readiness_cache"]["hit"] is False
    assert second["readiness_cache"]["hit"] is True
    assert second["readiness_cache"]["ttl_s"] == le.READINESS_CACHE_TTL_S
    assert second["n"] == first["n"]


def test_accounts_do_not_share_a_cache_entry(monkeypatch):
    calls = _install_counter(monkeypatch)
    le.live_engine_readiness("acct-1")
    le.live_engine_readiness("acct-2")
    le.live_engine_readiness(None)
    assert calls["n"] == 3


def test_expired_entry_recomputes(monkeypatch):
    calls = _install_counter(monkeypatch)
    clock = {"t": 1000.0}
    monkeypatch.setattr(le, "_readiness_clock", lambda: clock["t"])
    le.live_engine_readiness("acct-1")
    clock["t"] += le.READINESS_CACHE_TTL_S + 0.1
    result = le.live_engine_readiness("acct-1")
    assert calls["n"] == 2
    assert result["readiness_cache"]["hit"] is False


def test_concurrent_callers_share_one_computation(monkeypatch):
    calls = _install_counter(monkeypatch, delay=0.2)
    results = []

    def worker():
        results.append(le.live_engine_readiness("acct-1"))

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert calls["n"] == 1
    assert {r["n"] for r in results} == {1}


def test_caller_mutation_cannot_poison_the_cache(monkeypatch):
    _install_counter(monkeypatch)
    first = le.live_engine_readiness("acct-1")
    first["nested"]["x"].append(99)
    first["would_start"] = True
    second = le.live_engine_readiness("acct-1")
    assert second["nested"]["x"] == [1]
    assert second["would_start"] is False


def test_evaluation_store_bypasses_the_cache(monkeypatch):
    calls = _install_counter(monkeypatch)
    le.live_engine_readiness("acct-1")
    result = le.live_engine_readiness(
        "acct-1", evaluation_store=object())
    assert calls["n"] == 2
    assert result["readiness_cache"]["bypassed"] == "evaluation_store"


def test_arm_flag_change_recomputes_within_ttl(monkeypatch):
    """Governance state is never served stale: arming (or disarming)
    inside the TTL window must recompute, not replay the old payload.
    Regression: CI #679/#681/#682, test_status_reports_both_gates."""
    calls = _install_counter(monkeypatch)
    armed = {"v": False}
    monkeypatch.setattr(le, "mt5_live_armed", lambda: armed["v"])
    le.live_engine_readiness("acct-1")
    armed["v"] = True
    result = le.live_engine_readiness("acct-1")
    assert calls["n"] == 2
    assert result["readiness_cache"]["hit"] is False


def test_cleared_set_change_recomputes_within_ttl(monkeypatch):
    calls = _install_counter(monkeypatch)
    cleared = {"v": ["s1"]}
    monkeypatch.setattr(
        le, "promotion_cleared_strategies",
        lambda venue="mt5": list(cleared["v"]))
    le.live_engine_readiness("acct-1")
    cleared["v"] = []
    result = le.live_engine_readiness("acct-1")
    assert calls["n"] == 2
    assert result["readiness_cache"]["hit"] is False
    # Same governing inputs again: the cache still collapses polls.
    again = le.live_engine_readiness("acct-1")
    assert calls["n"] == 2
    assert again["readiness_cache"]["hit"] is True
