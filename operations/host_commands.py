"""The operator surface's half of the Host command channel (H3).

``tradraig services`` never starts or stops a process itself: it
appends one command record to ``<log dir>/host_commands.jsonl`` and the
Host -- the single lifecycle owner -- executes it and publishes the
outcome as an event in ``host_events.jsonl`` carrying the command id.
This module is the file-format half of that contract (stdlib only, so
the console can import it anywhere): building and appending commands,
reading events back, and rendering the published Host state the way
the design's status table asks for it -- service, state, measured
identity, lock owner, last event.
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

COMMANDS_FILENAME = "host_commands.jsonl"
EVENTS_FILENAME = "host_events.jsonl"


def build_command(action: str, service: str, *, actor: str,
                  force: bool = False, reason: str = "",
                  now: Optional[float] = None) -> Dict[str, Any]:
    return {
        "id": uuid.uuid4().hex,
        "ts": time.time() if now is None else float(now),
        "actor": actor,
        "action": action,
        "service": service,
        "force": bool(force),
        "reason": reason,
    }


def append_command(state_dir: Path, command: Dict[str, Any]) -> Path:
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / COMMANDS_FILENAME
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(command, default=str) + "\n")
    return path


def read_events(state_dir: Path, tail: int = 200) -> List[Dict[str, Any]]:
    path = Path(state_dir) / EVENTS_FILENAME
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    events: List[Dict[str, Any]] = []
    for line in lines[-max(1, tail):]:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            events.append(item)
    return events


def find_command_result(state_dir: Path,
                        command_id: str) -> Optional[Dict[str, Any]]:
    """The Host's published outcome for one command, or None."""
    if not command_id:
        return None
    for event in read_events(state_dir, tail=2000):
        if event.get("command_id") == command_id and event.get("outcome"):
            return event
    return None


def _stamp(ts: Any) -> str:
    try:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime(
            "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError):
        return "?"


def _service_state(service: Dict[str, Any]) -> str:
    if service.get("held"):
        return "HELD (operator)"
    if service.get("healthy"):
        return "HEALTHY"
    if service.get("escalated"):
        return "ESCALATED"
    return "DOWN"


def _identity_text(service: Dict[str, Any]) -> str:
    identity = service.get("identity") or {}
    login = identity.get("venue_login")
    server = identity.get("venue_server")
    if login and server:
        return f"{login}@{server}"
    return str(service.get("detail") or "")[:64]


def _lock_text(service: Dict[str, Any]) -> str:
    owner = service.get("lock_owner") or {}
    if not owner:
        return "-"
    kind = owner.get("kind") or "?"
    pid = owner.get("pid")
    alive = "alive" if owner.get("alive") else "not alive"
    return f"{kind} pid={pid} ({alive})" if pid else f"{kind} ({alive})"


def render_status(state: Dict[str, Any], events: List[Dict[str, Any]],
                  now: Optional[float] = None) -> str:
    """The design's one-screen table over the Host's published state."""
    now = time.time() if now is None else now
    generated = state.get("generated_at")
    if generated:
        age = max(0, int(now - float(generated)))
        header = (f"Host state: cycle {state.get('cycle', '?')}, "
                  f"snapshot {age}s old ({_stamp(generated)} UTC)")
    else:
        header = "Host state: no snapshot published yet (is the Host up?)"
    last_event: Dict[str, str] = {}
    for event in events:
        service = str(event.get("service") or "")
        if service:
            last_event[service] = (
                f"{_stamp(event.get('at'))} {event.get('kind', '')}: "
                f"{event.get('detail', '')}")
    lines = [header, ""]
    lines.append(f"  {'SERVICE':<22} {'STATE':<16} {'IDENTITY / DETAIL':<46} "
                 f"{'LOCK OWNER':<26} LAST EVENT")
    for service in state.get("services") or []:
        name = str(service.get("service") or "?")
        lines.append(
            f"  {name:<22} {_service_state(service):<16} "
            f"{_identity_text(service):<46} {_lock_text(service):<26} "
            f"{last_event.get(name, '-')}")
        if service.get("recovery_attempts"):
            lines.append(f"  {'':<22} recovery attempts in window: "
                         f"{service['recovery_attempts']}")
    return "\n".join(lines)


def render_log(events: List[Dict[str, Any]]) -> str:
    lines = []
    for event in events:
        lines.append(
            f"{_stamp(event.get('at'))} UTC  "
            f"{str(event.get('kind') or ''):<10} "
            f"{str(event.get('service') or ''):<22} "
            f"{event.get('detail', '')}")
    return "\n".join(lines) if lines else "no Host events recorded yet"
