"""Per-account news/weekend trading-window toggles (shadow-first).

Approved 2026-12-21: block new entries only from 5 minutes before to
5 minutes after a high-impact event touching the symbol; existing
positions are never closed or reduced; two independent dynamic
toggles per account (news on by default, weekend off); calendar
blindness is named fail-closed; crypto is excluded from the weekend
guard. Enforcement is shadow-only until a separate governance
decision after a shadow week — ``mode`` cannot be stored as "live".
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from risk.trading_windows import TradingWindowsSettings

_TOGGLE_FIELDS = (
    "news_guard_enabled",
    "weekend_guard_enabled",
    "news_minutes_before",
    "news_minutes_after",
    "weekend_close_lead_minutes",
)


class AccountTradingWindowsError(RuntimeError):
    def __init__(self, code: str, message: str,
                 status_code: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class AccountTradingWindowsService:
    def __init__(
            self,
            repo: Optional[Any] = None) -> None:
        if repo is None:
            from persistence.repositories_accounts import (
                AccountRegistryRepository)
            repo = AccountRegistryRepository()
        self._repo = repo

    def get(self, account_id: str) -> Dict[str, Any]:
        stored = self._stored(account_id)
        effective = TradingWindowsSettings.from_dict(stored)
        return {
            "account_id": account_id,
            "trading_windows": effective.as_dict(),
            "stored": stored,
            "source": "account" if stored else "approved_defaults",
            "mode": "shadow",
            "live_effect": "none",
            "is_authorisation": False,
        }

    def update(self, account_id: str,
               changes: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(changes, dict) or not changes:
            raise AccountTradingWindowsError(
                "empty_trading_windows",
                "provide at least one trading-window toggle", 400)
        unknown = set(changes) - set(_TOGGLE_FIELDS)
        if unknown:
            raise AccountTradingWindowsError(
                "unknown_trading_windows_fields",
                "unknown trading-window fields: "
                f"{sorted(unknown)} (mode stays 'shadow' until live "
                "enforcement is separately approved)", 400)
        stored = self._stored(account_id)
        merged = {**stored, **changes}
        try:
            TradingWindowsSettings.from_dict(merged)
        except ValueError as exc:
            raise AccountTradingWindowsError(
                "trading_windows_invalid", str(exc), 400) from exc
        if not self._repo.set_trading_windows(account_id, merged):
            raise AccountTradingWindowsError(
                "unknown_account", "unknown account", 404)
        return self.get(account_id)

    def _stored(self, account_id: str) -> Dict[str, Any]:
        if self._repo.get(str(account_id or "")) is None:
            raise AccountTradingWindowsError(
                "unknown_account", "unknown account", 404)
        stored = self._repo.get_trading_windows(account_id)
        if stored is None:
            raise AccountTradingWindowsError(
                "unknown_account", "unknown account", 404)
        return stored
