"""Generalised enrolment: register_competition accepts every type.

The policy module has known four competition types since the 24/7
build, but the registration script only accepted monthly/wednesday,
so a The5ers or 24/7 account could not be enrolled through the
operator tool at all -- and its provider/server defaults were For
Traders for every type, so a The5ers registration silently recorded
the wrong server unless the operator remembered both flags.

These tests pin the generalisation: the type choices come from the
policy module (no drift), the provider/server resolve per type, the
24/7 policy version derives from the cycle start date (no collision
across cycles), the The5ers window is open-ended, and an apply writes
only the parameterised values -- with fakes, so no live account, no
vault, and no password anywhere near a report or a file.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from challenge.competition_policies import (  # noqa: E402
    COMPETITION_TYPES,
    build_wednesday_clash_policy,
)
from challenge.state_machine import ChallengeState  # noqa: E402
from scripts import register_competition as rc  # noqa: E402

PASSWORD = "test-only-password-1"


class _FakeChallenge:
    """A challenge service that records calls and never writes."""

    def __init__(self, template=None):
        self.template = template
        self.calls = []

    def resolve_ex(self, provider, program, server=None,
                   ignore_window=False):
        self.calls.append(("resolve_ex", provider, program, server))
        return SimpleNamespace(policy=self.template)

    def register_policy(self, policy):
        self.calls.append(("register_policy", policy.key))
        return {"registered": True, "key": policy.key,
                "policy_version": policy.policy_version,
                "is_fully_specified": policy.is_fully_specified,
                "missing_rules": policy.missing_rules()}

    def bind_program(self, login, provider=None, program=None,
                     server=None, source=None):
        self.calls.append(("bind_program", login, provider, program,
                           server))
        return {"bound": True, "program": program, "in_force": True}

    def machine(self, account_id):
        self.calls.append(("machine", account_id))
        return SimpleNamespace(state=ChallengeState.ONBOARDING)

    def transition(self, account_id, state, reason=None, actor=None):
        self.calls.append(("transition", account_id, state))
        return {"applied": True, "state": "active"}


class _FakeRepo:
    """An account registry that records the row it would write."""

    def __init__(self):
        self.calls = []

    def register(self, **kwargs):
        self.calls.append(kwargs)
        return {"account_id": "acc-test-1"}


class _FakeCreds:
    """A credential service that records the fields it would store."""

    def __init__(self):
        self.calls = []

    def set_credentials(self, venue, account_id, fields):
        self.calls.append((venue, account_id, dict(fields)))
        return {"fields": sorted(fields), "complete": True}


def _args(argv):
    return rc._parse_args(argv)


# -- the parser accepts every type the policy module knows ----------


@pytest.mark.parametrize("ctype", list(COMPETITION_TYPES))
def test_parse_args_accepts_every_known_type(ctype):
    args = _args(["--program", "P", "--login", "1",
                  "--competition-type", ctype,
                  "--effective-from", "2026-12-07T02:01",
                  "--effective-until", "2026-12-14T02:01"])
    assert args.competition_type == ctype


def test_parse_args_rejects_an_unknown_type():
    with pytest.raises(SystemExit):
        _args(["--program", "P", "--login", "1",
               "--competition-type", "fortnightly",
               "--effective-from", "2026-12-07T02:01",
               "--effective-until", "2026-12-14T02:01"])


def test_type_choices_come_from_the_policy_module():
    """The script cannot drift from the policy builders again."""
    assert rc._competition_type_choices() == tuple(COMPETITION_TYPES)
    assert set(COMPETITION_TYPES) == {
        "monthly", "wednesday", "the5ers", "24/7"}


# -- provider / server resolve per type ------------------------------


def test_the5ers_defaults_to_its_own_provider_and_server():
    args = _args(["--program", "The5ers", "--login", "12652979",
                  "--competition-type", "the5ers",
                  "--effective-from", "2026-12-02T14:00"])
    provider, server = rc._resolve_provider_server(args)
    assert provider == "The5ers"
    assert server == "FivePercentOnline-Experience"


@pytest.mark.parametrize("ctype", ["monthly", "wednesday", "24/7"])
def test_fortraders_types_default_to_fttrading_server(ctype):
    args = _args(["--program", "P", "--login", "1",
                  "--competition-type", ctype,
                  "--effective-from", "2026-12-07T02:01",
                  "--effective-until", "2026-12-14T02:01"])
    provider, server = rc._resolve_provider_server(args)
    assert provider == "For Traders"
    assert server == "FTTrading-Server"


def test_explicit_provider_and_server_always_win():
    args = _args(["--program", "The5ers", "--login", "12652979",
                  "--competition-type", "the5ers",
                  "--provider", "The5ers", "--server", "Other-Server-1",
                  "--effective-from", "2026-12-02T14:00"])
    provider, server = rc._resolve_provider_server(args)
    assert provider == "The5ers"
    assert server == "Other-Server-1"


def test_unknown_type_refuses_instead_of_defaulting():
    args = SimpleNamespace(competition_type="fortnightly",
                           provider=None, server=None)
    with pytest.raises(SystemExit) as exc:
        rc._resolve_provider_server(args)
    assert "unknown competition type" in str(exc.value)


# -- policy version derivation ----------------------------------------


def test_policy_version_derives_from_the_month():
    args = _args(["--program", "December Clash", "--login", "1",
                  "--competition-type", "monthly",
                  "--effective-from", "2026-12-01T12:00+00:00",
                  "--effective-until", "2026-12-31T21:00+00:00"])
    assert rc._resolve_policy_version(args) == "2026-12-v1"


def test_247_policy_version_derives_from_the_cycle_date():
    """A monthly-shaped version would collide across 24/7 cycles:
    the policy key carries no window, so the date is the version."""
    for start, expected in (
            ("2026-12-07T02:01", "2026-12-07-v1"),
            ("2026-12-14T02:01", "2026-12-14-v1"),
            ("2026-12-21T02:01", "2026-12-21-v1")):
        args = _args(["--program", "24/7 Clash", "--login", "1",
                      "--competition-type", "24/7",
                      "--effective-from", start,
                      "--effective-until", "2026-12-14T02:01"])
        assert rc._resolve_policy_version(args) == expected


def test_explicit_policy_version_wins():
    args = _args(["--program", "24/7 Clash", "--login", "1",
                  "--competition-type", "24/7",
                  "--effective-from", "2026-12-07T02:01",
                  "--effective-until", "2026-12-14T02:01",
                  "--policy-version", "2026-12-07-v9"])
    assert rc._resolve_policy_version(args) == "2026-12-07-v9"


def test_policy_version_needs_a_window_or_an_explicit_version():
    args = _args(["--program", "The5ers", "--login", "12652979",
                  "--competition-type", "the5ers"])
    with pytest.raises(SystemExit) as exc:
        rc._resolve_policy_version(args)
    assert "--policy-version is required" in str(exc.value)


# -- dry runs: the5ers + 24/7 ------------------------------------------


def test_dry_run_the5ers_is_open_ended_and_reports_the_guard():
    """No --effective-until: the The5ers window is open-ended, and the
    report says the one-position guard is required without setting it."""
    challenge = _FakeChallenge()
    args = _args(["--program", "The5ers", "--login", "12652979",
                  "--competition-type", "the5ers",
                  "--effective-from", "2026-12-02T14:00",
                  "--policy-version", "2026-12-v1"])
    report = rc.register(args, PASSWORD, challenge=challenge,
                         repo=_FakeRepo(), creds=_FakeCreds())

    assert report["dry_run"] is True
    assert report["provider"] == "The5ers"
    assert report["server"] == "FivePercentOnline-Experience"
    assert report["policy_version"] == "2026-12-v1"
    assert report["account_size"] == 0.0  # unknown, never guessed
    assert report["one_position_only_required"] is True
    assert "risk_policy_flag" in report["would"]
    assert "one_position_only=true" in report["would"]["risk_policy_flag"]
    assert report["symbols"] == []  # empty allow-list, fail-closed
    assert "max_leverage" in report["policy_missing_rules"]
    assert challenge.calls == [], "a dry run writes nothing"
    assert PASSWORD not in repr(report)


def test_dry_run_247_uses_the_cycle_version_and_the_23_symbols():
    challenge = _FakeChallenge()
    args = _args(["--program", "24/7 Clash", "--login", "1",
                  "--competition-type", "24/7",
                  "--effective-from", "2026-12-07T02:01",
                  "--effective-until", "2026-12-14T02:01"])
    report = rc.register(args, PASSWORD, challenge=challenge,
                         repo=_FakeRepo(), creds=_FakeCreds())

    assert report["dry_run"] is True
    assert report["provider"] == "For Traders"
    assert report["server"] == "FTTrading-Server"
    assert report["policy_version"] == "2026-12-07-v1"
    assert report["account_size"] == 100000.0
    assert len(report["symbols"]) == 23
    assert report["one_position_only_required"] is False
    assert challenge.calls == [], "a dry run writes nothing"
    assert PASSWORD not in repr(report)


def test_non_the5ers_still_requires_the_window_end():
    challenge = _FakeChallenge()
    args = _args(["--program", "24/7 Clash", "--login", "1",
                  "--competition-type", "24/7",
                  "--effective-from", "2026-12-07T02:01"])
    with pytest.raises(SystemExit) as exc:
        rc.register(args, PASSWORD, challenge=challenge,
                    repo=_FakeRepo(), creds=_FakeCreds())
    assert "--effective-until is required" in str(exc.value)


# -- apply: only the parameterised values are written ------------------


def test_apply_the5ers_writes_the5ers_values(tmp_path):
    challenge = _FakeChallenge()
    repo = _FakeRepo()
    creds = _FakeCreds()
    competitions_file = tmp_path / "competitions.json"
    args = _args(["--program", "The5ers", "--login", "12652979",
                  "--competition-type", "the5ers",
                  "--effective-from", "2026-12-02T14:00",
                  "--policy-version", "2026-12-v1",
                  "--owner", "op-1",
                  "--competitions-file", str(competitions_file),
                  "--apply"])
    report = rc.register(args, PASSWORD, challenge=challenge,
                         repo=repo, creds=creds)

    assert report["account_id"] == "acc-test-1"
    assert report["one_position_only_required"] is True
    assert report["challenge_state"]["applied"] is True
    assert repo.calls[0]["venue_server"] == "FivePercentOnline-Experience"
    assert repo.calls[0]["provider"] == "The5ers"
    assert repo.calls[0]["venue_login"] == "12652979"
    assert creds.calls[0][2]["server"] == "FivePercentOnline-Experience"
    assert ("bind_program", "12652979", "The5ers", "The5ers",
            "FivePercentOnline-Experience") in challenge.calls
    managed = json.loads(competitions_file.read_text(encoding="utf-8"))
    entry = managed["accounts"][0]
    assert entry["competition_type"] == "the5ers"
    assert entry["server"] == "FivePercentOnline-Experience"
    assert entry["login"] == "12652979"
    assert entry["enabled"] is True
    assert PASSWORD not in repr(report)
    assert PASSWORD not in competitions_file.read_text(encoding="utf-8")


def test_apply_monthly_still_uses_fortraders_defaults(tmp_path):
    """The generalisation changes nothing for the existing types."""
    template = build_wednesday_clash_policy(account_size=10000.0)
    challenge = _FakeChallenge(template=template)
    repo = _FakeRepo()
    creds = _FakeCreds()
    competitions_file = tmp_path / "competitions.json"
    args = _args(["--program", "December Clash", "--login", "1705779",
                  "--competition-type", "monthly",
                  "--effective-from", "2026-12-01T12:00+00:00",
                  "--effective-until", "2026-12-31T21:00+00:00",
                  "--policy-version", "2026-12-v1",
                  "--owner", "op-1",
                  "--competitions-file", str(competitions_file),
                  "--apply"])
    report = rc.register(args, PASSWORD, challenge=challenge,
                         repo=repo, creds=creds)

    assert report["provider"] == "For Traders"
    assert report["server"] == "FTTrading-Server"
    assert report["one_position_only_required"] is False
    assert repo.calls[0]["venue_server"] == "FTTrading-Server"
    managed = json.loads(competitions_file.read_text(encoding="utf-8"))
    assert managed["accounts"][0]["competition_type"] == "monthly"


# -- no singleton login anywhere in the enrolment path -------------------


def test_enrolment_script_names_no_singleton_login():
    """The enrolment path takes --login; no account number is baked
    into its logic. (Docstring examples may name real logins; the
    rule is about defaults and code paths, not examples.)"""
    source = Path(rc.__file__).read_text(encoding="utf-8")
    assert "1394844" not in source  # the old singleton, gone
    with pytest.raises(SystemExit):
        rc._parse_args(["--program", "December Clash",
                        "--competition-type", "monthly",
                        "--effective-from", "2026-12-01T12:00+00:00",
                        "--effective-until", "2026-12-31T21:00+00:00"])
