"""FundedNext thin runner (recommendations system, step 2).

Covers ``scripts/fundednext_recommend.py`` as a thin runner over the
generalised evaluator chain: the FundedNext profile/account shape,
the output contract (``recommendations.json``, the shape the watch
pulls), the empty-cleared early return (no terminal attach), and the
ERROR-verdict behaviour. The chain itself is tested by
``tests/test_risk/test_evaluator_chain.py``; here ``run_chain`` is
stubbed so the runner's own translation is what is exercised. The
real MT5 module is never imported: the adapter takes ``mt5=None``
and the stubbed chain never touches a terminal.
"""

import importlib.util
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from operations.evaluator_chain import (  # noqa: E402
    ChainError,
    ChainReasonCode,
    ChainRunResult,
    Recommendation,
)

_spec = importlib.util.spec_from_file_location(
    "fundednext_recommend", REPO_ROOT / "scripts" / "fundednext_recommend.py")
fundednext_recommend = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fundednext_recommend)

SID = "audusd:ict_liquidity_sweep_reversal:v1"
NOW_S = 1796670000


def _config(tmp_path, login="35609990"):
    cfg = {"active_account": login,
           "accounts": {login: {
               "server": "FundedNext-Server3",
               "broker": "FundedNext",
               "venue": "mt5",
               "terminal_path": "C:/projac/TraderAIG/mt5-dev/terminal64.exe",
               "cleared_file": "cleared_strategies.json"}}}
    path = tmp_path / "fundednext_evaluator_config.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return path


def _entry():
    return {
        "strategy_id": SID, "asset": "AUDUSD",
        "family": "ict_liquidity_sweep_reversal", "venue": "mt5",
        "status": "active",
        "cleared_at": "2026-12-07T07:03:00Z",
        "cleared_by": "user",
        "decision": "cleared_with_conditions",
        "condition": "thin margin",
        "evidence": {
            "ev_r": 0.489, "pf": 2.392, "trades": 37,
            "oos_ev": 1.1401, "walkforward": "4/4",
            "survival": 0.977, "gates_passed": 7,
            "sensitivity": {"ev_r": 0.0345, "pf": 1.0661},
            "verdicts_file": "retest_fundednext_dec7.json",
            "window_utc": "2026-12-01/2026-12-07",
        },
    }


def _cleared_doc(entries, account="35609990"):
    return {"account": account, "venue": "mt5",
            "broker": "FundedNext", "server": "FundedNext-Server3",
            "cleared": entries}


def _write(tmp_path, name, data):
    path = tmp_path / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _recommendation():
    return Recommendation(
        strategy_id=SID, symbol="AUDUSD", direction="long",
        entry=0.65942, entry_range=(0.65892, 0.65992),
        entry_bar_time="2026-12-07T18:59:00Z",
        expires_at="2026-12-07T20:00:00Z",
        stop_loss=0.65742, sl_distance=0.002,
        sl_distance_usd_per_lot=200.0, risk_usd=1000.0,
        risk_pct_equity=1.0, take_profit_1=0.66142,
        take_profit_2=0.66342, lots=5.0, volume_min=0.01,
        volume_max=5.0, volume_step=0.01,
        competition_max_lots=5.0, commission_usd=30.0,
        net_ev_usd=459.0, reason={"strategy": SID},
        invalidation="a candle close beyond the stop",
        condition="thin margin",
        key=f"{SID}:long:1796669940",
        alert_id=f"{SID}:long:1796669940",
        issued_at="2026-12-07T19:00:00Z",
        bar_window_ref={"venue": "mt5", "symbol": "AUDUSD",
                        "timeframe": "M1", "bars": 300},
        account="35609990", venue="mt5",
        server="FundedNext-Server3",
        broker="FundedNext",
        family="ict_liquidity_sweep_reversal", version="v1",
        variant_hash="d664bef77ccce0e7", status="open",
        source="evaluator-chain:fundednext")


def _chain_result(**over):
    kw = dict(
        run_id="run-1", profile_name="fundednext",
        account="35609990", venue="mt5",
        server="FundedNext-Server3", mode="advisory",
        generated_at_utc="2026-12-07T19:00:00Z",
        cleared_seen=1, offered_symbols=("AUDUSD", "EURUSD"),
        evaluated=[{"strategy_id": SID, "symbol": "AUDUSD",
                    "signal": True,
                    "recommendation": _recommendation().to_dict(),
                    "refusal_code": None, "refusal_reason": None,
                    "skipped_not_offered": False}],
        recommendations=[_recommendation()],
        alert_events=[], global_refusal=None,
        global_refusal_code=None, notes=[],
        recorded=True, equity=98389.0)
    kw.update(over)
    return ChainRunResult(**kw)


# -- the FundedNext shape ------------------------------------------------

def test_build_profile_carries_the_competition_terms(tmp_path):
    cleared = _write(tmp_path, "cleared.json", _cleared_doc([_entry()]))
    config = json.loads(_config(tmp_path).read_text(encoding="utf-8"))
    login, account = fundednext_recommend.resolve_account(config)
    profile = fundednext_recommend.build_profile(
        account, cleared, login)
    assert profile.execution_mode == "advisory"
    assert profile.limits_provider == {"daily_pct": 5.0,
                                       "overall_pct": 10.0}
    assert profile.limits_owner == {
        "per_trade_pct": 1.0, "daily_pct": 3.0,
        "trailing_dd_pct": 10.0, "overall_warning_pct": 7.0}
    assert profile.sizing_base == {
        "basis": "equity", "risk_per_trade_pct": 1.0,
        "nominal_cap_pct": 6.0}
    assert profile.session == {
        "mode": "trading", "start": "2026-12-01T00:00:00Z",
        "end": "2026-12-14T19:00:00Z"}
    assert profile.competition_id == 67
    assert profile.validate().ok


def test_build_account_dict_carries_the_venue_terms(tmp_path):
    config = json.loads(_config(tmp_path).read_text(encoding="utf-8"))
    login, account = fundednext_recommend.resolve_account(config)
    out = fundednext_recommend.build_account_dict(account, login)
    assert out["login"] == "35609990"
    assert out["server"] == "FundedNext-Server3"
    assert out["broker"] == "FundedNext"
    assert out["baseline"] == 100000.0
    assert out["commission_per_lot"] == 3.0
    assert out["competition_max_lots"] == {"forex": 5.0, "other": 3.0}
    assert out["max_open_positions"] == 5


# -- the output contract ---------------------------------------------------

def test_evaluate_translates_the_chain_result(tmp_path, monkeypatch):
    config = json.loads(_config(tmp_path).read_text(encoding="utf-8"))
    cleared = _write(tmp_path, "cleared.json",
                     _cleared_doc([_entry()]))
    defs = _write(tmp_path, "fundednext_cleared_definitions.json",
                  {"strategies": {SID: {"variant_hash": "x",
                                        "instrument_type": "forex"}}})
    seen = {}

    def fake_run_chain(**kwargs):
        seen.update(kwargs)
        return _chain_result()

    monkeypatch.setattr(fundednext_recommend, "run_chain",
                        fake_run_chain)
    result = fundednext_recommend.evaluate(
        config, run_dir=str(tmp_path), cleared_path=str(cleared),
        definitions_path=str(defs), now_s=NOW_S)

    # The runner's own shape: the watch's contract, exactly.
    assert result["account"] == "35609990"
    assert result["server"] == "FundedNext-Server3"
    assert result["broker"] == "FundedNext"
    assert result["venue"] == "mt5"
    assert result["run_dir"] == str(tmp_path)
    assert result["cleared_file_account"] == "35609990"
    assert result["cleared_seen"] == 1
    assert result["offered_symbols"] == ["AUDUSD", "EURUSD"]
    assert result["equity"] == 98389.0
    assert result["global_refusal"] is None
    # The chain's refusal_code is dropped: it was never in this
    # contract.
    row = result["evaluated"][0]
    assert row["strategy_id"] == SID
    assert row["signal"] is True
    assert "refusal_code" not in row
    assert row["refusal_reason"] is None
    rec = result["recommendations"][0]
    assert rec["strategy_id"] == SID
    assert rec["source"] == "evaluator-chain:fundednext"
    assert rec["status"] == "open"
    assert rec["broker"] == "FundedNext"
    # The runner's call into the chain: the FundedNext source, the
    # script's own risk-state file (the day-start/peak series is
    # unbroken), recording on.
    assert seen["source"] == "evaluator-chain:fundednext"
    assert seen["risk_state_file"] == str(
        tmp_path / "fundednext_evaluator_state_35609990.json")
    assert seen["record"] is True
    assert seen["now"] == NOW_S


def test_evaluate_empty_cleared_attaches_to_no_terminal(
        tmp_path, monkeypatch):
    config = json.loads(_config(tmp_path).read_text(encoding="utf-8"))
    cleared = _write(tmp_path, "cleared.json", _cleared_doc([]))
    defs = _write(tmp_path, "fundednext_cleared_definitions.json",
                  {"strategies": {}})

    def fail_run_chain(**kwargs):
        raise AssertionError("run_chain must not be called")

    monkeypatch.setattr(fundednext_recommend, "run_chain",
                        fail_run_chain)
    result = fundednext_recommend.evaluate(
        config, run_dir=str(tmp_path), cleared_path=str(cleared),
        definitions_path=str(defs), now_s=NOW_S)
    assert result["recommendations"] == []
    assert result["evaluated"] == []
    assert result["cleared_seen"] == 0
    assert "equity" not in result
    assert any("no active entries" in n for n in result["notes"])


def test_evaluate_context_feeds_only_day_start_and_peak(
        tmp_path, monkeypatch):
    config = json.loads(_config(tmp_path).read_text(encoding="utf-8"))
    cleared = _write(tmp_path, "cleared.json",
                     _cleared_doc([_entry()]))
    defs = _write(tmp_path, "fundednext_cleared_definitions.json",
                  {"strategies": {SID: {"variant_hash": "x",
                                        "instrument_type": "forex"}}})
    seen = {}

    def fake_run_chain(**kwargs):
        seen.update(kwargs)
        return _chain_result(evaluated=[], recommendations=[],
                             cleared_seen=1, equity=98389.0)

    monkeypatch.setattr(fundednext_recommend, "run_chain",
                        fake_run_chain)
    context = {"equity": 111111.0, "day_start_equity": 99000.0,
               "peak_equity": 99500.0, "open_symbols": ["EURUSD"],
               "open_count": 1}
    result = fundednext_recommend.evaluate(
        config, run_dir=str(tmp_path), cleared_path=str(cleared),
        definitions_path=str(defs), context=context, now_s=NOW_S)
    # Only day_start/peak travel into the chain; the terminal's own
    # equity (the chain's live context) is what is reported.
    assert seen["risk_state"] == {"day_start_equity": 99000.0,
                                  "peak_equity": 99500.0}
    assert result["equity"] == 98389.0


def test_main_writes_the_state_files_and_exits_zero(
        tmp_path, monkeypatch, capsys):
    config_path = _config(tmp_path)
    cleared = _write(tmp_path, "cleared.json",
                     _cleared_doc([_entry()]))
    defs = _write(tmp_path, "fundednext_cleared_definitions.json",
                  {"strategies": {SID: {"variant_hash": "x",
                                        "instrument_type": "forex"}}})
    monkeypatch.setattr(
        fundednext_recommend, "run_chain",
        lambda **kwargs: _chain_result())
    code = fundednext_recommend.main([
        "--config", str(config_path), "--run-dir", str(tmp_path),
        "--cleared-file", str(cleared),
        "--definitions-file", str(defs)])
    assert code == 0
    canonical = json.loads(
        (tmp_path / "recommendations.json").read_text(
            encoding="utf-8"))
    assert canonical["account"] == "35609990"
    assert len(canonical["recommendations"]) == 1
    per_account = json.loads(
        (tmp_path / "recommendations_35609990.json").read_text(
            encoding="utf-8"))
    assert per_account == canonical


def test_main_chain_error_writes_error_json_and_exits_two(
        tmp_path, monkeypatch, capsys):
    config_path = _config(tmp_path)
    cleared = _write(tmp_path, "cleared.json",
                     _cleared_doc([_entry()]))
    defs = _write(tmp_path, "fundednext_cleared_definitions.json",
                  {"strategies": {SID: {"variant_hash": "x",
                                        "instrument_type": "forex"}}})

    def boom(**kwargs):
        raise ChainError(ChainReasonCode.TERMINAL_UNAVAILABLE,
                         "mt5.initialize failed")

    monkeypatch.setattr(fundednext_recommend, "run_chain", boom)
    code = fundednext_recommend.main([
        "--config", str(config_path), "--run-dir", str(tmp_path),
        "--cleared-file", str(cleared),
        "--definitions-file", str(defs)])
    assert code == 2
    err = json.loads(
        (tmp_path / "recommendations.json").read_text(
            encoding="utf-8"))
    assert err["verdict"] == "ERROR"
    assert err["account"] == "35609990"
    assert "mt5.initialize failed" in err["error"]
