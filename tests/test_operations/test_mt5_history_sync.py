from operations.mt5_history_sync import MT5HistorySync, enabled_by_env


class FakeHistoryAdapter:
    connected = False

    def __init__(self):
        self.calls = []
        self._last_error = None

    def connect(self):
        self.calls.append(("connect",))
        self.connected = True
        return True

    def sync_history(self, days):
        self.calls.append(("sync_history", days))
        return [{"record_id": "mt5:1"}]

    def run_sync_cycle(self):
        raise AssertionError("history sync must not run a full sync cycle")

    def place_order(self, *_args, **_kwargs):
        raise AssertionError("history sync must never place orders")


def test_history_sync_uses_full_range_then_recent_window(monkeypatch):
    adapter = FakeHistoryAdapter()
    sync = MT5HistorySync(adapter, interval_seconds=60, initial_days=36500)
    monkeypatch.setattr(sync, "_ledger_summary", lambda: (1, "latest"))

    sync._sync_once(initial=True)
    sync._sync_once(initial=False)

    assert adapter.calls == [
        ("connect",),
        ("sync_history", 36500),
        ("sync_history", 7),
    ]
    assert sync.status()["state"] == "success"
    assert sync.status()["last_cycle_records"] == 1
    assert sync.status()["total_history_records"] == 1
    assert sync.status()["latest_record_at"] == "latest"
    assert sync.status()["read_only"] is True


def test_history_sync_reports_failed_reads(monkeypatch):
    adapter = FakeHistoryAdapter()

    def fail_history(days):
        raise OSError("history unavailable")

    adapter.sync_history = fail_history
    sync = MT5HistorySync(adapter)
    monkeypatch.setattr(sync, "_ledger_summary", lambda: (0, None))

    sync._sync_once(initial=True)

    assert sync.status()["state"] == "error"
    assert sync.status()["last_error"] == "OSError"
    assert sync.status()["last_success_at"] is None


def test_history_sync_enabled_setting_is_explicit(monkeypatch):
    monkeypatch.setenv("TRADERAIG_MT5_HISTORY_SYNC_ENABLED", "true")
    assert enabled_by_env() is True

    monkeypatch.setenv("TRADERAIG_MT5_HISTORY_SYNC_ENABLED", "0")
    assert enabled_by_env() is False

    monkeypatch.setenv("TRADERAIG_MT5_HISTORY_SYNC_ENABLED", "sometimes")
    try:
        enabled_by_env()
    except ValueError as exc:
        assert "must be a boolean" in str(exc)
    else:
        raise AssertionError("invalid opt-in value must be rejected")
