"""TraderAIG Host launcher: the scheduled task's action.

Why this exists: a Host run directly as a scheduled task's action
process kept exiting cleanly (result 0) after a few minutes, for a
reason the event logs never recorded, while detached child processes
(the backend, spawned the same way by its watchdog) live indefinitely.
So the task no longer runs the Host itself. It runs this launcher,
which spawns the Host as a detached child -- the backend's survival
class -- and exits immediately. The 10-minute trigger then simply
re-fires the launcher; while a Host holds the lock, it is a no-op.

The launcher never supervises and never trades: it checks the Host
lock, spawns at most one detached Host, and leaves. The Host's own
stdout/stderr land in logs/host.out.log / logs/host.err.log (the same
files scripts/host_run.bat has always used), so a future Host exit
leaves its output behind as evidence.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def lock_holder_pid(log_dir: str) -> int:
    """The pid recorded in the Host lock file, or 0 when unreadable."""
    from operations.host import LOCK_FILENAME

    try:
        with open(os.path.join(log_dir, LOCK_FILENAME),
                  encoding="utf-8") as handle:
            return int(handle.read().strip())
    except (OSError, ValueError):
        return 0


def host_already_running(log_dir: str) -> bool:
    """True when a live process owns the Host lock."""
    from operations.host import _pid_alive

    holder = lock_holder_pid(log_dir)
    return bool(holder) and _pid_alive(holder)


def spawn_host() -> int:
    """Spawn the Host detached (the backend's launcher) and return its pid."""
    from operations.host import real_python
    from tools.tradraig import _start_detached

    return _start_detached(
        [real_python(), "-m", "scripts.traderaig_host", "run"],
        ROOT, "host")


def main() -> int:
    log_dir = os.path.join(ROOT, "logs")
    if host_already_running(log_dir):
        print("host_launcher: a Host already owns the lock; nothing to do")
        return 0
    pid = spawn_host()
    print(f"host_launcher: spawned detached Host pid={pid}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
