"""Tests for dynamic vs fixed sizing policy resolution.

The pilot cap is per-account: 6% of equity in notional terms, in lots
(TRADERAIG_PILOT_MAX_NOTIONAL_FRACTION, default 0.06), so every account
size gets its own calculation. At the tournament account (equity ~100,000,
BTCUSD ~60,000) that reproduces the previous fixed cap of 0.10 lots.
"""

import pytest

from types import SimpleNamespace

from core.contracts import TradeDirection
from core.pipeline import TradingLoop
from decision.thesis import TradeCandidate
from schools.board import Deliberation


def _candidate(entry=2000.0, symbol="XAUUSD"):
    return TradeCandidate(
        candidate_id="c1",
        thesis_id="t1",
        symbol=symbol,
        direction=TradeDirection.LONG,
        entry=entry,
        stop_loss=entry - 10.0,
        take_profit=entry + 20.0,
        size=0.01,
        risk_reward=2.0,
        confidence=0.8,
    )


def _delib(kind="multi_source"):
    d = Deliberation("XAUUSD", 1.0)
    d.confluence_kind = kind
    d.selected = SimpleNamespace(school_id="structure", pattern="trend_continuation",
                                 direction=TradeDirection.LONG, anchor="a1", meta={})
    return d


def test_fixed_size_override_wins(monkeypatch):
    monkeypatch.setenv("TRADERAIG_SIZING_MODE", "fixed")
    monkeypatch.setenv("TRADERAIG_FIXED_SIZE", "0.12")
    monkeypatch.setenv("TRADERAIG_PILOT_MAX_NOTIONAL_FRACTION", "0.06")
    loop = TradingLoop("XAUUSD", enable_execution=True, use_school_board=True)
    monkeypatch.setattr(loop, "_account_equity", lambda: 100000.0)
    c = _candidate()
    size = loop._resolve_position_size(c, _delib("multi_source"))
    assert size == 0.12
    assert c.sizing_mode == "fixed"
    assert c.size_reason == "fixed_override"


def test_dynamic_size_is_capped_and_discounted_for_single_source(monkeypatch):
    monkeypatch.setenv("TRADERAIG_SIZING_MODE", "dynamic")
    monkeypatch.setenv("TRADERAIG_PILOT_MAX_NOTIONAL_FRACTION", "0.06")
    monkeypatch.setenv("TRADERAIG_SINGLE_SOURCE_SIZE_MULTIPLIER", "0.5")
    loop = TradingLoop("XAUUSD", enable_execution=True, use_school_board=True)
    # equity 1,000 at entry 2,000 -> pilot cap 0.03 lots, below the 0.4
    # the discounted volume would otherwise give.
    monkeypatch.setattr(loop, "_account_equity", lambda: 1000.0)
    c = _candidate()
    monkeypatch.setattr("core.pipeline.risk_governor.compute_volume", lambda candidate: 0.8)
    size = loop._resolve_position_size(c, _delib("single_source_exception"))
    assert size == 0.03
    assert c.sizing_mode == "dynamic"
    assert "single_source_discount" in c.size_reason


def test_dynamic_size_without_discount_uses_computed_volume(monkeypatch):
    monkeypatch.setenv("TRADERAIG_SIZING_MODE", "dynamic")
    monkeypatch.setenv("TRADERAIG_PILOT_MAX_NOTIONAL_FRACTION", "0.06")
    loop = TradingLoop("XAUUSD", enable_execution=True, use_school_board=True)
    monkeypatch.setattr(loop, "_account_equity", lambda: 100000.0)
    c = _candidate()
    monkeypatch.setattr("core.pipeline.risk_governor.compute_volume", lambda candidate: 0.3)
    size = loop._resolve_position_size(c, _delib("multi_source"))
    assert size == 0.3
    assert c.size_reason == "dynamic_risk"


@pytest.mark.parametrize(
    "equity,expected_cap",
    [(100000.0, 0.10), (10000.0, 0.01), (1000.0, 0.001), (10.0, 0.00001)],
)
def test_pilot_cap_scales_with_account_size(monkeypatch, equity, expected_cap):
    """Each account size gets its own pilot cap: equity * 0.06 / price."""
    monkeypatch.setenv("TRADERAIG_SIZING_MODE", "dynamic")
    monkeypatch.setenv("TRADERAIG_PILOT_MAX_NOTIONAL_FRACTION", "0.06")
    loop = TradingLoop("BTCUSD", enable_execution=True, use_school_board=True)
    monkeypatch.setattr(loop, "_account_equity", lambda: equity)
    c = _candidate(entry=60000.0, symbol="BTCUSD")
    assert loop._pilot_max_lots(c) == pytest.approx(expected_cap)
    monkeypatch.setattr("core.pipeline.risk_governor.compute_volume", lambda candidate: 8.7)
    size = loop._resolve_position_size(c, _delib("multi_source"))
    assert size == max(0.01, round(expected_cap, 2))


def test_legacy_fixed_pilot_cap_is_ignored(monkeypatch):
    """A stale TRADERAIG_PILOT_MAX_SIZE cannot re-impose a fixed cap."""
    monkeypatch.setenv("TRADERAIG_SIZING_MODE", "dynamic")
    monkeypatch.setenv("TRADERAIG_PILOT_MAX_SIZE", "5.0")
    monkeypatch.setenv("TRADERAIG_PILOT_MAX_NOTIONAL_FRACTION", "0.06")
    loop = TradingLoop("BTCUSD", enable_execution=True, use_school_board=True)
    monkeypatch.setattr(loop, "_account_equity", lambda: 100000.0)
    c = _candidate(entry=60000.0, symbol="BTCUSD")
    monkeypatch.setattr("core.pipeline.risk_governor.compute_volume", lambda candidate: 8.7)
    size = loop._resolve_position_size(c, _delib("multi_source"))
    assert size == 0.10


def test_pilot_cap_falls_back_when_equity_or_price_unavailable(monkeypatch):
    """Missing equity or price falls back to the conservative 0.10 lots."""
    monkeypatch.setenv("TRADERAIG_SIZING_MODE", "dynamic")
    monkeypatch.setenv("TRADERAIG_PILOT_MAX_NOTIONAL_FRACTION", "0.06")
    loop = TradingLoop("BTCUSD", enable_execution=True, use_school_board=True)
    monkeypatch.setattr("core.pipeline.risk_governor.compute_volume", lambda candidate: 8.7)
    monkeypatch.setattr(loop, "_account_equity", lambda: 0.0)
    c = _candidate(entry=60000.0, symbol="BTCUSD")
    assert loop._resolve_position_size(c, _delib("multi_source")) == 0.10
    monkeypatch.setattr(loop, "_account_equity", lambda: 100000.0)
    c = _candidate(entry=0.0, symbol="BTCUSD")
    assert loop._resolve_position_size(c, _delib("multi_source")) == 0.10


def test_zero_volume_from_governor_is_not_revived_to_minimum(monkeypatch):
    """A deliberate zero from compute_volume (margin cap, zero SL distance)
    stays zero: the late veto's size check rejects it instead of the
    pipeline flooring it back up to the 0.01 broker minimum."""
    monkeypatch.setenv("TRADERAIG_SIZING_MODE", "dynamic")
    monkeypatch.setenv("TRADERAIG_PILOT_MAX_NOTIONAL_FRACTION", "0.06")
    loop = TradingLoop("XAUUSD", enable_execution=True, use_school_board=True)
    monkeypatch.setattr(loop, "_account_equity", lambda: 100000.0)
    c = _candidate()
    monkeypatch.setattr("core.pipeline.risk_governor.compute_volume", lambda candidate: 0.0)
    assert loop._resolve_position_size(c, _delib("multi_source")) == 0.0
    assert c.size == 0.0
