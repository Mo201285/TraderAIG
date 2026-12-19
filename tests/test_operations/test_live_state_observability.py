"""Step 15: durable push/poll observability logs (JSONL in logs/).

In-process only: no live DB, no network, no tokens. The log helpers
write to a tmp dir; the wiring tests monkeypatch the path resolver
and the poller, and the bridge token lives only in the env -- it must
never appear in any log line.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.live_state import (  # noqa: E402
    LiveStateError,
    process_pending_grant_requests,
    record_poll_outcome,
    record_push_outcome,
)
from scripts import live_state_sync  # noqa: E402

NOW = 1_800_000_000.0
TOKEN = "bridge-token-SECRET-sentinel"


def _read_lines(path):
    return [json.loads(line) for line in Path(path).read_text(
        encoding="utf-8").splitlines() if line.strip()]


def _env(monkeypatch):
    monkeypatch.setenv("TRADERAIG_LIVE_STATE_CLOUD_URL",
                       "https://example.invalid")
    monkeypatch.setenv("TRADERAIG_LIVE_STATE_TOKEN", TOKEN)


# -- push helper -----------------------------------------------------------

def test_push_log_success_line_carries_login_and_received_at(tmp_path):
    log = tmp_path / "push.jsonl"
    record = record_push_outcome(
        account_id="acct-1", login="1556265", outcome="ok",
        received_at=1796171405.0, log_path=log, now=NOW)
    lines = _read_lines(log)
    assert len(lines) == 1
    assert lines[0] == record
    assert record["timestamp"].endswith("Z")
    assert record["login"] == "1556265"
    assert record["received_at"] == 1796171405.0
    assert record["error"] == ""
    assert TOKEN not in log.read_text(encoding="utf-8")


def test_push_log_failure_line_carries_the_error(tmp_path):
    log = tmp_path / "push.jsonl"
    record = record_push_outcome(
        account_id="acct-1", outcome="failed",
        error="snapshot failed: unknown account", log_path=log, now=NOW)
    assert _read_lines(log) == [record]
    assert record["login"] == ""
    assert record["outcome"] == "failed"
    assert record["error"] == "snapshot failed: unknown account"
    assert record["received_at"] is None


def test_push_log_appends_one_line_per_account(tmp_path):
    log = tmp_path / "push.jsonl"
    record_push_outcome(account_id="acct-1", login="1556265",
                        outcome="ok", received_at=1.0,
                        log_path=log, now=NOW)
    record_push_outcome(account_id="acct-2", login="1848210",
                        outcome="ok", received_at=2.0,
                        log_path=log, now=NOW + 300)
    lines = _read_lines(log)
    assert [line["account_id"] for line in lines] == ["acct-1", "acct-2"]
    assert [line["login"] for line in lines] == ["1556265", "1848210"]
    assert lines[0]["received_at"] == 1.0
    assert lines[1]["received_at"] == 2.0


def test_push_log_record_has_no_unexpected_fields(tmp_path):
    log = tmp_path / "push.jsonl"
    record = record_push_outcome(
        account_id="acct-1", login="1556265", outcome="ok",
        received_at=1.0, log_path=log, now=NOW)
    assert set(record) == {"timestamp", "account_id", "login", "outcome",
                           "received_at", "error"}


def test_push_log_never_raises_on_an_unwritable_path(tmp_path):
    # Observability must not break the bridge: a read-only logs dir
    # drops the line silently.
    blocked = tmp_path / "blocked.jsonl"
    blocked.mkdir()
    record = record_push_outcome(
        account_id="acct-1", outcome="ok", log_path=blocked, now=NOW)
    assert record["outcome"] == "ok"


# -- poll helper -----------------------------------------------------------

def test_poll_log_line_carries_request_id_and_reason(tmp_path):
    log = tmp_path / "poll.jsonl"
    record = record_poll_outcome(
        request_id="lgr-9", login="7770001", kind="grant",
        outcome="refused", reason="unknown venue identity",
        reported=True, log_path=log, now=NOW)
    lines = _read_lines(log)
    assert len(lines) == 1
    assert lines[0] == record
    assert record["timestamp"].endswith("Z")
    assert record["resolved_at"] == record["timestamp"]
    assert record["reason"] == "unknown venue identity"
    assert TOKEN not in log.read_text(encoding="utf-8")


def test_poll_log_record_has_no_unexpected_fields(tmp_path):
    log = tmp_path / "poll.jsonl"
    record = record_poll_outcome(
        request_id="lgr-9", login="7770001", kind="grant",
        outcome="refused", reason="unknown venue identity",
        log_path=log, now=NOW)
    assert set(record) == {"timestamp", "request_id", "login", "kind",
                           "outcome", "reason", "reported", "resolved_at"}


# -- poller outcome carries the login --------------------------------------

class _FakePollClient:
    def __init__(self, pending):
        self._pending = pending
        self.resolved = []

    def fetch_pending_requests(self):
        return list(self._pending)

    def resolve_request(self, request_id, status, reason=""):
        self.resolved.append({"request_id": request_id, "status": status,
                              "reason": reason})
        return {"request_id": request_id, "status": status}


class _FakeDeviceAccounts:
    def __init__(self, accounts):
        self._by_identity = {
            (str(a["venue_login"]), str(a["venue_server"])): a
            for a in accounts}

    def get_by_identity(self, venue, login, server):
        if str(venue or "").lower() != "mt5":
            return None
        account = self._by_identity.get((str(login), str(server)))
        return dict(account) if account else None


def test_poller_outcome_carries_the_venue_login():
    client = _FakePollClient([{
        "request_id": "lgr-5", "account_id": "acct-9",
        "owner_user_id": "owner-1", "kind": "grant",
        "venue_login": "7770001",
        "venue_server": "FTTrading-Server"}])
    outcomes = process_pending_grant_requests(
        client, accounts=_FakeDeviceAccounts([]))
    assert outcomes[0]["login"] == "7770001"
    assert outcomes[0]["status"] == "refused"
    assert outcomes[0]["reason"] == "unknown venue identity"


# -- script wiring -----------------------------------------------------------

class _PushClient:
    def __init__(self, *args, fail_ids=()):
        self._fail_ids = set(fail_ids)

    def push_snapshot(self, snapshot):
        if snapshot.get("account_id") in self._fail_ids:
            raise LiveStateError("cloud unreachable")
        return {"received_at": 1796171405.0}


def _route_log_path(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "operations.live_state.live_state_log_path",
        lambda name: tmp_path / name)


def test_push_command_logs_one_line_per_account(monkeypatch, tmp_path):
    _env(monkeypatch)
    _route_log_path(monkeypatch, tmp_path)
    monkeypatch.setattr(live_state_sync, "LiveStateClient", _PushClient)
    monkeypatch.setattr(
        live_state_sync, "build_snapshot",
        lambda account_id: {"account_id": account_id,
                            "venue_login": "1556265"})
    monkeypatch.setattr(
        "governance.identity.identity.rehydrate", lambda: 1)

    assert live_state_sync.main(
        ["push", "--account-id", "acct-1"]) == 0
    lines = _read_lines(tmp_path / "live_state_push.jsonl")
    assert len(lines) == 1
    assert lines[0]["account_id"] == "acct-1"
    assert lines[0]["login"] == "1556265"
    assert lines[0]["outcome"] == "ok"
    assert lines[0]["received_at"] == 1796171405.0
    assert TOKEN not in (tmp_path / "live_state_push.jsonl").read_text(
        encoding="utf-8")


def test_push_all_logs_success_and_failure_lines(monkeypatch, tmp_path):
    _env(monkeypatch)
    _route_log_path(monkeypatch, tmp_path)
    monkeypatch.setattr(live_state_sync, "LiveStateClient",
                        lambda *args: _PushClient(fail_ids={"acct-2"}))
    monkeypatch.setattr(
        live_state_sync, "build_snapshot",
        lambda account_id: {"account_id": account_id,
                            "venue_login": "1556265"})
    monkeypatch.setattr(
        "governance.identity.identity.rehydrate", lambda: 1)
    monkeypatch.setattr(
        live_state_sync, "_all_push_account_ids",
        lambda: ["acct-1", "acct-2"])

    assert live_state_sync.main(["push", "--all-managed"]) == 1
    lines = _read_lines(tmp_path / "live_state_push.jsonl")
    assert [line["account_id"] for line in lines] == ["acct-1", "acct-2"]
    assert lines[0]["outcome"] == "ok"
    assert lines[1]["outcome"] == "failed"
    assert lines[1]["error"] == "cloud unreachable"


def test_poll_command_logs_one_line_per_resolved_request(
        monkeypatch, tmp_path):
    _env(monkeypatch)
    _route_log_path(monkeypatch, tmp_path)
    canned = [
        {"request_id": "lgr-1", "account_id": "acct-1",
         "device_account_id": "acct-1", "login": "1556265",
         "kind": "grant", "status": "granted",
         "reason": "granted for demo environment", "reported": True},
        {"request_id": "lgr-2", "account_id": "acct-2",
         "device_account_id": "", "login": "7770001",
         "kind": "grant", "status": "refused",
         "reason": "unknown venue identity", "reported": True},
    ]
    monkeypatch.setattr(
        live_state_sync, "process_pending_grant_requests",
        lambda client: list(canned))
    # Step 5: the link-sync queue rides the same poll cycle.
    monkeypatch.setattr(
        live_state_sync, "_cmd_poll_link_sync", lambda args: 0)
    monkeypatch.setattr(
        live_state_sync, "_cmd_poll_bybit_testnet", lambda args: 0)
    monkeypatch.setattr(
        live_state_sync, "_cmd_poll_bybit_live", lambda args: 0)
    monkeypatch.setattr(live_state_sync, "LiveStateClient",
                        lambda *args: object())

    assert live_state_sync.main(["poll-grants"]) == 0
    lines = _read_lines(tmp_path / "live_state_poll.jsonl")
    assert len(lines) == 2
    assert [line["request_id"] for line in lines] == ["lgr-1", "lgr-2"]
    assert [line["outcome"] for line in lines] == ["granted", "refused"]
    assert lines[1]["reason"] == "unknown venue identity"
    assert lines[1]["login"] == "7770001"
    assert TOKEN not in (tmp_path / "live_state_poll.jsonl").read_text(
        encoding="utf-8")


def test_poll_command_logs_nothing_when_nothing_is_pending(
        monkeypatch, tmp_path):
    _env(monkeypatch)
    _route_log_path(monkeypatch, tmp_path)
    monkeypatch.setattr(
        live_state_sync, "process_pending_grant_requests",
        lambda client: [])
    monkeypatch.setattr(
        live_state_sync, "_cmd_poll_link_sync", lambda args: 0)
    monkeypatch.setattr(
        live_state_sync, "_cmd_poll_bybit_testnet", lambda args: 0)
    monkeypatch.setattr(
        live_state_sync, "_cmd_poll_bybit_live", lambda args: 0)
    monkeypatch.setattr(live_state_sync, "LiveStateClient",
                        lambda *args: object())

    assert live_state_sync.main(["poll-grants"]) == 0
    assert not (tmp_path / "live_state_poll.jsonl").exists()
