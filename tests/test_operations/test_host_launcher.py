"""The Host launcher: spawn only when no live Host owns the lock."""
from __future__ import annotations

import scripts.host_launcher as launcher


def _write_lock(tmp_path, pid: int) -> None:
    (tmp_path / ".traderaig_host.lock").write_text(str(pid),
                                                   encoding="utf-8")


def test_no_lock_file_means_not_running(tmp_path):
    assert launcher.host_already_running(str(tmp_path)) is False


def test_garbage_lock_means_not_running(tmp_path):
    (tmp_path / ".traderaig_host.lock").write_text("not-a-pid",
                                                   encoding="utf-8")
    assert launcher.host_already_running(str(tmp_path)) is False


def test_live_holder_means_running(tmp_path, monkeypatch):
    _write_lock(tmp_path, 4242)
    import operations.host as host_module
    monkeypatch.setattr(host_module, "_pid_alive", lambda pid: pid == 4242)
    assert launcher.host_already_running(str(tmp_path)) is True


def test_dead_holder_means_not_running(tmp_path, monkeypatch):
    _write_lock(tmp_path, 4242)
    import operations.host as host_module
    monkeypatch.setattr(host_module, "_pid_alive", lambda pid: False)
    assert launcher.host_already_running(str(tmp_path)) is False


def test_main_spawns_only_when_no_live_host(tmp_path, monkeypatch):
    spawned = []
    monkeypatch.setattr(launcher, "host_already_running",
                        lambda log_dir: False)
    monkeypatch.setattr(launcher, "spawn_host",
                        lambda: spawned.append(1) or 777)
    assert launcher.main() == 0
    assert spawned == [1]

    monkeypatch.setattr(launcher, "host_already_running",
                        lambda log_dir: True)
    assert launcher.main() == 0
    assert spawned == [1], "a live Host must not be duplicated"
