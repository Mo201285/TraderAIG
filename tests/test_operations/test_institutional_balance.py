"""Institutional-balance shadow layer tests.

Old behaviour named first: before this build there was no allocator, no
per-strategy model file, no decay monitor, and no unified attachment --
a fresh registration created an account row with no institutional-balance
approach present, and an Account Profile carried no derived shadow
components.  These tests pin the new shadow/propose-only behaviour and,
critically, that it has zero effect on live sizing.
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations import institutional_balance as ib  # noqa: E402
from operations.account_profile import AccountProfile, ProfileError  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
AS_OF = "2026-12-12T12:00:00+00:00"


def strategy(strategy_id="btcusd:ict_liquidity_sweep_reversal:v3", **over):
    base = {
        "strategy_id": strategy_id,
        "venue": "mt5",
        "status": "active",
        "evidence": {
            "ev_r": 0.3636,
            "pf": 1.6926,
            "trades": 44,
            "win_rate": 0.5227,
            "sensitivity": {"core_ok": True, "ev_r": 0.2555, "pf": 1.443},
            "verdicts_file": "hidden_files/december-retest/retest.json",
            "verdicts_sha256": "a" * 64,
            "window_utc": "test window",
            "gates_passed": "7/7",
            "walkforward": "3/4",
            "survival": 0.944,
            "oos_ev": 0.3933,
            "max_drawdown_r": 2.0,
        },
        "live_rs": [1.0, -1.0, 2.0, -1.0] * 6,
        "cost_r": 0.05,
        "realized_vol": 0.02,
        "target_vol": 0.02,
    }
    base.update(over)
    return base


def clearance_entry(strategy_id="btcusd:ict_liquidity_sweep_reversal:v3",
                    account="1556265", **over):
    base = {
        "strategy_id": strategy_id,
        "asset": "BTCUSD",
        "family": "ict_liquidity_sweep_reversal",
        "decision": "cleared",
        "status": "active",
        "cleared_at": "2026-12-01T12:00:00Z",
        "cleared_by": "governance (user decision)",
        "condition": None,
        "revocation_reason": None,
        "revoked_at": None,
        "evidence": strategy()["evidence"],
        "_account": account,
        "_accounts": [account],
        "_venue": "mt5",
        "_source_file": "files/december-competition/cleared_strategies.json",
    }
    base.update(over)
    return base


def propose(strategies, **over):
    kwargs = {
        "account": {"account_id": "1556265", "venue": "mt5"},
        "strategies": strategies,
        "equity": 100_000.0,
        "trailing_dd_pct": 1.0,
        "as_of": AS_OF,
        "inputs_observed_at": AS_OF,
    }
    kwargs.update(over)
    return ib.propose_allocation(**kwargs)


# ---------------------------------------------------------------------------
# Unified attachment: every account, by construction
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("venue,unified,manual", [
    ("mt5", "mt5", False),
    ("match-trader", "match-trader", True),
    ("cex", "cex", False),
    ("okx", "cex", False),
    ("binance", "cex", False),
    ("bybit", "cex", False),
    ("fundednext-mt5", "mt5", False),
])
def test_attachment_same_shadow_approach_for_every_venue(
        venue, unified, manual):
    attachment = ib.attachment_for_account(venue=venue)
    assert attachment["mode"] == "shadow"
    assert attachment["authority"] == "propose_only"
    assert attachment["venue"] == unified
    assert attachment["manual_advisory"] is manual
    components = attachment["components"]
    assert components["shadow_allocator"]["enabled"] is True
    assert components["shadow_allocator"]["live_effect"] == "none"
    assert components["model_files"]["enabled"] is True
    assert components["alpha_decay_monitor"]["automatic_demotion"] is False


def test_attachment_shadow_all_plans_bounded_authority_never_enabled():
    for plan in ("free", "starter", "pro", "institutional", None):
        attachment = ib.attachment_for_account(venue="mt5", plan=plan)
        assert attachment["activation"]["shadow_enabled_all_plans"] is True
        assert attachment["activation"]["bounded_authority_enabled"] is False
    institutional = ib.attachment_for_account(
        venue="mt5", plan="institutional")
    assert institutional["activation"][
        "bounded_authority_eligible_by_plan"] is True
    entitled = ib.attachment_for_account(
        venue="mt5", entitlements={"can_manage_risk"})
    assert entitled["activation"][
        "bounded_authority_eligible_by_plan"] is True
    free = ib.attachment_for_account(venue="mt5", plan="free")
    assert free["activation"]["bounded_authority_eligible_by_plan"] is False


def test_profile_carries_derived_attachment_and_refuses_stored_copy():
    profile = AccountProfile.from_dict(
        {"venue": "match-trader", "execution_mode": "advisory"}, "fp")
    attachment = profile.institutional_balance()
    assert attachment["manual_advisory"] is True
    assert profile.to_dict()["institutional_balance"] == attachment
    with pytest.raises(ProfileError, match="institutional_balance"):
        AccountProfile.from_dict(
            {"venue": "mt5", "institutional_balance": {"mode": "live"}},
            "bad")


def test_fresh_registration_comes_up_with_shadow_components():
    """The unified-model proof: register a brand-new account through the
    repository choke point and assert the approach is present with no
    manual wiring; an existing row read back carries it too."""
    from sqlalchemy import delete

    from persistence.db import bind_test_session
    from persistence.models_accounts import AccountRecord
    from persistence.repositories_accounts import AccountRegistryRepository

    session = bind_test_session()
    session.execute(delete(AccountRecord).where(
        AccountRecord.venue_login == "IB-FRESH-1"))
    session.commit()
    repo = AccountRegistryRepository(session)
    try:
        created = repo.register(
            venue="okx", venue_login="IB-FRESH-1",
            owner_user_id="ib-owner-1")
        attachment = created["institutional_balance"]
        assert attachment["mode"] == "shadow"
        assert attachment["venue"] == "cex"
        assert attachment["components"]["shadow_allocator"]["enabled"]
        assert attachment["components"]["model_files"]["enabled"]
        assert attachment["components"]["alpha_decay_monitor"]["enabled"]
        read_back = repo.get(created["account_id"])
        assert read_back["institutional_balance"] == attachment
        # The same fresh account runs the shadow bundle with no wiring:
        # attachment present, allocation fail-closed (nothing cleared
        # yet), no model files invented.
        bundle = ib.run_shadow_for_account(
            account=created, clearance_entries=[],
            equity=10_000.0, trailing_dd_pct=0.0, as_of=AS_OF)
        assert bundle["attachment"]["mode"] == "shadow"
        assert bundle["model_files"] == []
        assert bundle["allocation"]["ok"] is False
        assert "no_active_cleared_strategies" in (
            bundle["allocation"]["reasons"])
    finally:
        session.execute(delete(AccountRecord).where(
            AccountRecord.venue_login == "IB-FRESH-1"))
        session.commit()


# ---------------------------------------------------------------------------
# Bayesian posterior
# ---------------------------------------------------------------------------

def test_posterior_shrinks_documented_ev_and_widens_without_live_data():
    post = ib.posterior_ev(
        documented_ev_r=0.3636, live_n=0, live_mean_r=None, cost_r=0.05)
    assert post["prior_mean_r"] == pytest.approx(0.5 * (0.3636 - 0.05))
    assert post["net_posterior_mean_r"] == pytest.approx(post["prior_mean_r"])
    assert post["posterior_uncertainty_r"] > 0.3


def test_posterior_updates_toward_live_evidence_net_of_cost():
    post = ib.posterior_ev(
        documented_ev_r=0.3636, live_n=100, live_mean_r=0.10,
        live_variance_r=1.0, cost_r=0.05)
    assert post["net_posterior_mean_r"] == pytest.approx(0.05, abs=0.02)
    assert post["posterior_uncertainty_r"] < 0.1


# ---------------------------------------------------------------------------
# Shadow allocator
# ---------------------------------------------------------------------------

def test_allocator_proposes_inside_envelope_and_one_percent_cap():
    decision = propose([
        strategy(),
        strategy("btcusd:ict_liquidity_sweep_reversal:v1",
                 live_rs=[-1.0, 0.5] * 12),
    ])
    assert decision["ok"] is True
    assert decision["live_effect"] == "none"
    assert decision["allocated_share_fraction"] <= 1.0
    assert decision["envelope_pct_of_equity"] == pytest.approx(5.0)
    for alloc in decision["allocations"]:
        assert alloc["share_fraction"] <= alloc["share_cap_fraction"]
        assert alloc["size_multiplier"] <= 1.0
        assert alloc["would_be_risk_pct"] <= 1.0
    total_budget = sum(
        a["risk_budget_pct_of_equity"] for a in decision["allocations"])
    assert total_budget <= decision["envelope_pct_of_equity"] + 1e-9


def test_allocator_revoked_strategy_share_pinned_to_zero():
    decision = propose([
        strategy(),
        strategy("usdcad:ict_liquidity_sweep_reversal:v7",
                 status="revoked"),
    ])
    revoked = [a for a in decision["allocations"]
               if a["status"] == "revoked"][0]
    assert revoked["share_fraction"] == 0.0
    assert revoked["size_multiplier"] == 0.0


def test_allocator_exploration_floor_with_declared_cost_cap():
    many = [
        strategy(f"btcusd:family{i}:v1", live_rs=[],
                 evidence={**strategy()["evidence"], "ev_r": -0.2,
                           "sensitivity": {"core_ok": False,
                                           "ev_r": -0.25, "pf": 0.8}})
        for i in range(10)
    ]
    decision = propose(many)
    assert decision["ok"] is True
    floored = [a for a in decision["allocations"]
               if a["exploration_floor_eligible"]]
    assert floored
    assert sum(a["share_fraction"] for a in floored) <= 0.10 + 1e-9


def test_allocator_weekly_change_cap_and_cadence():
    first = propose([strategy(), strategy(
        "btcusd:ict_liquidity_sweep_reversal:v1", live_rs=[-1.0] * 24)])
    previous = dict(first)
    previous["as_of"] = "2026-12-05T12:00:00+00:00"
    second = propose(
        [strategy(live_rs=[3.0] * 24),
         strategy("btcusd:ict_liquidity_sweep_reversal:v1",
                  live_rs=[-1.0] * 24)],
        previous=previous)
    assert second["ok"] is True
    before = {a["strategy_id"]: a["share_fraction"]
              for a in first["allocations"]}
    for alloc in second["allocations"]:
        old = before[alloc["strategy_id"]]
        if old > 0:
            assert alloc["share_fraction"] <= old * 1.25 + 1e-9
    too_soon = propose([strategy()], previous=first)
    assert too_soon["ok"] is False
    assert "cadence_not_due" in too_soon["reasons"]


def test_allocator_volatility_multiplier_measured_and_clipped():
    decision = propose([strategy(realized_vol=0.01, target_vol=0.04)])
    alloc = decision["allocations"][0]
    assert alloc["volatility_multiplier_shadow"] == pytest.approx(1.5)
    assert alloc["size_multiplier"] <= 1.0
    assert alloc["would_be_risk_pct"] <= 1.0


def test_allocator_drawdown_ladder_shrinks_envelope():
    calm = propose([strategy()], trailing_dd_pct=1.0)
    deep = propose([strategy()], trailing_dd_pct=6.0)
    assert deep["envelope_pct_of_equity"] < calm["envelope_pct_of_equity"]
    assert deep["ladder_multiplier"] == 0.5


@pytest.mark.parametrize("over,reason", [
    ({"equity": None}, "equity_unknown"),
    ({"trailing_dd_pct": None}, "trailing_dd_unknown"),
    ({"trailing_dd_pct": 10.0}, "trailing_dd_stop"),
    ({"daily_loss_pct": 3.0}, "daily_loss_stop"),
    ({"inputs_observed_at": "2026-11-01T12:00:00+00:00"}, "inputs_stale"),
    ({"account": {}}, "account_unidentified"),
])
def test_allocator_fail_closed_with_named_reasons(over, reason):
    decision = propose([strategy()], **over)
    assert decision["ok"] is False
    assert reason in decision["reasons"]
    assert decision["allocations"] == []


def test_promotion_criteria_preregistered_five_conditions():
    assert [c["id"] for c in ib.PROMOTION_CRITERIA] == [
        "risk_adjusted_superiority",
        "drawdown_not_worse",
        "survives_best_week_removal",
        "envelope_never_breached",
        "breadth_named_honestly",
    ]


def test_no_live_effect_sizing_path_never_reads_allocator():
    """Zero-live-effect proof: no sizing/execution module references the
    shadow allocator, and step-9 sizing is byte-identical before and
    after a shadow proposal runs."""
    for rel in (
        "operations/position_sizing.py",
        "operations/evaluator_chain.py",
        "operations/live_engine.py",
        "risk/governor.py",
    ):
        text = (ROOT / rel).read_text(encoding="utf-8", errors="replace")
        assert "institutional_balance" not in text, rel

    from operations.position_sizing import compute_size

    kwargs = dict(
        account_id="1556265", symbol="BTCUSD",
        strategy_id="btcusd:ict_liquidity_sweep_reversal:v3",
        equity=100_000.0, peak=100_000.0,
        sl_distance_usd_per_lot=10_000.0, price=47_000.0,
        contract_size=1.0,
    )
    before = compute_size(**kwargs)
    decision = propose([strategy()])
    assert decision["ok"] is True
    after = compute_size(**kwargs)
    assert before.lots == after.lots
    assert before.risk_usd == after.risk_usd
    assert before.nominal_cap_exceeded == after.nominal_cap_exceeded


# ---------------------------------------------------------------------------
# Model files + decay monitor
# ---------------------------------------------------------------------------

def test_model_files_generated_from_clearance_registry_and_register():
    entry = clearance_entry()
    entry["_accounts"] = ["1556265", "1848210"]
    rows = [{
        "account_id": "1556265",
        "strategy_id": entry["strategy_id"],
        "venue": "mt5",
        "alerts_entered": 24,
        "total_r": 2.4,
        "gross_win_r": 6.0,
        "gross_loss_r": 3.6,
        "won": 12,
        "lost": 12,
    }]
    files = ib.build_model_files(
        [entry],
        registry_entries=[{
            "strategy_id": entry["strategy_id"], "stage": "paper",
            "variant_hash": "abc123",
        }],
        outcome_rows=rows,
        generated_at=AS_OF,
    )
    assert len(files) == 1
    model = files[0]
    assert model["account_scope"] == ["1556265", "1848210"]
    assert model["documented_validation"]["ev_r"] == pytest.approx(0.3636)
    assert model["clearance_evidence"]["verdicts_sha256"] == "a" * 64
    assert model["registry"]["stage"] == "paper"
    # Per-account live evidence, never combined into one headline.
    assert model["live_by_account"]["1556265"]["n"] == 24
    assert model["live_by_account"]["1848210"]["n"] == 0
    assert model["review_cadence"] == "weekly"
    assert model["promotion_demotion_history"][0]["event"] == (
        "clearance_adopted")


def test_decay_monitor_thresholds_propose_never_demote():
    live = {"n": 24, "ev_r": -0.05, "pf": 0.8}
    decay = ib.assess_decay(documented_ev_r=0.3636, live=live)
    assert decay["state"] == "decay_proposal"
    assert "propose_share_reduction" in decay["proposals"]
    assert "propose_withdrawal_review" in decay["proposals"]
    assert decay["automatic_action"] == "none"
    thin = ib.assess_decay(
        documented_ev_r=0.3636, live={"n": 5, "ev_r": -1.0, "pf": 0.1})
    assert thin["state"] == "insufficient_live_evidence"
    assert thin["proposals"] == []


def test_decay_lessons_are_proposed_only_with_alpha_decay_source():
    entry = clearance_entry()
    rows = [{
        "account_id": "1556265",
        "strategy_id": entry["strategy_id"],
        "venue": "mt5",
        "alerts_entered": 24,
        "total_r": -1.2,
        "gross_win_r": 2.0,
        "gross_loss_r": 3.2,
        "won": 8,
        "lost": 16,
    }]
    files = ib.build_model_files([entry], outcome_rows=rows,
                                 generated_at=AS_OF)
    drafts = ib.propose_decay_lessons(files, day="2026-12-12")
    assert len(drafts) == 1
    draft = drafts[0]
    assert draft["status"] == "proposed"
    assert draft["requires_governance"] is True
    assert draft["source"] == "alpha_decay"
    assert draft["account_id"] == "1556265"
    # Recording without a store fails closed, never into a test store.
    result = ib.record_decay_lessons(drafts)
    assert result["recorded"] == 0
    assert result["skipped"][0]["reason"] == "store_unconfigured"
    saved = []
    store = type("Store", (), {"save": lambda self, d: saved.append(d)})()
    result = ib.record_decay_lessons(drafts, store=store)
    assert result["recorded"] == 1
    assert saved[0]["status"] == "proposed"


def test_learning_core_accepts_alpha_decay_source():
    from operations.learning_core import LESSON_SOURCES, build_lesson

    assert "alpha_decay" in LESSON_SOURCES
    lesson = build_lesson(
        day="2026-12-12", statement="decay check", source="alpha_decay")
    assert lesson["status"] == "proposed"


# ---------------------------------------------------------------------------
# Unified shadow bundle across account kinds
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("account,entry_account,venue,mode", [
    ({"account_id": "1556265", "venue": "mt5"}, "1556265", "mt5", "auto"),
    ({"account_id": "101377873", "venue": "match-trader"},
     "101377873", "match-trader", "advisory"),
    ({"account_id": "35609990", "venue": "mt5"},
     "35609990", "mt5", "advisory"),
    ({"account_id": "okx-demo", "venue": "cex"},
     "okx-demo", "cex", "advisory"),
])
def test_shadow_bundle_same_approach_every_account_kind(
        account, entry_account, venue, mode):
    entry = clearance_entry(account=entry_account)
    entry["_venue"] = venue
    account = {**account, "execution_mode": mode}
    bundle = ib.run_shadow_for_account(
        account=account, clearance_entries=[entry],
        equity=100_000.0, trailing_dd_pct=1.0,
        as_of=AS_OF, inputs_observed_at=AS_OF, plan="institutional")
    assert bundle["live_effect"] == "none"
    assert bundle["attachment"]["mode"] == "shadow"
    assert bundle["attachment"]["manual_advisory"] is (mode == "advisory")
    assert len(bundle["model_files"]) == 1
    assert bundle["allocation"]["ok"] is True
    assert bundle["allocation"]["allocations"][0]["would_be_risk_pct"] <= 1.0


def test_write_shadow_artifacts_explicit_directory_only(tmp_path):
    bundle = ib.run_shadow_for_account(
        account={"account_id": "1556265", "venue": "mt5"},
        clearance_entries=[clearance_entry()],
        equity=100_000.0, trailing_dd_pct=1.0,
        as_of=AS_OF, inputs_observed_at=AS_OF)
    result = ib.write_shadow_artifacts(bundle, tmp_path / "shadow")
    names = {Path(p).name for p in result["written"]}
    assert "shadow-allocation.json" in names
    assert "attachment.json" in names
    assert any(name.startswith("model-") for name in names)
    payload = json.loads(
        (tmp_path / "shadow" / "shadow-allocation.json").read_text())
    assert payload["live_effect"] == "none"
