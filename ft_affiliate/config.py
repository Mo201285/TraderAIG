from __future__ import annotations

import ipaddress
import os
import tomllib
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlsplit

from .models import Rule


class ConfigError(ValueError):
    """Raised when local configuration is invalid or unsafe."""


@dataclass(frozen=True)
class Config:
    database_path: Path
    browser_endpoint: str
    api_url: str
    enabled: bool
    dry_run: bool
    max_attempts: int
    timeout_seconds: float
    rules: tuple[Rule, ...]


def _decimal(value: object, field: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ConfigError(f"Invalid decimal in {field}") from exc
    if not result.is_finite():
        raise ConfigError(f"Invalid decimal in {field}")
    return result


def _loopback(hostname: str | None) -> bool:
    if not hostname:
        return False
    if hostname.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def validate_api_url(url: str) -> str:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise ConfigError("Invalid TraderAIG API URL") from exc
    if parts.username or parts.password or parts.fragment or parts.query or not parts.hostname:
        raise ConfigError("Invalid TraderAIG API URL")
    if parts.scheme == "https":
        return url.rstrip("/")
    if parts.scheme == "http" and _loopback(parts.hostname):
        return url.rstrip("/")
    if port is not None and not 1 <= port <= 65535:
        raise ConfigError("Invalid TraderAIG API URL")
    raise ConfigError("API URL must use HTTPS or HTTP loopback")


def _rules(raw_rules: object) -> tuple[Rule, ...]:
    if not isinstance(raw_rules, list):
        raise ConfigError("rules must be an array of tables")
    result: list[Rule] = []
    for index, item in enumerate(raw_rules):
        if not isinstance(item, dict):
            raise ConfigError(f"rules[{index}] must be a table")
        try:
            name = str(item["name"]).strip()
            commission_type = str(item["commission_type"]).strip().casefold()
            product = str(item.get("product", "*")).strip().casefold()
            product_id = str(item["product_id"]).strip()
        except KeyError as exc:
            raise ConfigError(f"rules[{index}] is missing a required field") from exc
        if not name or not commission_type or not product or not product_id:
            raise ConfigError(f"rules[{index}] has an empty required field")
        result.append(
            Rule(
                name=name,
                commission_type=commission_type,
                product=product,
                product_id=product_id,
                plan=str(item.get("plan", "")),
                service=str(item.get("service", "")),
                minimum_commission=_decimal(
                    item.get("minimum_commission", "0.01"),
                    f"rules[{index}].minimum_commission",
                ),
            )
        )
    return tuple(result)


def load_config(path: Path | str) -> Config:
    config_path = Path(path)
    try:
        with config_path.open("rb") as stream:
            raw = tomllib.load(stream)
    except OSError as exc:
        raise ConfigError("Cannot read config file") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError("Config file is not valid TOML") from exc

    app = raw.get("affiliate", {})
    browser = raw.get("browser", {})
    delivery = raw.get("delivery", {})
    if not all(isinstance(value, dict) for value in (app, browser, delivery)):
        raise ConfigError("affiliate, browser, and delivery sections must be tables")
    try:
        db_path = Path(app.get("database_path", ".data/ft_affiliate.sqlite3"))
        endpoint = str(browser.get("endpoint", "http://127.0.0.1:9222"))
        api_url = validate_api_url(
            os.environ.get("TRADERAIG_API_URL", str(delivery.get("api_url", "")))
        )
        enabled = app.get("enabled", False)
        dry_run = app.get("dry_run", True)
        max_attempts = int(delivery.get("max_attempts", 5))
        timeout = float(delivery.get("timeout_seconds", 15))
    except ConfigError:
        raise
    except (TypeError, ValueError) as exc:
        raise ConfigError("Invalid affiliate configuration value") from exc
    if not isinstance(enabled, bool) or not isinstance(dry_run, bool):
        raise ConfigError("enabled and dry_run must be booleans")
    if max_attempts < 1 or max_attempts > 100:
        raise ConfigError("max_attempts must be between 1 and 100")
    if timeout <= 0 or timeout > 300:
        raise ConfigError("timeout_seconds must be between 0 and 300")
    try:
        endpoint_parts = urlsplit(endpoint)
        endpoint_port = endpoint_parts.port
    except ValueError as exc:
        raise ConfigError("Invalid Chrome DevTools endpoint") from exc
    if (
        endpoint_parts.scheme != "http"
        or endpoint_parts.username
        or endpoint_parts.password
        or endpoint_parts.query
        or endpoint_parts.fragment
        or not _loopback(endpoint_parts.hostname)
        or (endpoint_port is not None and not 1 <= endpoint_port <= 65535)
    ):
        raise ConfigError("Chrome DevTools endpoint must be HTTP loopback")
    if not db_path.is_absolute():
        db_path = Path.cwd() / db_path
    return Config(
        database_path=db_path,
        browser_endpoint=endpoint.rstrip("/"),
        api_url=api_url,
        enabled=enabled,
        dry_run=dry_run,
        max_attempts=max_attempts,
        timeout_seconds=timeout,
        rules=_rules(raw.get("rule", [])),
    )
