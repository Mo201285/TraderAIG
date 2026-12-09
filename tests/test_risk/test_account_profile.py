"""Account Profile (integration-design step 7).

(a) schema: exactly the section-2 fields, defaults, round-trip,
    the derived dd_rule (never stored), the registry-key name;
(b) fail-closed validation: every named reason - placeholder /
    missing login, unknown venue / execution mode, stored symbols,
    owner limits (missing, invalid, above the standing caps),
    provider limits (unknown recorded, malformed refused), sizing
    base, cleared file (null rules, wrong-venue file, unscoped,
    missing), session window, competition id;
(c) the Wednesday profile: loads from the shipped registry with
    every known field, and validates clean in trading-ready AUTO
    (login filled, cleared file bound, provider limits unknown);
(d) loader: registry errors, unknown profile, unknown field,
    stored dd_rule;
(e) live check (fake mt5): placeholder refuses before the terminal
    is touched, happy path discovers symbols, wrong login/server,
    init/info/symbols failures;
(f) CLI: --list, --validate exit codes, --verify-live on a
    placeholder profile (synthetic; the shipped Wednesday profile
    is trading-ready now).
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

# A valid profile: FundedNext-shaped, monitoring-only advisory, so
# the null cleared file is allowed and validation passes clean.
BASE = {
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


def profile(**overrides):
    """A profile from BASE with overrides applied."""
    data = dict(BASE)
    data.update(overrides)
    return AccountProfile.from_dict(data, "test")


def valid():
    """A profile that must validate clean."""
    return profile()


def wednesday():
    """The shipped Wednesday profile, from the shipped registry."""
    return ap.load_profile(
        "wednesday-2026-12-09", DEFAULT_REGISTRY_PATH)


class FakeMt5:
    """A terminal stand-in that records every call."""

    def __init__(self, login="35609990", server="FundedNext-Server3",
                 symbols=("EURUSD", "AUDUSD", "XAUUSD"),
                 init_ok=True, info_present=True, symbols_ok=True):
        self.login = login
        self.server = server
        self.symbols = symbols
        self.init_ok = init_ok
        self.info_present = info_present
        self.symbols_ok = symbols_ok
        self.calls = []

    def initialize(self, path=None):
        self.calls.append(("initialize", path))
        return self.init_ok

    def last_error(self):
        return (1, "fake error")

    def account_info(self):
        self.calls.append(("account_info",))
        if not self.info_present:
            return None
        return SimpleNamespace(login=self.login, server=self.server)

    def symbols_get(self):
        self.calls.append(("symbols_get",))
        if not self.symbols_ok:
            return None
        return [SimpleNamespace(name=name) for name in self.symbols]


# ---------------------------------------------------------------------------
# (a) schema, defaults, derived dd_rule
# ---------------------------------------------------------------------------

def test_from_dict_round_trip_keeps_exactly_section2_fields():
    round_tripped = profile().to_dict()
    assert round_tripped["venue"] == "mt5"
    assert round_tripped["server"] == "FundedNext-Server3"
    assert round_tripped["login"] == "35609990"
    assert round_tripped["symbols_offered"] is None
    assert round_tripped["execution_mode"] == "advisory"
    assert round_tripped["limits_provider"] == {
        "daily_pct": 5.0, "overall_pct": 10.0}
    assert round_tripped["limits_owner"] == {
        "per_trade_pct": 1.0, "daily_pct": 3.0, "trailing_dd_pct": 10.0}
    assert round_tripped["sizing_base"] == {
        "basis": "equity", "risk_per_trade_pct": 1.0,
        "nominal_cap_pct": 6.0}
    assert round_tripped["cleared_file"] is None
    assert round_tripped["competition_id"] == 67
    # to_dict adds the DERIVED dd_rule; the file never stores it.
    assert round_tripped["dd_rule"]["kind"] == "trailing"
    assert round_tripped["dd_rule"]["pct"] == 10.0
    assert round_tripped["dd_rule"]["basis"] == "owner"
    assert set(round_tripped) == set(ap.PROFILE_FIELDS)


def test_defaults_are_null_not_guessed():
    minimal = AccountProfile.from_dict({"venue": "mt5"}, "minimal")
    assert minimal.symbols_offered is None
    assert minimal.limits_provider is None
    assert minimal.cleared_file is None
    assert minimal.competition_id is None
    assert minimal.login is None


def test_registry_key_is_the_name_not_a_section2_field():
    assert profile().name == "test"
    assert "name" not in ap.PROFILE_FIELDS


def test_dd_rule_provider_unknown_falls_back_to_owner_trailing():
    rule = ap.effective_dd_rule(None, dict(BASE["limits_owner"]))
    assert rule == {
        "kind": "trailing", "pct": 10.0,
        "basis": "owner", "provider": "unknown",
    }


def test_dd_rule_provider_stricter_fixed_wins():
    rule = ap.effective_dd_rule(
        {"daily_pct": 5.0, "overall_pct": 5.0},
        dict(BASE["limits_owner"]))
    assert rule == {
        "kind": "fixed", "pct": 5.0,
        "basis": "provider", "provider": 5.0,
    }


def test_dd_rule_tie_goes_to_trailing_owner():
    rule = ap.effective_dd_rule(
        {"daily_pct": 5.0, "overall_pct": 10.0},
        dict(BASE["limits_owner"]))
    assert rule["kind"] == "trailing"
    assert rule["basis"] == "owner"
    assert rule["provider"] == 10.0


def test_dd_rule_provider_looser_than_owner_keeps_trailing():
    rule = ap.effective_dd_rule(
        {"overall_pct": 15.0}, dict(BASE["limits_owner"]))
    assert rule == {
        "kind": "trailing", "pct": 10.0,
        "basis": "owner", "provider": 15.0,
    }


def test_is_monitoring_only():
    assert valid().is_monitoring_only is True
    trading = profile(session={
        "start": "2026-12-09T12:00:00Z",
        "end": "2026-12-10T12:00:00Z", "mode": "trading"})
    assert trading.is_monitoring_only is False


# ---------------------------------------------------------------------------
# (c) the Wednesday profile, from the shipped registry
# ---------------------------------------------------------------------------

def test_wednesday_profile_loads_with_every_known_field():
    wed = wednesday()
    assert wed.name == "wednesday-2026-12-09"
    assert wed.venue == "mt5"
    assert wed.server == "FTTrading-Server"
    assert wed.login == "1900722"
    assert wed.symbols_offered is None
    assert wed.execution_mode == "auto"
    assert wed.limits_provider is None
    assert wed.limits_owner == {
        "per_trade_pct": 1.0, "daily_pct": 3.0, "trailing_dd_pct": 10.0}
    assert wed.sizing_base == {
        "basis": "equity", "risk_per_trade_pct": 1.0,
        "nominal_cap_pct": 6.0}
    assert wed.cleared_file == "../files/wednesday-day-of-checklist/cleared_strategies.json"
    assert wed.session == {
        "start": "2026-12-09T12:00:00Z",
        "end": "2026-12-10T12:00:00Z",
        "mode": "trading",
    }
    assert wed.competition_id is None
    assert wed.is_monitoring_only is False


def test_wednesday_profile_validates_clean_with_provider_unknown():
    # Trading-ready AUTO (2026-12-09): login filled, cleared file bound.
    # The provider limits stay unknown (null) and are recorded, not refused.
    result = wednesday().validate()
    assert result.ok is True
    assert result.codes() == ()
    assert result.unknowns == ("limits_provider",)


def test_wednesday_dd_rule_is_owner_trailing_with_provider_unknown():
    rule = wednesday().effective_dd_rule()
    assert rule == {
        "kind": "trailing", "pct": 10.0,
        "basis": "owner", "provider": "unknown",
    }


# ---------------------------------------------------------------------------
# (b) fail-closed validation, reason by reason
# ---------------------------------------------------------------------------

def test_valid_profile_passes_with_no_reasons():
    result = valid().validate()
    assert result.ok is True
    assert result.codes() == ()
    assert result.unknowns == ()


@pytest.mark.parametrize("login", ["<login>", "<LOGIN>", "<<TBD>>", "  "])
def test_placeholder_logins_refuse(login):
    result = profile(login=login).validate()
    assert result.ok is False
    assert "login_placeholder" in result.codes() or \
        "login_missing" in result.codes()


def test_missing_login_refuses_with_login_missing():
    result = profile(login=None).validate()
    assert result.ok is False
    assert result.codes() == ("login_missing",)


def test_unknown_venue_refuses():
    result = profile(venue="okx").validate()
    assert result.ok is False
    assert result.codes() == ("unknown_venue",)


def test_fundednext_mcp_is_not_a_known_venue():
    # Design section 2 names "fundednext-mcp", but no live file
    # carries it: the FundedNext cleared file and evaluator config
    # both say venue "mt5". It is refused, not silently accepted.
    result = profile(venue="fundednext-mcp").validate()
    assert result.ok is False
    assert result.codes() == ("unknown_venue",)


def test_match_trader_is_a_known_venue():
    result = profile(venue="match-trader").validate()
    assert result.ok is True


def test_missing_venue_refuses():
    result = profile(venue=None).validate()
    assert result.ok is False
    assert result.codes() == ("venue_missing",)


def test_missing_server_refuses():
    result = profile(server="").validate()
    assert result.ok is False
    assert result.codes() == ("server_missing",)


def test_unknown_execution_mode_refuses():
    result = profile(execution_mode="semi-auto").validate()
    assert result.ok is False
    assert result.codes() == ("unknown_execution_mode",)


def test_missing_execution_mode_refuses():
    result = profile(execution_mode=None).validate()
    assert result.ok is False
    assert result.codes() == ("execution_mode_missing",)


def test_stored_symbols_refuse():
    result = profile(symbols_offered=["BTCUSD"]).validate()
    assert result.ok is False
    assert result.codes() == ("symbols_offered_stored",)


def test_missing_owner_limits_refuse():
    result = profile(limits_owner=None).validate()
    assert result.ok is False
    assert result.codes() == ("limits_owner_missing",)


def test_non_object_owner_limits_refuse():
    result = profile(limits_owner="1%").validate()
    assert result.ok is False
    assert result.codes() == ("limits_owner_invalid",)


def test_owner_limits_incomplete_refuse():
    result = profile(limits_owner={"per_trade_pct": 1.0}).validate()
    assert result.ok is False
    assert result.codes() == ("limits_owner_invalid",)


@pytest.mark.parametrize("field,value,code", [
    ("per_trade_pct", 2.0, "limits_owner_per_trade_above_cap"),
    ("daily_pct", 5.0, "limits_owner_daily_above_cap"),
    ("trailing_dd_pct", 15.0, "limits_owner_trailing_above_cap"),
])
def test_owner_limits_above_the_standing_caps_refuse(field, value, code):
    owner = dict(BASE["limits_owner"])
    owner[field] = value
    result = profile(limits_owner=owner).validate()
    assert result.ok is False
    assert result.codes() == (code,)


def test_stricter_owner_limits_pass():
    # Stricter owner limits need matching stricter sizing: a 1%
    # sizing risk against a 0.5% owner limit is rightly refused.
    owner = {"per_trade_pct": 0.5, "daily_pct": 2.0, "trailing_dd_pct": 8.0}
    sizing = dict(BASE["sizing_base"])
    sizing["risk_per_trade_pct"] = 0.5
    assert profile(
        limits_owner=owner, sizing_base=sizing).validate().ok is True


def test_provider_limits_unknown_is_recorded_not_refused():
    result = profile(limits_provider=None).validate()
    assert result.ok is True
    assert result.unknowns == ("limits_provider",)


@pytest.mark.parametrize("provider", [
    {},
    {"daily_pct": "5%"},
    {"overall_pct": 0},
    {"overall_pct": 101.0},
])
def test_malformed_provider_limits_refuse(provider):
    result = profile(limits_provider=provider).validate()
    assert result.ok is False
    assert result.codes() == ("limits_provider_invalid",)


def test_missing_sizing_base_refuses():
    result = profile(sizing_base=None).validate()
    assert result.ok is False
    assert result.codes() == ("sizing_base_missing",)


def test_sizing_base_unknown_basis_refuses():
    sizing = dict(BASE["sizing_base"])
    sizing["basis"] = "balance"
    result = profile(sizing_base=sizing).validate()
    assert result.ok is False
    assert result.codes() == ("sizing_base_unknown_basis",)


def test_sizing_risk_above_owner_cap_refuses():
    sizing = dict(BASE["sizing_base"])
    sizing["risk_per_trade_pct"] = 2.0
    result = profile(sizing_base=sizing).validate()
    assert result.ok is False
    assert result.codes() == ("sizing_risk_above_owner_cap",)


def test_sizing_risk_above_owner_limit_but_below_standing_cap_refuses():
    owner = dict(BASE["limits_owner"])
    owner["per_trade_pct"] = 0.5
    sizing = dict(BASE["sizing_base"])
    sizing["risk_per_trade_pct"] = 1.0
    result = profile(limits_owner=owner, sizing_base=sizing).validate()
    assert result.ok is False
    assert result.codes() == ("sizing_risk_above_owner_cap",)


def test_stricter_sizing_risk_passes():
    sizing = dict(BASE["sizing_base"])
    sizing["risk_per_trade_pct"] = 0.5
    assert profile(sizing_base=sizing).validate().ok is True


def test_missing_session_refuses():
    result = profile(session=None).validate()
    assert result.ok is False
    # With no session the null-cleared-file allowance cannot apply
    # either (it needs a monitoring-only session), so both fire.
    assert result.codes() == (
        "cleared_file_required", "session_missing")


def test_session_malformed_start_refuses():
    result = profile(session={
        "start": "tomorrow",
        "end": "2026-12-10T12:00:00Z",
        "mode": "monitoring-only"}).validate()
    assert result.ok is False
    assert result.codes() == ("session_malformed",)


def test_session_end_not_after_start_refuses():
    result = profile(session={
        "start": "2026-12-10T12:00:00Z",
        "end": "2026-12-09T12:00:00Z",
        "mode": "monitoring-only"}).validate()
    assert result.ok is False
    assert result.codes() == ("session_window_invalid",)


def test_session_unknown_mode_refuses():
    result = profile(session={
        "start": "2026-12-09T12:00:00Z",
        "end": "2026-12-10T12:00:00Z",
        "mode": "live"}).validate()
    assert result.ok is False
    # An unknown mode is not monitoring-only, so the null cleared
    # file is refused alongside it.
    assert result.codes() == (
        "cleared_file_required", "session_mode_unknown")


def test_session_open_ended_has_no_session_reason():
    result = profile(session={
        "start": "2026-12-01T00:00:00Z", "end": None,
        "mode": "trading"}).validate()
    # Trading + null cleared file still refuses (cleared_file rule),
    # but the open-ended session itself is fine: no session reason.
    assert "session_malformed" not in result.codes()
    assert "session_window_invalid" not in result.codes()
    assert result.codes() == ("cleared_file_required",)


@pytest.mark.parametrize("competition_id", ["67", 0, -3, True])
def test_bad_competition_id_refuses(competition_id):
    result = profile(competition_id=competition_id).validate()
    assert result.ok is False
    assert result.codes() == ("competition_id_invalid",)


# ---------------------------------------------------------------------------
# (b, continued) cleared-file rules
# ---------------------------------------------------------------------------

def _write_cleared(tmp_path, data, name="cleared.json"):
    path = tmp_path / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


def test_null_cleared_file_allowed_for_monitoring_only_advisory():
    assert valid().validate().ok is True


def test_null_cleared_file_refused_for_trading_session():
    result = profile(session={
        "start": "2026-12-09T12:00:00Z",
        "end": "2026-12-10T12:00:00Z",
        "mode": "trading"}).validate()
    assert result.ok is False
    assert result.codes() == ("cleared_file_required",)


def test_null_cleared_file_refused_for_auto_mode():
    result = profile(execution_mode="auto").validate()
    assert result.ok is False
    assert result.codes() == ("cleared_file_required",)


def test_cleared_file_from_another_venue_refuses(tmp_path):
    # Same server as the profile, so only the venue rule fires.
    other = _write_cleared(tmp_path, {
        "account": "101377873", "broker": "FundingPips",
        "venue": "match-trader", "server": "FundedNext-Server3",
        "cleared": []})
    result = profile(cleared_file=other).validate()
    assert result.ok is False
    assert result.codes() == ("cleared_file_venue_mismatch",)


def test_cleared_file_matching_venue_but_wrong_server_refuses(tmp_path):
    wrong_server = _write_cleared(tmp_path, {
        "account": "35609990", "broker": "FundedNext",
        "venue": "mt5", "server": "FundedNext-Server9",
        "cleared": []})
    result = profile(cleared_file=wrong_server).validate()
    assert result.ok is False
    assert result.codes() == ("cleared_file_server_mismatch",)


def test_cleared_file_unscoped_refuses(tmp_path):
    unscoped = _write_cleared(tmp_path, {"cleared": []})
    result = profile(cleared_file=unscoped).validate()
    assert result.ok is False
    assert result.codes() == ("cleared_file_unscoped",)


def test_cleared_file_missing_refuses(tmp_path):
    missing = str(tmp_path / "does-not-exist.json")
    result = profile(cleared_file=missing).validate()
    assert result.ok is False
    assert result.codes() == ("cleared_file_missing",)


def test_cleared_file_unreadable_refuses(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    result = profile(cleared_file=str(bad)).validate()
    assert result.ok is False
    assert result.codes() == ("cleared_file_unreadable",)


def test_cleared_file_matching_venue_and_server_passes(tmp_path):
    own = _write_cleared(tmp_path, {
        "account": "35609990", "broker": "FundedNext",
        "venue": "mt5", "server": "FundedNext-Server3",
        "cleared": []})
    assert profile(cleared_file=own).validate().ok is True


def test_cleared_file_server_spacing_variant_accepted(tmp_path):
    # The terminal reports "FundedNext-Server 3"; the file writes
    # "FundedNext-Server3" — whitespace is not identity.
    own = _write_cleared(tmp_path, {
        "account": "35609990", "broker": "FundedNext",
        "venue": "mt5", "server": "FundedNext-Server 3",
        "cleared": []})
    assert profile(cleared_file=own).validate().ok is True


def test_relative_cleared_file_resolves_against_registry_dir(tmp_path):
    own = _write_cleared(tmp_path, {
        "account": "35609990", "broker": "FundedNext",
        "venue": "mt5", "server": "FundedNext-Server3",
        "cleared": []})
    name = Path(own).name
    result = profile(cleared_file=name).validate(base_dir=tmp_path)
    assert result.ok is True


# ---------------------------------------------------------------------------
# (d) loader
# ---------------------------------------------------------------------------

def _write_registry(tmp_path, profiles, version=1):
    path = tmp_path / "account_profiles.json"
    path.write_text(
        json.dumps({"version": version, "profiles": profiles}),
        encoding="utf-8")
    return path


def test_load_registry_lists_the_shipped_profiles():
    assert ap.list_profiles(DEFAULT_REGISTRY_PATH) == [
        "okx-demo", "wednesday-2026-12-09"]


def test_load_unknown_profile_names_the_known_ones():
    with pytest.raises(ProfileError, match="wednesday-2026-12-09"):
        ap.load_profile("no-such-profile", DEFAULT_REGISTRY_PATH)


def test_load_registry_missing_file_raises(tmp_path):
    with pytest.raises(ProfileError, match="unreadable"):
        ap.load_registry(tmp_path / "missing.json")


def test_load_registry_corrupt_json_raises(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{nope", encoding="utf-8")
    with pytest.raises(ProfileError, match="corrupt"):
        ap.load_registry(bad)


def test_load_registry_wrong_version_raises(tmp_path):
    path = _write_registry(tmp_path, {"x": dict(BASE)}, version=2)
    with pytest.raises(ProfileError, match="version"):
        ap.load_registry(path)


def test_load_registry_empty_profiles_raises(tmp_path):
    path = _write_registry(tmp_path, {})
    with pytest.raises(ProfileError, match="profiles"):
        ap.load_registry(path)


def test_from_dict_unknown_field_raises():
    data = dict(BASE)
    data["program"] = "Wednesday Clash"
    with pytest.raises(ProfileError, match="unknown field"):
        AccountProfile.from_dict(data, "test")


def test_from_dict_stored_dd_rule_raises():
    data = dict(BASE)
    data["dd_rule"] = {"kind": "trailing", "pct": 10.0}
    with pytest.raises(ProfileError, match="dd_rule"):
        AccountProfile.from_dict(data, "test")


def test_from_dict_non_object_raises():
    with pytest.raises(ProfileError, match="not an object"):
        AccountProfile.from_dict(["venue"], "test")


# ---------------------------------------------------------------------------
# (e) live check (fake mt5)
# ---------------------------------------------------------------------------

def test_live_check_happy_path_discovers_symbols():
    check = ap.verify_against_terminal(
        valid(), terminal_path=r"C:\mt5\terminal64.exe",
        mt5=FakeMt5())
    assert check.ok is True
    assert check.login == "35609990"
    assert check.server == "FundedNext-Server3"
    assert check.discovered_symbols == ("AUDUSD", "EURUSD", "XAUUSD")
    assert check.codes() == ()


def test_live_check_placeholder_refuses_before_touching_terminal():
    # The shipped Wednesday profile is trading-ready now, so the
    # placeholder refusal is covered with a synthetic placeholder
    # profile instead of the Wednesday one.
    mt5 = FakeMt5()
    check = ap.verify_against_terminal(
        profile(login="<login>"), terminal_path=r"C:\mt5\terminal64.exe",
        mt5=mt5)
    assert check.ok is False
    assert check.codes() == ("login_placeholder",)
    assert mt5.calls == []


def test_live_check_missing_terminal_path_refuses():
    check = ap.verify_against_terminal(valid(), mt5=FakeMt5())
    assert check.ok is False
    assert check.codes() == ("terminal_path_missing",)


def test_live_check_wrong_login_refuses():
    check = ap.verify_against_terminal(
        valid(), terminal_path=r"C:\mt5\terminal64.exe",
        mt5=FakeMt5(login="99999999"))
    assert check.ok is False
    assert check.codes() == ("wrong_login",)


def test_live_check_wrong_server_refuses():
    check = ap.verify_against_terminal(
        valid(), terminal_path=r"C:\mt5\terminal64.exe",
        mt5=FakeMt5(server="Other-Server"))
    assert check.ok is False
    assert check.codes() == ("wrong_server",)


def test_live_check_server_spacing_variant_accepted():
    check = ap.verify_against_terminal(
        valid(), terminal_path=r"C:\mt5\terminal64.exe",
        mt5=FakeMt5(server="FundedNext-Server 3"))
    assert check.ok is True


def test_live_check_init_failure_refuses():
    check = ap.verify_against_terminal(
        valid(), terminal_path=r"C:\mt5\terminal64.exe",
        mt5=FakeMt5(init_ok=False))
    assert check.ok is False
    assert check.codes() == ("terminal_init_failed",)


def test_live_check_no_login_refuses():
    check = ap.verify_against_terminal(
        valid(), terminal_path=r"C:\mt5\terminal64.exe",
        mt5=FakeMt5(info_present=False))
    assert check.ok is False
    assert check.codes() == ("no_login",)


def test_live_check_symbols_discover_failure_refuses():
    check = ap.verify_against_terminal(
        valid(), terminal_path=r"C:\mt5\terminal64.exe",
        mt5=FakeMt5(symbols_ok=False))
    assert check.ok is False
    assert check.codes() == ("symbols_discover_failed",)


# ---------------------------------------------------------------------------
# (f) CLI
# ---------------------------------------------------------------------------

def test_cli_list_exits_zero(capsys):
    assert ap.main([
        "--registry", str(DEFAULT_REGISTRY_PATH), "--list"]) == 0
    assert "wednesday-2026-12-09" in capsys.readouterr().out


def test_cli_validate_wednesday_exits_zero(capsys):
    assert ap.main([
        "--registry", str(DEFAULT_REGISTRY_PATH),
        "--profile", "wednesday-2026-12-09", "--validate"]) == 0
    assert "valid: yes" in capsys.readouterr().out


def test_cli_validate_valid_profile_exits_zero(tmp_path, capsys):
    registry = _write_registry(
        tmp_path, {"fundednext": dict(BASE)})
    assert ap.main([
        "--registry", str(registry),
        "--profile", "fundednext", "--validate"]) == 0
    assert "valid: yes" in capsys.readouterr().out


def test_cli_verify_live_placeholder_exits_two_without_mt5(tmp_path, capsys):
    # The placeholder refuses before any terminal is touched, so
    # this runs on Linux with no MetaTrader5 installed. The shipped
    # Wednesday profile is trading-ready now, so the placeholder
    # profile is synthetic (written to a tmp registry).
    registry = _write_registry(
        tmp_path, {"placeholder": dict(BASE, login="<login>")})
    assert ap.main([
        "--registry", str(registry),
        "--profile", "placeholder",
        "--verify-live",
        "--terminal-path", r"C:\mt5\terminal64.exe"]) == 2
    assert "login_placeholder" in capsys.readouterr().out


def test_cli_unknown_profile_exits_two(capsys):
    assert ap.main([
        "--registry", str(DEFAULT_REGISTRY_PATH),
        "--profile", "no-such-profile", "--validate"]) == 2
    assert "profile error" in capsys.readouterr().err
