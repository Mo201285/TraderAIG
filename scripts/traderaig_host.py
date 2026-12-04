"""TraderAIG Host: the single owner of backend/worker lifecycles.

Usage:
  python -m scripts.traderaig_host run     # supervise forever (the daemon)
  python -m scripts.traderaig_host once    # one supervision pass, printed
  python -m scripts.traderaig_host status  # the last published state

Run it with the base interpreter, not a venv python: on Windows the venv
executable is a redirector whose pid is not the child's, which is exactly
the failure this Host exists to remove. The Host starts no live engine,
arms nothing, and grants no consent -- it owns processes, not trading.
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Console-control handling (Windows only).
#
# Diagnosis (2026-11-28, files/host-death-diagnosis/diagnosis.md): the Host
# runs as an Interactive-principal at-logon task inside the RDP session, and
# Windows kills such a process with STATUS_CONTROL_C_EXIT (0xC000013A) on
# console-close / logoff / shutdown events -- Python's default handler
# refuses those events, so the Host died with no traceback. This handler
# claims CLOSE / LOGOFF / SHUTDOWN (returns TRUE) so the Host survives a
# console close or a transient session event, and refuses CTRL_C (returns
# FALSE) so Python still raises KeyboardInterrupt -- the deliberate-stop
# path in main() below, unchanged.
#
# Honest limit: the handler does NOT make the Host survive a full session
# logoff -- Windows destroys session processes at session end regardless.
# The periodic relaunch task (scripts/host_relaunch_check.py) bounds the
# gap when the Host does die.
#
# The handler runs on a thread Windows creates, so it does no I/O --
# printing or logging from it could deadlock against the main thread. It
# only returns. The ctypes callback is kept in a module-level reference:
# a collected callback unregisters itself and can crash the process.

CTRL_C_EVENT = 0
CTRL_BREAK_EVENT = 1
CTRL_CLOSE_EVENT = 2
CTRL_LOGOFF_EVENT = 5
CTRL_SHUTDOWN_EVENT = 6

_CONSOLE_CTRL_EVENTS_TO_SWALLOW = frozenset(
    {CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT}
)

_console_ctrl_handler_routine = None


def _console_ctrl_handler(ctrl_type):
    """Console-control handler: TRUE (1) claims the event, FALSE (0) lets
    Python handle it. CLOSE / LOGOFF / SHUTDOWN are claimed; CTRL_C and
    CTRL_BREAK are refused so KeyboardInterrupt still stops the Host."""
    if ctrl_type in _CONSOLE_CTRL_EVENTS_TO_SWALLOW:
        return 1
    return 0


def install_console_ctrl_handler():
    """Install the console-control handler on Windows; no-op elsewhere.

    Returns True when the handler is installed, False on any other
    platform or when registration fails.
    """
    if sys.platform != "win32":
        return False
    import ctypes

    global _console_ctrl_handler_routine
    try:
        handler_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_ulong)
        _console_ctrl_handler_routine = handler_type(_console_ctrl_handler)
        return bool(ctypes.windll.kernel32.SetConsoleCtrlHandler(
            _console_ctrl_handler_routine, True))
    except (AttributeError, OSError):
        return False


def _print_snapshot(snapshot: dict) -> None:
    print(f"host cycle {snapshot.get('cycle')} "
          f"at {snapshot.get('generated_at')}")
    for service in snapshot.get("services", []):
        mark = "OK " if service.get("healthy") else "DOWN"
        extra = service.get("action") or service.get("detail") or ""
        esc = " ESCALATED" if service.get("escalated") else ""
        print(f"  [{mark}] {service.get('service')}: {extra}{esc}")
    for event in snapshot.get("events", []):
        print(f"  event {event.get('kind')} "
              f"{event.get('service')}: {event.get('detail')}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="traderaig_host")
    parser.add_argument("command", choices=("run", "once", "status"))
    args = parser.parse_args(argv)

    from operations.host import (
        HostSupervisor, acquire_host_lock, detect_previous_host,
        read_published_state,
    )

    if args.command == "status":
        snapshot = read_published_state()
        if not snapshot:
            print("host has not published a state yet")
            return 1
        _print_snapshot(snapshot)
        return 0

    # The previous Host's death is visible only if it is read BEFORE
    # acquire_host_lock() overwrites the lock file (operations/host.py:
    # detect_previous_host); the record is handed to the supervisor,
    # which announces it on its first cycle.
    previous_host = detect_previous_host()
    host = HostSupervisor(previous_host=previous_host)
    if args.command == "once":
        _print_snapshot(host.run_once())
        return 0

    # Claim console-close/logoff/shutdown so a transient session event
    # does not kill the Host; Ctrl-C still stops it deliberately.
    install_console_ctrl_handler()
    if not acquire_host_lock():
        print("traderaig_host: another Host already owns the lock; "
              "refusing to run a second one")
        return 3
    print("traderaig_host: supervising (workers first, then backend); "
          "Ctrl-C to stop")
    host.start()
    try:
        while True:
            import time

            time.sleep(3600)
    except KeyboardInterrupt:
        host.stop()
        print("traderaig_host: stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
