"""Tests for the feed-health precondition + venue/cloud divergence guard.

Build step 2 of the integration-design build order. The December 5 fault
is the regression shape: the spread read 0.0 in every veto check, so the
SL-distance guard's floor was 0 and the guard "passed" without measuring
anything, while the venue sat +3.65% above the Twelve Data candles the
signal was computed on. Both new preconditions refuse the decision with a
reason-coded veto row through the existing `veto_reason` path.
"""

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.contracts import TradeDirection
from core.market_plane import MarketPlane
from core.state import AccountState, CanonicalState, MarketState
from decision.candidate import TradeCandidate
from risk.governor import (
    MAX_SPREAD_RATIO,
    VENUE_CLOUD_DIVERGENCE_LIMIT,
    RiskGovernor,
    RiskDecisionKind,
    _divergence_limit,
)


def _state(symbol="XAUUSD", *, spread=0.5, last_price=2000.25,
           bid=2000.0, ask=2000.5, tick_size=0.01, tick_value=1.0,
           published_at=0.0, unmeasurable_reason=None,
           equity=10000.0):
    s = CanonicalState()
    s.set_account(AccountState(login=1, balance=equity, equity=equity))
    s.upsert_market(MarketState(
        symbol=symbol, bid=bid, ask=ask, spread=spread,
        last_price=last_price, last_tick_time=1.0,
        tick_size=tick_size, tick_value=tick_value,
        unmeasurable_reason=unmeasurable_reason,
        published_at=published_at,
        volume_min=0.01, volume_step=0.01, volume_max=100.0))
    return s


def _candidate(symbol="XAUUSD", entry=2000.0, stop_loss=1990.0,
               direction=TradeDirection.LONG):
    return TradeCandidate(
        candidate_id="c1", thesis_id="t1", symbol=symbol,
        direction=direction, entry=entry, stop_loss=stop_loss,
        take_profit=2020.0, size=0.1, risk_reward=2.0, confidence=0.8,
    )


def _check(decision, name):
    checks = (decision.checks if hasattr(decision, "checks")
              else decision["checks"])
    return next(c for c in checks if c["name"] == name)


# -- feed health ----------------------------------------------------------

def test_feed_health_vetoes_zero_spread_dec5_shape():
    """Spread 0.0 (Dec 5) refuses the decision before the SL guard."""
    s = _state(spread=0.0, bid=2000.0, ask=2000.0, last_price=2000.0,
               published_at=time.time())
    d = RiskGovernor(state_ref=s).veto_reason(_candidate())
    assert d.kind == RiskDecisionKind.VETOED
    assert "spread unreadable" in d.reason
    check = _check(d, "feed_health")
    assert check["passed"] is False
    assert check["detail"]["cause"] == "spread_unreadable"
    assert check["detail"]["spread"] == 0.0
    # The refusal is a recorded veto row with the reason code + values.
    assert len(s.risk.vetoes) == 1
    recorded = s.risk.vetoes[0]
    assert recorded["candidate_id"] == "c1"
    assert recorded["kind"] == "vetoed"
    row = _check(recorded, "feed_health")
    assert row["passed"] is False
    assert row["detail"]["cause"] == "spread_unreadable"


def test_feed_health_allows_healthy_live_quote():
    s = _state(published_at=time.time())
    d = RiskGovernor(state_ref=s).veto_reason(_candidate())
    assert d.kind == RiskDecisionKind.APPROVED
    check = _check(d, "feed_health")
    assert check["passed"] is True
    assert check["detail"]["cause"] is None


def test_feed_health_vetoes_no_market_data():
    s = CanonicalState()
    s.set_account(AccountState(login=1, balance=10000.0, equity=10000.0))
    d = RiskGovernor(state_ref=s).veto_reason(_candidate())
    assert d.kind == RiskDecisionKind.VETOED
    assert "no market data" in d.reason
    assert _check(d, "feed_health")["detail"]["cause"] == "no_market_data"


def test_feed_health_vetoes_spread_beyond_sane_bound():
    # ratio 5.0 / 2000 = 0.0025 >= the institutional 0.002 bound.
    s = _state(spread=5.0, bid=1997.5, ask=2002.5, last_price=2000.0,
               published_at=time.time())
    d = RiskGovernor(state_ref=s).veto_reason(_candidate())
    assert d.kind == RiskDecisionKind.VETOED
    assert "spread exceeds sane bound" in d.reason
    cause = _check(d, "feed_health")["detail"]["cause"]
    assert cause == "spread_exceeds_sane_bound"
    assert "spread too wide for execution" in d.reason  # price quality too


def test_feed_health_vetoes_stale_quote():
    s = _state(published_at=time.time() - 300.0)
    d = RiskGovernor(state_ref=s).veto_reason(_candidate())
    assert d.kind == RiskDecisionKind.VETOED
    assert "quote stale" in d.reason
    check = _check(d, "feed_health")
    assert check["detail"]["cause"] == "quote_stale"
    assert check["detail"]["quote_age_seconds"] > 120.0


def test_feed_health_allows_fresh_quote():
    s = _state(published_at=time.time() - 30.0)
    d = RiskGovernor(state_ref=s).veto_reason(_candidate())
    assert d.kind == RiskDecisionKind.APPROVED
    assert _check(d, "feed_health")["passed"] is True


def test_feed_health_vetoes_unmeasurable_tick_economics():
    s = _state(tick_size=0.0, tick_value=0.0, published_at=time.time())
    d = RiskGovernor(state_ref=s).veto_reason(_candidate())
    assert d.kind == RiskDecisionKind.VETOED
    assert "tick economics unmeasurable" in d.reason
    cause = _check(d, "feed_health")["detail"]["cause"]
    assert cause == "tick_economics_unmeasurable"


def test_feed_health_vetoes_publisher_no_tick_marker():
    s = _state(tick_size=0.0, tick_value=0.0,
               unmeasurable_reason="no_tick", published_at=time.time())
    d = RiskGovernor(state_ref=s).veto_reason(_candidate())
    assert d.kind == RiskDecisionKind.VETOED
    assert "tick economics unmeasurable" in d.reason
    assert "no_tick" in d.reason


def test_feed_health_skips_tick_economics_on_synthetic_quote():
    """A backtest quote has no contract facts and no plane stamp: the
    live-only sub-checks skip instead of vetoing every simulated trade."""
    s = _state(spread=0.05, tick_size=0.0, tick_value=0.0,
               published_at=0.0)
    d = RiskGovernor(state_ref=s).veto_reason(_candidate())
    assert d.kind == RiskDecisionKind.APPROVED
    assert _check(d, "feed_health")["passed"] is True


# -- divergence guard ------------------------------------------------------

def _btc_state(*, ask, bid=None, published_at=None):
    return _state(symbol="BTCUSD", spread=ask - (bid if bid is not None
                                                  else ask - 10.0),
                  last_price=(ask + (bid if bid is not None else ask - 10.0)) / 2.0,
                  bid=bid if bid is not None else ask - 10.0, ask=ask,
                  tick_size=0.01, tick_value=0.01,
                  published_at=time.time() if published_at is None
                  else published_at,
                  equity=100000.0)


def _btc_candidate(entry=60000.0, direction=TradeDirection.LONG):
    return TradeCandidate(
        candidate_id="c2", thesis_id="t2", symbol="BTCUSD",
        direction=direction, entry=entry,
        stop_loss=entry - 100.0 if direction == TradeDirection.LONG
        else entry + 100.0,
        take_profit=entry + 300.0, size=0.1, risk_reward=3.0,
        confidence=0.8,
    )


def test_divergence_vetoes_above_one_percent_dec5_shape():
    """Venue +3.65% above the cloud setup price (Dec 5) is refused."""
    s = _btc_state(ask=62190.0)
    d = RiskGovernor(state_ref=s).veto_reason(_btc_candidate())
    assert d.kind == RiskDecisionKind.VETOED
    assert "venue/cloud divergence" in d.reason
    check = _check(d, "venue_cloud_divergence")
    assert check["passed"] is False
    assert check["detail"]["gap"] == pytest.approx(0.0365)
    assert check["detail"]["limit"] == pytest.approx(0.01)
    assert check["detail"]["venue_price"] == pytest.approx(62190.0)
    assert check["detail"]["cloud_price"] == pytest.approx(60000.0)
    assert check["detail"]["reason_code"] == "venue_cloud_divergence"
    # Recorded veto row carries the measured gap.
    assert len(s.risk.vetoes) == 1
    row = _check(s.risk.vetoes[0], "venue_cloud_divergence")
    assert row["detail"]["gap"] == pytest.approx(0.0365)


def test_divergence_allows_below_one_percent():
    s = _btc_state(ask=60300.0)
    d = RiskGovernor(state_ref=s).veto_reason(_btc_candidate())
    assert d.kind == RiskDecisionKind.APPROVED
    check = _check(d, "venue_cloud_divergence")
    assert check["passed"] is True
    assert check["detail"]["gap"] == pytest.approx(0.005)


def test_divergence_uses_bid_for_shorts():
    s = _state(symbol="XAUUSD", spread=0.5, bid=1940.0, ask=1940.5,
               last_price=1940.25, tick_size=0.01, tick_value=1.0,
               published_at=time.time())
    d = RiskGovernor(state_ref=s).veto_reason(
        _candidate(entry=2000.0, stop_loss=2010.0,
                   direction=TradeDirection.SHORT))
    assert d.kind == RiskDecisionKind.VETOED
    check = _check(d, "venue_cloud_divergence")
    assert check["detail"]["venue_price"] == pytest.approx(1940.0)
    assert check["detail"]["gap"] == pytest.approx(0.03)


def test_divergence_skips_synthetic_quotes():
    """On a backtest quote the 'venue' price IS the bar close, so the gap
    would measure entry-zone distance, not venue/cloud divergence."""
    s = _btc_state(ask=63000.0, published_at=0.0)
    d = RiskGovernor(state_ref=s).veto_reason(_btc_candidate())
    assert d.kind == RiskDecisionKind.APPROVED
    check = _check(d, "venue_cloud_divergence")
    assert check["passed"] is True
    assert check["detail"]["gap"] is None


# -- named constants + plane stamping --------------------------------------

def test_divergence_limit_defaults_to_one_percent(monkeypatch):
    monkeypatch.delenv("TRADERAIG_VENUE_CLOUD_DIVERGENCE_LIMIT",
                       raising=False)
    assert VENUE_CLOUD_DIVERGENCE_LIMIT == pytest.approx(0.01)
    assert MAX_SPREAD_RATIO == pytest.approx(0.002)
    assert _divergence_limit() == pytest.approx(0.01)


def test_divergence_limit_env_override(monkeypatch):
    monkeypatch.setenv("TRADERAIG_VENUE_CLOUD_DIVERGENCE_LIMIT", "0.02")
    assert _divergence_limit() == pytest.approx(0.02)
    monkeypatch.setenv("TRADERAIG_VENUE_CLOUD_DIVERGENCE_LIMIT",
                       "not-a-number")
    assert _divergence_limit() == pytest.approx(0.01)
    monkeypatch.setenv("TRADERAIG_VENUE_CLOUD_DIVERGENCE_LIMIT", "0")
    assert _divergence_limit() == pytest.approx(0.01)


def test_publish_quote_stamps_published_at():
    plane = MarketPlane()
    mk = MarketState(symbol="BTCUSD", bid=60000.0, ask=60010.0,
                     spread=10.0, last_price=60005.0,
                     last_tick_time=time.time(),
                     tick_size=0.01, tick_value=0.01)
    assert mk.published_at == 0.0
    before = time.time()
    plane.publish_quote(mk, source="mt5")
    assert before <= mk.published_at <= time.time()
    assert plane.quote("BTCUSD") is mk
    assert plane.quote_freshness("BTCUSD") == "fresh"
