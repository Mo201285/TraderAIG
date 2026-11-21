"""Mutable, operator-authored defaults for MT5 challenge accounts.

These values are dynamic operator risk preferences, never provider facts.
They do not grant live authority and do not replace an official policy.

Defaults can be maintained per account type so the operator can apply
manual choices consistently across the governed path (tournament,
challenge/evaluation, funded, and similar account kinds) without
presenting those choices as provider-verified terms.
"""

from __future__ import annotations

import json
import math
import os
import threading
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, Optional

from core.config import settings


ACCOUNT_TYPES = ("challenge", "tournament", "funded")
DEFAULT_ACCOUNT_TYPE = "challenge"
_PROFILE_KEY = "profiles"
_TYPE_KEY = "selected_account_type"

DEFAULTS: Dict[str, Any] = {
    "profit_target": 5.0,
    "daily_loss_limit": 0.05,
    "minimum_trading_days": 5,
    "max_leverage": 1500.0,
    "drawdown_type": "trailing",
    "allowed_instruments": ["EURUSD", "GBPUSD", "BTCUSD", "ETHUSD"],
    "overnight": "crypto_only",
    "weekend": "crypto_only",
    "source": "operator supplied",
    "origin": "operator",
    "provider_verified": False,
}


def normalize_account_type(value: Any, *, default: str = DEFAULT_ACCOUNT_TYPE) -> str:
    raw = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "": default,
        "default": default,
        "evaluation": "challenge",
        "eval": "challenge",
        "challenge_evaluation": "challenge",
        "competition": "tournament",
        "instant": "funded",
        "instant_funding": "funded",
        "live_funded": "funded",
    }
    normalized = aliases.get(raw, raw)
    if normalized not in ACCOUNT_TYPES:
        raise ValueError(
            f"unknown account_type {value!r}; expected one of {', '.join(ACCOUNT_TYPES)}"
        )
    return normalized


def _default_profile(account_type: str = DEFAULT_ACCOUNT_TYPE) -> Dict[str, Any]:
    profile = deepcopy(DEFAULTS)
    profile["account_type"] = normalize_account_type(account_type)
    return profile


def _environment_defaults() -> Dict[str, Any]:
    values = _default_profile(DEFAULT_ACCOUNT_TYPE)
    try:
        values["profit_target"] = float(os.getenv(
            "MT5_OPERATOR_PROFIT_TARGET", str(values["profit_target"])))
        values["daily_loss_limit"] = float(os.getenv(
            "MT5_OPERATOR_DAILY_LOSS_LIMIT", str(values["daily_loss_limit"])))
        values["minimum_trading_days"] = int(os.getenv(
            "MT5_OPERATOR_MIN_TRADING_DAYS",
            str(values["minimum_trading_days"])))
        values["max_leverage"] = float(os.getenv(
            "MT5_OPERATOR_MAX_LEVERAGE", str(values["max_leverage"])))
        values["drawdown_type"] = str(os.getenv(
            "MT5_OPERATOR_DRAWDOWN_TYPE", values["drawdown_type"]))
        instruments = os.getenv("MT5_OPERATOR_ALLOWED_INSTRUMENTS")
        if instruments:
            values["allowed_instruments"] = [
                item.strip().upper() for item in instruments.split(",")
                if item.strip()
            ]
        values["overnight"] = str(os.getenv(
            "MT5_OPERATOR_OVERNIGHT", values["overnight"]))
        values["weekend"] = str(os.getenv(
            "MT5_OPERATOR_WEEKEND", values["weekend"]))
    except (TypeError, ValueError):
        return _default_profile(DEFAULT_ACCOUNT_TYPE)
    return values


def _normalize_profile(raw: Any, account_type: str) -> Dict[str, Any]:
    profile = _default_profile(account_type)
    if isinstance(raw, dict):
        for key in DEFAULTS:
            if key in raw:
                profile[key] = deepcopy(raw[key])
        if "source" in raw:
            profile["source"] = raw["source"]
    profile["account_type"] = account_type
    profile["origin"] = "operator"
    profile["provider_verified"] = False
    return profile


class OperatorDefaultsStore:
    def __init__(self, path: Optional[Path] = None) -> None:
        self._path = Path(path or (settings.logging.directory / "operator_mt5_defaults.json"))
        self._lock = threading.RLock()
        self._profiles: Dict[str, Dict[str, Any]] = {
            t: _default_profile(t) for t in ACCOUNT_TYPES
        }
        self._profiles[DEFAULT_ACCOUNT_TYPE] = _environment_defaults()
        self._selected_account_type = DEFAULT_ACCOUNT_TYPE
        self._load()

    def _load(self) -> None:
        try:
            if not self._path.is_file():
                return
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return
            if _PROFILE_KEY in raw and isinstance(raw.get(_PROFILE_KEY), dict):
                profiles = raw.get(_PROFILE_KEY) or {}
                for account_type in ACCOUNT_TYPES:
                    if account_type in profiles:
                        self._profiles[account_type] = _normalize_profile(
                            profiles.get(account_type), account_type)
                selected = raw.get(_TYPE_KEY) or raw.get("default_account_type")
                if selected:
                    try:
                        self._selected_account_type = normalize_account_type(selected)
                    except ValueError:
                        self._selected_account_type = DEFAULT_ACCOUNT_TYPE
                return
            # Legacy flat format: treat as defaults for challenge/evaluation type.
            legacy_type = DEFAULT_ACCOUNT_TYPE
            try:
                legacy_type = normalize_account_type(raw.get("account_type"), default=legacy_type)
            except ValueError:
                legacy_type = DEFAULT_ACCOUNT_TYPE
            self._profiles[legacy_type] = _normalize_profile(raw, legacy_type)
            self._selected_account_type = legacy_type
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            self._profiles = {t: _default_profile(t) for t in ACCOUNT_TYPES}
            self._profiles[DEFAULT_ACCOUNT_TYPE] = _environment_defaults()
            self._selected_account_type = DEFAULT_ACCOUNT_TYPE

    def _serialize(self) -> Dict[str, Any]:
        return {
            _PROFILE_KEY: {t: deepcopy(self._profiles[t]) for t in ACCOUNT_TYPES},
            _TYPE_KEY: self._selected_account_type,
            "account_types": list(ACCOUNT_TYPES),
            "default_account_type": DEFAULT_ACCOUNT_TYPE,
        }

    def get(self, account_type: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            resolved = normalize_account_type(
                account_type or self._selected_account_type,
                default=self._selected_account_type,
            )
            defaults = deepcopy(self._profiles.get(resolved) or _default_profile(resolved))
            defaults["account_type"] = resolved
            return {
                "account_type": resolved,
                "account_types": list(ACCOUNT_TYPES),
                "default_account_type": DEFAULT_ACCOUNT_TYPE,
                "defaults": defaults,
                "profiles": {t: deepcopy(self._profiles[t]) for t in ACCOUNT_TYPES},
                "provider_verified": False,
                "origin": "operator",
                "source": defaults.get("source", "operator supplied"),
            }

    def update(self, changes: Dict[str, Any], account_type: Optional[str] = None) -> Dict[str, Any]:
        if not isinstance(changes, dict) or not changes:
            raise ValueError("at least one operator default is required")
        resolved = normalize_account_type(
            account_type or changes.get("account_type") or self._selected_account_type,
            default=self._selected_account_type,
        )
        payload = {k: v for k, v in changes.items() if k != "account_type"}
        unknown = set(payload) - set(DEFAULTS)
        unknown.discard("source")
        unknown.discard("origin")
        unknown.discard("provider_verified")
        if unknown:
            raise ValueError(f"unknown operator defaults: {sorted(unknown)}")

        with self._lock:
            next_values = deepcopy(self._profiles.get(resolved) or _default_profile(resolved))
            if "profit_target" in payload:
                value = float(payload["profit_target"])
                if not math.isfinite(value) or value < 0:
                    raise ValueError("profit_target must be a finite non-negative number")
                next_values["profit_target"] = value
            if "daily_loss_limit" in payload:
                value = float(payload["daily_loss_limit"])
                if not math.isfinite(value) or not 0 < value <= 1:
                    raise ValueError("daily_loss_limit must be in (0, 1]")
                next_values["daily_loss_limit"] = value
            if "minimum_trading_days" in payload:
                value = int(payload["minimum_trading_days"])
                if value < 0:
                    raise ValueError("minimum_trading_days must be non-negative")
                next_values["minimum_trading_days"] = value
            if "max_leverage" in payload:
                value = float(payload["max_leverage"])
                if not math.isfinite(value) or value <= 0:
                    raise ValueError("max_leverage must be a finite positive number")
                next_values["max_leverage"] = value
            if "drawdown_type" in payload:
                value = str(payload["drawdown_type"]).strip().lower()
                if value not in {"static", "floating", "trailing"}:
                    raise ValueError("drawdown_type must be static, floating, or trailing")
                next_values["drawdown_type"] = value
            if "allowed_instruments" in payload:
                raw = payload["allowed_instruments"]
                if not isinstance(raw, (list, tuple)):
                    raise ValueError("allowed_instruments must be a list")
                instruments = [str(v).strip().upper() for v in raw if str(v).strip()]
                if len(instruments) != len(set(instruments)):
                    raise ValueError("allowed_instruments cannot contain duplicates")
                next_values["allowed_instruments"] = instruments
            if "overnight" in payload:
                value = str(payload["overnight"]).strip().lower()
                if value not in {"allowed", "denied", "crypto_only"}:
                    raise ValueError("overnight must be allowed, denied, or crypto_only")
                next_values["overnight"] = value
            if "weekend" in payload:
                value = str(payload["weekend"]).strip().lower()
                if value not in {"allowed", "denied", "crypto_only"}:
                    raise ValueError("weekend must be allowed, denied, or crypto_only")
                next_values["weekend"] = value
            if "source" in payload:
                source = str(payload["source"]).strip()
                if not source:
                    raise ValueError("source is required for operator defaults")
                next_values["source"] = source

            next_values["account_type"] = resolved
            next_values["origin"] = "operator"
            next_values["provider_verified"] = False
            self._profiles[resolved] = next_values
            self._selected_account_type = resolved
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._serialize(), ensure_ascii=False,
                                      indent=2, sort_keys=True),
                           encoding="utf-8")
            tmp.replace(self._path)
        return self.get(resolved)


operator_mt5_defaults = OperatorDefaultsStore()
