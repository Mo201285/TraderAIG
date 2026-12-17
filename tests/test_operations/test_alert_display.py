"""Tests for chart-alerts step (d): the display-only register rules.

The layer is read-only: it groups records, counts down expiry,
computes readiness live at display time, and derives chart lines.
It never orders, never settles an alert, never recomputes an
outcome — the tests below pin that boundary as well as the rules.
"""

import sys
from datetime import datetime, timezone

sys.path.insert(0, ".")

from operations import alert_display  # noqa: E402
from operations.alert_display import (  # noqa: E402
    alert_chart_lines,
    compute_display_readiness,
    entry_bar_epoch,
    format_countdown,
    group_alerts,
    is_alert_for_chart,
    parse_iso_utc,
)

BASE = 1796700000  # 2026-12-08T03:20:00Z, a minute boundary


def _iso(epoch):
    return datetime.fromtimestamp(float(epoch), tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def _alert(**overrides):
    record = {
        "alert_id": "audusd:ict_liquidity_sweep_reversal:v1:long:1796669880",
        "venue": "match-trader",
        "symbol": "AUDUSD",
        "timeframe": "M1",
        "account": "101377873",
        "strategy_id": "audusd:ict_liquidity_sweep_reversal:v1",
        "direction": "long",
        "entry": 0.65652,
        "entry_range": [0.656493, 0.656547],
        "entry_bar_time": _iso(BASE - 60),
        "issued_at": _iso(BASE),
        "expires_at": _iso(BASE + 3600),
        "stop_loss": 0.65641,
        "sl_distance": 0.00011,
        "take_profit_1": 0.65663,
        "take_profit_2": 0.65674,
        "lots": 87.8,
        "risk_usd": 965.89,
        "reason": {"ev": 0.489, "pf": 2.392},
        "invalidation": "close beyond the stop",
        "condition": None,
        "bar_window_ref": {"venue": "match-trader", "symbol": "AUDUSD",
                           "timeframe": "M1", "bars": 300,
                           "from": _iso(BASE - 300 * 60),
                           "to": _iso(BASE - 60)},
        "status": "open",
    }
    record.update(overrides)
    return record


def _entry(record, **overrides):
    entry = {"payload": record, "content_hash": "abc",
             "collected_at": BASE, "received_at": BASE,
             "source": "device", "published_by": "device",
             "alert_id": record["alert_id"], "venue": record["venue"],
             "symbol": record["symbol"],
             "timeframe": record["timeframe"],
             "status": record["status"], "account": record["account"]}
    entry.update(overrides)
    return entry


def _bar(time, open_, high, low, close):
    return {"time": time, "open": open_, "high": high,
            "low": low, "close": close}


# ---------------------------------------------------------------- grouping

def test_grouping_splits_new_and_finished_newest_first():
    open_new = _alert(alert_id="a1", issued_at=_iso(BASE))
    open_old = _alert(alert_id="a2", issued_at=_iso(BASE - 600))
    entered = _alert(alert_id="a3", status="entered",
                     issued_at=_iso(BASE - 300))
    won = _alert(alert_id="a4", status="won", issued_at=_iso(BASE - 900),
                 outcome={"status": "won", "r": 1.0,
                          "decided_at": _iso(BASE - 100), "path": ["tp2"],
                          "gap_entry": False, "no_tp": False,
                          "measured_from": {"venue": "match-trader",
                                            "symbol": "AUDUSD",
                                            "timeframe": "M1", "bars": 320}})
    lost = _alert(alert_id="a5", status="lost", issued_at=_iso(BASE - 1200),
                  outcome={"status": "lost", "r": -1.0,
                           "decided_at": _iso(BASE - 500), "path": ["sl"],
                           "gap_entry": False, "no_tp": False,
                           "measured_from": {"venue": "match-trader",
                                             "symbol": "AUDUSD",
                                             "timeframe": "M1", "bars": 310}})
    groups = group_alerts([_entry(lost), _entry(open_old), _entry(won),
                           _entry(entered), _entry(open_new)])
    assert [e["alert_id"] for e in groups["new"]] == ["a1", "a3", "a2"]
    assert [e["alert_id"] for e in groups["finished"]] == ["a4", "a5"]


def test_grouping_drops_unknown_status_and_never_mutates():
    weird = _alert(alert_id="a9", status="pending")
    entry = _entry(weird)
    groups = group_alerts([entry])
    assert groups == {"new": [], "finished": []}
    assert entry["payload"]["status"] == "pending"


def test_grouping_settled_without_decided_at_falls_back_to_issued():
    first = _alert(alert_id="b1", status="expired_untouched",
                   issued_at=_iso(BASE - 100))
    second = _alert(alert_id="b2", status="expired_untouched",
                    issued_at=_iso(BASE - 200))
    groups = group_alerts([_entry(second), _entry(first)])
    assert [e["alert_id"] for e in groups["finished"]] == ["b1", "b2"]


def test_grouping_ignores_entries_without_payload():
    assert group_alerts([{"alert_id": "x"}, None, {}]) == {
        "new": [], "finished": []}


# ---------------------------------------------------------------- countdown

def test_countdown_formats_hours_minutes_seconds():
    assert format_countdown(BASE + 2 * 3600 + 14 * 60, BASE) == {
        "text": "2h 14m", "expired": False}
    assert format_countdown(BASE + 14 * 60 + 32, BASE) == {
        "text": "14m 32s", "expired": False}
    assert format_countdown(BASE + 32, BASE) == {
        "text": "32s", "expired": False}


def test_countdown_expired_at_and_past_expiry():
    assert format_countdown(BASE, BASE) == {
        "text": "expired", "expired": True}
    assert format_countdown(BASE - 10, BASE) == {
        "text": "expired", "expired": True}


def test_countdown_unknown_when_expiry_unparseable():
    assert format_countdown("not-a-date", BASE) == {
        "text": "unknown", "expired": False}
    assert format_countdown(None, BASE) == {
        "text": "unknown", "expired": False}


def test_countdown_accepts_iso_text():
    assert format_countdown(_iso(BASE + 90), BASE) == {
        "text": "1m 30s", "expired": False}


# --------------------------------------------------------------- readiness

def _ready_kwargs(**overrides):
    kwargs = {"now": BASE + 600, "account_covered": True,
              "risk_breaches": 0, "position_open": False}
    kwargs.update(overrides)
    return kwargs


def test_readiness_all_pass_is_ready():
    # Bars below the entry range: no wick overlap, no close beyond
    # the stop, so conditions 1 and 3 pass.
    bars = [_bar(BASE + 60, 0.65645, 0.65649, 0.65640, 0.65646),
            _bar(BASE + 120, 0.65646, 0.65649, 0.65642, 0.65647)]
    result = compute_display_readiness(
        _alert(), bars, **_ready_kwargs())
    assert result["overall"] == "ready"
    assert all(v == "pass" for v in result["conditions"].values())


def test_readiness_entry_touch_fails_condition_one_only():
    bars = [_bar(BASE + 60, 0.65650, 0.65660, 0.65648, 0.65651)]
    result = compute_display_readiness(
        _alert(), bars, **_ready_kwargs())
    assert result["conditions"]["entry_untouched"] == "fail"
    assert result["conditions"]["expiry_alive"] == "pass"
    assert result["overall"] == "not_ready"


def test_readiness_bars_at_or_before_issue_do_not_count():
    bars = [_bar(BASE, 0.65650, 0.65660, 0.65640, 0.65651),
            _bar(BASE - 60, 0.65650, 0.65660, 0.65640, 0.65651)]
    result = compute_display_readiness(
        _alert(), bars, **_ready_kwargs())
    # Both bars touched the entry range and closed through the stop
    # — but they opened at or before issue, so they must not fail
    # either condition. With no bar after issue, both are unknown,
    # never failed by stale bars.
    assert result["conditions"]["entry_untouched"] == "unknown"
    assert result["conditions"]["not_invalidated"] == "unknown"
    assert result["overall"] == "unknown"


def test_readiness_expired_fails_condition_two():
    bars = [_bar(BASE + 60, 0.65645, 0.65649, 0.65640, 0.65646)]
    result = compute_display_readiness(
        _alert(), bars, **_ready_kwargs(now=BASE + 3600))
    assert result["conditions"]["expiry_alive"] == "fail"
    assert result["overall"] == "not_ready"


def test_readiness_close_beyond_stop_invalidates_long_and_short():
    long_bars = [_bar(BASE + 60, 0.65650, 0.65652, 0.65648, 0.65641)]
    result = compute_display_readiness(
        _alert(), long_bars, **_ready_kwargs())
    assert result["conditions"]["not_invalidated"] == "fail"
    short = _alert(direction="short", entry_range=[0.656493, 0.656547],
                   stop_loss=0.65663)
    short_bars = [_bar(BASE + 60, 0.65650, 0.65652, 0.65648, 0.65663)]
    result = compute_display_readiness(
        short, short_bars, **_ready_kwargs())
    assert result["conditions"]["not_invalidated"] == "fail"


def test_readiness_wick_touch_alone_does_not_invalidate():
    # A wick through the stop is a filled stop for the outcome job
    # (design §3), but invalidation speaks in closes (§1) — so a
    # wick alone leaves condition 3 green here.
    bars = [_bar(BASE + 60, 0.65650, 0.65652, 0.65630, 0.65650)]
    result = compute_display_readiness(
        _alert(), bars, **_ready_kwargs())
    assert result["conditions"]["not_invalidated"] == "pass"


def test_readiness_uncovered_account_is_unknown_never_ready_or_blocked():
    result = compute_display_readiness(
        _alert(), [_bar(BASE + 60, 0.65645, 0.65649, 0.65640, 0.65646)],
        **_ready_kwargs(account_covered=False))
    assert result["conditions"]["risk_lines_green"] == "unknown"
    assert result["conditions"]["no_open_position"] == "unknown"
    assert result["conditions"]["entry_untouched"] == "pass"
    assert result["overall"] == "unknown"


def test_readiness_risk_breach_fails_and_missing_read_is_unknown():
    result = compute_display_readiness(
        _alert(), [_bar(BASE + 60, 0.65645, 0.65649, 0.65640, 0.65646)],
        **_ready_kwargs(risk_breaches=2))
    assert result["conditions"]["risk_lines_green"] == "fail"
    assert result["overall"] == "not_ready"
    result = compute_display_readiness(
        _alert(), [_bar(BASE + 60, 0.65645, 0.65649, 0.65640, 0.65646)],
        **_ready_kwargs(risk_breaches=None))
    assert result["conditions"]["risk_lines_green"] == "unknown"
    assert result["overall"] == "unknown"


def test_readiness_open_position_fails_and_unknown_position_is_unknown():
    result = compute_display_readiness(
        _alert(), [_bar(BASE + 60, 0.65645, 0.65649, 0.65640, 0.65646)],
        **_ready_kwargs(position_open=True))
    assert result["conditions"]["no_open_position"] == "fail"
    result = compute_display_readiness(
        _alert(), [_bar(BASE + 60, 0.65645, 0.65649, 0.65640, 0.65646)],
        **_ready_kwargs(position_open=None))
    assert result["conditions"]["no_open_position"] == "unknown"
    assert result["overall"] == "unknown"


def test_readiness_no_bars_leaves_bar_conditions_unknown():
    result = compute_display_readiness(_alert(), [], **_ready_kwargs())
    assert result["conditions"]["entry_untouched"] == "unknown"
    assert result["conditions"]["not_invalidated"] == "unknown"
    assert result["conditions"]["expiry_alive"] == "pass"
    assert result["overall"] == "unknown"


def test_readiness_malformed_record_fields_are_unknown_not_guessed():
    broken = _alert(entry_range="nonsense", expires_at="not-a-date",
                    stop_loss="nonsense")
    result = compute_display_readiness(
        broken, [_bar(BASE + 60, 0.65645, 0.65649, 0.65640, 0.65646)],
        **_ready_kwargs())
    assert result["conditions"]["entry_untouched"] == "unknown"
    assert result["conditions"]["expiry_alive"] == "unknown"
    assert result["conditions"]["not_invalidated"] == "unknown"
    assert result["overall"] == "unknown"


# -------------------------------------------------------------- chart lines

def test_chart_lines_are_the_five_design_lines_in_order():
    lines = alert_chart_lines(_alert())
    assert [(line["kind"], line["style"]) for line in lines] == [
        ("entry_low", "dashed"), ("entry_high", "dashed"),
        ("stop_loss", "solid"), ("take_profit_1", "dashed"),
        ("take_profit_2", "solid")]
    assert [line["price"] for line in lines] == [
        0.656493, 0.656547, 0.65641, 0.65663, 0.65674]
    assert [line["title"] for line in lines] == [
        "entry low", "entry high", "SL", "TP1", "TP2"]


def test_chart_lines_empty_when_entry_range_or_levels_bad():
    assert alert_chart_lines(_alert(entry_range=[0.65, 0.65])) == []
    assert alert_chart_lines(_alert(entry_range="bad")) == []
    assert alert_chart_lines(_alert(stop_loss=None)) == []


def test_is_alert_for_chart_matches_symbol_and_timeframe_only():
    alert = _alert()
    assert is_alert_for_chart(alert, "AUDUSD", "M1") is True
    assert is_alert_for_chart(alert, "audusd", "m1") is True
    assert is_alert_for_chart(alert, "XAUUSD", "M1") is False
    assert is_alert_for_chart(alert, "AUDUSD", "M15") is False


def test_entry_bar_epoch_parses_and_rejects_garbage():
    assert entry_bar_epoch(_alert()) == BASE - 60
    assert entry_bar_epoch(_alert(entry_bar_time="garbage")) is None


def test_parse_iso_utc_handles_z_and_naive():
    assert parse_iso_utc(_iso(BASE)) == BASE
    assert parse_iso_utc("2026-12-08T03:20:00") == BASE
    assert parse_iso_utc("") is None
    assert parse_iso_utc(None) is None
    assert parse_iso_utc(123) is None


def test_module_has_no_settle_or_order_surface():
    names = {name for name in dir(alert_display)
             if not name.startswith("_")}
    assert not {name for name in names
                if "settle" in name or "order" in name}


def test_readiness_unknown_conditions_carry_named_reasons():
    result = compute_display_readiness(
        _alert(), [], **_ready_kwargs(account_covered=False))
    assert result["reasons"]["entry_untouched"] == "no_bars_after_issue"
    assert result["reasons"]["not_invalidated"] == "no_bars_after_issue"
    assert result["reasons"]["risk_lines_green"] == \
        "account_not_covered_by_live_read"
    assert result["reasons"]["no_open_position"] == \
        "account_not_covered_by_live_read"
    for code, state in result["conditions"].items():
        if state == "unknown":
            assert result["reasons"][code]
