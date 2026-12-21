"""Resolver wiring the shadow trading-window guard into the governor.

Settings source of truth, in order:
1. the account row's ``trading_windows_json`` (what the حساباتي
   toggles write through the API), when the account is registered —
   addressed by account id, or by the MT5 gate's ``login@server``
   identity resolved through the account registry;
2. the device profile registry (``config/account_profiles.json``)
   matched by profile name, login, or ``login@server`` — the shape
   the December workers carry;
3. the approved defaults (news on +/-5m, weekend off) when neither
   names the account, so the shadow week still measures.

Calendar: the sealed official BLS snapshot (USD cover only while
seal/completeness/staleness pass). Other currencies stay honestly
incomplete — named ``news_calendar_incomplete`` — until BEA/Fed/ECB
sources are wired the same sealed way; no coverage is invented.

Cost guard (approved 2026-12-21): the live path must not pay a
parse per candidate under the device's RAM pressure. The BLS
snapshot and the profile registry are cached by file signature
(mtime+size) and re-read only when the file changes; account-row
settings are cached per account for a short TTL so a حساباتي toggle
still lands within a minute. Staleness is re-judged against the
clock on every resolve, so a cached snapshot still goes named-stale
on schedule.

Sink: append-only JSONL, one record per measured candidate, tagged
with its construction source (``desk`` / ``mt5_gate``) so the same
candidate measured at both governors stays distinguishable and the
shadow-week readout can dedupe on ``candidate_id+source``.

Shadow only: the governor check records ``would_block`` and never
vetoes. Nothing here grants consent, clearance or execution.
"""
from __future__ import annotations

import json
import threading
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from risk.news_calendar import (
    BLS_SNAPSHOT_MAX_AGE, DEFAULT_BLS_SNAPSHOT_PATH, load_bls_calendar)
from risk.trading_windows import TradingWindowsSettings

# Per-device shadow measurement log (repo logs/, beside the other
# append-only observability JSONL files).
DEFAULT_SHADOW_SINK_PATH = (
    Path(__file__).resolve().parents[1]
    / "logs" / "trading_windows_shadow.jsonl"
)
# A حساباتي toggle change reaches the measurement within this long.
SETTINGS_CACHE_TTL_SECONDS = 60.0
_STALE_PROBLEM = "news_calendar_stale:bls_snapshot_age_exceeded"

_SINK_LOCK = threading.Lock()


def _settings_from_db(account_id: Optional[str]) -> Optional[Dict[str, Any]]:
    if not account_id:
        return None
    try:
        from persistence.repositories_accounts import (
            AccountRegistryRepository)
        repo = AccountRegistryRepository()
        stored = repo.get_trading_windows(account_id)
        if stored is not None:
            return stored
        # The MT5 last-stop gate identifies itself as login@server;
        # resolve that identity to the registered account row so the
        # حساباتي toggles govern the measurement there too.
        login, sep, server = str(account_id).partition("@")
        if sep and login.strip() and server.strip():
            row = repo.get_by_identity("mt5", login.strip(), server.strip())
            if row is not None:
                return repo.get_trading_windows(row["account_id"])
        return None
    except Exception:  # noqa: BLE001 - fall through to the registry
        return None


def _profiles_path(profiles_path: Optional[Path]) -> Path:
    if profiles_path is not None:
        return Path(profiles_path)
    from operations.account_profile import DEFAULT_REGISTRY_PATH
    return Path(DEFAULT_REGISTRY_PATH)


def _file_signature(path: Path) -> Optional[Tuple[str, int, int]]:
    try:
        stat = path.stat()
    except OSError:
        return None
    return (str(path), stat.st_mtime_ns, stat.st_size)


def _settings_from_profiles(
        account_id: Optional[str],
        profiles: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not account_id or not profiles:
        return None
    wanted = str(account_id).strip()
    for name, profile in profiles.items():
        login = str(profile.login or "").strip()
        identities = {name, login,
                      f"{login}@{profile.server}" if login else ""}
        if wanted in identities:
            return profile.effective_trading_windows()
    return None


def make_trading_windows_shadow_sink(
    *,
    source: str,
    path: Optional[Path] = None,
) -> Callable[[Dict[str, Any]], None]:
    """Append-only JSONL sink tagged with its construction source.

    A write failure raises into the governor's shadow check, which
    names it in the check detail (``sink_error``) and never lets it
    reach the live decision.
    """
    target = Path(path) if path is not None else DEFAULT_SHADOW_SINK_PATH
    tag = str(source or "").strip() or "unknown"

    def sink(record: Dict[str, Any]) -> None:
        line = json.dumps({**record, "source": tag},
                          ensure_ascii=False, sort_keys=True)
        with _SINK_LOCK:
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")

    return sink


def make_trading_windows_shadow_resolver(
    *,
    profiles_path: Optional[Path] = None,
    bls_snapshot_path: Optional[Path] = None,
    positions_provider: Optional[Callable[..., Any]] = None,
    clock: Optional[Callable[[], datetime]] = None,
    settings_ttl_seconds: float = SETTINGS_CACHE_TTL_SECONDS,
) -> Callable[[Optional[str], Any], Dict[str, Any]]:
    """Build the resolver RiskGovernor calls per candidate (shadow).

    Caches: BLS snapshot and profile registry by file signature,
    account-row settings per account for ``settings_ttl_seconds``.
    """
    now_fn = clock or (lambda: datetime.now(timezone.utc))
    ttl = timedelta(seconds=max(float(settings_ttl_seconds), 0.0))
    lock = threading.Lock()
    db_cache: Dict[str, Tuple[datetime, Optional[Dict[str, Any]]]] = {}
    registry_cache: Dict[str, Any] = {"signature": object(), "profiles": None}
    calendar_cache: Dict[str, Any] = {"signature": object(), "value": None}

    def stored_settings(account_id: Optional[str],
                        now: datetime) -> Optional[Dict[str, Any]]:
        stored = None
        db_cached = False
        if account_id and ttl > timedelta(0):
            with lock:
                hit = db_cache.get(str(account_id))
            if hit is not None and now - hit[0] < ttl:
                # A cached miss still skips the DB read, but must
                # not skip the profile registry below: its mtime
                # cache is what lets a registry edit land at once.
                stored, db_cached = hit[1], True
        if not db_cached:
            stored = _settings_from_db(account_id)
            if account_id and ttl > timedelta(0):
                with lock:
                    db_cache[str(account_id)] = (now, stored)
        if stored is not None:
            return stored
        path = _profiles_path(profiles_path)
        signature = _file_signature(path)
        with lock:
            cached = registry_cache["signature"] == signature
            profiles = registry_cache["profiles"]
        if not cached:
            try:
                from operations.account_profile import load_registry
                profiles = load_registry(path)
            except Exception:  # noqa: BLE001 - defaults still measure
                profiles = None
            with lock:
                registry_cache.update(signature=signature, profiles=profiles)
        return _settings_from_profiles(account_id, profiles)

    def calendar(now: datetime):
        path = (Path(bls_snapshot_path) if bls_snapshot_path is not None
                else DEFAULT_BLS_SNAPSHOT_PATH)
        signature = _file_signature(path)
        with lock:
            cached = calendar_cache["signature"] == signature
            value = calendar_cache["value"]
        if not cached:
            loaded, problems = load_bls_calendar(path, now=now)
            # Cache the seal/completeness verdict; staleness is
            # re-judged per resolve so the snapshot still ages out
            # by name while its file is unchanged.
            base_problems = [p for p in problems if p != _STALE_PROBLEM]
            value = (loaded, base_problems)
            with lock:
                calendar_cache.update(signature=signature, value=value)
        loaded, problems = value
        problems = list(problems)
        fetched = loaded.fetched_at
        stale = (
            fetched is not None
            and now - (fetched if fetched.tzinfo
                       else fetched.replace(tzinfo=timezone.utc))
            > BLS_SNAPSHOT_MAX_AGE)
        if stale:
            problems.append(_STALE_PROBLEM)
        complete = () if problems else loaded.complete_currencies
        if not problems and not complete and loaded.events:
            # Loaded while stale (complete stripped by the loader)
            # but fresh against this resolve's clock: the sealed
            # snapshot is complete USD cover again.
            complete = ("USD",)
        if complete != loaded.complete_currencies:
            loaded = replace(loaded, complete_currencies=complete)
        return loaded, problems

    def resolve(account_id: Optional[str], candidate: Any) -> Dict[str, Any]:
        now = now_fn()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        settings = TradingWindowsSettings.from_dict(
            stored_settings(account_id, now))
        snapshot, problems = calendar(now)
        existing = ()
        if positions_provider is not None:
            existing = positions_provider(account_id, candidate) or ()
        return {
            "settings": settings,
            "calendar": snapshot,
            "calendar_max_age": BLS_SNAPSHOT_MAX_AGE,
            "calendar_problems": problems,
            "existing_positions": existing,
            "now": now,
            "action": "open",
        }

    return resolve
