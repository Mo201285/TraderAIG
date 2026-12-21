"""Resolver wiring the shadow trading-window guard into the governor.

Settings source of truth, in order:
1. the account row's ``trading_windows_json`` (what the حساباتي
   toggles write through the API), when the account is registered;
2. the device profile registry (``config/account_profiles.json``)
   matched by profile name, login, or ``login@server`` — the shape
   the December workers carry;
3. the approved defaults (news on +/-5m, weekend off) when neither
   names the account, so the shadow week still measures.

Calendar: the sealed official BLS snapshot (USD cover only while
seal/completeness/staleness pass). Other currencies stay honestly
incomplete — named ``news_calendar_incomplete`` — until BEA/Fed/ECB
sources are wired the same sealed way; no coverage is invented.

Shadow only: the governor check records ``would_block`` and never
vetoes. Nothing here grants consent, clearance or execution.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from risk.news_calendar import BLS_SNAPSHOT_MAX_AGE, load_bls_calendar
from risk.trading_windows import TradingWindowsSettings


def _settings_from_db(account_id: Optional[str]) -> Optional[Dict[str, Any]]:
    if not account_id:
        return None
    try:
        from persistence.repositories_accounts import (
            AccountRegistryRepository)
        return AccountRegistryRepository().get_trading_windows(account_id)
    except Exception:  # noqa: BLE001 - fall through to the registry
        return None


def _settings_from_registry(
        account_id: Optional[str],
        profiles_path: Optional[Path]) -> Optional[Dict[str, Any]]:
    if not account_id:
        return None
    try:
        from operations.account_profile import load_registry
        profiles = load_registry(profiles_path)
    except Exception:  # noqa: BLE001
        return None
    wanted = str(account_id).strip()
    for name, profile in profiles.items():
        login = str(profile.login or "").strip()
        identities = {name, login,
                      f"{login}@{profile.server}" if login else ""}
        if wanted in identities:
            return profile.effective_trading_windows()
    return None


def make_trading_windows_shadow_resolver(
    *,
    profiles_path: Optional[Path] = None,
    bls_snapshot_path: Optional[Path] = None,
    positions_provider: Optional[Callable[..., Any]] = None,
    clock: Optional[Callable[[], datetime]] = None,
) -> Callable[[Optional[str], Any], Dict[str, Any]]:
    """Build the resolver RiskGovernor calls per candidate (shadow)."""
    now_fn = clock or (lambda: datetime.now(timezone.utc))

    def resolve(account_id: Optional[str], candidate: Any) -> Dict[str, Any]:
        stored = _settings_from_db(account_id)
        if stored is None:
            stored = _settings_from_registry(account_id, profiles_path)
        settings = TradingWindowsSettings.from_dict(stored)
        now = now_fn()
        calendar, problems = load_bls_calendar(bls_snapshot_path, now=now)
        existing = ()
        if positions_provider is not None:
            existing = positions_provider(account_id, candidate) or ()
        return {
            "settings": settings,
            "calendar": calendar,
            "calendar_max_age": BLS_SNAPSHOT_MAX_AGE,
            "calendar_problems": problems,
            "existing_positions": existing,
            "now": now,
            "action": "open",
        }

    return resolve
