"""Periodic Host relaunch check (read-only with respect to the lock).

Run by the TAIG-Host-Relaunch scheduled task every 5 minutes. It asks one
question: is a live Host holding the lock? If yes, it does nothing. If no,
it starts TAIG-Host-Start, the at-logon task that starts the Host.

It never writes the lock file: it reuses operations.host._pid_alive and
_holder_identity read-only. In particular it never calls acquire_host_lock,
which would overwrite the lock with this checker's own pid.

An unreadable holder identity is treated as "a Host may be alive": the
checker does not start the task and retries on the next run. The lock
itself is the ultimate guard -- a second Host refuses when the holder is
a live Host -- so the checker's caution only avoids pointless starts.

Exit codes: 0 = a live Host holds the lock (nothing done), or the task
was started; 1 = anything failed.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from operations.host import _holder_identity, _pid_alive  # noqa: E402

LOCK_FILENAME = ".traderaig_host.lock"
HOST_TASK_NAME = "TAIG-Host-Start"


def _read_lock_pid(lock_path: Path):
    """The pid recorded in the lock file, or None when there is none."""
    try:
        text = lock_path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def host_is_alive(lock_path, pid_alive=_pid_alive,
                  holder_identity=_holder_identity):
    """True when a live Host holds the lock.

    A dead holder, a live non-Host holder (pid reuse), a missing lock file
    and a corrupt lock file all mean "no live Host". An unreadable holder
    identity is treated conservatively as "a Host may be alive" -- the
    checker does nothing and the next run retries.
    """
    pid = _read_lock_pid(lock_path)
    if pid is None:
        return False
    if not pid_alive(pid):
        return False
    is_host, _command_line = holder_identity(pid)
    if is_host is True:
        return True
    if is_host is False:
        return False
    return True  # unreadable: assume a Host may be alive; retry next run


def _start_host_task():
    """Start TAIG-Host-Start; returns (ok, stdout, stderr)."""
    result = subprocess.run(
        ["schtasks", "/Run", "/TN", HOST_TASK_NAME],
        capture_output=True, text=True, timeout=60)
    return (result.returncode == 0,
            result.stdout.strip(), result.stderr.strip())


def main(argv=None):
    repo_root = Path(__file__).resolve().parent.parent
    lock_path = repo_root / "logs" / LOCK_FILENAME
    try:
        pid = _read_lock_pid(lock_path)
        if host_is_alive(lock_path):
            print(f"host_relaunch_check: live Host holds the lock "
                  f"(pid {pid}); nothing to do")
            return 0
        detail = f"lock pid {pid}" if pid is not None else "no lock file"
        ok, out, err = _start_host_task()
        if ok:
            print(f"host_relaunch_check: no live Host ({detail}); "
                  f"started {HOST_TASK_NAME}")
            return 0
        print(f"host_relaunch_check: failed to start {HOST_TASK_NAME}: "
              f"{err or out}")
        return 1
    except Exception as exc:
        print(f"host_relaunch_check: error: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
