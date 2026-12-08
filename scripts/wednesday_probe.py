#!/usr/bin/env python3
"""Read-only probe for the Wednesday Dec 9 account — device side.

Runs ON the Windows device (invoked from the VM watch via tssh), because
the worker HTTP surface is loopback-only: each worker binds 127.0.0.1 and
its GETs need a per-account bearer token that is derived on the device
from the vault (``accounts.worker_auth``) and must never leave it.
Nothing here writes, orders, or touches the Algo toggle, the vault, or
any policy row. The probe only reads:

  1. the LIVE ``competitions.json`` — finds the Wednesday entry
     (program "Wednesday Clash", server "FTTrading-Server",
     competition_type "wednesday");
  2. device PostgreSQL (best-effort, read-only transaction) — confirms
     the ``2026-12-09-v1`` policy row and the challenge state;
  3. the worker ports (8100..8199) — finds the listener whose
     ``/worker/health`` answers for this account_id, then reads
     ``/worker/account`` and ``/worker/positions`` on 127.0.0.1.

The port is found by scanning, not by reading the supervisor's recorded
port: the recorded pid is known to go stale (Dec 8: both December
workers reported "not running" while live listeners answered on their
ports), so a live listener that identifies itself as this account is
the truth, and a recorded port is only a hint.

Exit 0 on a completed probe — even when the account is not registered
or the worker is down, because those are states, not probe failures.
Exit 2 only when the probe itself failed (competitions.json unreadable
or invalid, or an unexpected error); the caller must treat exit 2 as
"blind", never as "nothing changed".
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

PROGRAM = "Wednesday Clash"
SERVER = "FTTrading-Server"
COMPETITION_TYPE = "wednesday"
POLICY_VERSION = "2026-12-09-v1"
LIVE_REPO_ROOT = r"C:\projac\TraderAIG"
DEFAULT_COMPETITIONS = os.path.join(LIVE_REPO_ROOT, "competitions.json")
DEFAULT_PORT_BASE = 8100
DEFAULT_PORT_COUNT = 100
HTTP_TIMEOUT_S = 2.0
CONNECT_TIMEOUT_S = 0.25
MAX_BODY = 65536


class ProbeError(Exception):
    """The probe itself failed (caller: treat as blind)."""


def port_range():
    """(base, count) mirroring accounts.supervisor.port_range."""
    def _env_int(name, default):
        raw = os.getenv(name)
        if raw is None or str(raw).strip() == "":
            return default
        try:
            return int(str(raw).strip())
        except ValueError:
            return default

    base = _env_int("TRADERAIG_ACCOUNT_PORT_BASE", DEFAULT_PORT_BASE)
    count = _env_int("TRADERAIG_ACCOUNT_PORT_COUNT", DEFAULT_PORT_COUNT)
    if count < 1:
        count = 1
    return base, count


def port_listening(port):
    """True when something accepts TCP on 127.0.0.1:port (fast)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(CONNECT_TIMEOUT_S)
    try:
        return sock.connect_ex(("127.0.0.1", int(port))) == 0
    except (OSError, ValueError):
        return False
    finally:
        sock.close()


def worker_token(account_id):
    """Bearer token for one account's worker, derived on-device.

    The same derivation the supervisor uses (HMAC of
    ``worker:<account_id>`` keyed by the vault service token). Returns
    "" when no secret resolves — the worker then keeps loopback-only
    trust and the client sends no bearer. The token is used only here,
    on the device, and is never printed.
    """
    try:
        from accounts.worker_auth import worker_token as _derive

        return str(_derive(str(account_id or "").strip()) or "")
    except Exception:  # noqa: BLE001 - no token means loopback trust
        return ""


def worker_get(port, path, token):
    """GET one worker route on 127.0.0.1. Returns the JSON dict.

    A 503 that carries JSON is a meaningful answer (e.g. /worker/account
    with "no terminal attached"), not a transport failure, so HTTPError
    bodies are parsed and returned with their status attached.
    Raises ProbeError on unreachable/invalid responses.
    """
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer %s" % token
    request = urllib.request.Request(
        "http://127.0.0.1:%d%s" % (int(port), path),
        headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_S) as resp:
            raw = resp.read(MAX_BODY + 1)
            status = resp.status
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read(MAX_BODY + 1)
        except Exception:  # noqa: BLE001 - no body at all
            raw = b""
        status = exc.code
        if not raw:
            raise ProbeError(
                "worker %s returned HTTP %d with no body" % (path, status))
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProbeError("worker %s unreachable: %s" % (path, exc))
    if len(raw) > MAX_BODY:
        raise ProbeError("worker %s returned an oversized response" % path)
    try:
        result = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ProbeError("worker %s returned invalid JSON: %s" % (path, exc))
    if not isinstance(result, dict):
        raise ProbeError("worker %s returned a non-object payload" % path)
    result["_http_status"] = status
    return result


def find_entries(accounts, login=None):
    """Wednesday entries in competitions.json (usually exactly one).

    With --login, the entry for that login instead (dry-run support for
    learning the shapes against a live account). Returns a list; an
    empty list means "not registered".
    """
    matches = []
    for entry in accounts or []:
        if not isinstance(entry, dict):
            continue
        if login is not None:
            if str(entry.get("login") or "").strip() == str(login).strip():
                matches.append(entry)
            continue
        if (str(entry.get("program") or "").strip() == PROGRAM
                and str(entry.get("server") or "").strip() == SERVER
                and str(entry.get("competition_type") or "").strip()
                == COMPETITION_TYPE):
            matches.append(entry)
    return matches


def pg_check(account_id, login):
    """Best-effort read-only PG check. Never raises, never fails probe.

    Returns {"available": bool, "policy_found": bool|None,
    "policy_id": int|None, "state": str|None,
    "bindings": int|None, "error": str|None}.
    Uses the checklist's verified pattern: load_dotenv from the LIVE
    .env, then a READ ONLY transaction.
    """
    out = {"available": False, "policy_found": None, "policy_id": None,
           "state": None, "bindings": None, "error": None}
    try:
        from dotenv import load_dotenv
        from sqlalchemy import create_engine, text

        load_dotenv(os.path.join(LIVE_REPO_ROOT, ".env"), override=True)
        url = (
            "postgresql+psycopg://%s:%s@127.0.0.1:5432/%s?connect_timeout=10"
            % (os.environ["POSTGRES_USER"], os.environ["POSTGRES_PASSWORD"],
               os.environ.get("POSTGRES_DB", "traderaig"))
        )
        engine = create_engine(url)
        with engine.connect() as conn:
            conn.execute(text("BEGIN TRANSACTION READ ONLY"))
            row = conn.execute(text(
                "SELECT id FROM challenge_policies "
                "WHERE program = :program AND policy_version = :version"
                ), {"program": PROGRAM, "version": POLICY_VERSION}).fetchone()
            out["policy_found"] = row is not None
            out["policy_id"] = int(row[0]) if row is not None else None
            state = conn.execute(text(
                "SELECT state FROM challenge_states "
                "WHERE account_id = :account_id"
                ), {"account_id": account_id}).fetchone()
            out["state"] = str(state[0]) if state is not None else None
            out["bindings"] = int(conn.execute(text(
                "SELECT count(*) FROM challenge_program_bindings "
                "WHERE account_login = :login"
                ), {"login": login}).scalar() or 0)
            conn.execute(text("ROLLBACK"))
        out["available"] = True
    except Exception as exc:  # noqa: BLE001 - PG is advisory, not fatal
        out["error"] = str(exc)[:300]
    return out


def scan_workers(account_id, token):
    """Find the worker serving this account_id.

    Returns (worker, foreign) where worker is the matched health dict
    plus "port" (or None), and foreign is a list of {port, account_id}
    for live workers serving other accounts (expected: the December
    workers; reported for diagnostics, never alerted on).
    """
    base, count = port_range()
    worker = None
    foreign = []
    for port in range(base, base + count):
        if not port_listening(port):
            continue
        try:
            health = worker_get(port, "/worker/health", token)
        except ProbeError:
            continue
        if health.get("role") != "mt5_account_worker":
            continue
        other = str(health.get("account_id") or "").strip()
        if other == str(account_id).strip():
            health = dict(health)
            health["port"] = port
            worker = health
        elif other:
            foreign.append({"port": port, "account_id": other})
    return worker, foreign


def probe(competitions_file, repo_root, login=None, check_pg=True):
    """One read-only probe. Returns the result dict (never raises for
    expected states; raises ProbeError only when the probe itself
    failed)."""
    if repo_root and repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    try:
        with open(competitions_file, encoding="utf-8") as handle:
            data = json.load(handle)
    except OSError as exc:
        raise ProbeError("cannot read %s: %s" % (competitions_file, exc))
    except ValueError as exc:
        raise ProbeError("%s is not valid JSON: %s" % (competitions_file, exc))
    accounts = data.get("accounts") if isinstance(data, dict) else None
    if not isinstance(accounts, list):
        raise ProbeError("%s has no 'accounts' list" % competitions_file)

    result = {
        "registered": False,
        "checked_at_utc": datetime.now(timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"),
        "competitions_file": competitions_file,
        "matches": [],
        "worker": None,
        "foreign_workers": [],
        "account": None,
        "positions": None,
        "trade_allowed": None,
        "policy": {"available": False, "policy_found": None,
                   "policy_id": None, "state": None, "bindings": None,
                   "error": "not checked"},
        "notes": [],
    }
    matches = find_entries(accounts, login=login)
    if not matches:
        return result
    result["matches"] = [
        {"account_id": m.get("account_id"), "login": m.get("login"),
         "server": m.get("server"), "program": m.get("program"),
         "competition_type": m.get("competition_type"),
         "terminal_path": m.get("terminal_path"),
         "enabled": m.get("enabled"), "symbols": m.get("symbols")}
        for m in matches
    ]
    if len(matches) != 1:
        result["notes"].append(
            "%d Wednesday entries in competitions.json — expected exactly "
            "one; using the first" % len(matches))
    entry = matches[0]
    account_id = str(entry.get("account_id") or "").strip()
    entry_login = str(entry.get("login") or "").strip()
    if not account_id:
        raise ProbeError("Wednesday entry has no account_id")
    result.update({
        "registered": True,
        "account_id": account_id,
        "login": entry_login,
        "server": str(entry.get("server") or "").strip(),
        "program": str(entry.get("program") or "").strip(),
        "terminal_path": entry.get("terminal_path"),
        "symbols": entry.get("symbols"),
        "enabled": entry.get("enabled"),
    })
    if check_pg:
        result["policy"] = pg_check(account_id, entry_login)

    token = worker_token(account_id)
    worker, foreign = scan_workers(account_id, token)
    result["foreign_workers"] = foreign
    if worker is None:
        result["worker"] = {"port": None, "healthy": False,
                            "detail": "no worker answered for this account"}
        return result
    result["worker"] = {
        "port": worker.get("port"),
        "healthy": bool(worker.get("attached") is True),
        "attached": worker.get("attached"),
        "role": worker.get("role"),
        "uptime_s": worker.get("uptime_s"),
        "cycles": worker.get("cycles"),
        "last_cycle_at": worker.get("last_cycle_at"),
        "orders": worker.get("orders"),
        "last_error": worker.get("last_error"),
    }
    if worker.get("attached") is not True:
        result["notes"].append("worker on :%d is not attached to a terminal"
                               % worker.get("port"))
        return result
    try:
        account_payload = worker_get(
            worker["port"], "/worker/account", token)
    except ProbeError as exc:
        result["account"] = {"ok": False, "error": str(exc)}
        return result
    result["account"] = account_payload
    result["trade_allowed"] = account_payload.get("trade_allowed")
    identity = account_payload.get("identity") or {}
    if not isinstance(identity, dict):
        identity = {}
    # The worker reports its live session as venue_login/venue_server
    # (verified live on :8100); login/server are accepted as fallback.
    live_login = str(identity.get("venue_login")
                     or identity.get("login") or "").strip()
    live_server = str(identity.get("venue_server")
                      or identity.get("server") or "").strip()
    if live_login and live_login != entry_login:
        result["notes"].append(
            "worker identity login %s != registered login %s — foreign "
            "session, left for a human decision" % (live_login, entry_login))
    if live_server and live_server != SERVER:
        result["notes"].append(
            "worker identity server %s != %s" % (live_server, SERVER))
    try:
        positions_payload = worker_get(
            worker["port"], "/worker/positions", token)
    except ProbeError as exc:
        result["positions"] = {"ok": False, "error": str(exc)}
        return result
    result["positions"] = positions_payload
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Read-only probe for the Wednesday Dec 9 account.")
    parser.add_argument("--competitions-file", default=DEFAULT_COMPETITIONS,
                        help="live competitions.json (default: %(default)s)")
    parser.add_argument("--repo-root", default=LIVE_REPO_ROOT,
                        help="repo root for imports (default: %(default)s)")
    parser.add_argument("--login", default=None,
                        help="probe the entry for this login instead of "
                        "the Wednesday programme (dry-run support)")
    parser.add_argument("--no-pg", action="store_true",
                        help="skip the PostgreSQL check")
    args = parser.parse_args(argv)
    try:
        result = probe(args.competitions_file, args.repo_root,
                       login=args.login, check_pg=not args.no_pg)
    except ProbeError as exc:
        print(json.dumps({"probe_error": str(exc)[:500]},
                         ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
