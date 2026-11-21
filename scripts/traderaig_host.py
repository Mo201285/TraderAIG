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
        HostSupervisor, acquire_host_lock, read_published_state,
    )

    if args.command == "status":
        snapshot = read_published_state()
        if not snapshot:
            print("host has not published a state yet")
            return 1
        _print_snapshot(snapshot)
        return 0

    host = HostSupervisor()
    if args.command == "once":
        _print_snapshot(host.run_once())
        return 0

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
