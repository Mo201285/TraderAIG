"""Tests for cross-process MT5 terminal ownership arbitration.

The contract under test: exactly one process may pass the ``mt5.initialize``
seam for a terminal profile. Contenders fail closed with the owner's pid; a dead
owner's lock is reclaimable; and a failed initialize never leaves a lock behind.
No real MT5, no real process is spawned.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from execution import mt5_adapter as adapter_mod  # noqa: E402
from execution import terminal_ownership as own  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_lock_dir(monkeypatch, tmp_path):
    """Point every lock at a temp dir and leave no held keys between tests."""
    monkeypatch.setattr(own, "_log_dir", lambda: str(tmp_path))
    for key in list(own._HELD):
        own.release(key)
    yield
    for key in list(own._HELD):
        own.release(key)


def _lock(key="D:\\mt5\\terminal64.exe"):
    return Path(own.lock_path(key))


def test_key_and_lock_path_are_stable_and_credential_free():
    assert own.key_for("") == "default"
    assert own.key_for("  D:\\mt5\\terminal64.exe  ") == "D:\\mt5\\terminal64.exe"
    p1 = own.lock_path("D:\\mt5\\terminal64.exe")
    p2 = own.lock_path("D:\\mt5\\terminal64.exe")
    assert p1 == p2
    assert p1.endswith(".lock")


def test_acquire_records_owner_and_release_frees_it():
    verdict = own.acquire("D:\\mt5\\terminal64.exe", kind="backend")
    assert verdict["ok"] is True
    assert verdict["reason"] == "acquired"
    rec = own.owner("D:\\mt5\\terminal64.exe")
    assert rec["pid"] == os.getpid()
    assert rec["kind"] == "backend"
    assert _lock().exists()
    assert own.release("D:\\mt5\\terminal64.exe") is True
    assert not _lock().exists()
    assert own.owner("D:\\mt5\\terminal64.exe") is None


def test_reentrant_acquire_from_same_process_is_allowed():
    assert own.acquire("D:\\mt5\\terminal64.exe", kind="worker")["ok"] is True
    again = own.acquire("D:\\mt5\\terminal64.exe", kind="worker")
    assert again["ok"] is True
    assert again["reason"] == "already-held-by-this-process"


def test_live_other_owner_fails_closed(monkeypatch):
    # Simulate a lock held by a different, live process.
    path = _lock()
    path.write_text(json.dumps({"pid": 424242, "kind": "backend"}), encoding="utf-8")
    monkeypatch.setattr(own, "_pid_alive", lambda pid: True)
    verdict = own.acquire("D:\\mt5\\terminal64.exe", kind="worker")
    assert verdict["ok"] is False
    assert "held-by-backend" in verdict["reason"]
    assert "424242" in verdict["reason"]
    assert path.exists()  # never delete another process's live lock


def test_stale_owner_lock_is_reclaimed(monkeypatch):
    path = _lock()
    path.write_text(json.dumps({"pid": 999999, "kind": "worker"}), encoding="utf-8")
    monkeypatch.setattr(own, "_pid_alive", lambda pid: False)
    verdict = own.acquire("D:\\mt5\\terminal64.exe", kind="backend")
    assert verdict["ok"] is True
    assert own.owner("D:\\mt5\\terminal64.exe")["pid"] == os.getpid()


def test_release_does_not_delete_another_process_lock(monkeypatch):
    path = _lock()
    foreign = {"pid": 424242, "kind": "backend"}
    path.write_text(json.dumps(foreign), encoding="utf-8")
    monkeypatch.setattr(own, "_pid_alive", lambda pid: True)
    assert own.acquire("D:\\mt5\\terminal64.exe", kind="worker")["ok"] is False
    assert own.release("D:\\mt5\\terminal64.exe") is False  # we never held it
    assert json.loads(path.read_text(encoding="utf-8")) == foreign


def test_two_terminal_paths_have_independent_locks():
    """A second terminal (mt5-dev) can be owned while portable is owned."""
    portable = "C:\\projac\\TraderAIG\\mt5-portable\\terminal64.exe"
    dev = "C:\\projac\\TraderAIG\\mt5-dev\\terminal64.exe"
    assert own.acquire(portable, kind="backend")["ok"] is True
    assert own.acquire(dev, kind="worker")["ok"] is True
    assert own.owner(portable)["kind"] == "backend"
    assert own.owner(dev)["kind"] == "worker"
    assert own.lock_path(portable) != own.lock_path(dev)
    assert own.release(portable) is True
    assert own.owner(dev) is not None  # releasing one does not free the other
    assert own.release(dev) is True


def test_describe_is_read_only():
    own.acquire("D:\\mt5\\terminal64.exe", kind="backend")
    info = own.describe("D:\\mt5\\terminal64.exe")
    assert info["held_by_this_process"] is True
    assert info["owner"]["pid"] == os.getpid()
    assert _lock().exists()


# -- connect() integration -------------------------------------------------


def _fake_mt5_with_calls():
    calls = []

    class _Fake:
        TRADE_ACTION_DEAL = 1
        ORDER_TYPE_BUY = 0
        ORDER_TYPE_SELL = 1
        ORDER_TIME_GTC = 0
        ORDER_FILLING_IOC = 1
        ORDER_FILLING_FOK = 0
        ORDER_FILLING_RETURN = 2
        ORDER_FILLING_BOC = 3
        TIMEFRAME_M1 = 1
        TIMEFRAME_M5 = 5
        TIMEFRAME_M15 = 15
        TIMEFRAME_H1 = 16385
        TRADE_RETCODE_DONE = 10009

        def initialize(self, **kw):
            calls.append(kw)
            return True

        def shutdown(self):
            return None

        def last_error(self):
            return (0, "ok")

        def account_info(self):
            # The session-first connect() verifies the bound account after
            # initialize(); the fake must report the expected account or
            # verification fails closed (MT5_ACCOUNT_MISMATCH).
            return SimpleNamespace(login=123456, server="Broker-Demo")

        def terminal_info(self):
            return SimpleNamespace(name="fake", trade_allowed=True, connected=True)

    return _Fake(), calls


def _creds(monkeypatch):
    # MT5Config is frozen: replace the whole object, as the adapter suite does.
    monkeypatch.setattr(adapter_mod, "settings", SimpleNamespace(
        mt5=SimpleNamespace(login=123456, password="secret",
                            server="Broker-Demo",
                            terminal_path="D:\\mt5\\terminal64.exe")))


def test_connect_fails_closed_without_calling_initialize(monkeypatch):
    fake, calls = _fake_mt5_with_calls()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    _creds(monkeypatch)
    monkeypatch.setattr(
        own, "acquire",
        lambda *a, **k: {"ok": False, "reason": "held-by-worker pid=555",
                         "owner": {"pid": 555, "kind": "worker"}})
    adapter = adapter_mod.MT5Adapter()
    assert adapter.connect() is False
    assert calls == []
    assert "MT5_OWNERSHIP" in adapter.status()["last_error"]
    assert "held-by-worker" in adapter.status()["last_error"]


def test_failed_initialize_releases_the_lock(monkeypatch):
    fake, _ = _fake_mt5_with_calls()
    fake.initialize = lambda **kw: False
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    _creds(monkeypatch)
    adapter = adapter_mod.MT5Adapter()
    assert adapter.connect() is False
    assert own.owner(adapter_mod.settings.mt5.terminal_path) is None


def test_disconnect_releases_the_lock(monkeypatch):
    fake, _ = _fake_mt5_with_calls()
    monkeypatch.setattr(adapter_mod, "_mt5", lambda: fake)
    _creds(monkeypatch)
    adapter = adapter_mod.MT5Adapter()
    assert adapter.connect() is True
    assert own.owner(adapter_mod.settings.mt5.terminal_path) is not None
    adapter.disconnect()
    assert own.owner(adapter_mod.settings.mt5.terminal_path) is None
