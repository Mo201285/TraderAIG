from pathlib import Path

import pytest

from ft_affiliate.browser import BrowserError, _validate_affiliate_url
from ft_affiliate.config import ConfigError, load_config, validate_api_url


def test_config_defaults_are_disabled_and_api_environment_override_is_validated(
    monkeypatch,
):
    example = Path(__file__).parents[2] / "ft_affiliate" / "config.example.toml"
    monkeypatch.delenv("TRADERAIG_API_URL", raising=False)
    config = load_config(example)
    assert config.enabled is False
    assert config.dry_run is True
    assert config.max_attempts == 5
    assert config.rules[0].commission_type == "first"
    monkeypatch.setenv("TRADERAIG_API_URL", "http://127.0.0.1:8000")
    assert load_config(example).api_url == "http://127.0.0.1:8000"
    with pytest.raises(ConfigError, match="HTTPS or HTTP loopback"):
        validate_api_url("http://api.example.test")


def test_browser_scope_accepts_only_affiliate_page_and_known_pagination():
    assert _validate_affiliate_url(
        "https://app.fortraders.com/trading/affiliate?page=2"
    ).endswith("?page=2")
    with pytest.raises(BrowserError, match="Only the authenticated"):
        _validate_affiliate_url("https://app.fortraders.com/trading/profile")
    with pytest.raises(BrowserError, match="unsupported query"):
        _validate_affiliate_url(
            "https://app.fortraders.com/trading/affiliate?customer=1042"
        )
