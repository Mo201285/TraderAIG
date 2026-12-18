"""Cloud chart candles + per-trade table wiring (mirror fallbacks).

Root causes fixed: the cloud chart read only the canonical plane
(empty without an MT5 terminal) and the account table read only
cloud-local persistence (no device trips). Both now fall back to
sanitized device mirrors; provenance/freshness named, cloud never
governs, no login/server crosses.
"""
import sys
import time

sys.path.insert(0, ".")

from operations.mirror import (  # noqa: E402
    CHART_MIRROR_SYMBOLS,
    CHART_MIRROR_TIMEFRAMES,
    account_mirror_key,
    build_account_trips,
    build_venue_candles,
    content_hash,
    validate_account_trips,
)


def _trip(**over):
    trip = {
        "trip_number": 1, "symbol": "BTCUSD", "side": "long",
        "quantity": 0.1, "net_true": 12.5, "executor": "system_engine",
        "strategy_id": "btcusd-v3", "management": "governed_desk",
        "opened_at": "2026-12-17T10:00:00Z",
        "closed_at": "2026-12-17T11:00:00Z", "outcome": "win",
    }
    trip.update(over)
    return trip


def test_account_trips_payload_sanitized_and_valid():
    payload = build_account_trips(
        "mt5", "1556265", "FTTrading-Server", "حساب-أ", [_trip()],
        published_by="test",
        collected_at=time.time(), totals={"round_trips": 1})
    assert validate_account_trips(payload) is None
    assert payload["account_alias"] == "حساب-أ"
    assert payload["account_key"] == account_mirror_key(
        "mt5", "1556265", "FTTrading-Server")
    assert "1556265" not in str(payload["account_key"])
    assert payload["trips"][0]["executor"] == "system_engine"


def test_account_trips_refuses_login_leak():
    payload = build_account_trips(
        "mt5", "1556265", "FTTrading-Server", "حساب-أ", [_trip()],
        published_by="test", collected_at=time.time())
    payload["trips"][0]["login"] = "1556265"
    payload["content_hash"] = content_hash(payload)
    error = validate_account_trips(payload)
    assert error is not None and "forbidden" in error


def test_chart_mirror_covers_chart_symbols_and_timeframes():
    for symbol in ("EURUSD", "GBPUSD", "ETHUSD", "BTCUSD", "XAUUSD"):
        assert symbol in CHART_MIRROR_SYMBOLS
    assert CHART_MIRROR_TIMEFRAMES == ("M15", "H1")


def test_mirror_chart_candles_fallback(monkeypatch):
    import persistence.db as db
    import persistence.repositories as repos
    from operations.api import _mirror_chart_candles

    bars = [{"time": 1700000000 + i * 3600, "open": 1.0, "high": 1.1,
             "low": 0.9, "close": 1.05, "volume": 10.0,
             "tick_volume": 10.0} for i in range(60)]
    payload = build_venue_candles(
        "XAUUSD", "H1", bars, published_by="test",
        collected_at=time.time())

    class FakeRepo:
        def __init__(self, session=None):
            pass

        def get_latest_venue_candles(self, symbol, timeframe, venue="mt5"):
            assert (symbol, timeframe) == ("XAUUSD", "H1")
            return {"payload": payload, "received_at": time.time()}

    monkeypatch.setattr(db, "persistence_enabled", lambda: True)
    monkeypatch.setattr(db, "make_live_session",
                        lambda: type("S", (), {"close": lambda self: None})())
    monkeypatch.setattr(repos, "MirrorRepository", FakeRepo)
    candles, provenance = _mirror_chart_candles("XAUUSD", "H1", 300)
    assert len(candles) == 60
    assert provenance["source"] == "device_mirror"
    assert provenance["freshness"] == "fresh"


def test_mirror_key_is_venue_identity_not_account_uuid():
    # The device managed account_id and the cloud record id are
    # different opaque uuids for the same account; the one identity
    # both sides hold is (venue, login, server). Keying by either
    # uuid rendered the cloud table empty behind a full mirror.
    key = account_mirror_key("mt5", "1556265", "FTTrading-Server")
    assert key == account_mirror_key(" MT5 ", " 1556265 ",
                                     "FTTrading-Server")
    assert key != account_mirror_key("mt5", "1848210",
                                     "FTTrading-Server")
    assert key != account_mirror_key("mt5", "1556265", "Other-Server")
    for venue, login in (("", "1556265"), ("mt5", ""), ("", "")):
        try:
            account_mirror_key(venue, login, "FTTrading-Server")
        except ValueError as exc:
            assert "identity unresolved" in str(exc)
        else:  # pragma: no cover - refusal is the contract
            raise AssertionError("unresolved identity must be refused")


def test_mirror_account_trips_two_accounts_link_by_identity(monkeypatch):
    """Producer -> stored -> consumer proof for two accounts.

    The producer builds each payload from the device-side venue
    identity; the consumer is called with the cloud record uuid
    (a different opaque id) and must resolve the same key through
    the record's venue identity. Row counts and totals stay per
    account, never combined; an unknown cloud id reads nothing.
    """
    import persistence.db as db
    import persistence.repositories as repos
    from operations.api import _mirror_account_trips

    payloads = {}
    for login, alias, count in (("1556265", "حساب-أ", 2),
                                ("1848210", "حساب-ب", 1)):
        payload = build_account_trips(
            "mt5", login, "FTTrading-Server", alias,
            [_trip(trip_number=i + 1) for i in range(count)],
            published_by="test", collected_at=time.time(),
            totals={"round_trips": count})
        assert validate_account_trips(payload) is None
        payloads[payload["account_key"]] = payload

    cloud_records = {
        "cloud-uuid-a": ("mt5", "1556265", "FTTrading-Server"),
        "cloud-uuid-b": ("mt5", "1848210", "FTTrading-Server"),
    }

    class FakeRecord:
        def __init__(self, venue, login, server):
            self.venue = venue
            self.venue_login = login
            self.venue_server = server

    class FakeSession:
        def get(self, _model, account_id):
            identity = cloud_records.get(account_id)
            return FakeRecord(*identity) if identity else None

        def close(self):
            pass

    class FakeRepo:
        def __init__(self, session=None):
            pass

        def get_latest_account_trips(self, account_key):
            payload = payloads.get(account_key)
            if payload is None:
                return None
            return {"payload": payload, "received_at": time.time()}

    monkeypatch.setattr(db, "persistence_enabled", lambda: True)
    monkeypatch.setattr(db, "make_live_session", lambda: FakeSession())
    monkeypatch.setattr(repos, "MirrorRepository", FakeRepo)

    first = _mirror_account_trips("cloud-uuid-a", 50)
    assert first["source"] == "device-mirror"
    assert first["account_alias"] == "حساب-أ"
    assert len(first["round_trips"]) == 2
    assert first["totals"] == {"round_trips": 2}
    assert first["round_trips"][0]["management"] == "governed_desk"
    assert first["mirror_state"] == "fresh"

    second = _mirror_account_trips("cloud-uuid-b", 50)
    assert second["account_alias"] == "حساب-ب"
    assert len(second["round_trips"]) == 1
    assert second["totals"] == {"round_trips": 1}

    # Unresolved identity: no guessed key, no other account's rows.
    assert _mirror_account_trips("cloud-uuid-unknown", 50) is None


def test_producer_resolves_venue_identity_from_managed_entry(
        monkeypatch, tmp_path):
    """The device producer keys by venue identity, not its uuid."""
    import json

    competitions = tmp_path / "competitions.json"
    competitions.write_text(json.dumps({"accounts": [
        {"account_id": "device-uuid-a", "login": "1556265",
         "server": "FTTrading-Server"},
        {"account_id": "device-uuid-b", "login": "1848210",
         "server": "FTTrading-Server"},
    ]}), encoding="utf-8")
    monkeypatch.setenv("TRADERAIG_COMPETITIONS_FILE", str(competitions))
    from scripts.live_state_sync import _account_venue_identity

    assert _account_venue_identity("device-uuid-a") == (
        "mt5", "1556265", "FTTrading-Server")
    assert _account_venue_identity("device-uuid-b") == (
        "mt5", "1848210", "FTTrading-Server")
