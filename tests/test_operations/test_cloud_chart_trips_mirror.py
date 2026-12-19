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
    assert CHART_MIRROR_TIMEFRAMES == (
        "M1", "M5", "M15", "M30", "H1", "H4", "D1")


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


def test_alias_order_is_sorted_login_never_account_uuid():
    """UUID sort inverted حساب-أ/حساب-ب in the live mirror.

    The register contract assigns aliases in sorted-login order;
    a producer keyed by opaque account ids must sort by the
    resolved login. Here the uuid order is the exact reverse of
    the login order, which is what the device held live.
    """
    from operations.register_snapshot import alias_by_sorted_login

    aliases = alias_by_sorted_login([
        ("zzzz-device-uuid", "1556265"),
        ("aaaa-device-uuid", "1848210"),
    ])
    assert aliases["zzzz-device-uuid"] == "حساب-أ"
    assert aliases["aaaa-device-uuid"] == "حساب-ب"


def test_mirror_consumer_slices_the_newest_trips(monkeypatch):
    """A chronological window + limit means the newest rows."""
    import persistence.db as db
    import persistence.repositories as repos
    from operations.api import _mirror_account_trips

    payload = build_account_trips(
        "mt5", "1556265", "FTTrading-Server", "حساب-أ",
        [_trip(trip_number=i + 1) for i in range(10)],
        published_by="test", collected_at=time.time(),
        totals={"round_trips": 10, "window_trips": 10})

    class FakeRecord:
        venue = "mt5"
        venue_login = "1556265"
        venue_server = "FTTrading-Server"

    class FakeSession:
        def get(self, _model, account_id):
            return FakeRecord()

        def close(self):
            pass

    class FakeRepo:
        def __init__(self, session=None):
            pass

        def get_latest_account_trips(self, account_key):
            return {"payload": payload, "received_at": time.time()}

    monkeypatch.setattr(db, "persistence_enabled", lambda: True)
    monkeypatch.setattr(db, "make_live_session", lambda: FakeSession())
    monkeypatch.setattr(repos, "MirrorRepository", FakeRepo)

    result = _mirror_account_trips("cloud-uuid-a", 3)
    assert [t["trip_number"] for t in result["round_trips"]] == [8, 9, 10]


def test_trips_producer_alias_and_latest_window(monkeypatch):
    """Producer proof: login-ordered alias, latest window, true numbers."""
    import persistence.repositories_trades as trades
    import scripts.live_state_sync as sync

    # Device uuid order is the reverse of login order (live shape).
    identities = {
        "zzzz-device-uuid": ("mt5", "1556265", "FTTrading-Server"),
        "aaaa-device-uuid": ("mt5", "1848210", "FTTrading-Server"),
    }
    pushed = []

    class FakeClient:
        def push_account_trips(self, payload):
            pushed.append(payload)
            return {"received_at": time.time()}

    class FakeRepo:
        def list_round_trips(self, account_id, limit=200, latest=False):
            assert latest is True
            return [{
                "symbol": "BTCUSD", "side": "long", "quantity": 0.1,
                "net_pnl": 1.0, "strategy_id": "btcusd-v3",
                "opened_at": 1700000000.0, "closed_at": 1700003600.0,
                "outcome": "win",
            }]

        def count_round_trips(self, account_id):
            return 364

    monkeypatch.setattr(sync, "_client", lambda: FakeClient())
    monkeypatch.setattr(
        sync, "_all_push_account_ids", lambda: list(identities))
    monkeypatch.setattr(
        sync, "_account_venue_identity", lambda aid: identities[aid])
    monkeypatch.setattr(
        sync, "_record_mirror_outcome", lambda **kw: None)
    monkeypatch.setattr(trades, "RoundTripRepository", FakeRepo)

    assert sync._cmd_push_account_trips(None) == 0
    by_alias = {p["account_alias"]: p for p in pushed}
    assert by_alias["حساب-أ"]["account_key"] == account_mirror_key(
        "mt5", "1556265", "FTTrading-Server")
    assert by_alias["حساب-ب"]["account_key"] == account_mirror_key(
        "mt5", "1848210", "FTTrading-Server")
    for payload in pushed:
        assert validate_account_trips(payload) is None
        assert payload["trips"][0]["trip_number"] == 364
        assert payload["totals"] == {"round_trips": 364,
                                      "window_trips": 1}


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
