"""Tests for the per-account MT5 worker (F5b).

The subject is the worker's *pure and quasi-pure* surface: which environment it
sets from an account's vault, what its health and sync report, and how its HTTP
handler routes. The terminal attach itself is the adapter's job and is covered
by the adapter tests; what matters here is that the worker never trades, never
claims to be attached when it is not, and never leaks a credential.

No real MT5, no real socket to an external host: the handler is exercised through
a loopback `ThreadingHTTPServer` on port 0 (an OS-picked free port), and the
adapter is a fake.
"""
from __future__ import annotations

import json
import sys
import threading
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts import account_worker as aw  # noqa: E402


@pytest.fixture(autouse=True)
def _lifecycle_to_tmp(monkeypatch, tmp_path):
    """Keep lifecycle sidecar lines out of the real logs/ dir during tests."""
    monkeypatch.setattr(aw.worker_lifecycle, "LOG_DIR", str(tmp_path))


class _FakeAdapter:
    def __init__(self, connect_ok=True):
        self._connect_ok = connect_ok
        self.connected = False
        self.attach_mode = None
        self._last_error = None
        self.syncs = []
        self.history_days = []

    def connect(self):
        self.connected = bool(self._connect_ok)
        self.attach_mode = "credentials" if self._connect_ok else None
        if not self._connect_ok:
            self._last_error = "MT5_LOCKED: nope"
        return self._connect_ok

    def run_sync_cycle(self, symbols=None):
        self.syncs.append(symbols)
        return {"account": 1, "positions": 2}

    def sync_history(self, days=7):
        self.history_days.append(days)
        return []

    def disconnect(self):
        self.connected = False


# -- apply_account_env ----------------------------------------------------


def test_apply_account_env_is_a_noop_when_env_is_complete(monkeypatch):
    """The supervisor already passed credentials; do not re-read the vault."""
    monkeypatch.setenv("MT5_LOGIN", "1")
    monkeypatch.setenv("MT5_PASSWORD", "p")
    monkeypatch.setenv("MT5_SERVER", "s")

    def _boom(*_a, **_k):
        raise AssertionError("must not touch the registry when env is set")

    monkeypatch.setattr("accounts.registry.AccountRegistry", _boom)
    result = aw.apply_account_env("acct-x")
    assert result["set"] == []


def test_apply_account_env_fills_only_missing_keys(monkeypatch):
    for k in ("MT5_LOGIN", "MT5_PASSWORD", "MT5_SERVER"):
        monkeypatch.delenv(k, raising=False)

    class _Registry:
        def by_id(self, account_id):
            return {"account_id": account_id, "venue": "mt5"}

    class _Creds:
        def resolve_for_account(self, venue, account_id):
            return {"login": "TEST-ACCT-1", "password": "pw", "server": "S"}

    monkeypatch.setattr("accounts.registry.AccountRegistry", _Registry)
    monkeypatch.setattr("accounts.registry.CredentialService", _Creds)

    result = aw.apply_account_env("acct-1")
    assert set(result["set"]) == {"MT5_LOGIN", "MT5_PASSWORD", "MT5_SERVER"}
    assert aw.os.environ["MT5_LOGIN"] == "TEST-ACCT-1"
    # And the returned map carries keys, never values.
    assert "pw" not in str(result)


# -- identity rehydrate (§55) ---------------------------------------------


def test_worker_rehydrates_identity_mirror(monkeypatch):
    """A fresh worker must see the same identity map as the main process.

    The Risk Governor's challenge gate resolves the principal from that map;
    without the boot step every candidate is vetoed `no_principal` (§54).
    """
    calls = []

    class _Identity:
        def rehydrate(self):
            calls.append(1)
            return 3

    monkeypatch.setitem(sys.modules, "governance.identity",
                        SimpleNamespace(identity=_Identity()))
    assert aw._rehydrate_identity() == 3
    assert calls == [1]


def test_worker_identity_rehydrate_failure_is_fail_safe(monkeypatch):
    """A missing/broken identity backend must not crash the worker."""
    class _Identity:
        def rehydrate(self):
            raise RuntimeError("no persistence backend")

    monkeypatch.setitem(sys.modules, "governance.identity",
                        SimpleNamespace(identity=_Identity()))
    assert aw._rehydrate_identity() == 0


def test_apply_account_env_refuses_a_non_mt5_account(monkeypatch):
    for k in ("MT5_LOGIN", "MT5_PASSWORD", "MT5_SERVER"):
        monkeypatch.delenv(k, raising=False)

    class _Registry:
        def by_id(self, account_id):
            return {"account_id": account_id, "venue": "binance"}

    monkeypatch.setattr("accounts.registry.AccountRegistry", _Registry)
    with pytest.raises(SystemExit) as exc:
        aw.apply_account_env("acct-cex")
    assert "MT5 only" in str(exc.value)


def test_apply_account_env_refuses_an_unknown_account(monkeypatch):
    for k in ("MT5_LOGIN", "MT5_PASSWORD", "MT5_SERVER"):
        monkeypatch.delenv(k, raising=False)

    class _Registry:
        def by_id(self, account_id):
            return None

    monkeypatch.setattr("accounts.registry.AccountRegistry", _Registry)
    with pytest.raises(SystemExit):
        aw.apply_account_env("ghost")


# -- WorkerState ----------------------------------------------------------


def test_health_is_honest_before_and_after_attach():
    state = aw.WorkerState("acct-1")
    assert state.health()["attached"] is False
    assert state.health()["account_id"] == "acct-1"
    assert state.health()["is_authorisation"] is False

    adapter = _FakeAdapter(connect_ok=True)
    assert state.attach(adapter) is True
    h = state.health()
    assert h["attached"] is True
    assert h["attach_mode"] == "credentials"
    assert h["role"] == "mt5_account_worker"


def test_attach_failure_is_reported_not_raised():
    state = aw.WorkerState("acct-1")
    adapter = _FakeAdapter(connect_ok=False)
    assert state.attach(adapter) is False
    assert "MT5_LOCKED" in state.health()["last_error"]
    assert state.health()["attached"] is False


def test_sync_without_an_attachment_refuses():
    state = aw.WorkerState("acct-1")
    result = state.sync()
    assert result["ok"] is False
    assert "no terminal" in result["error"]


def test_sync_counts_and_reports_no_trade():
    state = aw.WorkerState("acct-1")
    state.attach(_FakeAdapter(connect_ok=True))
    result = state.sync(["XAUUSD"])
    assert result["ok"] is True
    assert result["cycles"] == 1
    # The report is counts; it carries no order result and no is_authorisation.
    assert "order" not in json.dumps(result).lower()


def test_sync_swallows_adapter_error_into_the_report(monkeypatch):
    state = aw.WorkerState("acct-1")
    adapter = _FakeAdapter(connect_ok=True)

    def boom(symbols=None):
        raise RuntimeError("terminal went away")

    adapter.run_sync_cycle = boom
    state.attach(adapter)
    result = state.sync()
    assert result["ok"] is False
    assert "terminal went away" in result["error"]
    assert state.health()["last_error"] == "terminal went away"


def test_history_reads_only_records_scoped_to_this_worker(monkeypatch):
    from learning.experience import ExperienceRecord

    class Ledger:
        def __init__(self):
            self.records = [
                ExperienceRecord(
                    record_id="mt5:acct-1:deal-1",
                    decision_id="deal-1",
                    timestamp=aw.time.time(),
                    metadata={"account_id": "acct-1"},
                ),
                ExperienceRecord(
                    record_id="mt5:acct-2:deal-1",
                    decision_id="deal-1",
                    timestamp=aw.time.time(),
                    metadata={"account_id": "acct-2"},
                ),
            ]

        def all(self):
            return self.records

    ledger = Ledger()
    monkeypatch.setattr("learning.experience.ledger", ledger)
    state = aw.WorkerState("acct-1")
    adapter = _FakeAdapter()
    state.attach(adapter)

    result = state.history(10000)

    assert result["ok"] is True
    assert result["count"] == 1
    assert result["records"][0]["metadata"]["account_id"] == "acct-1"
    assert adapter.history_days == [10000]


# -- HTTP handler ---------------------------------------------------------


@pytest.fixture
def live_worker():
    """A real ThreadingHTTPServer on a free port, with a fake adapter."""
    from http.server import ThreadingHTTPServer

    state = aw.WorkerState("acct-1")
    state.attach(_FakeAdapter(connect_ok=True))
    handler = aw.build_handler(state, token="")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    httpd.daemon_threads = True
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield port, state
    httpd.shutdown()
    httpd.server_close()


def _get(url):
    with urllib.request.urlopen(url, timeout=5) as r:
        return r.status, json.loads(r.read().decode())


def test_handler_health_route(live_worker):
    port, _ = live_worker
    status, body = _get(f"http://127.0.0.1:{port}/worker/health")
    assert status == 200
    assert body["role"] == "mt5_account_worker"
    assert body["attached"] is True


def test_handler_sync_route(live_worker):
    port, state = live_worker
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/worker/sync", method="POST",
        data=json.dumps({"symbols": ["XAUUSD"]}).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as r:
        body = json.loads(r.read().decode())
    assert body["ok"] is True
    assert state.cycles == 1


def test_handler_history_route(live_worker):
    port, state = live_worker
    status, body = _get(
        f"http://127.0.0.1:{port}/worker/history?days=365")
    assert status == 200
    assert body["account_id"] == "acct-1"
    assert body["is_authorisation"] is False
    assert state._adapter.history_days == [365]


def test_handler_unknown_route_is_404(live_worker):
    port, _ = live_worker
    try:
        _get(f"http://127.0.0.1:{port}/worker/trade")
    except urllib.error.HTTPError as exc:
        assert exc.code == 404
    else:  # pragma: no cover
        pytest.fail("there must be no trade route on a worker")


def test_handler_requires_the_token_when_set():
    from http.server import ThreadingHTTPServer

    state = aw.WorkerState("acct-1")
    state.attach(_FakeAdapter(connect_ok=True))
    handler = aw.build_handler(state, token="s3cret")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    httpd.daemon_threads = True
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        try:
            _get(f"http://127.0.0.1:{port}/worker/health")
        except urllib.error.HTTPError as exc:
            assert exc.code == 401
        else:  # pragma: no cover
            pytest.fail("a token-protected worker must refuse an anonymous read")
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/worker/health",
            headers={"Authorization": "Bearer s3cret"})
        with urllib.request.urlopen(req, timeout=5) as r:
            assert r.status == 200
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_shutdown_requires_auth_and_stops_the_worker_state():
    from http.server import ThreadingHTTPServer

    state = aw.WorkerState("acct-1")
    state.attach(_FakeAdapter(connect_ok=True))
    shutdown_called = threading.Event()
    handler = aw.build_handler(
        state, token="worker-secret", shutdown=shutdown_called.set)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    httpd.daemon_threads = True
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{port}/worker/shutdown"
    try:
        request = urllib.request.Request(url, data=b"{}", method="POST")
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(request, timeout=5)
        assert exc.value.code == 401
        assert not state._stop.is_set()

        request = urllib.request.Request(
            url,
            data=b"{}",
            method="POST",
            headers={"Authorization": "Bearer worker-secret"},
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            body = json.loads(response.read().decode())
        assert response.status == 202
        assert body["account_id"] == "acct-1"
        assert body["stopping"] is True
        assert state._stop.is_set()
        assert shutdown_called.wait(timeout=2)
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_post_routes_drain_the_body_before_replying():
    """No POST reply may race ahead of the request body (CI #485).

    The 401/503/202/404 paths used to reply without reading the body;
    closing with unread bytes in the socket buffer resets the connection
    on Windows and the client sees ConnectionAbortedError instead of the
    reply. Sending the body in two parts proves the drain: while only
    half the body has arrived, no reply may come back.
    """
    import select
    import socket
    from http.server import ThreadingHTTPServer

    def post_in_two_parts(port, path, headers=()):
        body = b"x" * 8192
        lines = [
            f"POST {path} HTTP/1.0",
            "Host: 127.0.0.1",
            f"Content-Length: {len(body)}",
            *headers,
            "",
            "",
        ]
        with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
            sock.sendall("\r\n".join(lines).encode() + body[:4096])
            ready, _, _ = select.select([sock], [], [], 0.5)
            assert not ready, "handler replied before draining the body"
            sock.sendall(body[4096:])
            response = b""
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                response += chunk
        return int(response.split()[1])

    auth = ("Authorization: Bearer <redacted>",)

    # Shutdown unavailable (no callback): 503 after the drain.
    state = aw.WorkerState("acct-1")
    state.attach(_FakeAdapter(connect_ok=True))
    httpd = ThreadingHTTPServer(
        ("127.0.0.1", 0), aw.build_handler(state, token="<redacted>"))
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        port = httpd.server_address[1]
        assert post_in_two_parts(port, "/worker/shutdown", auth) == 503
        assert not state._stop.is_set()
    finally:
        httpd.shutdown()
        httpd.server_close()

    # Unauthorized 401, unknown route 404, shutdown 202.
    state = aw.WorkerState("acct-1")
    state.attach(_FakeAdapter(connect_ok=True))
    shutdown_called = threading.Event()
    httpd = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        aw.build_handler(state, token="<redacted>",
                         shutdown=shutdown_called.set))
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        port = httpd.server_address[1]
        assert post_in_two_parts(port, "/worker/shutdown") == 401
        assert not state._stop.is_set()
        assert post_in_two_parts(port, "/worker/nope", auth) == 404
        assert post_in_two_parts(port, "/worker/shutdown", auth) == 202
        assert state._stop.is_set()
        assert shutdown_called.wait(timeout=2)
    finally:
        httpd.shutdown()
        httpd.server_close()


# -- main -----------------------------------------------------------------


def test_main_requires_a_port(capsys):
    assert aw.main(["--account-id", "acct-1"]) == 2
    assert "--port is required" in capsys.readouterr().err


def test_main_rejects_an_unknown_account(monkeypatch, capsys):
    for k in ("MT5_LOGIN", "MT5_PASSWORD", "MT5_SERVER"):
        monkeypatch.delenv(k, raising=False)

    class _Registry:
        def by_id(self, account_id):
            return None

    monkeypatch.setattr("accounts.registry.AccountRegistry", _Registry)
    rc = aw.main(["--port", "8123", "--account-id", "ghost"])
    assert rc == 2
    assert "no account" in capsys.readouterr().err


def test_main_records_exit_on_unknown_account(monkeypatch, capsys):
    """The final cause survives to the sidecar even when attach never happens."""
    for k in ("MT5_LOGIN", "MT5_PASSWORD", "MT5_SERVER"):
        monkeypatch.delenv(k, raising=False)

    class _Registry:
        def by_id(self, account_id):
            return None

    recorded = []
    monkeypatch.setattr("accounts.registry.AccountRegistry", _Registry)
    monkeypatch.setattr(aw.worker_lifecycle, "record",
                        lambda account_id, event, **fields: recorded.append(
                            (account_id, event, fields)))
    assert aw.main(["--port", "8123", "--account-id", "ghost"]) == 2
    capsys.readouterr()
    assert any(event == "exit" and fields.get("return_code") == 2
               and "SystemExit" in fields.get("cause", "")
               for _, event, fields in recorded)



def test_sync_reports_identity_quarantine_as_failure():
    """A quarantined cycle ingested nothing (foreign terminal session):
    the worker reports not-ok + health last_error, never a clean sync."""
    state = aw.WorkerState("acct-1")
    adapter = _FakeAdapter(connect_ok=True)
    adapter.run_sync_cycle = lambda symbols=None: {
        "identity_gate": "quarantined_mismatch",
        "last_error": "MT5_IDENTITY_QUARANTINE: run_sync_cycle refused",
    }
    state.attach(adapter)
    result = state.sync()
    assert result["ok"] is False
    assert "MT5_IDENTITY_QUARANTINE" in result["error"]
    assert "MT5_IDENTITY_QUARANTINE" in state.health()["last_error"]
