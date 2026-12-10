"""The unified recommendation schema: the §2.6 shape binds, and the four
real clearance files pass it as they are.

Step 1 is definition + read-only validation: these tests pin the schema
(the Recommendation object and the clearance file) and prove the real
files need no loosening to pass it. Step 2 makes the six fields
(broker, family, version, variant_hash, status, source) mandatory
in every Recommendation.
"""
import copy
import json
import re
from pathlib import Path

import pytest

from operations import clearance_index as ci
from operations import recommendation_schema as rs
from operations.evaluator_chain import Recommendation


def _valid_recommendation():
    return {
        "strategy_id": "audusd:ict_liquidity_sweep_reversal:v1",
        "symbol": "AUDUSD",
        "direction": "long",
        "entry": 0.65,
        "entry_range": [0.6495, 0.6505],
        "entry_bar_time": "2026-12-10T14:00:00Z",
        "expires_at": "2026-12-10T15:00:00Z",
        "stop_loss": 0.648,
        "sl_distance": 0.002,
        "sl_distance_usd_per_lot": 200.0,
        "risk_usd": 1000.0,
        "risk_pct_equity": 0.01,
        "take_profit_1": 0.652,
        "take_profit_2": 0.654,
        "lots": 5.0,
        "volume_min": 0.01,
        "volume_max": 100.0,
        "volume_step": 0.01,
        "competition_max_lots": 5.0,
        "commission_usd": 45.0,
        "net_ev_usd": 489.0,
        "reason": {"ev_r": 0.489, "pf": 2.39, "trades": 37},
        "invalidation": "close below 0.6480",
        "condition": "thin_margin: first in the revocation queue",
        "key": "audusd:ict_liquidity_sweep_reversal:v1:long:2026-12-10T14:00:00Z",
        "alert_id": "audusd:ict_liquidity_sweep_reversal:v1:long:2026-12-10T14:00:00Z",
        "issued_at": "2026-12-10T14:00:00Z",
        "bar_window_ref": {"symbol": "AUDUSD", "timeframe": "M1",
                           "bars": 300},
        "account": "35609990",
        "venue": "mt5",
        "server": "FundedNext-Server3",
        "broker": "FundedNext",
        "family": "ict_liquidity_sweep_reversal",
        "version": "v1",
        "variant_hash": "abc123",
        "status": "open",
        "source": "evaluator-chain",
    }


def _valid_evidence():
    return {
        "bars_m1": 6000,
        "trades": 37,
        "win_rate": 0.6,
        "ev_r": 0.489,
        "pf": 2.39,
        "max_drawdown_r": 1.0,
        "oos_ev": 1.14,
        "walkforward": "4/4",
        "survival": 0.977,
        "gates_passed": "7/7",
        "sensitivity": {"core_ok": True, "cost_r": 0.1, "ev_r": 0.03,
                        "pf": 1.06},
        "variant_hash_match": True,
        "verdicts_file": "hidden_files/x.json",
        "verdicts_sha256": "a" * 64,
        "window_utc": "2026-12-01 00:00 -> 2026-12-07 04:41",
    }


def _valid_entry():
    return {
        "strategy_id": "audusd:ict_liquidity_sweep_reversal:v1",
        "asset": "AUDUSD",
        "family": "ict_liquidity_sweep_reversal",
        "decision": "cleared",
        "status": "active",
        "cleared_at": "2026-12-10T00:00:00Z",
        "cleared_by": "governance (user decision)",
        "condition": None,
        "revocation_reason": None,
        "revoked_at": None,
        "venue": "mt5",
        "evidence": _valid_evidence(),
    }


def _valid_clearance_doc():
    return {
        "account": "99999999",
        "broker": "TestBroker",
        "server": "Test-Server",
        "venue": "mt5",
        "updated_at": "2026-12-10T00:00:00Z",
        "cleared": [_valid_entry()],
    }


def _repo_root():
    return Path(__file__).resolve().parents[2]


# -- the Recommendation shape -------------------------------------------------

def test_valid_recommendation_dict_passes():
    problems, notes = rs.validate_recommendation(_valid_recommendation())
    assert problems == []
    # Step 2: the six fields are present and mandatory -- no
    # "step 2" note remains.
    assert not any("step 2" in note for note in notes)


def test_producer_output_passes_the_schema():
    """The chain's own Recommendation.to_dict() validates clean."""
    data = _valid_recommendation()
    rec = Recommendation(
        strategy_id=data["strategy_id"],
        symbol=data["symbol"],
        direction=data["direction"],
        entry=data["entry"],
        entry_range=tuple(data["entry_range"]),
        entry_bar_time=data["entry_bar_time"],
        expires_at=data["expires_at"],
        stop_loss=data["stop_loss"],
        sl_distance=data["sl_distance"],
        sl_distance_usd_per_lot=data["sl_distance_usd_per_lot"],
        risk_usd=data["risk_usd"],
        risk_pct_equity=data["risk_pct_equity"],
        take_profit_1=data["take_profit_1"],
        take_profit_2=data["take_profit_2"],
        lots=data["lots"],
        volume_min=data["volume_min"],
        volume_max=data["volume_max"],
        volume_step=data["volume_step"],
        competition_max_lots=data["competition_max_lots"],
        commission_usd=data["commission_usd"],
        net_ev_usd=data["net_ev_usd"],
        reason=data["reason"],
        invalidation=data["invalidation"],
        condition=data["condition"],
        key=data["key"],
        alert_id=data["alert_id"],
        issued_at=data["issued_at"],
        bar_window_ref=data["bar_window_ref"],
        account=data["account"],
        venue=data["venue"],
        server=data["server"],
        broker=data["broker"],
        family=data["family"],
        version=data["version"],
        variant_hash=data["variant_hash"],
        status=data["status"],
        source=data["source"],
    )
    problems, _notes = rs.validate_recommendation(rec.to_dict())
    assert problems == []


def test_producer_output_round_trips_through_from_dict():
    data = _valid_recommendation()
    rebuilt = Recommendation.from_dict(copy.deepcopy(data))
    assert rebuilt.to_dict()["key"] == data["key"]
    problems, _notes = rs.validate_recommendation(rebuilt.to_dict())
    assert problems == []


@pytest.mark.parametrize("missing", ["entry", "stop_loss", "take_profit_2",
                                     "lots", "reason", "key", "account",
                                     "venue", "server"])
def test_missing_required_field_is_a_problem(missing):
    data = _valid_recommendation()
    del data[missing]
    problems, _notes = rs.validate_recommendation(data)
    assert any(missing in p for p in problems)


@pytest.mark.parametrize("missing", ["broker", "family", "version",
                                     "variant_hash", "status",
                                     "source"])
def test_missing_step2_field_is_a_problem(missing):
    """Step 2: a Recommendation missing any of the six fields is
    a problem (variant_hash may be null, but the field itself
    must be present)."""
    data = _valid_recommendation()
    del data[missing]
    problems, _notes = rs.validate_recommendation(data)
    assert any(missing in p for p in problems)


def test_step2_variant_hash_may_be_null():
    data = _valid_recommendation()
    data["variant_hash"] = None
    problems, _notes = rs.validate_recommendation(data)
    assert problems == []


def test_bad_direction_is_a_problem():
    data = _valid_recommendation()
    data["direction"] = "up"
    problems, _notes = rs.validate_recommendation(data)
    assert problems


def test_entry_range_reversed_is_a_problem():
    data = _valid_recommendation()
    data["entry_range"] = [0.6505, 0.6495]
    problems, _notes = rs.validate_recommendation(data)
    assert problems


def test_entry_outside_its_range_is_a_problem():
    data = _valid_recommendation()
    data["entry"] = 0.651
    problems, _notes = rs.validate_recommendation(data)
    assert problems


def test_stop_loss_on_the_wrong_side_is_a_problem():
    data = _valid_recommendation()
    data["stop_loss"] = 0.652
    problems, _notes = rs.validate_recommendation(data)
    assert problems


def test_take_profit_2_must_be_beyond_take_profit_1():
    data = _valid_recommendation()
    data["take_profit_2"] = 0.651
    problems, _notes = rs.validate_recommendation(data)
    assert problems


def test_short_side_ordering_is_mirrored():
    data = _valid_recommendation()
    data.update({
        "direction": "short",
        "entry": 0.65,
        "entry_range": [0.6495, 0.6505],
        "stop_loss": 0.652,
        "take_profit_1": 0.648,
        "take_profit_2": 0.646,
    })
    problems, _notes = rs.validate_recommendation(data)
    assert problems == []
    data["take_profit_1"] = 0.652
    problems, _notes = rs.validate_recommendation(data)
    assert problems


def test_alert_id_must_equal_key():
    data = _valid_recommendation()
    data["alert_id"] = "something-else"
    problems, _notes = rs.validate_recommendation(data)
    assert problems


def test_non_object_is_a_problem():
    problems, _notes = rs.validate_recommendation(["not", "a", "dict"])
    assert problems


def test_step2_fields_are_validated_when_present():
    data = _valid_recommendation()
    # "revoked" is a real lifecycle state (a withdrawn clearance
    # revokes its open recommendations); the fixture's "open"
    # also passes.
    data["status"] = "revoked"
    problems, notes = rs.validate_recommendation(data)
    assert problems == []
    assert not any("step 2" in note for note in notes)
    data["status"] = "flying"
    problems, _notes = rs.validate_recommendation(data)
    assert problems
    data = _valid_recommendation()
    data["variant_hash"] = 123
    problems, _notes = rs.validate_recommendation(data)
    assert problems
    data = _valid_recommendation()
    data["broker"] = ""
    problems, _notes = rs.validate_recommendation(data)
    assert problems


def test_unknown_key_is_a_note_not_a_problem():
    data = _valid_recommendation()
    data["future_field"] = 1
    problems, notes = rs.validate_recommendation(data)
    assert problems == []
    assert any("future_field" in note for note in notes)


# -- the clearance-file shape -------------------------------------------------

def test_valid_clearance_doc_passes():
    problems, notes = rs.validate_clearance_file(_valid_clearance_doc())
    assert problems == []
    assert notes == []


#: The December file's documented extra keys (step 6): the two
#: accounts, the programme, and the sensitivity-method note per
#: entry. The schema notes them, never rejects them; the test
#: allow-lists exactly these keys, nothing else.
_DECEMBER_FILE_NOTE_KEYS = (
    ["accounts", "program"]
    + ["core_source", "sensitivity_method"] * 3)


@pytest.mark.parametrize("rel", ci.DEFAULT_CLEARANCE_FILES)
def test_the_four_real_clearance_files_pass_as_they_are(rel):
    """No loosening: the real files pass the unified schema unchanged."""
    path = _repo_root() / rel
    assert path.exists(), f"real clearance file missing: {rel}"
    problems, notes = rs.validate_clearance_file(
        json.loads(path.read_text(encoding="utf-8")))
    assert problems == [], f"{rel}: {problems}"
    if rel == ci.DECEMBER_CLEARANCE_FILE:
        noted = sorted(
            match.group(1)
            for note in notes
            for match in [re.search(r"key '([^']+)'", note)]
            if match is not None)
        assert noted == sorted(_DECEMBER_FILE_NOTE_KEYS), (
            f"{rel}: unexpected notes: {notes}")
    else:
        assert notes == [], f"{rel}: unexpected notes: {notes}"


@pytest.mark.parametrize("rel", ci.DEFAULT_CLEARANCE_FILES)
def test_the_four_real_clearance_files_load(rel):
    data, _notes = rs.load_clearance_file(_repo_root() / rel)
    assert data["venue"] in rs.CLEARANCE_VENUES
    assert len(data["cleared"]) > 0


@pytest.mark.parametrize("missing", ["account", "venue", "cleared",
                                     "strategy_id", "asset", "family",
                                     "decision", "status", "cleared_at",
                                     "cleared_by", "evidence"])
def test_clearance_missing_required_field_is_a_problem(missing):
    doc = _valid_clearance_doc()
    if missing in doc:
        del doc[missing]
    else:
        del doc["cleared"][0][missing]
    problems, _notes = rs.validate_clearance_file(doc)
    assert any(missing in p for p in problems)


def test_clearance_bad_decision_is_a_problem():
    doc = _valid_clearance_doc()
    doc["cleared"][0]["decision"] = "rejected"
    problems, _notes = rs.validate_clearance_file(doc)
    assert problems


def test_clearance_bad_venue_is_a_problem():
    doc = _valid_clearance_doc()
    doc["venue"] = "nowhere"
    problems, _notes = rs.validate_clearance_file(doc)
    assert problems


def test_clearance_entry_venue_must_match_the_file_venue():
    doc = _valid_clearance_doc()
    doc["cleared"][0]["venue"] = "cex"
    problems, _notes = rs.validate_clearance_file(doc)
    assert problems


def test_clearance_entry_venue_is_optional_fundednext_shape():
    """Finding 2026-12-10: the real FundedNext file omits per-entry
    venue; the top-level venue binds (the rule validate_cleared already
    documents). The schema accepts that shape."""
    doc = _valid_clearance_doc()
    del doc['cleared'][0]['venue']
    problems, _notes = rs.validate_clearance_file(doc)
    assert problems == []


def test_clearance_bad_strategy_id_shape_is_a_problem():
    doc = _valid_clearance_doc()
    doc["cleared"][0]["strategy_id"] = "AUDUSD v1"
    problems, _notes = rs.validate_clearance_file(doc)
    assert problems


def test_clearance_revoked_entry_needs_reason_and_time():
    doc = _valid_clearance_doc()
    doc["cleared"][0]["status"] = "revoked"
    problems, _notes = rs.validate_clearance_file(doc)
    assert len(problems) == 2
    doc["cleared"][0]["revoked_at"] = "2026-12-10T01:00:00Z"
    doc["cleared"][0]["revocation_reason"] = "live costs above snapshot"
    problems, _notes = rs.validate_clearance_file(doc)
    assert problems == []


def test_clearance_active_entry_must_not_carry_revocation():
    doc = _valid_clearance_doc()
    doc["cleared"][0]["revoked_at"] = "2026-12-10T01:00:00Z"
    problems, _notes = rs.validate_clearance_file(doc)
    assert problems


def test_clearance_bad_evidence_core_is_a_problem():
    doc = _valid_clearance_doc()
    doc["cleared"][0]["evidence"]["verdicts_sha256"] = "not-a-sha"
    problems, _notes = rs.validate_clearance_file(doc)
    assert problems
    doc = _valid_clearance_doc()
    doc["cleared"][0]["evidence"]["walkforward"] = "4 of 4"
    problems, _notes = rs.validate_clearance_file(doc)
    assert problems
    doc = _valid_clearance_doc()
    doc["cleared"][0]["evidence"]["win_rate"] = 1.5
    problems, _notes = rs.validate_clearance_file(doc)
    assert problems
    doc = _valid_clearance_doc()
    del doc["cleared"][0]["evidence"]["sensitivity"]["core_ok"]
    problems, _notes = rs.validate_clearance_file(doc)
    assert problems


def test_clearance_entry_level_ev_pf_extras_are_allowed():
    """FundedNext repeats ev_r/pf at entry level: tolerated, documented."""
    doc = _valid_clearance_doc()
    doc["cleared"][0]["ev_r"] = 0.489
    doc["cleared"][0]["pf"] = 2.3917
    problems, notes = rs.validate_clearance_file(doc)
    assert problems == []
    assert notes == []


def test_clearance_non_object_is_a_problem():
    problems, _notes = rs.validate_clearance_file(["not", "a", "dict"])
    assert problems


def test_load_missing_clearance_file_raises_missing(tmp_path):
    with pytest.raises(rs.ClearanceFileError) as excinfo:
        rs.load_clearance_file(tmp_path / "no-such-file.json")
    assert excinfo.value.reason == "missing"


def test_load_corrupt_clearance_file_raises_invalid(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(rs.ClearanceFileError) as excinfo:
        rs.load_clearance_file(path)
    assert excinfo.value.reason == "invalid"


def test_load_schema_invalid_clearance_file_raises_invalid(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text(json.dumps({"account": "1"}), encoding="utf-8")
    with pytest.raises(rs.ClearanceFileError) as excinfo:
        rs.load_clearance_file(path)
    assert excinfo.value.reason == "invalid"
