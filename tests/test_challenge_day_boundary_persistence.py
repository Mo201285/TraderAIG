"""A daily-loss day boundary is a fact, never a UTC default.

`server_utc_offset_hours()` still returns 0.0 as a display/legacy fallback, but
that float must never become a persisted `day_epoch`: a managed account whose
offset is neither registered nor measurable has no known broker day, and a UTC
midnight written under that name would survive a restart looking authoritative.
The write path now uses `day_boundary_offset()` (None when unknowable) and the
baseline keeps a prior known epoch instead of rolling a fabricated one.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from challenge import live  # noqa: E402
from challenge.policy import ChallengePolicy  # noqa: E402
from challenge.service import ChallengeService  # noqa: E402

ACCOUNT = "DAY-BOUNDARY-TEST"


class _Policy:
    """Just the field the offset helpers read."""

    def __init__(self, offset=None) -> None:
        if offset is not None:
            self.server_utc_offset_hours = offset


def _service() -> ChallengeService:
    return ChallengeService(store=None, restore=False)


def _observe(svc: ChallengeService, equity: float, **kwargs):
    svc.observe(ACCOUNT, equity=equity, balance=100_000.0, **kwargs)
    return svc.baseline_status(ACCOUNT)


# -- the offset source is reported, not guessed ---------------------------------


def test_day_boundary_offset_is_none_when_nothing_establishes_it(monkeypatch):
    monkeypatch.setattr(live, "measured_server_utc_offset_hours",
                        lambda symbol="BTCUSD": None)
    assert live.day_boundary_offset(_Policy()) is None
    # The legacy float path may still say 0.0 for display, but it is not the
    # value handed to the durable write path.
    assert live.server_utc_offset_hours(_Policy()) == 0.0


def test_day_boundary_offset_prefers_registered_then_measured(monkeypatch):
    monkeypatch.setattr(live, "measured_server_utc_offset_hours",
                        lambda symbol="BTCUSD": 2.0)
    assert live.day_boundary_offset(_Policy(3.0)) == pytest.approx(3.0)
    assert live.day_boundary_offset(_Policy()) == pytest.approx(2.0)


# -- the baseline never persists a phantom day ----------------------------------


def test_unknown_day_boundary_never_persists_a_utc_epoch():
    status = _observe(_service(), 100_000.0, server_utc_offset_hours=None)
    assert status["day_epoch"] is None
    assert status["day_start_equity"] is None
    assert status["day_low_equity"] is None
    assert status["trading_days"] == 0
    # Real readings are still folded in; refusing a day boundary is not a reason
    # to lose the equity low-water mark.
    assert status["equity_low"] == pytest.approx(100_000.0)


def test_unknown_day_boundary_keeps_a_known_epoch_without_a_fake_roll():
    svc = _service()
    before = _observe(svc, 100_000.0, day_epoch=1000,
                      server_utc_offset_hours=3.0)
    assert before["day_epoch"] == 1000
    assert before["trading_days"] == 1

    after = _observe(svc, 99_000.0, server_utc_offset_hours=None)
    assert after["day_epoch"] == 1000
    assert after["trading_days"] == 1
    assert after["day_start_equity"] == pytest.approx(100_000.0)
    assert after["day_low_equity"] == pytest.approx(99_000.0)


def test_an_injected_epoch_is_honoured_even_without_a_registered_offset():
    """A replay/backfill supplies a known day explicitly; that is not a guess."""
    status = _observe(_service(), 100_000.0, day_epoch=4242,
                      server_utc_offset_hours=None)
    assert status["day_epoch"] == 4242
    assert status["trading_days"] == 1


def test_a_known_offset_still_rolls_the_day():
    """The fail-closed change must not disable the real rollover."""
    svc = _service()
    _observe(svc, 100_000.0, day_epoch=1000, server_utc_offset_hours=3.0)
    after = _observe(svc, 99_000.0, day_epoch=1001,
                     server_utc_offset_hours=3.0)
    assert after["day_epoch"] == 1001
    assert after["trading_days"] == 2
    assert after["day_start_equity"] == pytest.approx(99_000.0)


# -- the live verdict passes the unknown-aware offset through --------------------


def test_verdict_reports_an_unknown_day_boundary_without_observing_utc(monkeypatch):
    policy = ChallengePolicy(provider="P", program="G", account_size=100_000.0,
                             policy_version="v1", server="S",
                             server_utc_offset_hours=None)
    monkeypatch.setattr(live, "tournament_status",
                        lambda state_ref=None: live.TournamentStatus(
                            applies=True, policy=policy, program="G"))
    monkeypatch.setattr(live, "connected_account_id",
                        lambda state_ref=None: ACCOUNT)
    monkeypatch.setattr(live, "account_inputs", lambda state_ref=None: {
        "equity": 100_000.0, "balance": 100_000.0,
        "margin": 0.0, "open_risk": 0.0})
    monkeypatch.setattr(live, "measured_server_utc_offset_hours",
                        lambda symbol="BTCUSD": None)

    seen = {}

    class _Service:
        def observe(self, account_id, **kwargs):
            seen.update(kwargs)

        def evaluate(self, account_id, governing_policy, **kwargs):
            return {"decision": {"permission": "PROTECT"}}

    import challenge.service as service_module
    monkeypatch.setattr(service_module, "challenge_service", _Service())

    result = live.verdict(observe=True)
    assert seen["server_utc_offset_hours"] is None
    assert result["day_boundary_known"] is False
    assert result["day_boundary_source"] == "unknown"
