"""CEX Account Profile fields (integration-design step 7b, section 8.2).

(a) schema: the section-8.2 fields in PROFILE_FIELDS, to_dict
    round trip with the derived watch_cadence, defaults null,
    stored watch_cadence refused at load like dd_rule;
(b) valid CEX profiles: paper validates clean with a null cleared
    file; testnet/live with a vault slot reference and their own
    cleared file validate clean;
(c) fail-closed validation, reason by reason: exchange (missing,
    unknown - bybit/binance refused, not-applicable on MT5), mode
    (missing, unknown, not-applicable), credentials_ref (required,
    not-applicable, not-a-reference, wrong-mode), market_type
    (missing, perp unsupported, unknown, not-applicable), symbols /
    fees / contract never stored, server/login not-applicable on
    CEX, session 24/7 (wrong mode, windows), fees unknown;
(d) watch cadence: derived 10 auto / 30 advisory, None for an
    unknown mode;
(e) cleared-file rules on CEX: paper + null allowed, testnet/live
    + null refused, own file passes, wrong-venue / stated-server
    refuse;
(f) the shipped okx-demo profile: loads from the shipped registry
    and refuses on exactly its two pending inputs;
(g) live check: a CEX profile refuses verify_wrong_venue before
    the terminal is touched;
(h) CLI: --validate on okx-demo exits 2, --show prints the derived
    watch cadence, --list names both profiles.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import operations.account_profile as ap  # noqa: E402
from operations.account_profile import (  # noqa: E402
    DEFAULT_REGISTRY_PATH,
    AccountProfile,
    ProfileError,
)

# A valid CEX profile: OKX, paper, advisory, 24/7 — so the null
# cleared file is allowed and no credentials are needed (paper
# never touches the network).
CEX_BASE = {
    "venue": "cex",
    "server": None,
    "login": None,
    "symbols_offered": None,
    "execution_mode": "advisory",
    "limits_provider": None,
    "limits_owner": {
        "per_trade_pct": 1.0,
        "daily_pct": 3.0,
        "trailing_dd_pct": 10.0,
    },
    "sizing_base": {
        "basis": "equity",
        "risk_per_trade_pct": 1.0,
        "nominal_cap_pct": 6.0,
    },
    "cleared_file": None,
    "session": {"mode": "24/7"},
    "competition_id": None,
    "exchange": "okx",
    "mode": "paper",
    "credentials_ref": None,
    "market_type": "spot",
    "symbols": None,
    "fees": None,
    "contract": None,
}

# A valid MT5 profile, for the not-applicable refusals: a CEX field
# stored on it must refuse.
MT5_BASE = {
    "venue": "mt5",
    "server": "FundedNext-Server3",
    "login": "35609990",
    "symbols_offered": None,
    "execution_mode": "advisory",
    "limits_provider": {"daily_pct": 5.0, "overall_pct": 10.0},
    "limits_owner": {
        "per_trade_pct": 1.0,
        "daily_pct": 3.0,
        "trailing_dd_pct": 10.0,
    },
    "sizing_base": {
        "basis": "equity",
        "risk_per_trade_pct": 1.0,
        "nominal_cap_pct": 6.0,
    },
    "cleared_file": None,
    "session": {
        "start": "2026-12-09T12:00:00Z",
        "end": "2026-12-10T12:00:00Z",
        "mode": "monitoring-only",
    },
    "competition_id": 67,
}


def cex_profile(**overrides):
    """A CEX profile from CEX_BASE with overrides applied."""
    data = dict(CEX_BASE)
    data.update(overrides)
    return AccountProfile.from_dict(data, "test-cex")


def mt5_profile(**overrides):
    """An MT5 profile from MT5_BASE with overrides applied."""
    data = dict(MT5_BASE)
    data.update(overrides)
    return AccountProfile.from_dict(data, "test-mt5")


def valid_cex():
    """A CEX profile that must validate clean."""
    return cex_profile()


def okx_demo():
    """The shipped OKX Demo profile, from the shipped registry."""
    return ap.load_profile("okx-demo", DEFAULT_REGISTRY_PATH)


def _write_cleared(tmp_path, data, name="cleared-cex.json"):
    path = tmp_path / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


def _write_cex_cleared(tmp_path, venue="cex", server=None):
    data = {"venue": venue, "cleared": []}
    if server is not None:
        data["server"] = server
    return _write_cleared(tmp_path, data)


class FakeMt5:
    """A terminal stand-in that records every call."""

    def __init__(self, login="35609990", server="FundedNext-Server3",
                 symbols=("EURUSD", "AUDUSD", "XAUUSD")):
        self.login = login
        self.server = server
        self.symbols = symbols
        self.calls = []

    def initialize(self, path=None):
        self.calls.append(("initialize", path))
        return True

    def last_error(self):
        return (1, "fake error")

    def account_info(self):
        self.calls.append(("account_info",))
        return SimpleNamespace(login=self.login, server=self.server)

    def symbols_get(self):
        self.calls.append(("symbols_get",))
        return [SimpleNamespace(name=name) for name in self.symbols]


# ---------------------------------------------------------------------------
# (a) schema, defaults, derived watch cadence
# ---------------------------------------------------------------------------

def test_cex_fields_are_in_profile_fields():
    for field in ("exchange", "mode", "credentials_ref", "market_type",
                  "symbols", "fees", "contract", "watch_cadence"):
        assert field in ap.PROFILE_FIELDS
    assert len(ap.PROFILE_FIELDS) == 20


def test_to_dict_round_trip_includes_cex_fields_and_derived_watch():
    round_tripped = valid_cex().to_dict()
    assert round_tripped["venue"] == "cex"
    assert round_tripped["server"] is None
    assert round_tripped["login"] is None
    assert round_tripped["exchange"] == "okx"
    assert round_tripped["mode"] == "paper"
    assert round_tripped["credentials_ref"] is None
    assert round_tripped["market_type"] == "spot"
    assert round_tripped["symbols"] is None
    assert round_tripped["fees"] is None
    assert round_tripped["contract"] is None
    # to_dict adds the DERIVED watch cadence; the file never stores it.
    assert round_tripped["watch_cadence"] == 30
    assert set(round_tripped) == set(ap.PROFILE_FIELDS)


def test_defaults_are_null_for_cex_fields():
    minimal = AccountProfile.from_dict({"venue": "cex"}, "minimal-cex")
    assert minimal.exchange is None
    assert minimal.mode is None
    assert minimal.credentials_ref is None
    assert minimal.market_type is None
    assert minimal.symbols is None
    assert minimal.fees is None
    assert minimal.contract is None
    assert minimal.effective_watch_cadence() is None


def test_stored_watch_cadence_raises_at_load():
    data = dict(CEX_BASE)
    data["watch_cadence"] = 10
    with pytest.raises(ProfileError, match="watch_cadence"):
        AccountProfile.from_dict(data, "test-cex")


def test_cex_symbols_wrong_type_raises_at_load():
    data = dict(CEX_BASE)
    data["symbols"] = "BTC-USDT"
    with pytest.raises(ProfileError, match="'symbols' must be a list"):
        AccountProfile.from_dict(data, "test-cex")


# ---------------------------------------------------------------------------
# (b) valid CEX profiles
# ---------------------------------------------------------------------------

def test_paper_cex_profile_validates_clean():
    result = valid_cex().validate()
    assert result.ok is True
    assert result.codes() == ()
    assert result.unknowns == ("fees", "limits_provider")


def test_testnet_cex_profile_with_ref_and_cleared_file_validates(tmp_path):
    cleared = _write_cex_cleared(tmp_path)
    result = cex_profile(
        mode="testnet", credentials_ref="cex.okx.demo",
        cleared_file=cleared).validate()
    assert result.ok is True
    assert result.codes() == ()
    assert result.unknowns == ("fees", "limits_provider")


def test_live_cex_profile_with_ref_and_cleared_file_validates(tmp_path):
    cleared = _write_cex_cleared(tmp_path)
    result = cex_profile(
        mode="live", credentials_ref="cex.okx",
        cleared_file=cleared).validate()
    assert result.ok is True
    assert result.codes() == ()


def test_auto_cex_paper_profile_validates_with_cleared_file(tmp_path):
    cleared = _write_cex_cleared(tmp_path)
    result = cex_profile(
        execution_mode="auto", cleared_file=cleared).validate()
    assert result.ok is True
    assert result.codes() == ()
    assert cex_profile(
        execution_mode="auto").effective_watch_cadence() == 10


# ---------------------------------------------------------------------------
# (c) fail-closed validation, reason by reason
# ---------------------------------------------------------------------------

def test_cex_is_a_known_venue():
    assert valid_cex().validate().ok is True


def test_venue_okx_still_unknown():
    # The venue is "cex"; "okx" is the exchange, not a venue.
    result = mt5_profile(venue="okx").validate()
    assert result.ok is False
    assert result.codes() == ("unknown_venue",)


def test_exchange_missing_refuses():
    result = cex_profile(exchange=None).validate()
    assert result.ok is False
    assert result.codes() == ("exchange_missing",)


@pytest.mark.parametrize("exchange", ["bybit", "binance", "kraken"])
def test_exchange_unknown_refuses(exchange):
    # A BybitVenue adapter exists in venues.py but has no
    # fetch_history_candles, and a BinanceVenue class exists but
    # build_venue does not register it — neither is accepted here.
    # OKX first by construction; another exchange is a governance
    # decision, not just config.
    result = cex_profile(exchange=exchange).validate()
    assert result.ok is False
    assert result.codes() == ("unknown_exchange",)


def test_exchange_on_mt5_profile_refuses():
    result = mt5_profile(exchange="okx").validate()
    assert result.ok is False
    assert result.codes() == ("exchange_not_applicable",)


def test_mode_missing_refuses():
    result = cex_profile(mode=None).validate()
    assert result.ok is False
    # An unknown mode is not paper, so the null cleared file is
    # refused alongside it (the step-7 pattern for unknown modes).
    assert result.codes() == (
        "mode_missing", "cleared_file_required")


def test_mode_unknown_refuses():
    result = cex_profile(mode="demo").validate()
    assert result.ok is False
    assert result.codes() == (
        "unknown_mode", "cleared_file_required")


def test_mode_on_mt5_profile_refuses():
    result = mt5_profile(mode="paper").validate()
    assert result.ok is False
    assert result.codes() == ("mode_not_applicable",)


def test_credentials_ref_required_for_testnet(tmp_path):
    cleared = _write_cex_cleared(tmp_path)
    result = cex_profile(
        mode="testnet", cleared_file=cleared).validate()
    assert result.ok is False
    assert result.codes() == ("credentials_ref_required",)


def test_credentials_ref_required_for_live(tmp_path):
    cleared = _write_cex_cleared(tmp_path)
    result = cex_profile(
        mode="live", cleared_file=cleared).validate()
    assert result.ok is False
    assert result.codes() == ("credentials_ref_required",)


def test_credentials_ref_not_applicable_for_paper():
    result = cex_profile(
        credentials_ref="cex.okx.demo").validate()
    assert result.ok is False
    assert result.codes() == ("credentials_ref_not_applicable",)


def test_credentials_ref_not_applicable_on_mt5():
    result = mt5_profile(credentials_ref="cex.okx.demo").validate()
    assert result.ok is False
    assert result.codes() == ("credentials_ref_not_applicable",)


@pytest.mark.parametrize("ref", [
    "AKIAIOSFODNN7EXAMPLE",
    "sk-abc123def456",
    "cex okx demo",
    "cex.okx.demo api key",
    "aGVsbG8gd29ybGQh",
    "cex.okx.demo/api_key",
])
def test_credentials_ref_raw_secret_refuses(ref, tmp_path):
    # A raw key, secret or passphrase has no dotted vault-slot
    # shape and is refused as not-a-reference — secrets live in
    # the vault only, never in a profile.
    cleared = _write_cex_cleared(tmp_path)
    result = cex_profile(
        mode="testnet", credentials_ref=ref,
        cleared_file=cleared).validate()
    assert result.ok is False
    assert result.codes() == ("credentials_ref_not_a_reference",)


def test_credentials_ref_live_set_on_testnet_refuses(tmp_path):
    cleared = _write_cex_cleared(tmp_path)
    result = cex_profile(
        mode="testnet", credentials_ref="cex.okx",
        cleared_file=cleared).validate()
    assert result.ok is False
    assert result.codes() == ("credentials_ref_wrong_mode",)


def test_credentials_ref_demo_set_on_live_refuses(tmp_path):
    cleared = _write_cex_cleared(tmp_path)
    result = cex_profile(
        mode="live", credentials_ref="cex.okx.demo",
        cleared_file=cleared).validate()
    assert result.ok is False
    assert result.codes() == ("credentials_ref_wrong_mode",)


def test_credentials_ref_demo_subslot_accepted_for_testnet(tmp_path):
    # A sub-slot beneath the demo set is still the demo set.
    cleared = _write_cex_cleared(tmp_path)
    result = cex_profile(
        mode="testnet", credentials_ref="cex.okx.demo.acct1",
        cleared_file=cleared).validate()
    assert result.ok is True


def test_credentials_ref_lookalike_slot_refuses_for_testnet(tmp_path):
    # The dot boundary matters: "cex.okx.demolition" is not the
    # demo set.
    cleared = _write_cex_cleared(tmp_path)
    result = cex_profile(
        mode="testnet", credentials_ref="cex.okx.demolition",
        cleared_file=cleared).validate()
    assert result.ok is False
    assert result.codes() == ("credentials_ref_wrong_mode",)


def test_market_type_missing_refuses():
    result = cex_profile(market_type=None).validate()
    assert result.ok is False
    assert result.codes() == ("market_type_missing",)


def test_market_type_perp_unsupported():
    # Perp is a later fork (funding, liquidation, margin) — it
    # needs a separate decision and build, so it refuses as
    # unsupported, not as unknown.
    result = cex_profile(market_type="perp").validate()
    assert result.ok is False
    assert result.codes() == ("market_type_unsupported",)


def test_market_type_unknown_refuses():
    result = cex_profile(market_type="futures").validate()
    assert result.ok is False
    assert result.codes() == ("unknown_market_type",)


def test_market_type_on_mt5_profile_refuses():
    result = mt5_profile(market_type="spot").validate()
    assert result.ok is False
    assert result.codes() == ("market_type_not_applicable",)


def test_symbols_stored_refuses():
    result = cex_profile(symbols=["BTC-USDT"]).validate()
    assert result.ok is False
    assert result.codes() == ("symbols_stored",)


def test_symbols_stored_refuses_on_mt5_too():
    result = mt5_profile(symbols=["BTCUSDT"]).validate()
    assert result.ok is False
    assert result.codes() == ("symbols_stored",)


def test_fees_stored_refuses():
    result = cex_profile(fees={"maker": 0.0008}).validate()
    assert result.ok is False
    assert result.codes() == ("fees_stored",)


def test_contract_stored_refuses():
    result = cex_profile(contract={"tick": 0.01}).validate()
    assert result.ok is False
    assert result.codes() == ("contract_stored",)


def test_server_stored_on_cex_refuses():
    result = cex_profile(server="OKX").validate()
    assert result.ok is False
    assert result.codes() == ("server_not_applicable",)


def test_login_stored_on_cex_refuses():
    result = cex_profile(login="123456").validate()
    assert result.ok is False
    assert result.codes() == ("login_not_applicable",)


def test_session_mode_not_24_7_and_window_refuse():
    result = cex_profile(session={
        "start": "2026-12-09T00:00:00Z",
        "end": "2026-12-10T00:00:00Z",
        "mode": "trading"}).validate()
    assert result.ok is False
    assert result.codes() == (
        "session_mode_not_24_7", "session_window_not_applicable")


def test_session_window_on_cex_refuses():
    result = cex_profile(session={
        "start": "2026-12-09T00:00:00Z",
        "end": "2026-12-10T00:00:00Z",
        "mode": "24/7"}).validate()
    assert result.ok is False
    assert result.codes() == ("session_window_not_applicable",)


def test_session_monitoring_only_on_cex_refuses():
    result = cex_profile(session={"mode": "monitoring-only"}).validate()
    assert result.ok is False
    assert result.codes() == ("session_mode_not_24_7",)


def test_mt5_session_24_7_refuses_as_unknown_mode():
    # "24/7" is not a session mode for MT5 profiles: the market
    # closes, so a 24/7 session on MT5 is a false claim.
    result = mt5_profile(session={
        "start": "2026-12-09T00:00:00Z",
        "end": "2026-12-10T00:00:00Z",
        "mode": "24/7"}).validate()
    assert result.ok is False
    assert result.codes() == (
        "cleared_file_required", "session_mode_unknown")


# ---------------------------------------------------------------------------
# (d) watch cadence
# ---------------------------------------------------------------------------

def test_watch_cadence_auto_is_10():
    assert ap.effective_watch_cadence_minutes("auto") == 10
    assert cex_profile(execution_mode="auto").effective_watch_cadence() == 10


def test_watch_cadence_advisory_is_30():
    assert ap.effective_watch_cadence_minutes("advisory") == 30
    assert valid_cex().effective_watch_cadence() == 30


def test_watch_cadence_unknown_mode_is_none():
    assert ap.effective_watch_cadence_minutes("semi-auto") is None
    assert ap.effective_watch_cadence_minutes(None) is None


def test_watch_cadence_in_to_dict():
    assert valid_cex().to_dict()["watch_cadence"] == 30
    assert cex_profile(
        execution_mode="auto").to_dict()["watch_cadence"] == 10


# ---------------------------------------------------------------------------
# (e) cleared-file rules on CEX
# ---------------------------------------------------------------------------

def test_null_cleared_file_refused_for_testnet():
    result = cex_profile(
        mode="testnet", credentials_ref="cex.okx.demo").validate()
    assert result.ok is False
    assert result.codes() == ("cleared_file_required",)


def test_null_cleared_file_refused_for_live():
    result = cex_profile(
        mode="live", credentials_ref="cex.okx").validate()
    assert result.ok is False
    assert result.codes() == ("cleared_file_required",)


def test_cleared_file_for_cex_passes(tmp_path):
    cleared = _write_cex_cleared(tmp_path)
    result = cex_profile(
        mode="testnet", credentials_ref="cex.okx.demo",
        cleared_file=cleared).validate()
    assert result.ok is True


def test_cleared_file_for_mt5_venue_refuses_on_cex(tmp_path):
    cleared = _write_cex_cleared(tmp_path, venue="mt5")
    result = cex_profile(
        mode="testnet", credentials_ref="cex.okx.demo",
        cleared_file=cleared).validate()
    assert result.ok is False
    assert result.codes() == ("cleared_file_venue_mismatch",)


def test_cleared_file_with_server_refuses_on_cex(tmp_path):
    # A CEX profile has no server, so a cleared file stating one
    # cannot belong to it.
    cleared = _write_cex_cleared(tmp_path, server="OKX")
    result = cex_profile(
        mode="testnet", credentials_ref="cex.okx.demo",
        cleared_file=cleared).validate()
    assert result.ok is False
    assert result.codes() == ("cleared_file_server_mismatch",)


# ---------------------------------------------------------------------------
# (f) the shipped okx-demo profile
# ---------------------------------------------------------------------------

def test_okx_demo_loads_from_shipped_registry():
    demo = okx_demo()
    assert demo.name == "okx-demo"
    assert demo.venue == "cex"
    assert demo.server is None
    assert demo.login is None
    assert demo.symbols_offered is None
    assert demo.execution_mode == "advisory"
    assert demo.limits_provider is None
    assert demo.limits_owner == {
        "per_trade_pct": 1.0, "daily_pct": 3.0, "trailing_dd_pct": 10.0}
    assert demo.sizing_base == {
        "basis": "equity", "risk_per_trade_pct": 1.0,
        "nominal_cap_pct": 6.0}
    assert demo.cleared_file is None
    assert demo.session == {"mode": "24/7"}
    assert demo.competition_id is None
    assert demo.exchange == "okx"
    assert demo.mode == "testnet"
    assert demo.credentials_ref is None
    assert demo.market_type == "spot"
    assert demo.symbols is None
    assert demo.fees is None
    assert demo.contract is None
    assert demo.is_monitoring_only is False


def test_okx_demo_refuses_on_its_two_pending_inputs_only():
    result = okx_demo().validate()
    assert result.ok is False
    assert result.codes() == (
        "credentials_ref_required", "cleared_file_required")
    assert result.unknowns == ("fees", "limits_provider")


def test_okx_demo_dd_rule_and_watch():
    demo = okx_demo()
    assert demo.effective_dd_rule() == {
        "kind": "trailing", "pct": 10.0,
        "basis": "owner", "provider": "unknown",
    }
    assert demo.effective_watch_cadence() == 30


def test_wednesday_now_validates_clean_in_auto():
    # Trading-ready AUTO (2026-12-09): login filled, cleared file bound.
    # The provider limits stay unknown (null) and are recorded, not refused.
    wed = ap.load_profile(
        "wednesday-2026-12-09", DEFAULT_REGISTRY_PATH)
    result = wed.validate()
    assert result.ok is True
    assert result.codes() == ()
    assert result.unknowns == ("limits_provider",)


def test_list_profiles_names_both():
    assert ap.list_profiles(DEFAULT_REGISTRY_PATH) == [
        "okx-demo", "wednesday-2026-12-09"]


# ---------------------------------------------------------------------------
# (g) live check
# ---------------------------------------------------------------------------

def test_live_check_cex_refuses_before_touching_terminal():
    mt5 = FakeMt5()
    check = ap.verify_against_terminal(
        valid_cex(), terminal_path=r"C:\mt5\terminal64.exe", mt5=mt5)
    assert check.ok is False
    assert check.codes() == ("verify_wrong_venue",)
    assert mt5.calls == []


def test_live_check_mt5_still_discovers_symbols():
    check = ap.verify_against_terminal(
        mt5_profile(), terminal_path=r"C:\mt5\terminal64.exe",
        mt5=FakeMt5())
    assert check.ok is True
    assert check.login == "35609990"
    assert check.server == "FundedNext-Server3"
    assert check.discovered_symbols == ("AUDUSD", "EURUSD", "XAUUSD")
    assert check.codes() == ()


# ---------------------------------------------------------------------------
# (h) CLI
# ---------------------------------------------------------------------------

def test_cli_validate_okx_demo_exits_two(capsys):
    assert ap.main([
        "--registry", str(DEFAULT_REGISTRY_PATH),
        "--profile", "okx-demo", "--validate"]) == 2
    assert "credentials_ref_required" in capsys.readouterr().out


def test_cli_show_okx_demo_prints_watch_cadence(capsys):
    assert ap.main([
        "--registry", str(DEFAULT_REGISTRY_PATH),
        "--profile", "okx-demo", "--show"]) == 0
    out = capsys.readouterr().out
    assert '"watch_cadence": 30' in out
    assert '"exchange": "okx"' in out


def test_cli_list_names_both_profiles(capsys):
    assert ap.main([
        "--registry", str(DEFAULT_REGISTRY_PATH), "--list"]) == 0
    out = capsys.readouterr().out
    assert "okx-demo" in out
    assert "wednesday-2026-12-09" in out


def test_cli_validate_paper_cex_exits_zero(tmp_path, capsys):
    registry = tmp_path / "account_profiles.json"
    registry.write_text(json.dumps({
        "version": 1,
        "profiles": {"paper-cex": dict(CEX_BASE)},
    }), encoding="utf-8")
    assert ap.main([
        "--registry", str(registry),
        "--profile", "paper-cex", "--validate"]) == 0
    out = capsys.readouterr().out
    assert "valid: yes" in out
    assert "watch: 30 min" in out
