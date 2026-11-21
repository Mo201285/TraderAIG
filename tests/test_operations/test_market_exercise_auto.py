"""Synthetic market-exercise scheduler tests."""

from operations.market_exercise import (
    MarketExerciseAuto,
    enabled_by_env,
)


def test_market_exercise_auto_defaults_off(monkeypatch):
    monkeypatch.delenv("TRADERAIG_MARKET_EXERCISE_AUTO", raising=False)
    assert enabled_by_env() is False


def test_market_exercise_auto_opt_in(monkeypatch):
    monkeypatch.setenv("TRADERAIG_MARKET_EXERCISE_AUTO", "1")
    assert enabled_by_env() is True


def test_market_exercise_cycle_is_synthetic_and_non_authorising(monkeypatch):
    monkeypatch.setenv("TRADERAIG_MARKET_EXERCISE_AUTO", "1")

    import operations.api as api

    monkeypatch.setattr(
        api,
        "start_exercise",
        lambda seconds=20.0: {
            "started": True,
            "running": True,
            "approx_duration_s": seconds,
        },
    )

    scheduler = MarketExerciseAuto()
    scheduler._thread = __import__("threading").Thread(
        target=lambda: None, name="exercise-test")
    scheduler._thread.start()
    scheduler._thread.join(timeout=1.0)
    report = scheduler.cycle()

    assert report["synthetic_data"] is True
    assert report["live_authority"] is False
    assert report["is_authorisation"] is False
    assert report["result"]["started"] is True
