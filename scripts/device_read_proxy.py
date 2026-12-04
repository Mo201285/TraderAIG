"""TraderAIG device read proxy (read-only, plus one credential probe).

Reads ONE JSON request from stdin and prints EXACTLY ONE JSON object to
stdout, then exits 0. Never writes to the DB, never starts/stops anything,
never touches the engine, worker, or Host. Diagnostics go to stderr only.

Request:
  {"query": "round-trips"|"orders"|"positions"|"health"|"truth",
   "login": "1394844", "limit": 50,
   "before": "<closed_at ISO-8601>"|null, "venue": "mt5"}
  {"query": "verify", "login": "1394844",
   "password": "<mt5 password>", "server": "FTTrading-Server"}

The "verify" query is the cloud MT5 credential probe: it runs
scripts/mt5_account_probe.py in a throwaway process (same shape as
accounts.onboarding.MT5Probe), which logs in, reads the account
snapshot and exits. It places no orders, writes nothing, and needs no
device account row -- cloud-only accounts verify the same way. The
password travels only in the probe subprocess stdin; it is never
logged, never returned, and never appears in any error message.

Run from C:\\projac\\TraderAIG (the SQLite DB is opened read-only via a
relative file: URI). Intended to be invoked as the forced command of a
dedicated restricted SSH key; see ~/workspace/phase3-read-proxy/DEVICE_SIDE.md.

Data source: PostgreSQL FIRST, SQLite fallback. Account resolution and the
round-trips / orders / truth queries read the production PostgreSQL database
(cutover 2026-12-01; December accounts live only there). If PostgreSQL is
unreachable, or the account is not found there, the proxy falls back to the
pre-cutover SQLite file (.data/traderaig.db), which still holds the November
accounts. The PostgreSQL connection is read-only at the server level
(default_transaction_read_only=on): a write is refused by the server, so
this proxy cannot modify any database. Test hook: setting
DEVICE_READ_PROXY_FORCE_SQLITE=1 forces the SQLite path.
"""

import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import traceback
from datetime import datetime, timezone

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

BASE_DIR = r"C:\projac\TraderAIG"
DB_URI = "file:.data/traderaig.db?mode=ro"
LOG_PATH = r"C:\projac\TraderAIG\logs\backend.err.log"
LOG_TAIL_BYTES = 8_000_000
ABSTAIN_MARKER = b"MT5 execution abstained"

QUERIES = ("round-trips", "orders", "positions", "health", "truth", "verify")
LOGIN_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
VENUE = "mt5"

# PostgreSQL-first data source (cutover 2026-12-01). The SQLite file below
# is the pre-cutover fallback only. Test hook: DEVICE_READ_PROXY_FORCE_SQLITE=1
# forces the SQLite path.
PG_CONNECT_TIMEOUT = 5
FORCE_SQLITE_ENV = "DEVICE_READ_PROXY_FORCE_SQLITE"

# MT5 credential probe (query "verify"): same throwaway-process shape as
# accounts.onboarding.MT5Probe. Test hooks: DEVICE_READ_PROXY_PROBE_SCRIPT
# overrides the probe script path; DEVICE_READ_PROXY_PROBE_TIMEOUT
# overrides the probe timeout in seconds.
VERIFY_PROBE_TIMEOUT_SECONDS = 25.0
PROBE_SCRIPT_ENV = "DEVICE_READ_PROXY_PROBE_SCRIPT"
PROBE_TIMEOUT_ENV = "DEVICE_READ_PROXY_PROBE_TIMEOUT"


class _DbConn:
    """sqlite3/psycopg adapter: one execute/fetch/close interface.

    The proxy's SQL uses `?` placeholders throughout; PostgreSQL needs
    `%s`. Every `?` in this file's SQL is a placeholder (no literal `?`
    in any string), so a plain replace is exact. SQLite passes through
    unchanged.
    """

    def __init__(self, raw, pg):
        self._raw = raw
        self._pg = pg

    def execute(self, sql, params=()):
        if self._pg:
            sql = sql.replace("?", "%s")
        return self._raw.execute(sql, params)

    def close(self):
        self._raw.close()


def _load_pg_config():
    """POSTGRES_* from the device .env (same parse as load_service_token).

    Returns a dict, or None when POSTGRES_HOST is absent/empty (PG is then
    unavailable and the caller falls back to SQLite). Values are never
    logged or printed.
    """
    cfg = {}
    try:
        with open(os.path.join(BASE_DIR, ".env"), encoding="utf-8",
                  errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                cfg[key.strip()] = value.strip().strip('"').strip("'")
    except Exception as exc:
        log_err("read-proxy: could not read .env for PG config: %s" % exc)
        return None
    host = cfg.get("POSTGRES_HOST") or ""
    if not host:
        return None
    return {
        "host": host,
        "user": cfg.get("POSTGRES_USER") or "traderaig",
        "password": cfg.get("POSTGRES_PASSWORD") or "",
        "dbname": cfg.get("POSTGRES_DB") or "traderaig",
        "port": int(cfg.get("POSTGRES_PORT") or "5432"),
    }


def _open_sqlite():
    """The pre-cutover SQLite file, read-only, wrapped for the PG dialect."""
    return _DbConn(sqlite3.connect(DB_URI, uri=True), pg=False)


def _open_pg():
    """Production PostgreSQL, read-only at the server level.

    psycopg.connect takes no read_only keyword in 3.2.3 (it raises
    ProgrammingError), and assigning Connection.read_only after connect
    left SHOW default_transaction_read_only at off -- so the read-only
    guarantee is set at connect time via libpq `options`, verified live:
    SHOW reports on and a CREATE TEMP TABLE is refused with
    ReadOnlySqlTransaction while SELECTs keep working.
    """
    import psycopg

    cfg = _load_pg_config()
    if cfg is None:
        raise RuntimeError("no POSTGRES_HOST in .env")
    raw = psycopg.connect(
        host=cfg["host"], user=cfg["user"], password=cfg["password"],
        dbname=cfg["dbname"], port=cfg["port"],
        connect_timeout=PG_CONNECT_TIMEOUT,
        options="-c default_transaction_read_only=on")
    return _DbConn(raw, pg=True)


def _open_db():
    """Return (_DbConn, source) with source "pg" or "sqlite".

    PostgreSQL first unless DEVICE_READ_PROXY_FORCE_SQLITE=1; any PG
    failure (missing config, missing driver, connect error) falls back
    to SQLite with the reason on stderr (exception type + message only;
    psycopg never echoes the password, and no value is logged here).
    """
    if os.environ.get(FORCE_SQLITE_ENV) == "1":
        log_err("read-proxy: %s=1, using SQLite" % FORCE_SQLITE_ENV)
        return _open_sqlite(), "sqlite"
    try:
        return _open_pg(), "pg"
    except Exception as exc:
        log_err("read-proxy: PG unavailable (%s: %s), falling back to "
                "SQLite" % (type(exc).__name__, exc))
        return _open_sqlite(), "sqlite"


def log_err(msg):
    try:
        print(msg, file=sys.stderr, flush=True)
    except Exception:
        pass


def now_iso():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def to_iso(value):
    """Epoch float/int or ISO string -> ISO-8601 UTC string, else None."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc).isoformat().replace("+00:00", "Z")
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return None


def to_epoch(value):
    """Epoch float/int or ISO string -> float epoch seconds, else None."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return float(value)
        except (OverflowError, ValueError):
            return None
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    return None


def parse_before(value):
    """ISO-8601 string -> epoch float; None stays None; bad input raises."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("before must be an ISO-8601 string or null")
    epoch = to_epoch(value)
    if epoch is None:
        raise ValueError("before is not a valid ISO-8601 timestamp")
    return epoch


def round2(value):
    if value is None:
        return None
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


def validate_request(raw):
    """Return (request_dict, error_dict|None)."""
    try:
        req = json.loads(raw)
    except Exception:
        return None, {"ok": False, "error": "bad_request", "detail": "stdin is not valid JSON"}
    if not isinstance(req, dict):
        return None, {"ok": False, "error": "bad_request", "detail": "request must be a JSON object"}
    query = req.get("query")
    if query not in QUERIES:
        return None, {"ok": False, "error": "bad_request",
                      "detail": "query must be one of: " + ", ".join(QUERIES)}
    login = req.get("login")
    if not isinstance(login, str) or not LOGIN_RE.match(login):
        return None, {"ok": False, "error": "bad_request",
                      "detail": "login must match ^[A-Za-z0-9_.-]{1,64}$"}
    venue = req.get("venue", VENUE)
    if venue != VENUE:
        return None, {"ok": False, "error": "bad_request",
                      "detail": "venue must be 'mt5' (only venue with device data)"}
    if query == "verify":
        server = req.get("server")
        if not isinstance(server, str) or not server.strip():
            return None, {"ok": False, "error": "bad_request",
                          "detail": "server must be a non-empty string"}
        password = req.get("password")
        if not isinstance(password, str):
            return None, {"ok": False, "error": "bad_request",
                          "detail": "password must be a string"}
        return {"query": query, "login": login, "venue": venue,
                "server": server.strip(), "password": password}, None
    limit = req.get("limit", 50)
    if isinstance(limit, bool) or not isinstance(limit, int):
        return None, {"ok": False, "error": "bad_request",
                      "detail": "limit must be an integer"}
    limit = max(1, min(200, limit))
    try:
        before_epoch = parse_before(req.get("before"))
    except ValueError as exc:
        return None, {"ok": False, "error": "bad_request", "detail": str(exc)}
    return {"query": query, "login": login, "venue": venue,
            "limit": limit, "before_epoch": before_epoch}, None


def resolve_account(con, login, venue):
    row = con.execute(
        "SELECT account_id FROM accounts WHERE venue_login=? AND venue=?",
        (login, venue)).fetchone()
    return row[0] if row else None


def fetch_trips(con, account_id, venue):
    """All trips for the account, with net_true from their deals.

    Returns list of dicts ordered by closed_at ASC (trip_number 1-based in
    that order), each carrying both the stored net and the deal-derived net.
    """
    rows = con.execute(
        "SELECT round_trip_id, symbol, side, strategy_id, quantity,"
        " entry_price, exit_price, gross_pnl, fees, swap, net_pnl,"
        " entry_deal_id, exit_deal_id, opened_at, closed_at,"
        " duration_seconds, outcome, status"
        " FROM round_trips WHERE account_id=? AND venue=?"
        " ORDER BY closed_at ASC, round_trip_id ASC",
        (account_id, venue)).fetchall()
    deals = {}
    for d in con.execute(
            "SELECT deal_id, venue_deal_ref, pnl, fee, swap FROM deals"
            " WHERE account_id=? AND venue=?", (account_id, venue)).fetchall():
        deals[d[0]] = {"venue_deal_ref": d[1], "pnl": d[2], "fee": d[3], "swap": d[4]}
    trips = []
    for i, r in enumerate(rows, start=1):
        (rt_id, symbol, side, strategy_id, quantity, entry_price,
         exit_price, gross, fees, swap, net_db, entry_deal, exit_deal,
         opened_at, closed_at, duration, outcome, status) = r
        matched = 0
        net_true = 0.0
        exit_ref = None
        for deal_id in (entry_deal, exit_deal):
            d = deals.get(deal_id)
            if d is None:
                continue
            matched += 1
            net_true += (d["pnl"] or 0.0) + (d["fee"] or 0.0) + (d["swap"] or 0.0)
            if deal_id == exit_deal:
                exit_ref = d["venue_deal_ref"]
        net_true = round(net_true, 2)
        net_db_r = round2(net_db)
        trips.append({
            "trip_number": i,
            "round_trip_id": rt_id,
            "symbol": symbol,
            "side": side,
            "strategy_id": strategy_id,
            "quantity": quantity,
            "entry_price": entry_price,
            "exit_price": exit_price,
            "gross_pnl": round2(gross),
            "fees": round2(fees),
            "swap": round2(swap),
            "net_db": net_db_r,
            "net_true": net_true,
            "net_mismatch": (net_db_r is not None
                             and abs(net_db_r - net_true) > 0.01),
            "deals_matched": matched,
            "exit_deal_id": exit_deal,
            "exit_deal_ref": exit_ref,
            "opened_at": to_iso(opened_at),
            "opened_at_epoch": to_epoch(opened_at),
            "closed_at": to_iso(closed_at),
            "closed_at_epoch": to_epoch(closed_at),
            "duration_seconds": duration,
            "outcome": outcome,
            "status": status,
        })
    return trips


def trip_totals(trips):
    return {
        "round_trips": len(trips),
        "total_realized_db": round(sum(t["net_db"] or 0.0 for t in trips), 2),
        "total_realized_true": round(sum(t["net_true"] or 0.0 for t in trips), 2),
        "swap_total": round(sum(t["swap"] or 0.0 for t in trips), 2),
        "fees_total": round(sum(t["fees"] or 0.0 for t in trips), 2),
    }


def count_abstentions():
    """Count 'MT5 execution abstained' in the tail of backend.err.log."""
    try:
        with open(LOG_PATH, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - LOG_TAIL_BYTES))
            return fh.read().count(ABSTAIN_MARKER), None
    except Exception as exc:
        return None, "backend.err.log unreadable: %s: %s" % (type(exc).__name__, exc)


def load_service_token():
    """Read AUTH_SERVICE_TOKEN from the device .env (never printed)."""
    try:
        with open(os.path.join(BASE_DIR, ".env"), encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("AUTH_SERVICE_TOKEN="):
                    os.environ["AUTH_SERVICE_TOKEN"] = (
                        line.split("=", 1)[1].strip().strip('"').strip("'"))
                    return True
    except Exception as exc:
        log_err("read-proxy: could not read .env token: %s" % exc)
    return False


def do_health():
    """Engine / reconciliation / worker state. Never fails the response."""
    sys.path.insert(0, BASE_DIR)
    load_service_token()
    out = {}
    try:
        from scripts.ensure_backend import http_get
        eng = http_get("http://127.0.0.1:8000/mt5/engine", timeout=15)
        if isinstance(eng, dict):
            s = eng.get("status") or {}
            out["engine"] = {"running": bool(s.get("running")),
                             "cycles": s.get("cycles"),
                             "would_start": eng.get("would_start")}
        else:
            out["engine"] = {"running": None, "cycles": None,
                             "would_start": None,
                             "error": "GET /mt5/engine returned no JSON"}
    except Exception as exc:
        out["engine"] = {"running": None, "cycles": None, "would_start": None,
                         "error": "%s: %s" % (type(exc).__name__, exc)}
    try:
        from scripts.ensure_backend import http_get
        rec = http_get("http://127.0.0.1:8000/execution/reconciliation", timeout=10)
        if isinstance(rec, dict):
            out["reconciliation"] = {"attempted": rec.get("attempted"),
                                     "last_ok": rec.get("last_ok")}
        else:
            out["reconciliation"] = {"attempted": None, "last_ok": None,
                                     "error": "GET /execution/reconciliation returned no JSON"}
    except Exception as exc:
        out["reconciliation"] = {"attempted": None, "last_ok": None,
                                 "error": "%s: %s" % (type(exc).__name__, exc)}
    try:
        from operations.worker_reconciliation import (
            probe_worker_session, WorkerReconciliationLoop)
        cfg = WorkerReconciliationLoop()._configured_account()
        if cfg is None:
            out["worker"] = {"connected": None, "account_matches": None,
                             "trade_allowed": None,
                             "error": "no configured account"}
        else:
            pr = probe_worker_session(cfg["account_id"], login=cfg["login"],
                                      server=cfg["server"])
            if isinstance(pr, dict):
                out["worker"] = {"connected": pr.get("connected"),
                                 "account_matches": pr.get("account_matches"),
                                 "trade_allowed": pr.get("trade_allowed"),
                                 "detail": pr.get("detail")}
            else:
                out["worker"] = {"connected": None, "account_matches": None,
                                 "trade_allowed": None,
                                 "error": "probe_worker_session returned None"}
    except Exception as exc:
        out["worker"] = {"connected": None, "account_matches": None,
                         "trade_allowed": None,
                         "error": "%s: %s" % (type(exc).__name__, exc)}
    return out


def do_orders(con, account_id, venue, limit):
    rows = con.execute(
        "SELECT order_id, symbol, side, order_type, status, requested_qty,"
        " filled_qty, limit_price, stop_price, avg_fill_price, fee_amount,"
        " strategy_id, candidate_id, risk_decision_id, venue_order_ref,"
        " submitted_at, filled_at, created_at"
        " FROM orders WHERE account_id=? AND venue=?",
        (account_id, venue)).fetchall()
    orders = [{
        "order_id": r[0],
        "symbol": r[1],
        "side": r[2],
        "order_type": r[3],
        "status": r[4],
        "requested_qty": r[5],
        "filled_qty": r[6],
        "limit_price": r[7],
        "stop_price": r[8],
        "avg_fill_price": r[9],
        "fee_amount": r[10],
        "strategy_id": r[11],
        "candidate_id": r[12],
        "risk_decision_id": r[13],
        "venue_order_ref": r[14],
        "submitted_at": to_iso(r[15]),
        "filled_at": to_iso(r[16]),
        "created_at": to_iso(r[17]),
        "_created_epoch": to_epoch(r[17]),
    } for r in rows]
    orders.sort(key=lambda o: (o["_created_epoch"] if o["_created_epoch"] is not None else 0.0),
                reverse=True)
    total = len(orders)
    for o in orders:
        del o["_created_epoch"]
    return {"orders": orders[:limit], "count": total}


def do_positions(con, account_id, venue):
    rows = con.execute(
        "SELECT position_id, symbol, side, volume, entry_price,"
        " current_price, sl, tp, status, strategy_id, unrealized_pnl,"
        " realized_pnl, swap, opened_at"
        " FROM positions WHERE account_id=? AND venue=? AND status='open'",
        (account_id, venue)).fetchall()
    positions = [{
        "position_id": r[0],
        "symbol": r[1],
        "side": r[2],
        "volume": r[3],
        "entry_price": r[4],
        "current_price": r[5],
        "sl": r[6],
        "tp": r[7],
        "status": r[8],
        "strategy_id": r[9],
        "unrealized_pnl": r[10],
        "realized_pnl": r[11],
        "swap": r[12],
        "opened_at": to_iso(r[13]),
    } for r in rows]
    return {"positions": positions, "open_count": len(positions)}


def do_truth(con, account_id, venue):
    as_of = now_iso()
    trips = fetch_trips(con, account_id, venue)
    totals = trip_totals(trips)
    n_orders = con.execute(
        "SELECT COUNT(*) FROM orders WHERE account_id=? AND venue=?",
        (account_id, venue)).fetchone()[0]
    by_status = {r[0]: r[1] for r in con.execute(
        "SELECT status, COUNT(*) FROM orders WHERE account_id=? AND venue=?"
        " GROUP BY status", (account_id, venue)).fetchall()}
    n_deals = con.execute(
        "SELECT COUNT(*) FROM deals WHERE account_id=? AND venue=?",
        (account_id, venue)).fetchone()[0]
    filled_qty = con.execute(
        "SELECT SUM(qty) FROM deals WHERE account_id=? AND venue=?",
        (account_id, venue)).fetchone()[0]
    n_positions = con.execute(
        "SELECT COUNT(*) FROM positions WHERE account_id=? AND venue=?",
        (account_id, venue)).fetchone()[0]
    n_open = con.execute(
        "SELECT COUNT(*) FROM positions WHERE account_id=? AND venue=?"
        " AND status='open'", (account_id, venue)).fetchone()[0]
    return {
        "links": {
            "intention": {"count": n_orders, "source": "device-db", "as_of": as_of},
            "order": {"count": n_orders, "source": "device-db", "as_of": as_of,
                      "by_status": by_status},
            "fill": {"count": n_deals, "source": "device-db", "as_of": as_of,
                     "filled_qty": filled_qty},
            "position": {"count": n_positions, "source": "device-db", "as_of": as_of,
                         "open": n_open},
            "close": {"count": len(trips), "source": "device-db", "as_of": as_of},
            "real_pnl": {"count": totals["total_realized_true"],
                         "unit": "USD", "source": "device-db", "as_of": as_of,
                         "total_realized_db": totals["total_realized_db"],
                         "total_realized_true": totals["total_realized_true"]},
        },
        "totals": totals,
    }


def _last_json_object(text):
    """Last JSON object in text, or None (the probe prints exactly one)."""
    if not isinstance(text, str):
        return None
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
        except ValueError:
            continue
        return parsed if isinstance(parsed, dict) else None
    return None


def _probe_timeout_seconds():
    """Probe timeout, overridable for tests only."""
    try:
        return float(os.environ.get(PROBE_TIMEOUT_ENV, "")
                     or VERIFY_PROBE_TIMEOUT_SECONDS)
    except ValueError:
        return VERIFY_PROBE_TIMEOUT_SECONDS


def _probe_script_path():
    """mt5_account_probe.py, overridable for tests only."""
    override = os.environ.get(PROBE_SCRIPT_ENV, "")
    if override:
        return override
    return os.path.join(BASE_DIR, "scripts", "mt5_account_probe.py")


def do_verify(req):
    """Run the MT5 login probe in a throwaway process.

    Returns the proxy envelope: ok:true with the probe verdict nested
    under "probe" when the probe ran and answered, ok:false with a
    probe_* error code when it did not run. The password travels only
    in the probe subprocess stdin; it is never logged, never returned,
    and never appears in any error message here.
    """
    payload = {"login": req["login"], "password": req["password"],
               "server": req["server"]}
    try:
        proc = subprocess.run(
            [sys.executable, _probe_script_path()],
            input=json.dumps(payload), text=True, capture_output=True,
            timeout=_probe_timeout_seconds(), check=False)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "probe_timeout"}
    except OSError:
        return {"ok": False, "error": "probe_failed"}
    parsed = _last_json_object(proc.stdout)
    if not isinstance(parsed, dict):
        return {"ok": False, "error": "probe_no_result"}
    return {"ok": True, "query": "verify", "login": req["login"],
            "as_of": now_iso(), "probe": parsed}


def main():
    try:
        raw = sys.stdin.read()
    except Exception as exc:
        log_err("read-proxy: stdin read failed: %s" % exc)
        raw = ""
    req, err = validate_request(raw)
    if err is not None:
        print(json.dumps(err))
        return 0
    query = req["query"]
    login = req["login"]
    venue = req["venue"]
    if query == "verify":
        # No DB, no account row: the probe logs into the venue directly,
        # so cloud-only accounts verify the same way as enrolled ones.
        print(json.dumps(do_verify(req)))
        return 0
    try:
        os.chdir(BASE_DIR)
        con, source = _open_db()
    except Exception as exc:
        log_err("read-proxy: DB open failed: %s" % traceback.format_exc())
        print(json.dumps({"ok": False, "error": "db_unavailable",
                          "detail": "%s: %s" % (type(exc).__name__, exc)}))
        return 0
    try:
        account_id = resolve_account(con, login, venue)
        if account_id is None and source == "pg":
            # The account may predate the PostgreSQL cutover: try the
            # pre-cutover SQLite file before reporting it missing.
            log_err("read-proxy: %s not found in PG, trying SQLite" % login)
            try:
                con.close()
            except Exception:
                pass
            con, source = _open_sqlite(), "sqlite"
            account_id = resolve_account(con, login, venue)
        if account_id is None:
            print(json.dumps({"ok": False, "error": "device_account_not_found",
                              "login": login, "venue": venue,
                              "source": source}))
            return 0
        base = {"ok": True, "query": query, "login": login,
                "account_id": account_id, "venue": venue, "as_of": now_iso(),
                "source": source}
        if query == "round-trips":
            trips = fetch_trips(con, account_id, venue)
            totals = trip_totals(trips)
            if req["before_epoch"] is not None:
                page = [t for t in trips
                        if t["closed_at_epoch"] is not None
                        and t["closed_at_epoch"] < req["before_epoch"]]
            else:
                page = list(trips)
            page.sort(key=lambda t: (t["closed_at_epoch"] or 0.0), reverse=True)
            page = page[:req["limit"]]
            abstentions, abst_note = count_abstentions()
            base["round_trips"] = page
            base["totals"] = totals
            base["abstentions"] = abstentions
            if abst_note:
                base["abstentions_note"] = abst_note
        elif query == "orders":
            base.update(do_orders(con, account_id, venue, req["limit"]))
        elif query == "positions":
            base.update(do_positions(con, account_id, venue))
        elif query == "health":
            base["health"] = do_health()
        elif query == "truth":
            base.update(do_truth(con, account_id, venue))
        print(json.dumps(base))
        return 0
    except Exception as exc:
        log_err("read-proxy: internal error: %s" % traceback.format_exc())
        print(json.dumps({"ok": False, "error": "internal",
                          "detail": "%s: %s" % (type(exc).__name__, exc)}))
        return 0
    finally:
        try:
            con.close()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
