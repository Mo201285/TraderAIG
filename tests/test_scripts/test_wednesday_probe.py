"""Unit tests for the Wednesday device-side probe (read-only).

Covers entry matching, the worker HTTP client, the port scan's
match/foreign classification, and the probe's exit contract. The live
PG check is only tested for its never-raises contract (the live
dry-run against December already proved the success path).
"""
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

import scripts.wednesday_probe as wp


WED_ENTRY = {
    "account_id": "wed-uuid-1", "login": "7777777",
    "server": "FTTrading-Server", "program": "Wednesday Clash",
    "competition_type": "wednesday",
    "terminal_path": r"C:\projac\TraderAIG\mt5-wed7777777\terminal64.exe",
    "enabled": True, "symbols": [],
}
DEC_ENTRY = {
    "account_id": "c5739f2850b645cf8970d36c670fc360", "login": "1556265",
    "server": "FTTrading-Server", "program": "December Clash",
    "competition_type": "monthly",
    "terminal_path": r"C:\projac\TraderAIG\mt5-dec1556265\terminal64.exe",
    "enabled": True, "symbols": ["BTCUSD", "USDCAD"],
}


def test_find_entries_matches_wednesday_only():
    entries = wp.find_entries([DEC_ENTRY, WED_ENTRY])
    assert entries == [WED_ENTRY]


def test_find_entries_rejects_wrong_server_and_type():
    wrong_server = dict(WED_ENTRY, server="Other-Server")
    wrong_type = dict(WED_ENTRY, competition_type="monthly")
    assert wp.find_entries([wrong_server, wrong_type]) == []


def test_find_entries_login_override():
    assert wp.find_entries([DEC_ENTRY, WED_ENTRY], login="1556265") \
        == [DEC_ENTRY]
    assert wp.find_entries([DEC_ENTRY, WED_ENTRY], login="9999999") == []


def test_find_entries_multiple_wednesday_entries():
    second = dict(WED_ENTRY, account_id="wed-uuid-2", login="8888888")
    assert wp.find_entries([WED_ENTRY, second]) == [WED_ENTRY, second]


def _serve(status, body, raw=False):
    """A one-route fake worker on an ephemeral port. Returns (server, port)."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_GET(self):
            payload = body if raw else json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]


def test_worker_get_returns_503_json_as_payload():
    server, port = _serve(503, {"ok": False, "error": "no terminal attached"})
    try:
        result = wp.worker_get(port, "/worker/account", "")
        assert result["ok"] is False
        assert result["_http_status"] == 503
    finally:
        server.shutdown()


def test_worker_get_unreachable_raises():
    with pytest.raises(wp.ProbeError):
        wp.worker_get(59998, "/worker/health", "")


def test_worker_get_invalid_json_raises():
    server, port = _serve(200, b"not json", raw=True)
    try:
        with pytest.raises(wp.ProbeError):
            wp.worker_get(port, "/worker/health", "")
    finally:
        server.shutdown()


def test_worker_get_non_object_raises():
    server, port = _serve(200, [1, 2, 3])
    try:
        with pytest.raises(wp.ProbeError):
            wp.worker_get(port, "/worker/health", "")
    finally:
        server.shutdown()


def test_scan_workers_classifies_match_and_foreign(monkeypatch):
    health = {"ok": True, "role": "mt5_account_worker",
              "account_id": "wed-uuid-1", "attached": True}
    server, port = _serve(200, health)
    try:
        monkeypatch.setattr(wp, "port_range", lambda: (port, 1))
        worker, foreign = wp.scan_workers("wed-uuid-1", "")
        assert worker is not None and worker["port"] == port
        assert worker["attached"] is True
        assert foreign == []
        worker2, foreign2 = wp.scan_workers("someone-else", "")
        assert worker2 is None
        assert foreign2 == [{"port": port, "account_id": "wed-uuid-1"}]
    finally:
        server.shutdown()


def test_probe_not_registered(tmp_path):
    path = tmp_path / "competitions.json"
    path.write_text(json.dumps(
        {"accounts": [DEC_ENTRY], "version": 1}), encoding="utf-8")
    result = wp.probe(str(path), repo_root=None, check_pg=False)
    assert result["registered"] is False
    assert result["matches"] == []
    assert result["worker"] is None


def test_probe_registered_but_no_worker(tmp_path, monkeypatch):
    path = tmp_path / "competitions.json"
    path.write_text(json.dumps(
        {"accounts": [WED_ENTRY], "version": 1}), encoding="utf-8")
    # A port range nothing listens on: the probe must report the
    # worker as missing, not fail.
    monkeypatch.setattr(wp, "port_range", lambda: (59990, 2))
    result = wp.probe(str(path), repo_root=None, check_pg=False)
    assert result["registered"] is True
    assert result["account_id"] == "wed-uuid-1"
    assert result["worker"] == {"port": None, "healthy": False,
                                "detail": "no worker answered for this "
                                "account"}
    assert result["policy"]["available"] is False


def test_probe_missing_file_raises(tmp_path):
    with pytest.raises(wp.ProbeError):
        wp.probe(str(tmp_path / "nope.json"), repo_root=None,
                 check_pg=False)


def test_probe_invalid_json_raises(tmp_path):
    path = tmp_path / "competitions.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(wp.ProbeError):
        wp.probe(str(path), repo_root=None, check_pg=False)


def test_probe_no_accounts_list_raises(tmp_path):
    path = tmp_path / "competitions.json"
    path.write_text(json.dumps({"version": 1}), encoding="utf-8")
    with pytest.raises(wp.ProbeError):
        wp.probe(str(path), repo_root=None, check_pg=False)


def test_pg_check_never_raises(monkeypatch):
    import sqlalchemy

    def _boom(*args, **kwargs):
        raise RuntimeError("boom")

    # The probe builds its DSN from POSTGRES_USER/POSTGRES_PASSWORD
    # (loaded from the live .env on the device); without them the URL
    # build raises KeyError before create_engine is ever called, so
    # the engine-error path this test proves is never reached. Set
    # them here so the test is hermetic in any environment (CI has
    # neither a live .env nor these vars).
    monkeypatch.setenv("POSTGRES_USER", "test-user")
    monkeypatch.setenv("POSTGRES_PASSWORD", "test-password")
    monkeypatch.setattr(sqlalchemy, "create_engine", _boom)
    out = wp.pg_check("wed-uuid-1", "7777777")
    assert out["available"] is False
    assert out["policy_found"] is None
    assert "boom" in (out["error"] or "")


def test_main_exit_2_on_missing_file(tmp_path):
    assert wp.main(["--competitions-file", str(tmp_path / "nope.json"),
                    "--no-pg"]) == 2


def test_main_exit_0_not_registered(tmp_path, capsys):
    path = tmp_path / "competitions.json"
    path.write_text(json.dumps(
        {"accounts": [DEC_ENTRY], "version": 1}), encoding="utf-8")
    assert wp.main(["--competitions-file", str(path), "--no-pg"]) == 0
    assert json.loads(capsys.readouterr().out)["registered"] is False


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
