"""Step 3: profile + empty clearance at linking, legacy migration.

Pins: a linked account gets a validating monitoring-only profile
(standing owner limits, advisory) and a schema-valid empty clearance
file in the same step; re-runs preserve operator edits and adopted
clearance entries; collisions/corruption refuse loudly; the legacy
pass tags ``unknown`` without blocking and completes missing halves,
dry-run writing nothing.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from accounts.provisioning import (  # noqa: E402
    ProvisioningError,
    ensure_profile_and_clearance,
    migrate_legacy_accounts,
    profile_name_for,
)
from accounts.verification import is_stored_unverified  # noqa: E402
from operations.account_profile import load_registry  # noqa: E402
from operations.recommendation_schema import load_clearance_file  # noqa: E402

LOGIN = "7770001"
SERVER = "FTTrading-Server"


@pytest.fixture()
def paths(tmp_path):
    return {"profiles": tmp_path / "config" / "account_profiles.json"}


def _ensure(paths, **overrides):
    kwargs = {"login": LOGIN, "server": SERVER,
              "account_type": "monthly", "plan": "institutional",
              "session_start": "2026-12-01T12:00+00:00",
              "session_end": "2026-12-31T21:00+00:00",
              "limits_provider": {"daily_pct": 5.0, "overall_pct": 10.0},
              "profiles_path": paths["profiles"]}
    kwargs.update(overrides)
    return ensure_profile_and_clearance(**kwargs)


def test_creates_validating_profile_and_empty_clearance(paths):
    report = _ensure(paths)
    assert report["profile"]["action"] == "created"
    assert report["clearance"] == {"action": "created_empty",
                                   "cleared_count": 0}
    assert report["monitoring_only"] is True
    assert report["is_authorisation"] is False

    profiles = load_registry(paths["profiles"])
    profile = profiles[profile_name_for(LOGIN, SERVER)]
    assert profile.venue == "mt5"
    assert profile.login == LOGIN and profile.server == SERVER
    assert profile.execution_mode == "advisory"
    assert profile.is_monitoring_only is True
    assert profile.limits_owner == {
        "per_trade_pct": 1.0, "daily_pct": 3.0,
        "trailing_dd_pct": 10.0}
    assert profile.limits_provider == {"daily_pct": 5.0,
                                       "overall_pct": 10.0}
    result = profile.validate(base_dir=paths["profiles"].parent)
    assert result.ok, result.codes()

    document, notes = load_clearance_file(report["clearance_file"])
    assert document["account"] == LOGIN
    assert document["venue"] == "mt5"
    assert document["server"] == SERVER
    assert document["cleared"] == []
    assert any("clears nothing" in note for note in notes)


def test_rerun_preserves_operator_edits_and_adopted_clearance(paths):
    first = _ensure(paths)
    document = json.loads(paths["profiles"].read_text())
    name = profile_name_for(LOGIN, SERVER)
    document["profiles"][name]["execution_mode"] = "auto"
    document["profiles"][name]["session"] = {
        "mode": "trading", "start": "2026-12-01T12:00+00:00",
        "end": "2026-12-31T21:00+00:00"}
    paths["profiles"].write_text(json.dumps(document, indent=2))
    clearance = json.loads(Path(first["clearance_file"]).read_text())
    clearance["cleared"] = [{
        "strategy_id": "btcusd:ict:v1", "asset": "BTCUSD",
        "family": "ict", "decision": "cleared", "status": "active",
        "cleared_at": "2026-12-15T00:00:00+00:00",
        "cleared_by": "governance", "condition": None,
        "revocation_reason": None, "revoked_at": None,
        "evidence": {
            "bars_m1": 3000, "trades": 40, "win_rate": 0.55,
            "ev_r": 0.2, "pf": 1.4, "max_drawdown_r": 3.0,
            "oos_ev": 0.1, "walkforward": "4/4", "survival": 0.9,
            "gates_passed": "7/7", "sensitivity": {"ev_r": 0.15, "pf": 1.2, "core_ok": True},
            "variant_hash_match": True, "verdicts_file": "v.json",
            "verdicts_sha256": "a" * 64, "window_utc": "2026-11",
        },
    }]
    Path(first["clearance_file"]).write_text(json.dumps(clearance))

    second = _ensure(paths)
    assert second["profile"]["action"] == "existing"
    assert second["clearance"]["action"] == "existing"
    assert second["clearance"]["cleared_count"] == 1
    kept = json.loads(paths["profiles"].read_text())["profiles"][name]
    assert kept["execution_mode"] == "auto"
    assert json.loads(
        Path(first["clearance_file"]).read_text())["cleared"]


def test_missing_cleared_file_pointer_is_completed(paths):
    _ensure(paths)
    document = json.loads(paths["profiles"].read_text())
    name = profile_name_for(LOGIN, SERVER)
    document["profiles"][name]["cleared_file"] = None
    paths["profiles"].write_text(json.dumps(document, indent=2))
    report = _ensure(paths)
    assert report["profile"]["action"] == "completed_cleared_file"
    kept = json.loads(paths["profiles"].read_text())["profiles"][name]
    assert kept["cleared_file"] == report["cleared_file_ref"]


def test_profile_name_collision_refuses(paths):
    _ensure(paths)
    document = json.loads(paths["profiles"].read_text())
    document["profiles"][profile_name_for(LOGIN, SERVER)]["login"] = "999"
    paths["profiles"].write_text(json.dumps(document, indent=2))
    with pytest.raises(ProvisioningError, match="already belongs"):
        _ensure(paths)


def test_corrupt_registry_refuses_instead_of_rewriting(paths):
    paths["profiles"].parent.mkdir(parents=True)
    paths["profiles"].write_text("{not json")
    with pytest.raises(ProvisioningError, match="corrupt"):
        _ensure(paths)
    assert paths["profiles"].read_text() == "{not json"


def test_existing_other_accounts_profile_is_preserved(paths):
    paths["profiles"].parent.mkdir(parents=True)
    paths["profiles"].write_text(json.dumps({
        "version": 1,
        "profiles": {"okx-demo": {"venue": "cex"}},
    }, indent=2))
    _ensure(paths)
    document = json.loads(paths["profiles"].read_text())
    assert document["profiles"]["okx-demo"] == {"venue": "cex"}
    assert profile_name_for(LOGIN, SERVER) in document["profiles"]


class FakeRepo:
    def __init__(self, rows):
        self.rows = rows

    def list_all(self):
        return [dict(row) for row in self.rows]

    def set_verification(self, account_id, record):
        for row in self.rows:
            if row["account_id"] == account_id:
                row["verification"] = dict(record)
                return True
        return False


def _legacy_rows():
    return [
        {"account_id": "a1", "venue": "mt5", "venue_login": LOGIN,
         "venue_server": SERVER, "verification": {}},
        {"account_id": "a2", "venue": "mt5", "venue_login": "8800011",
         "venue_server": "Broker-Server",
         "verification": {"status": "stored_unverified"}},
        {"account_id": "a3", "venue": "cex", "venue_login": "",
         "venue_server": "", "verification": {}},
    ]


def test_legacy_migration_dry_run_writes_nothing(paths):
    repo = FakeRepo(_legacy_rows())
    report = migrate_legacy_accounts(
        repo, profiles_path=paths["profiles"], dry_run=True)
    assert report["tagged_unknown"] == 1
    assert report["provisioned"] == 0
    assert not paths["profiles"].exists()
    assert repo.rows[0]["verification"] == {}


def test_legacy_migration_tags_unknown_and_completes(paths):
    repo = FakeRepo(_legacy_rows())
    audit = []
    report = migrate_legacy_accounts(
        repo, profiles_path=paths["profiles"], dry_run=False,
        audit=lambda *a: audit.append(a))
    assert report["errors"] == 0
    assert report["tagged_unknown"] == 1
    assert report["provisioned"] == 2
    tagged = repo.rows[0]["verification"]
    assert tagged["status"] == "unknown"
    assert tagged["reason"] == "legacy_pre_verification_state"
    # Unknown never blocks: only stored_unverified does.
    assert is_stored_unverified(repo.rows[0]) is False
    # The declared state of the second account is kept untouched.
    assert repo.rows[1]["verification"] == {
        "status": "stored_unverified"}
    profiles = load_registry(paths["profiles"])
    assert profile_name_for(LOGIN, SERVER) in profiles
    assert profile_name_for("8800011", "Broker-Server") in profiles
    assert [row[0] for row in audit] == [
        "account.legacy_migration", "account.legacy_migration"]
    # Idempotent: a second pass tags nothing new.
    again = migrate_legacy_accounts(
        repo, profiles_path=paths["profiles"], dry_run=False)
    assert again["tagged_unknown"] == 0
    assert again["errors"] == 0
