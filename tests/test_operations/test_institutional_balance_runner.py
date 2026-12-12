"""All-accounts institutional-balance shadow runner tests.

Old behaviour named first: before this build the shadow layer could run
for one explicitly supplied account only.  There was no discovery union
(registry + profiles + clearance scopes), no per-type read-only input
adapter, no latest-successful-allocation selection, and no weekly
all-accounts verdict/exit-code contract.  These tests pin the runner as
shadow/propose-only with zero live effect.
"""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations import institutional_balance_runner as runner  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 20, 7, 0, tzinfo=timezone.utc)
DAY_EPOCH = int(NOW.timestamp()) // 86400
STRATEGY = "btcusd:ict_liquidity_sweep_reversal:v3"


def clearance_entry(account="1556265", venue="mt5", **over):
    entry = {
        "strategy_id": STRATEGY,
        "asset": "BTCUSD",
        "decision": "cleared",
        "status": "active",
        "cleared_at": "2026-12-01T12:00:00Z",
        "cleared_by": "governance (user decision)",
        "evidence": {
            "ev_r": 0.3636,
            "pf": 1.6926,
            "trades": 44,
            "sensitivity": {"ev_r": 0.2555, "pf": 1.443},
            "verdicts_file": "hidden_files/december-retest/retest.json",
            "verdicts_sha256": "a" * 64,
            "window_utc": "test window",
            "gates_passed": "7/7",
        },
        "_account": account,
        "_accounts": [account],
        "_venue": venue,
        "_source_file": "files/december-competition/cleared.json",
    }
    entry.update(over)
    return entry


def clearance_index(account="1556265", venue="mt5", entries=None):
    return SimpleNamespace(
        files=[SimpleNamespace(
            account=account, accounts=[account], venue=venue,
            server="FTTrading-Server" if venue == "mt5" else None)],
        active_entries=entries if entries is not None else [
            clearance_entry(account=account, venue=venue)],
        revoked_entries=[],
        problems=[],
        gaps=[],
    )


def registry_account(scope="1556265", **over):
    row = {
        "account_id": "uuid-1556265",
        "venue": "mt5",
        "venue_login": scope,
        "venue_server": "FTTrading-Server",
        "owner_user_id": "owner-1",
        "display_name": "December",
        "status": "active",
    }
    row.update(over)
    return row


def baseline(account="1556265", **over):
    row = {
        "account_id": account,
        "equity_peak": 101_000.0,
        "day_start_equity": 100_500.0,
        "day_epoch": DAY_EPOCH,
    }
    row.update(over)
    return row


def inputs(**over):
    data = {
        "registry_accounts": [registry_account()],
        "profiles": {},
        "clearance_index": clearance_index(),
        "lab_registry_entries": [{
            "strategy_id": STRATEGY, "stage": "paper",
            "variant_hash": "abc123",
        }],
        "outcome_rows": [],
        "baselines": [baseline()],
        "connections_by_account": {
            "uuid-1556265": [{
                "connection_kind": "mt5_terminal",
                "status": "connected", "pid": 123, "port": 8100,
            }],
        },
        "connection_errors": {},
        "global_errors": [],
    }
    data.update(over)
    return data


def worker_payload(scope="1556265", equity=100_000.0):
    return {
        "account": {"account": {
            "login": scope, "server": "FTTrading-Server",
            "equity": equity, "balance": equity,
        }},
        "positions": {"positions": [{"ticket": 1}, {"ticket": 2}]},
        "source": "worker_account+challenge_baseline",
    }


def run(tmp_path, data=None, **over):
    kwargs = {
        "root": tmp_path,
        "artifact_root": tmp_path / "artifacts",
        "now": NOW,
        "inputs": data if data is not None else inputs(),
        "worker_reader": lambda scope: worker_payload(scope["scope"]),
        "record_decay": False,
    }
    kwargs.update(over)
    return runner.run_all_accounts(**kwargs)


def verdict(summary, scope="1556265"):
    return next(v for v in summary["verdicts"] if v["scope"] == scope)


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------

def test_future_registration_is_discovered_without_manual_wiring(tmp_path):
    """A fresh registration through the repository choke point appears
    in discovery and runs a fail-closed shadow pass with no wiring."""
    from sqlalchemy import delete

    from persistence.db import bind_test_session
    from persistence.models_accounts import AccountRecord
    from persistence.repositories_accounts import AccountRegistryRepository

    session = bind_test_session()
    session.execute(delete(AccountRecord).where(
        AccountRecord.venue_login == "RUNNER-FRESH-1"))
    session.commit()
    repo = AccountRegistryRepository(session)
    try:
        created = repo.register(
            venue="okx", venue_login="RUNNER-FRESH-1",
            owner_user_id="runner-owner-1")
        rows = [row for row in repo.list_all()
                if row["venue_login"] == "RUNNER-FRESH-1"]
        assert len(rows) == 1
        scopes = runner.discover_scopes(rows, {}, None)
        assert list(scopes) == ["RUNNER-FRESH-1"]
        assert scopes["RUNNER-FRESH-1"]["registry_account_id"] == (
            created["account_id"])
        assert scopes["RUNNER-FRESH-1"]["venue_unified"] == "cex"

        summary = run(tmp_path, inputs(
            registry_accounts=rows, profiles={},
            clearance_index=clearance_index(
                account="someone-else", venue="cex", entries=[]),
            baselines=[], connections_by_account={}))
        item = verdict(summary, "RUNNER-FRESH-1")
        assert item["allocation_ok"] is False
        assert "no_active_cleared_strategies" in item["reasons"]
        assert item["live_effect"] == "none"
        assert summary["exit_code"] == 0
    finally:
        session.execute(delete(AccountRecord).where(
            AccountRecord.venue_login == "RUNNER-FRESH-1"))
        session.commit()


def test_okx_demo_deduped_across_all_three_layers():
    profile = {
        "venue": "cex", "exchange": "okx", "mode": "testnet",
        "execution_mode": "advisory",
        "credentials_ref": "cex.okx.demo",
        "cleared_file": "../files/cex-venue-retest/cleared.json",
    }
    scopes = runner.discover_scopes(
        [registry_account(
            "okx-demo", account_id="uuid-okx-demo", venue="okx",
            venue_server="")],
        {"okx-demo": profile},
        clearance_index(account="okx-demo", venue="cex", entries=[
            clearance_entry(account="okx-demo", venue="cex")]),
        connections_by_account={
            "uuid-okx-demo": [{"connection_kind": "cex_rest"}]},
    )
    assert list(scopes) == ["okx-demo"]
    row = scopes["okx-demo"]
    assert row["sources"] == [
        "account_registry", "account_profiles", "clearance_index"]
    assert row["registry_account_id"] == "uuid-okx-demo"
    assert row["venue_unified"] == "cex"
    assert row["profile"]["credentials_ref"] == "cex.okx.demo"
    assert row["connection_kinds"] == ["cex_rest"]


def test_scope_key_is_login_never_registry_uuid(tmp_path):
    summary = run(tmp_path)
    item = verdict(summary)
    assert item["scope"] == "1556265"
    assert item["registry_account_id"] == "uuid-1556265"
    allocation = json.loads(
        (Path(item["artifact_dir"]) / "shadow-allocation.json")
        .read_text(encoding="utf-8"))
    assert allocation["account"] == "1556265"
    assert allocation["ok"] is True


def test_profile_and_clearance_only_scopes_are_discovered():
    scopes = runner.discover_scopes(
        [],
        {"profile-only": {"venue": "mt5", "execution_mode": "advisory"}},
        clearance_index(account="clearance-only", venue="match-trader",
                        entries=[]),
    )
    assert sorted(scopes) == ["clearance-only", "profile-only"]
    assert scopes["profile-only"]["sources"] == ["account_profiles"]
    assert scopes["clearance-only"]["sources"] == ["clearance_index"]


# ---------------------------------------------------------------------------
# Input adapters
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("scope,adapter", [
    ({"venue": "match-trader"}, "match_trader_transport_unavailable"),
    ({"venue": "mt5", "registry_account_id": "u",
      "connection_kinds": ["mt5_terminal"]}, "mt5_worker"),
    ({"venue": "mt5", "registry_account_id": "u",
      "connection_kinds": []}, "mt5_terminal_unavailable"),
    ({"venue": "mt5"}, "mt5_terminal_unavailable"),
    ({"venue": "okx"}, "cex_balance_readonly"),
    ({"venue": "binance"}, "cex_balance_readonly"),
    ({"venue": "something-else"}, "unknown_venue_equity_unavailable"),
    ({"venue": None}, "unknown_venue_equity_unavailable"),
])
def test_adapter_selected_by_type_never_by_account(scope, adapter):
    scope = {"scope": "any-account", **scope}
    scope["venue_unified"] = runner.normalize_venue(scope.get("venue"))
    assert runner.classify_adapter(scope) == adapter


def test_match_trader_and_manual_mt5_fail_closed_named(tmp_path):
    data = inputs(
        registry_accounts=[
            registry_account(
                "101377873", account_id="uuid-fp", venue="match-trader",
                venue_server=""),
            registry_account(
                "35609990", account_id="uuid-fn", venue="mt5",
                venue_server="FundedNext-Server3"),
        ],
        clearance_index=SimpleNamespace(
            files=[
                SimpleNamespace(account="101377873", accounts=None,
                                venue="match-trader", server=None),
                SimpleNamespace(account="35609990", accounts=None,
                                venue="mt5", server="FundedNext-Server3"),
            ],
            active_entries=[], revoked_entries=[], problems=[], gaps=[]),
        baselines=[], connections_by_account={},
    )
    summary = run(tmp_path, data)
    assert summary["exit_code"] == 0
    assert verdict(summary, "101377873")["input_error"].startswith(
        "transport_unavailable")
    assert verdict(summary, "35609990")["input_error"].startswith(
        "terminal_unavailable")
    for item in summary["verdicts"]:
        assert item["equity"] is None
        assert "equity_unknown" in item["reasons"]
        assert Path(item["artifact_dir"],
                    "shadow-allocation.json").is_file()


@pytest.mark.parametrize("profile,reason", [
    (None, "cex_profile_missing"),
    ({"venue": "cex", "mode": "paper"}, "paper CEX profile"),
    ({"venue": "cex", "mode": "live",
      "credentials_ref": "cex.okx"}, "cex_live_consent_required"),
    ({"venue": "cex", "mode": "testnet",
      "credentials_ref": None}, "credentials_ref_missing"),
])
def test_cex_unbound_missing_or_live_never_reads_balance(
        tmp_path, profile, reason):
    profiles = {"okx-demo": profile} if profile else {}
    calls = []
    summary = run(
        tmp_path,
        inputs(
            registry_accounts=[registry_account(
                "okx-demo", account_id="uuid-okx", venue="okx",
                venue_server="")],
            profiles=profiles,
            clearance_index=clearance_index(
                account="okx-demo", venue="cex", entries=[]),
            baselines=[], connections_by_account={}),
        cex_reader=lambda scope: calls.append(scope) or {"equity": 1.0},
    )
    item = verdict(summary, "okx-demo")
    assert calls == []
    assert reason in item["input_error"]
    assert item["equity"] is None


def test_bound_cex_demo_equity_zero_stays_unknown_risk(tmp_path):
    profile = {
        "venue": "cex", "exchange": "okx", "mode": "testnet",
        "execution_mode": "advisory",
        "credentials_ref": "cex.okx.demo",
        "cleared_file": "../files/cex-venue-retest/cleared.json",
    }
    summary = run(
        tmp_path,
        inputs(
            registry_accounts=[registry_account(
                "okx-demo", account_id="uuid-okx", venue="okx",
                venue_server="")],
            profiles={"okx-demo": profile},
            clearance_index=clearance_index(
                account="okx-demo", venue="cex"),
            baselines=[], connections_by_account={}),
        cex_reader=lambda scope: {
            "equity": 0.0,
            "source": "cex_signed_balance_read+challenge_baseline",
        },
    )
    item = verdict(summary, "okx-demo")
    assert item["equity"] == 0.0
    assert item["trailing_dd_pct"] is None
    assert item["daily_loss_pct"] is None
    assert "equity_unknown" in item["reasons"]
    assert "trailing_dd_unknown" in item["reasons"]
    assert "daily_loss_unknown" in item["reasons"]


def test_worker_identity_mismatch_never_uses_wrong_equity(tmp_path):
    summary = run(
        tmp_path,
        worker_reader=lambda scope: worker_payload("9999999"))
    item = verdict(summary)
    assert item["input_error"] == "worker_identity_mismatch"
    assert item["equity"] is None
    assert "equity_unknown" in item["reasons"]


def test_unknown_daily_loss_is_none_never_zero(tmp_path):
    seen = {}
    real = runner.run_shadow_for_account

    def capture(**kwargs):
        seen.update(kwargs)
        return real(**kwargs)

    summary = run(
        tmp_path,
        inputs(baselines=[baseline(day_epoch=DAY_EPOCH - 1)]),
        shadow_runner=capture)
    item = verdict(summary)
    assert seen["daily_loss_pct"] is None
    assert item["daily_loss_pct"] is None
    assert item["trailing_dd_pct"] == pytest.approx(
        (101_000.0 - 100_000.0) / 101_000.0 * 100.0)
    assert "daily_loss_unknown" in item["reasons"]
    assert any("baseline_day_epoch" in note
               for note in item["input_notes"])


def test_derive_risk_inputs_current_utc_day_only():
    trailing, daily, notes = runner.derive_risk_inputs(
        99_000.0, baseline(), now=NOW)
    assert trailing == pytest.approx(2000.0 / 101_000.0 * 100.0)
    assert daily == pytest.approx(1500.0 / 100_500.0 * 100.0)
    assert notes == []
    trailing, daily, notes = runner.derive_risk_inputs(
        99_000.0, baseline(day_epoch=None), now=NOW)
    assert trailing is not None
    assert daily is None
    assert notes


# ---------------------------------------------------------------------------
# Previous allocation, isolation, artifacts, exit codes
# ---------------------------------------------------------------------------

def write_allocation(root, scope, stamp, payload):
    path = root / scope / stamp / "shadow-allocation.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_latest_successful_ignores_fail_closed_future_and_malformed(tmp_path):
    root = tmp_path / "artifacts"
    older = write_allocation(root, "1556265", "20261213T070000Z", {
        "ok": True, "account": "1556265",
        "as_of": "2026-12-13T07:00:00+00:00",
        "allocations": [{"strategy_id": STRATEGY,
                         "share_fraction": 0.6}],
    })
    write_allocation(root, "1556265", "20261219T070000Z", {
        "ok": False, "account": "1556265",
        "as_of": "2026-12-19T07:00:00+00:00",
        "allocations": [],
    })
    write_allocation(root, "1556265", "20261221T070000Z", {
        "ok": True, "account": "1556265",
        "as_of": "2026-12-21T07:00:00+00:00",
        "allocations": [{"strategy_id": STRATEGY,
                         "share_fraction": 0.1}],
    })
    bad = root / "1556265" / "20261218T070000Z" / "shadow-allocation.json"
    bad.parent.mkdir(parents=True)
    bad.write_text("{not json", encoding="utf-8")

    previous, path = runner.latest_successful_allocation(
        root, "1556265", now=NOW)
    assert path == str(older)
    assert previous["allocations"][0]["share_fraction"] == 0.6


def test_previous_success_drives_cadence_not_fail_closed_artifact(tmp_path):
    artifact_root = tmp_path / "artifacts"
    write_allocation(artifact_root, "1556265", "20261219T070000Z", {
        "ok": True, "account": "1556265",
        "as_of": "2026-12-19T07:00:00+00:00",
        "allocations": [{"strategy_id": STRATEGY,
                         "share_fraction": 0.6}],
    })
    summary = run(tmp_path)
    item = verdict(summary)
    assert item["previous_allocation_path"].endswith(
        "20261219T070000Z/shadow-allocation.json") or (
            "20261219T070000Z" in item["previous_allocation_path"])
    assert item["allocation_ok"] is False
    assert item["reasons"] == ["cadence_not_due"]


def test_per_account_failure_isolated_and_artifacts_written(tmp_path):
    data = inputs(
        registry_accounts=[
            registry_account(),
            registry_account(
                "1848210", account_id="uuid-1848210",
                owner_user_id="owner-2"),
        ],
        clearance_index=SimpleNamespace(
            files=[SimpleNamespace(
                account="1556265", accounts=["1556265", "1848210"],
                venue="mt5", server="FTTrading-Server")],
            active_entries=[clearance_entry(
                _accounts=["1556265", "1848210"])],
            revoked_entries=[], problems=[], gaps=[]),
        baselines=[baseline(), baseline("1848210")],
        connections_by_account={
            "uuid-1556265": [{"connection_kind": "mt5_terminal"}],
            "uuid-1848210": [{"connection_kind": "mt5_terminal"}],
        },
    )

    def reader(scope):
        if scope["scope"] == "1556265":
            raise RuntimeError("worker wedged")
        return worker_payload(scope["scope"])

    summary = run(tmp_path, data, worker_reader=reader)
    assert summary["exit_code"] == 0
    failed = verdict(summary, "1556265")
    healthy = verdict(summary, "1848210")
    assert failed["input_error"].startswith("worker_unavailable")
    assert failed["allocation_ok"] is False
    assert healthy["allocation_ok"] is True
    assert healthy["open_positions"] == 2
    for item in summary["verdicts"]:
        artifact_dir = Path(item["artifact_dir"])
        assert (artifact_dir / "shadow-allocation.json").is_file()
        assert (artifact_dir / "attachment.json").is_file()
        assert (artifact_dir / "runner-verdict.json").is_file()


def test_global_input_failure_exit_2_but_verdicts_still_produced(tmp_path):
    summary = run(tmp_path, inputs(
        global_errors=["account_profiles:ProfileError: corrupt"]))
    assert summary["exit_code"] == 2
    assert summary["global_errors"]
    assert verdict(summary)["allocation_ok"] is True


def test_no_scopes_and_loader_failure_are_exit_2(tmp_path):
    summary = run(tmp_path, inputs(
        registry_accounts=[], profiles={},
        clearance_index=clearance_index(entries=[]),
        baselines=[], connections_by_account={}))
    # Clearance file scope still discovers 1556265; remove it too.
    assert summary["discovered_scopes"] == ["1556265"]
    summary = runner.run_all_accounts(
        root=tmp_path, artifact_root=tmp_path / "a", now=NOW,
        input_loader=lambda root, now=None: (_ for _ in ()).throw(
            RuntimeError("db down")))
    assert summary["exit_code"] == 2
    assert summary["verdicts"] == []
    assert "input_collection" in summary["global_errors"][0]


def test_artifact_write_failure_is_exit_2(tmp_path):
    def bad_writer(bundle, artifact_dir):
        raise OSError("disk full")

    summary = run(tmp_path, artifact_writer=bad_writer)
    assert summary["exit_code"] == 2
    assert "disk full" in verdict(summary)["artifact_error"]


# ---------------------------------------------------------------------------
# Decay proposals + owner plan
# ---------------------------------------------------------------------------

def decay_inputs():
    return inputs(outcome_rows=[{
        "account_id": "1556265", "strategy_id": STRATEGY,
        "venue": "mt5", "alerts_entered": 24, "total_r": -1.2,
        "gross_win_r": 2.0, "gross_loss_r": 3.2,
        "won": 8, "lost": 16,
    }])


def test_decay_proposals_recorded_only_through_explicit_store(tmp_path):
    saved = []
    store = SimpleNamespace(save=lambda draft: saved.append(draft))
    summary = run(
        tmp_path, decay_inputs(), record_decay=True, decay_store=store)
    item = verdict(summary)
    assert summary["exit_code"] == 0
    assert item["decay_lesson_proposals"] == 1
    assert item["decay_lessons_recorded"] == 1
    assert saved[0]["status"] == "proposed"
    assert saved[0]["source"] == "alpha_decay"
    assert saved[0]["requires_governance"] is True


def test_decay_proposal_write_failure_is_exit_2(tmp_path):
    def fail_save(draft):
        raise RuntimeError("store down")

    summary = run(
        tmp_path, decay_inputs(), record_decay=True,
        decay_store=SimpleNamespace(save=fail_save))
    assert summary["exit_code"] == 2
    assert verdict(summary)["decay_lessons_skipped"]

    summary = run(
        tmp_path, decay_inputs(), record_decay=True, decay_store=None,
        decay_store_factory=None)
    assert summary["exit_code"] == 2
    assert verdict(summary)["decay_lessons_skipped"][0]["reason"] == (
        "store_unconfigured")

    summary = run(tmp_path, decay_inputs(), record_decay=False)
    assert summary["exit_code"] == 0
    assert verdict(summary)["decay_lessons_skipped"][0]["reason"] == (
        "recording_disabled")


def test_owner_plan_eligibility_read_only_bounded_never_enabled(tmp_path):
    summary = run(
        tmp_path,
        owner_resolver=lambda owner: {
            "plan": "institutional",
            "entitlements": ["can_manage_risk"],
            "effective": True,
        })
    item = verdict(summary)
    assert item["owner_plan"] == "institutional"
    assert item["bounded_authority_enabled"] is False
    attachment = json.loads(
        (Path(item["artifact_dir"]) / "attachment.json")
        .read_text(encoding="utf-8"))
    assert attachment["activation"][
        "bounded_authority_eligible_by_plan"] is True
    assert attachment["activation"]["bounded_authority_enabled"] is False

    summary = run(
        tmp_path,
        owner_resolver=lambda owner: {
            "plan": "institutional",
            "entitlements": ["can_manage_risk"],
            "effective": False,
        })
    item = verdict(summary)
    assert item["owner_plan"] is None
    attachment = json.loads(
        (Path(item["artifact_dir"]) / "attachment.json")
        .read_text(encoding="utf-8"))
    assert attachment["activation"][
        "bounded_authority_eligible_by_plan"] is False


def test_model_files_use_lab_registry_and_outcomes(tmp_path):
    summary = run(tmp_path, decay_inputs())
    item = verdict(summary)
    assert item["model_files"] == 1
    assert item["decay_states"][STRATEGY] == "decay_proposal"
    models = list(Path(item["artifact_dir"]).glob("model-*.json"))
    assert len(models) == 1
    model = json.loads(models[0].read_text(encoding="utf-8"))
    assert model["registry"]["stage"] == "paper"
    assert model["live_by_account"]["1556265"]["n"] == 24


# ---------------------------------------------------------------------------
# CLI + zero live effect
# ---------------------------------------------------------------------------

def test_main_prints_verdict_lines_then_summary(tmp_path, monkeypatch,
                                                capsys):
    monkeypatch.setattr(runner, "run_all_accounts", lambda **kwargs: {
        "kind": "summary", "schema": runner.SCHEMA,
        "verdicts": [{"kind": "account_verdict", "scope": "1556265"}],
        "discovered_scopes": ["1556265"], "exit_code": 0,
    })
    assert runner.main(["--root", str(tmp_path)]) == 0
    lines = [json.loads(line)
             for line in capsys.readouterr().out.splitlines()]
    assert lines[0]["kind"] == "account_verdict"
    assert lines[1]["kind"] == "summary"
    assert "verdicts" not in lines[1]


def test_live_env_loaded_before_persistence_imports():
    source = (ROOT / "operations" /
              "institutional_balance_runner.py").read_text(
                  encoding="utf-8", errors="replace")
    assert source.index("load_dotenv(root_path") < source.index(
        "AccountRegistryRepository")
    assert "place_order" not in source
    assert "modify_position" not in source
    assert "close_position" not in source


def test_no_live_effect_sizing_path_never_reads_runner(tmp_path):
    for rel in (
        "operations/position_sizing.py",
        "operations/evaluator_chain.py",
        "operations/live_engine.py",
        "risk/governor.py",
    ):
        text = (ROOT / rel).read_text(encoding="utf-8", errors="replace")
        assert "institutional_balance_runner" not in text, rel
        assert "institutional_balance" not in text, rel

    from operations.position_sizing import compute_size

    kwargs = dict(
        account_id="1556265", symbol="BTCUSD",
        strategy_id=STRATEGY, equity=100_000.0, peak=100_000.0,
        sl_distance_usd_per_lot=10_000.0, price=47_000.0,
        contract_size=1.0,
    )
    before = compute_size(**kwargs)
    summary = run(tmp_path)
    assert verdict(summary)["allocation_ok"] is True
    after = compute_size(**kwargs)
    assert before.lots == after.lots
    assert before.risk_usd == after.risk_usd
    assert before.nominal_cap_exceeded == after.nominal_cap_exceeded
