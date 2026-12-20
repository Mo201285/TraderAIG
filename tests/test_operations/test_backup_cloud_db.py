"""Backup-script guards from the 2026-12-20 disk-full incident.

The Sunday weekly copy must be atomic: a truncated weekly .db left by a
disk-full copy made the off-EC2 pull fail integrity even though the
daily backup was sound.
"""
import importlib.util
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_SPEC = importlib.util.spec_from_file_location(
    "backup_cloud_db",
    Path(__file__).resolve().parents[2] / "scripts" / "backup_cloud_db.py")
backup_cloud_db = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(backup_cloud_db)


def test_weekly_copy_is_atomic_and_complete(tmp_path):
    daily = tmp_path / "traderaig-20261220-020006.db"
    weekly_dir = tmp_path / "weekly"
    weekly_dir.mkdir()
    weekly = weekly_dir / daily.name
    daily.write_bytes(b"verified-backup" * 1024)

    backup_cloud_db.copy_weekly_backup(str(daily), str(weekly))

    assert weekly.read_bytes() == daily.read_bytes()
    assert not (weekly_dir / (daily.name + ".tmp")).exists()


def test_failed_weekly_copy_leaves_no_partial_db(tmp_path, monkeypatch):
    daily = tmp_path / "traderaig-20261220-020006.db"
    weekly_dir = tmp_path / "weekly"
    weekly_dir.mkdir()
    weekly = weekly_dir / daily.name
    daily.write_bytes(b"x" * 4096)

    def disk_full(src, dst):
        Path(dst).write_bytes(b"partial")
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(backup_cloud_db.shutil, "copy2", disk_full)
    with pytest.raises(OSError):
        backup_cloud_db.copy_weekly_backup(str(daily), str(weekly))

    assert not weekly.exists()
    assert not (weekly_dir / (daily.name + ".tmp")).exists()
    assert daily.read_bytes() == b"x" * 4096
