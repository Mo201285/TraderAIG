"""One-time registry reclassification script (XAUUSD -> metal, BTCUSD -> crypto)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import json

import pytest

from scripts.reclassify_registry import main, reclassify


def _fixture_registry(tmp_path):
    """The live registry's shape, shrunk: one row per case."""
    rows = [
        {"strategy_id": "xauusd:ob_mitigation:v2", "variant_hash": "h",
         "family": "ob_mitigation", "asset": "XAUUSD", "stage": "candidate",
         "validation": None, "history": ["registered#candidate"],
         "live_performance": {}, "instrument_type": "unknown"},
        {"strategy_id": "btcusd:ob_mitigation:v0", "variant_hash": "h",
         "family": "ob_mitigation", "asset": "BTCUSD", "stage": "candidate",
         "validation": None, "history": ["registered#candidate"],
         "live_performance": {}, "instrument_type": "unknown"},
        {"strategy_id": "eurusd:ob_mitigation:v3", "variant_hash": "h",
         "family": "ob_mitigation", "asset": "EURUSD", "stage": "research",
         "validation": None, "history": ["registered#research"],
         "live_performance": {}, "instrument_type": "forex"},
        {"strategy_id": "btcusd:ict_liquidity_sweep_reversal:v1",
         "variant_hash": "h", "family": "ict_liquidity_sweep_reversal",
         "asset": "BTCUSD", "stage": "paper", "validation": None,
         "history": ["registered#research", "promote#candidate",
                     "promote#validated", "promote#paper"],
         "live_performance": {}, "instrument_type": "crypto"},
    ]
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(rows), encoding="utf-8")
    return path


def test_dry_run_reports_without_writing(tmp_path):
    path = _fixture_registry(tmp_path)
    before = path.read_text(encoding="utf-8")
    report = reclassify(path, apply=False)
    assert report["dry_run"] is True
    assert report["total"] == 4
    assert report["unknown_before"] == 2
    assert [(c["strategy_id"], c["new"]) for c in report["reclassified"]] == [
        ("xauusd:ob_mitigation:v2", "metal"),
        ("btcusd:ob_mitigation:v0", "crypto"),
    ]
    assert report["counts_after"] == {"crypto": 2, "forex": 1, "metal": 1}
    assert path.read_text(encoding="utf-8") == before  # untouched


def test_apply_writes_backup_and_is_idempotent(tmp_path):
    path = _fixture_registry(tmp_path)
    report = reclassify(path, apply=True)
    assert report["dry_run"] is False
    assert len(report["reclassified"]) == 2
    assert report["backup"] is not None
    assert Path(report["backup"]).exists()
    data = json.loads(path.read_text(encoding="utf-8"))
    by_id = {d["strategy_id"]: d for d in data}
    assert by_id["xauusd:ob_mitigation:v2"]["instrument_type"] == "metal"
    assert by_id["btcusd:ob_mitigation:v0"]["instrument_type"] == "crypto"
    assert by_id["eurusd:ob_mitigation:v3"]["instrument_type"] == "forex"
    assert by_id["btcusd:ict_liquidity_sweep_reversal:v1"]["instrument_type"] == "crypto"
    # the live-stage row is untouched in stage and history
    assert by_id["btcusd:ict_liquidity_sweep_reversal:v1"]["stage"] == "paper"
    # second run: nothing left to do
    again = reclassify(path, apply=True)
    assert again["reclassified"] == []
    assert again["unknown_before"] == 0


def test_cli_dry_run_returns_zero(tmp_path):
    path = _fixture_registry(tmp_path)
    assert main(["--registry", str(path)]) == 0
    assert main(["--registry", str(path), "--dry-run"]) == 0


def test_cli_rejects_contradictory_flags(tmp_path, capsys):
    path = _fixture_registry(tmp_path)
    with pytest.raises(SystemExit, match="2"):
        main(["--registry", str(path), "--dry-run", "--apply"])
    # dry-run through the CLI also writes nothing
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data[0]["instrument_type"] == "unknown"


def test_missing_registry_file_exits_2(tmp_path, capsys):
    assert main(["--registry", str(tmp_path / "nope.json")]) == 2
    assert "not found" in capsys.readouterr().err
