"""Step 6 tests: venue-bar sourcing, the default-off switch, fail-closed
reads, no-mixing, and the M15 revalidation evidence.

No real terminal, no real cloud, no live DB: feeds are fakes, the lab
reads a temp CSV, and the revalidation script is exercised through its
pure helpers (the live fetch/evaluate/merge run happens on the device
and its verdict JSON is the evidence artefact).
"""
import csv
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import core.contracts as contracts
from core.market_plane import MarketPlane
from core.state import CanonicalState, state
from scripts import account_worker as aw
from scripts import revalidate_venue_btcusd as rv
from scripts.strategy_lab_run import load_candles
from scripts.strategy_lab_run import main as lab_main


@pytest.fixture(autouse=True)
def _reset_canonical_state():
    """Hermetic tests: never bleed canonical positions/orders into other
    files via the module-global singleton `state`."""
    state.__dict__.clear()
    state.__dict__.update(CanonicalState().__dict__)
    yield
    state.__dict__.clear()
    state.__dict__.update(CanonicalState().__dict__)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _bars(symbol="BTCUSD", timeframe="M15", n=10, close=45000.0,
          base=None, step=900):
    """n bars ending at `base` (default: the current M15 bar start, so the
    window is current and fresh)."""
    if base is None:
        now = time.time()
        base = int(now // step) * step
    return [contracts.Candle(
        symbol=symbol, timeframe=timeframe,
        time=base - (n - 1 - i) * step,
        open=close + i, high=close + i + 1, low=close + i - 1,
        close=close + i, volume=0.0, tick_volume=10.0)
        for i in range(n)]


class _FakeFetcher:
    """A callable feed: (symbol, timeframe, count) -> bars (or raise)."""

    def __init__(self, bars=None, error=None):
        self._bars = list(bars or [])
        self._error = error
        self.calls = []

    def __call__(self, symbol, timeframe, count):
        self.calls.append((symbol, timeframe, count))
        if self._error is not None:
            raise self._error
        return list(self._bars)


class _FakePos:
    position_id = "mt5-pos-77"
    entry_price = 4350.21
    volume = 0.01
    symbol = "XAUUSD"

    def as_dict(self):
        return {"position_id": self.position_id,
                "entry_price": self.entry_price,
                "volume": self.volume, "symbol": self.symbol}


class _FakeAdapter:
    """Minimal adapter for LiveEngine construction (mirrors the engine
    tests' fake, plus disconnect for stop())."""

    def __init__(self, result=None):
        self.result = result
        self.connected = False
        self._last_error = ""
        self.synced = 0
        self.positions = []
        self.history_days = []
        self.fetch_candles = MagicMock()

    @property
    def available(self):
        return True

    def status(self):
        return {"last_error": self._last_error, "positions": self.positions,
                "session_login": "123"}

    def connect(self):
        self.connected = True
        return True

    def disconnect(self):
        self.connected = False
        return True

    def _lazy_connect_if_possible(self):
        self.connected = True
        return True

    def sync_positions(self):
        self.synced += 1
        if self.result is not None:
            self.positions = [_FakePos()]
        return self.positions

    def sync_account(self):
        from core.state import AccountState
        account = AccountState(login=123, balance=10000.0, equity=10000.0)
        state.set_account(account)
        return account

    def sync_market(self, symbol):
        pass

    def sync_history(self, days=None):
        self.history_days.append(days)

    def place_position(self, candidate, decision_kind, **kwargs):
        return self.result


def _make_engine(plane, signal_source="cloud", **kwargs):
    from operations.live_engine import LiveEngine
    kwargs.setdefault("symbols", ["BTCUSD"])
    return LiveEngine(adapter=_FakeAdapter(_FakePos()), plane=plane,
                      signal_source=signal_source, **kwargs)


# ---------------------------------------------------------------------------
# Plane: the source preference
# ---------------------------------------------------------------------------

def test_preference_pins_pull_to_mt5_only():
    """A pinned window pulls from the pinned feed only; the cloud feed is
    never even called."""
    mt5 = _FakeFetcher(bars=_bars(close=46000.0))
    cloud = _FakeFetcher(bars=_bars(close=44000.0))
    plane = MarketPlane(min_pull_interval=0.0)
    plane.register_feed("mt5", mt5)
    plane.register_feed("cloud", cloud)
    plane.set_source_preference("BTCUSD", "M15", "mt5")

    read = plane.read("BTCUSD", "M15", 10)

    assert [c.close for c in read.candles] == [46000.0 + i for i in range(10)]
    assert read.source == "mt5"
    assert cloud.calls == []
    assert len(mt5.calls) == 1


def test_preference_fails_closed_when_pinned_feed_not_registered():
    """The pinned feed is absent: the read is empty and the cloud feed is
    never consulted (no silent fallback)."""
    cloud = _FakeFetcher(bars=_bars(close=44000.0))
    plane = MarketPlane(min_pull_interval=0.0)
    plane.register_feed("cloud", cloud)
    plane.set_source_preference("BTCUSD", "M15", "mt5")

    read = plane.read("BTCUSD", "M15", 10)

    assert read.candles == []
    assert cloud.calls == []
    win = plane.window("BTCUSD", "M15")
    assert win is not None
    assert any("pinned feed mt5 is not registered" in e
               for e in win.errors)


def test_preference_fails_closed_when_pinned_feed_raises():
    """The pinned feed dies: the read is empty, the failure is recorded on
    the window, and the cloud feed is never tried."""
    mt5 = _FakeFetcher(error=RuntimeError("terminal down"))
    cloud = _FakeFetcher(bars=_bars(close=44000.0))
    plane = MarketPlane(min_pull_interval=0.0)
    plane.register_feed("mt5", mt5)
    plane.register_feed("cloud", cloud)
    plane.set_source_preference("BTCUSD", "M15", "mt5")

    read = plane.read("BTCUSD", "M15", 10)

    assert read.candles == []
    assert cloud.calls == []
    assert len(mt5.calls) == 1
    win = plane.window("BTCUSD", "M15")
    assert any("mt5" in e for e in win.errors)


def test_preference_shadows_other_source_publish():
    """Under a venue pin, a cloud publish is shadowed (window untouched)
    and a venue publish replaces the window."""
    plane = MarketPlane(min_pull_interval=0.0)
    plane.publish_candles("BTCUSD", "M15", _bars(close=44000.0),
                          source="cloud")
    plane.set_source_preference("BTCUSD", "M15", "mt5")

    assert plane.publish_candles("BTCUSD", "M15", _bars(close=44100.0),
                                 source="cloud") is None
    win = plane.window("BTCUSD", "M15")
    assert win.source == "cloud"
    assert win.bars[-1].close == 44000.0 + 9
    assert len(win.shadowed) == 1
    assert "pinned to source mt5" in win.shadowed[0]["why"]

    assert plane.publish_candles("BTCUSD", "M15", _bars(close=46000.0),
                                 source="mt5") is not None
    win = plane.window("BTCUSD", "M15")
    assert win.source == "mt5"
    assert win.bars[-1].close == 46000.0 + 9


def test_preference_repulls_window_owned_by_cloud():
    """A current, fresh cloud-owned window is NOT re-pulled on its own --
    but the pin forces a re-pull from the venue feed."""
    mt5 = _FakeFetcher(bars=_bars(close=46000.0))
    cloud = _FakeFetcher(bars=_bars(close=44000.0))
    plane = MarketPlane(min_pull_interval=0.0)
    plane.register_feed("mt5", mt5)
    plane.register_feed("cloud", cloud)
    plane.publish_candles("BTCUSD", "M15", _bars(close=44000.0),
                          source="cloud")

    read = plane.read("BTCUSD", "M15", 10)
    assert read.source == "cloud"
    assert mt5.calls == [] and cloud.calls == []

    plane.set_source_preference("BTCUSD", "M15", "mt5")
    read = plane.read("BTCUSD", "M15", 10)
    assert read.source == "mt5"
    assert [c.close for c in read.candles] == [46000.0 + i for i in range(10)]
    assert len(mt5.calls) == 1
    assert cloud.calls == []


def test_clear_preference_restores_cloud_pull():
    """Clearing the pin before any pull leaves the cloud-owned window
    pulling from the cloud again."""
    mt5 = _FakeFetcher(bars=_bars(close=46000.0))
    cloud = _FakeFetcher(bars=_bars(close=44000.0))
    plane = MarketPlane(min_pull_interval=0.0)
    plane.register_feed("mt5", mt5)
    plane.register_feed("cloud", cloud)
    # Stale bars (fixed old base) so the window needs a pull.
    plane.publish_candles("BTCUSD", "M15",
                          _bars(close=44000.0, base=1_700_000_000.0),
                          source="cloud")
    plane.set_source_preference("BTCUSD", "M15", "mt5")
    assert plane.clear_source_preference("BTCUSD", "M15") is True

    read = plane.read("BTCUSD", "M15", 10)
    assert read.source == "cloud"
    assert len(cloud.calls) == 1
    assert mt5.calls == []


def test_append_bars_from_other_source_shadowed_under_pin():
    """Streaming appends from a non-pinned source are refused; the pinned
    source's appends still land."""
    plane = MarketPlane(min_pull_interval=0.0)
    plane.publish_candles("BTCUSD", "M15", _bars(close=46000.0),
                          source="mt5")
    plane.set_source_preference("BTCUSD", "M15", "mt5")
    last = plane.window("BTCUSD", "M15").bars[-1].time

    assert plane.append_bars("BTCUSD", "M15",
                             _bars(close=44000.0, n=1, base=last + 900),
                             source="cloud") == 0
    assert plane.window("BTCUSD", "M15").bars[-1].close == 46000.0 + 9
    assert plane.append_bars("BTCUSD", "M15",
                             _bars(close=46100.0, n=1, base=last + 900),
                             source="mt5") == 1
    assert plane.window("BTCUSD", "M15").bars[-1].close == 46100.0


def test_preference_is_scoped():
    """A pin on one account's partition does not touch the shared plane."""
    mt5 = _FakeFetcher(bars=_bars(close=46000.0))
    cloud = _FakeFetcher(bars=_bars(close=44000.0))
    plane = MarketPlane(min_pull_interval=0.0)
    plane.register_feed("cloud", cloud)
    plane.register_feed("mt5", mt5, account_scope="acct-1")
    plane.register_feed("cloud", cloud, account_scope="acct-1")
    plane.scope("acct-1").set_source_preference("BTCUSD", "M15", "mt5")

    shared = plane.read("BTCUSD", "M15", 10)
    assert shared.source == "cloud"
    scoped = plane.scope("acct-1").read("BTCUSD", "M15", 10)
    assert scoped.source == "mt5"
    assert [c.close for c in scoped.candles] == [46000.0 + i for i in range(10)]


def test_snapshot_lists_preferences():
    plane = MarketPlane(min_pull_interval=0.0)
    plane.set_source_preference("BTCUSD", "M15", "mt5")
    assert plane.snapshot()["source_preferences"] == {"BTCUSD/M15": "mt5"}
    assert plane.scope("acct-1").snapshot()["source_preferences"] == {}


def test_refresh_with_wrong_source_refused_under_pin():
    mt5 = _FakeFetcher(bars=_bars(close=46000.0))
    cloud = _FakeFetcher(bars=_bars(close=44000.0))
    plane = MarketPlane(min_pull_interval=0.0)
    plane.register_feed("mt5", mt5)
    plane.register_feed("cloud", cloud)
    plane.set_source_preference("BTCUSD", "M15", "mt5")

    assert plane.refresh("BTCUSD", "M15", 10, source="cloud") is None
    assert cloud.calls == []
    assert plane.refresh("BTCUSD", "M15", 10, source="mt5") is not None
    assert plane.window("BTCUSD", "M15").source == "mt5"


def test_reset_drops_pin():
    plane = MarketPlane(min_pull_interval=0.0)
    plane.set_source_preference("BTCUSD", "M15", "mt5")
    plane.reset("BTCUSD", "M15")
    assert plane.source_preference("BTCUSD", "M15") is None
    plane.set_source_preference("BTCUSD", "M15", "mt5")
    plane.reset()
    assert plane.source_preference("BTCUSD", "M15") is None


# ---------------------------------------------------------------------------
# Engine: the default-off switch
# ---------------------------------------------------------------------------

def test_engine_default_is_cloud_and_sets_no_preference():
    """The default engine is cloud: no pin, no behaviour change."""
    plane = MarketPlane(min_pull_interval=0.0)
    engine = _make_engine(plane)
    assert engine.signal_source == "cloud"
    assert plane.source_preferences() == {}
    assert engine.status()["signal_source"] == "cloud"
    assert engine.status()["signal_source_preferences"] == {}
    # No window yet: the actual owner is honestly None, not "cloud".
    assert engine.status()["window_sources"] == {"BTCUSD/M15": None}


def test_engine_venue_pins_m15_and_h1():
    """A venue engine pins its signal window and its higher timeframe."""
    plane = MarketPlane(min_pull_interval=0.0)
    engine = _make_engine(plane, signal_source="venue", htf_timeframe="H1")
    assert engine.signal_source == "venue"
    assert plane.source_preference("BTCUSD", "M15") == "mt5"
    assert plane.source_preference("BTCUSD", "H1") == "mt5"
    status = engine.status()
    assert status["signal_source"] == "venue"
    assert status["signal_source_preferences"] == {
        "BTCUSD/M15": "mt5", "BTCUSD/H1": "mt5"}
    assert status["window_sources"] == {
        "BTCUSD/M15": None, "BTCUSD/H1": None}


def test_engine_status_exposes_actual_window_source_after_fallback():
    """2026-12-12 regression: a configured-cloud engine whose window
    fell back to venue bars after a transient cloud failure must say
    so in status -- signal_source (configured) stays "cloud" while
    window_sources (actual) reads "mt5" -- and must return to cloud
    once the cloud feed recovers, without a restart."""
    plane = MarketPlane(min_pull_interval=0.0, fallback_retry_interval=0.0)
    engine = _make_engine(plane)
    # The constructor registers the real feeds; replace them with fakes
    # before any read so no network/terminal is involved.
    cloud = _FakeFetcher(error=RuntimeError("HTTP 504"))
    plane.register_feed("cloud", cloud)
    plane.register_feed("twelvedata",
                        _FakeFetcher(error=RuntimeError("no key")))
    plane.register_feed("mt5", _FakeFetcher(bars=_bars(close=46000.0)))
    plane.register_feed("cex",
                        _FakeFetcher(error=RuntimeError("crypto only")))

    plane.read("BTCUSD", "M15", 10)
    status = engine.status()
    assert status["signal_source"] == "cloud"
    assert status["window_sources"] == {"BTCUSD/M15": "mt5"}
    assert plane.window("BTCUSD", "M15").fallback_from == "cloud"

    # Cloud recovers: two consecutive successful probes return the
    # window, and status tracks the actual owner back to cloud.
    cloud._error = None
    cloud._bars = _bars(close=44000.0)
    plane.read("BTCUSD", "M15", 10)
    assert engine.status()["window_sources"] == {"BTCUSD/M15": "mt5"}
    plane.read("BTCUSD", "M15", 10)
    status = engine.status()
    assert status["signal_source"] == "cloud"
    assert status["window_sources"] == {"BTCUSD/M15": "cloud"}


def test_engine_venue_invalid_signal_source_raises():
    plane = MarketPlane(min_pull_interval=0.0)
    with pytest.raises(ValueError, match="signal_source"):
        _make_engine(plane, signal_source="twelvedata")


def test_engine_stop_clears_preferences(tmp_path, monkeypatch):
    """A stopped venue engine releases its pins."""
    plane = MarketPlane(min_pull_interval=0.0)
    engine = _make_engine(plane, signal_source="venue")
    assert plane.source_preferences()
    monkeypatch.setattr(engine, "_stop_record_path",
                        lambda: tmp_path / "stop.json")
    engine.stop()
    assert plane.source_preferences() == {}


# ---------------------------------------------------------------------------
# Factory: the switch travels to the worker build
# ---------------------------------------------------------------------------

def test_clean_signal_source():
    import operations.engine_factory as ef
    assert ef._clean_signal_source(None) == "cloud"
    assert ef._clean_signal_source("") == "cloud"
    assert ef._clean_signal_source("venue") == "venue"
    assert ef._clean_signal_source(" VENUE ") == "venue"
    with pytest.raises(ValueError, match="signal_source"):
        ef._clean_signal_source("twelvedata")


def test_build_engine_for_worker_passes_signal_source(monkeypatch):
    import operations.engine_factory as ef

    seen = {}

    class _StubEngine:
        def __init__(self, **kwargs):
            seen.update(kwargs)
            self.account_id = ""

    monkeypatch.setattr(ef, "LiveEngine", _StubEngine)
    from execution.mt5_adapter import MT5Adapter
    adapter = MT5Adapter.__new__(MT5Adapter)
    # login/server are read-only properties over the _*_override attrs.
    adapter._login_override = 1556265
    adapter._server_override = "FTTrading-Server"
    engine = ef.build_engine_for_worker(
        "1556265", adapter=adapter, login=1556265,
        server="FTTrading-Server", symbols=["BTCUSD"],
        signal_source="venue")
    assert engine is not None
    assert seen.get("signal_source") == "venue"


def test_build_engine_for_worker_rejects_bad_signal_source():
    import operations.engine_factory as ef
    with pytest.raises(ValueError, match="signal_source"):
        ef.build_engine_for_worker(
            "1556265", adapter=None, login=1556265,
            server="FTTrading-Server", symbols=["BTCUSD"],
            signal_source="nope")


def test_is_worker_engine_checks_signal_source():
    import operations.engine_factory as ef
    eng = SimpleNamespace(_stop_record_name="1556265",
                          _disconnect_on_stop=False,
                          _configured_symbols=["BTCUSD"],
                          _signal_source="venue")
    assert ef._is_worker_engine(eng, "1556265", ["BTCUSD"], "venue") is True
    assert ef._is_worker_engine(eng, "1556265", ["BTCUSD"], "cloud") is False


# ---------------------------------------------------------------------------
# Lab: the timeframe reaches the csv leg
# ---------------------------------------------------------------------------

def _write_csv(tmp_path, rows=5):
    path = tmp_path / "btcusd.csv"
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["timestamp", "open", "high", "low", "close",
                    "volume", "tick_volume"])
        base = 1_700_000_000.0
        for i in range(rows):
            w.writerow([base + i * 900, 45000 + i, 45001 + i, 44999 + i,
                        45000.5 + i, 0, 10])
    return path


def test_load_candles_csv_carries_timeframe(tmp_path):
    path = _write_csv(tmp_path)
    m15 = load_candles("csv", "BTCUSD", 5, csv_path=path, timeframe="M15")
    assert len(m15) == 5
    assert all(c.timeframe == "M15" for c in m15)
    assert m15[0].close == 45000.5
    m1 = load_candles("csv", "BTCUSD", 5, csv_path=path)
    assert all(c.timeframe == "M1" for c in m1)


def test_lab_cli_rejects_unknown_timeframe(tmp_path):
    path = _write_csv(tmp_path)
    with pytest.raises(SystemExit) as exc:
        lab_main(["--source", "csv", "--csv-path", str(path),
                  "--assets", "btcusd", "--timeframe", "W9",
                  "--output-dir", str(tmp_path / "out")])
    assert exc.value.code == 2


# ---------------------------------------------------------------------------
# Worker: the entry carries the switch
# ---------------------------------------------------------------------------

def test_signal_source_from_entry():
    assert aw.signal_source_from_entry({}) == "cloud"
    assert aw.signal_source_from_entry(None) == "cloud"
    assert aw.signal_source_from_entry({"signal_source": "venue"}) == "venue"
    assert aw.signal_source_from_entry({"signal_source": " VENUE "}) == "venue"
    assert aw.signal_source_from_entry({"signal_source": ""}) == "cloud"
    with pytest.raises(ValueError, match="signal_source"):
        aw.signal_source_from_entry({"signal_source": "twelvedata"})


# ---------------------------------------------------------------------------
# Revalidation script: pure helpers
# ---------------------------------------------------------------------------

def test_revalidate_lab_command_has_guard_and_m15():
    cmd = rv.lab_command("py", "lab.py", "venue.csv", "out")
    assert "--generation-guard" in cmd
    assert cmd[cmd.index("--timeframe") + 1] == "M15"
    assert cmd[cmd.index("--assets") + 1] == "btcusd"
    assert cmd[cmd.index("--source") + 1] == "csv"


def test_align_legs_detects_utc_offset():
    base = 1_700_000_000.0
    cloud = [{"time": base + i * 900, "close": 45000.0 + i}
             for i in range(10)]
    venue = [{"time": base + 7200 + i * 900, "close": 46000.0 + i}
             for i in range(10)]
    offset, pairs = rv.align_legs(venue, cloud)
    assert offset == 7200
    assert len(pairs) == 10
    assert pairs[0][0]["close"] == 46000.0
    assert pairs[0][1]["close"] == 45000.0


def test_divergence_stats_known_values():
    pairs = [({"close": 46000.0}, {"close": 45000.0}),
             ({"close": 47000.0}, {"close": 45000.0})]
    stats = rv.divergence_stats(pairs)
    assert stats["pairs"] == 2
    assert stats["mean_usd"] == 1500.0
    assert stats["mean_pct"] == round((1000 / 45000 + 2000 / 45000) / 2, 6)
    assert stats["max_abs_usd"] == 2000.0
