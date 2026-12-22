import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from operations.sre import (  # noqa: E402
    DEFAULT_SLOS, compare_parity, error_budget_report, evaluate_slo,
    parity_manifest, recovery_drill, validate_postmortem,
)


def test_no_observations_is_insufficient_not_success():
    r = evaluate_slo(DEFAULT_SLOS[0], 0, 0)
    assert r["status"] == "insufficient_data"
    assert r["live_effect"] == "none"


def test_error_budget_breach_recommends_freeze_never_enforces():
    report = error_budget_report({
        "intent_to_ack_latency": (900, 1000),       # 90% < 99.5%
        "unknown_state_orders": (999, 1000),        # 1 unknown = breach
    })
    assert report["change_freeze_recommended"] is True
    assert set(report["breached"]) == {
        "intent_to_ack_latency", "unknown_state_orders"}
    # unmeasured SLOs named, not omitted
    assert "stale_data_age" in report["insufficient_data"]
    assert report["live_effect"] == "none"


def test_within_budget_no_freeze():
    report = error_budget_report(
        {s.name: (10000, 10000) for s in DEFAULT_SLOS})
    assert report["change_freeze_recommended"] is False
    assert report["breached"] == []


def test_budget_low_warning():
    slo = [s for s in DEFAULT_SLOS if s.name == "backend_probe_response"][0]
    r = evaluate_slo(slo, 992, 1000)  # allowed bad 10, used 8 = 80%
    assert r["status"] == "budget_low"


def test_parity_ok_and_breaks_named(tmp_path):
    (tmp_path / "a.py").write_text("x=1\n")
    (tmp_path / "b.py").write_text("y=2\n")
    expected = parity_manifest(tmp_path, ["a.py", "b.py"], ["KEY_A"])
    assert compare_parity(expected, expected)["ok"] is True
    (tmp_path / "a.py").write_text("x=999\n")  # Knight-style drift
    actual = parity_manifest(tmp_path, ["a.py"], ["KEY_A", "KEY_B"])
    verdict = compare_parity(expected, actual)
    assert verdict["ok"] is False
    assert verdict["mismatched_files"] == ["a.py"]
    assert verdict["missing_files"] == ["b.py"]
    assert verdict["extra_env_keys"] == ["KEY_B"]
    # hashes/key names only -- no values anywhere
    assert "999" not in str(actual)


def test_recovery_drill_isolated_and_timed(tmp_path):
    src = tmp_path / "src"
    (src / ".data").mkdir(parents=True)
    (src / ".data" / "state.json").write_text('{"k": 1}')
    result = recovery_drill(src, tmp_path / "drill", sources=[".data"])
    assert result["ok"] is True
    assert result["status"] == "drill_passed"
    assert result["file_count"] == 1
    assert result["timings_seconds"]["total"] >= 0
    restored = Path(result["isolated_target"]) / ".data" / "state.json"
    assert restored.read_text() == '{"k": 1}'
    assert result["live_effect"] == "none"


def test_recovery_drill_refuses_target_inside_source(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    result = recovery_drill(src, src / "drill")
    assert result["ok"] is False
    assert result["status"] == "refused_target_inside_source"


def test_postmortem_completeness_named():
    bad = validate_postmortem({"incident": "x"})
    assert bad["ok"] is False
    assert "root_cause" in bad["missing_fields"]
    good = validate_postmortem({
        "incident": "x", "detected_at": "t", "resolved_at": "t",
        "user_impact": "none", "timeline": ["a"], "root_cause": "r",
        "what_went_well": "w", "action_items": ["fix"]})
    assert good["ok"] is True
