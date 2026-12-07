"""Tests for scripts/host_relaunch_check.py."""
from __future__ import annotations

import sys

sys.path.insert(0, ".")

import scripts.host_relaunch_check as relaunch


def _write_lock(tmp_path, text):
    lock = tmp_path / ".traderaig_host.lock"
    lock.write_text(text)
    return lock


def test_host_is_alive_when_a_live_host_holds_the_lock(tmp_path):
    lock = _write_lock(tmp_path, "1234")
    assert relaunch.host_is_alive(
        lock,
        pid_alive=lambda pid: pid == 1234,
        holder_identity=lambda pid: (True, "traderaig_host.py run")) is True


def test_host_is_not_alive_when_the_holder_is_dead(tmp_path):
    lock = _write_lock(tmp_path, "1234")
    assert relaunch.host_is_alive(
        lock,
        pid_alive=lambda pid: False,
        holder_identity=lambda pid: (True, "traderaig_host.py run")) is False


def test_host_is_not_alive_when_the_holder_is_a_live_non_host(tmp_path):
    lock = _write_lock(tmp_path, "1234")
    assert relaunch.host_is_alive(
        lock,
        pid_alive=lambda pid: True,
        holder_identity=lambda pid: (False, "chrome crashpad")) is False


def test_host_is_not_alive_when_the_lock_is_missing(tmp_path):
    assert relaunch.host_is_alive(
        tmp_path / ".traderaig_host.lock",
        pid_alive=lambda pid: True,
        holder_identity=lambda pid: (True, "traderaig_host.py run")) is False


def test_host_is_not_alive_when_the_lock_is_corrupt(tmp_path):
    lock = _write_lock(tmp_path, "not-a-pid")
    assert relaunch.host_is_alive(
        lock,
        pid_alive=lambda pid: True,
        holder_identity=lambda pid: (True, "traderaig_host.py run")) is False


def test_unreadable_holder_is_treated_as_a_live_host(tmp_path):
    lock = _write_lock(tmp_path, "1234")
    assert relaunch.host_is_alive(
        lock,
        pid_alive=lambda pid: True,
        holder_identity=lambda pid: (None, "")) is True
