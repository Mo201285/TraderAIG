"""Dynamic operator-authored MT5 defaults are stored, validated and non-authorising.

Defaults are maintained per account type (challenge, tournament, funded) so
manual operator choices can be applied consistently without being treated as
provider-verified terms.
"""

from pathlib import Path

import pytest

from challenge.operator_defaults import OperatorDefaultsStore


def _profile(result, account_type="challenge"):
    if isinstance(result, dict) and "defaults" in result and isinstance(result.get("defaults"), dict):
        if "profiles" in result or "account_type" in result:
            return result["defaults"]
    return result


def test_operator_defaults_persist_and_update(tmp_path):
    store = OperatorDefaultsStore(Path(tmp_path) / "defaults.json")
    updated = store.update({
        "profit_target": 5.0,
        "daily_loss_limit": 0.05,
        "minimum_trading_days": 5,
        "max_leverage": 1500.0,
        "drawdown_type": "trailing",
        "allowed_instruments": ["EURUSD", "GBPUSD", "BTCUSD", "ETHUSD"],
        "overnight": "crypto_only",
        "weekend": "crypto_only",
        "source": "operator supplied",
    })
    profile = _profile(updated)
    assert profile["daily_loss_limit"] == 0.05
    assert profile["max_leverage"] == 1500.0
    assert profile["origin"] == "operator"
    assert profile["provider_verified"] is False
    assert updated["account_type"] == "challenge"

    reloaded = OperatorDefaultsStore(Path(tmp_path) / "defaults.json")
    assert _profile(reloaded.get())["drawdown_type"] == "trailing"
    assert _profile(reloaded.get("challenge"))["drawdown_type"] == "trailing"


def test_default_instruments_and_holding_rules_match_operator_scope(
        tmp_path, monkeypatch):
    for name in (
        "MT5_OPERATOR_ALLOWED_INSTRUMENTS",
        "MT5_OPERATOR_OVERNIGHT",
        "MT5_OPERATOR_WEEKEND",
    ):
        monkeypatch.delenv(name, raising=False)

    defaults = _profile(OperatorDefaultsStore(Path(tmp_path) / "defaults.json").get())

    assert defaults["allowed_instruments"] == [
        "EURUSD", "GBPUSD", "BTCUSD", "ETHUSD"]
    assert defaults["overnight"] == "crypto_only"
    assert defaults["weekend"] == "crypto_only"


@pytest.mark.parametrize("changes", [
    {"daily_loss_limit": 0},
    {"daily_loss_limit": 1.5},
    {"drawdown_type": "unknown"},
    {"overnight": "sometimes"},
    {"allowed_instruments": "BTCUSD"},
])
def test_operator_defaults_reject_invalid_values(tmp_path, changes):
    store = OperatorDefaultsStore(Path(tmp_path) / "defaults.json")
    with pytest.raises(ValueError):
        store.update(changes)


def test_operator_defaults_reject_unknown_fields(tmp_path):
    store = OperatorDefaultsStore(Path(tmp_path) / "defaults.json")
    with pytest.raises(ValueError, match="unknown"):
        store.update({"provider_profit_target": 5.0})


def test_operator_defaults_are_isolated_per_account_type(tmp_path):
    store = OperatorDefaultsStore(Path(tmp_path) / "defaults.json")
    store.update({"profit_target": 9.0, "source": "op tournament"}, account_type="tournament")
    store.update({"profit_target": 6.0, "source": "op challenge"}, account_type="challenge")

    tournament = store.get("tournament")
    challenge = store.get("challenge")
    assert _profile(tournament)["profit_target"] == 9.0
    assert _profile(challenge)["profit_target"] == 6.0
    assert tournament["profiles"]["tournament"]["profit_target"] == 9.0
    assert tournament["profiles"]["challenge"]["profit_target"] == 6.0
    assert _profile(store.get("funded"))["profit_target"] == 5.0

    reloaded = OperatorDefaultsStore(Path(tmp_path) / "defaults.json")
    assert _profile(reloaded.get("tournament"))["profit_target"] == 9.0
    assert _profile(reloaded.get("challenge"))["profit_target"] == 6.0


def test_operator_defaults_load_legacy_flat_format(tmp_path):
    path = Path(tmp_path) / "defaults.json"
    path.write_text(
        '{"profit_target": 7.0, "source": "legacy", "account_type": "tournament"}',
        encoding="utf-8",
    )
    store = OperatorDefaultsStore(path)
    loaded = store.get("tournament")
    profile = _profile(loaded)
    assert profile["profit_target"] == 7.0
    assert profile["source"] == "legacy"
    assert profile["account_type"] == "tournament"
    assert profile["provider_verified"] is False
