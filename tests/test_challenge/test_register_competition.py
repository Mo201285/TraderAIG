"""Generalised enrolment: register_competition accepts every type.

These tests pin the generalisation: the type choices come from the
policy module (no drift), the provider/server resolve per type, and
an apply writes only the parameterised values -- with fakes, so no
live account, no vault, and no password anywhere near a report or
a file.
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
    assert set(COMPETITION_TYPES) == {"monthly", "wednesday"}


# -- provider / server resolve per type ------------------------------


@pytest.mark.parametrize("ctype", ["monthly", "wednesday"])
def test_fortraders_types_default_to_fttrading_server(ctype):
    args = _args(["--program", "P", "--login", "1",
                  "--competition-type", ctype,
                  "--effective-from", "2026-12-07T02:01",
                  "--effective-until", "2026-12-14T02:01"])
    provider, server = rc._resolve_provider_server(args)
    assert provider == "For Traders"
    assert server == "FTTrading-Server"


def test_explicit_provider_and_server_always_win():
    args = _args(["--program", "December Clash", "--login", "1",
                  "--competition-type", "monthly",
                  "--provider", "Other-Provider", "--server", "Other-Server-1",
                  "--effective-from", "2026-12-01T12:00+00:00",
                  "--effective-until", "2026-12-31T21:00+00:00"])
    provider, server = rc._resolve_provider_server(args)
    assert provider == "Other-Provider"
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


def test_explicit_policy_version_wins():
    args = _args(["--program", "December Clash", "--login", "1",
                  "--competition-type", "monthly",
                  "--effective-from", "2026-12-01T12:00+00:00",
                  "--effective-until", "2026-12-31T21:00+00:00",
                  "--policy-version", "2026-12-v9"])
    assert rc._resolve_policy_version(args) == "2026-12-v9"


def test_policy_version_needs_a_window_or_an_explicit_version():
    args = _args(["--program", "December Clash", "--login", "1",
                  "--competition-type", "monthly"])
    with pytest.raises(SystemExit) as exc:
        rc._resolve_policy_version(args)
    assert "--policy-version is required" in str(exc.value)


# -- dry runs ------------------------------------------


def test_dry_run_monthly_writes_nothing():
    # A monthly dry run reports program, version, size and symbols --
    # and writes nothing (no policy, binding, account, or credentials).
    template = build_wednesday_clash_policy(account_size=10000.0)
    challenge = _FakeChallenge(template=template)
    repo = _FakeRepo()
    creds = _FakeCreds()
    args = _args(["--program", "December Clash", "--login", "1705779",
                  "--competition-type", "monthly",
                  "--effective-from", "2026-12-01T12:00+00:00",
                  "--effective-until", "2026-12-31T21:00+00:00",
                  "--policy-version", "2026-12-v1"])
    report = rc.register(args, PASSWORD, challenge=challenge,
                         repo=repo, creds=creds)

    assert report["dry_run"] is True
    assert report["provider"] == "For Traders"
    assert report["server"] == "FTTrading-Server"
    assert report["policy_version"] == "2026-12-v1"
    assert report["account_size"] == 10000.0
    assert len(report["symbols"]) == 31
    assert repo.calls == []
    assert creds.calls == []
    assert all(call[0] == "resolve_ex" for call in challenge.calls), \
        "a dry run reads the template but registers nothing"
    assert PASSWORD not in repr(report)


def test_monthly_still_requires_the_window_end():
    challenge = _FakeChallenge()
    args = _args(["--program", "December Clash", "--login", "1",
                  "--competition-type", "monthly",
                  "--effective-from", "2026-12-01T12:00+00:00"])
    with pytest.raises(SystemExit) as exc:
        rc.register(args, PASSWORD, challenge=challenge,
                    repo=_FakeRepo(), creds=_FakeCreds())
    assert "--effective-until is required" in str(exc.value)


# -- apply: only the parameterised values are written ------------------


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
