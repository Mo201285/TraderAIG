"""Per-account engine factory (Option A, Phase 2 completion).

The Option A registry (``register_engine`` / ``get_engine`` /
``resolve_live_engine``) exists since Phase 2, but nothing ever built a
second engine: ``LiveEngine`` and ``MT5Adapter`` were only ever
constructed for the configured account. This module is the missing
construction side: given a managed account (its registry id, MT5
login/server, and dedicated terminal path), build its adapter and its
engine, register the engine, and hand it back.

Construction only. Building never touches a terminal, never starts an
engine, never grants consent, and never reads a credential:

* The adapter is built WITHOUT a password (``password=""``, so it
  cannot inherit the configured account's password through the
  adapter's settings fallback). ``connect()`` then attaches to the
  account's already-running, already-logged-in terminal
  (session-attach) -- the worker logs the terminal in at provisioning
  time (Phase 1). A terminal that is not running or not logged in
  fails closed at connect time, never here.
* The engine is registered, not started. Starting is the caller's job,
  in the process that owns the account's terminal -- one
  ``mt5.initialize()`` binds one process to one terminal/login, so a
  second engine cannot run in the backend process next to the
  singleton. The factory builds the engine; process placement (the
  account's worker process) gives it its terminal and its isolation.
* The feed is scoped per account (``market_plane.scope(account_id)``),
  and the position ledger is per account
  (``position_manager_<id8>.json``). The canonical ``state`` and the
  process-wide plane are still shared by design -- the same split the
  paper engine documents in ``operations/live_engine.py`` -- so two
  engines in ONE process would still share one account mirror. That
  is why the factory is construction, not co-location: one engine per
  worker process is the deployment shape that makes the isolation
  real. The worker variant (``build_engine_for_worker``) is the Phase 3
  shape: the worker already owns a connected adapter for its account,
  so the factory takes that adapter instead of building a second one
  (a second adapter would re-acquire the terminal lock and
  re-initialize the session). The worker engine never disconnects its
  adapter: stopping the engine must not kill the worker's own terminal
  session, so ``disconnect_on_stop=False`` and the stop record is per
  account.
"""
from __future__ import annotations

from typing import Any, Callable, List, Mapping, Optional, Sequence

from accounts.risk_profiles import policy_for_account
from core.market_plane import market_plane
from execution.mt5_adapter import MT5Adapter
from governance.identity import RiskPolicy
from operations.live_engine import (
    LiveEngine,
    get_engine,
    register_engine,
)


def _clean(value: Any, field: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"engine factory: {field} is required")
    return text


def _clean_login(value: Any) -> int:
    try:
        login = int(str(value or "").strip())
    except (TypeError, ValueError):
        raise ValueError(
            "engine factory: login must be an MT5 account number") from None
    if login <= 0:
        raise ValueError(
            "engine factory: login must be an MT5 account number")
    return login


def _clean_signal_source(value: Any) -> str:
    """'cloud' (default) or 'venue'; anything else fails fast.

    The signal source decides where the engine's bars come from.
    'venue' pins the engine's windows to the terminal's bars (step 6);
    the live cutover is a governance decision, never a default.
    """
    src = str(value or "cloud").strip().lower()
    if src not in ("cloud", "venue"):
        raise ValueError(
            "engine factory: signal_source must be 'cloud' or 'venue'")
    return src


def _symbols_from(value: Any) -> Optional[List[str]]:
    """A symbol list from a string (``"BTCUSD,XAUUSD"``) or a list."""
    if value is None:
        return None
    if isinstance(value, str):
        symbols = [s.strip().upper() for s in value.split(",") if s.strip()]
        return symbols or None
    return [str(s).strip().upper() for s in value if str(s).strip()] or None


def build_engine_for_account(
        account_id: str, *, login: Any, server: str,
        terminal_path: str, symbols: Optional[Sequence[str]] = None,
        paper: bool = False, password: Optional[str] = None,
        risk_policy_resolver: Optional[Callable[[str], RiskPolicy]] = None,
        ledger_name: Optional[str] = None,
        signal_source: str = "cloud") -> LiveEngine:
    """Build (or return the existing) live engine for one account.

    Fail closed: an empty account id, a non-numeric login, an empty
    server, or a missing terminal path raises ``ValueError`` -- a
    per-account engine without its own terminal is a misconfiguration,
    never a silent fall back to the shared terminal. An engine already
    registered for the account is returned unchanged (building twice
    must not fork the registry). A registered engine built with a
    different ``signal_source`` is a mismatch, not a reuse: it raises
    instead of silently serving the wrong source.
    """
    account_id = _clean(account_id, "account_id")
    login = _clean_login(login)
    server = _clean(server, "server")
    terminal_path = _clean(terminal_path, "terminal_path")
    signal_source = _clean_signal_source(signal_source)
    existing = get_engine(account_id)
    if existing is not None:
        # A registered engine built with a different signal source is a
        # mismatch, not a reuse: serving the wrong source silently
        # would trade on bars the operator did not choose.
        existing_source = getattr(existing, "_signal_source", "cloud")
        if existing_source != signal_source:
            raise ValueError(
                "engine factory: an engine is already registered for "
                f"{account_id} with signal_source "
                f"{existing_source!r}, not {signal_source!r}; "
                "rebuild it instead of reusing it")
        return existing
    adapter = MT5Adapter(
        login=login, server=server,
        # No password by default: the adapter must attach to the
        # already-logged-in terminal, never inherit the configured
        # account's password (None would fall back to settings.mt5).
        # An explicit password is only for callers that deliberately
        # want credential connect (tests, mainly).
        password=password if password is not None else "",
        terminal_path=terminal_path, account_id=account_id)
    ledger = (str(ledger_name).strip() if ledger_name
              else f"position_manager_{account_id[:8]}.json")
    engine = LiveEngine(
        symbols=list(symbols) if symbols else None,
        adapter=adapter, account_id=account_id,
        risk_policy_resolver=risk_policy_resolver or policy_for_account,
        ledger_name=ledger,
        plane=market_plane.scope(account_id),
        paper=paper,
        signal_source=signal_source)
    return register_engine(engine)


def build_engine_for_managed_account(
        entry: Mapping[str, Any], *, symbols: Optional[Sequence[str]] = None,
        paper: bool = False,
        risk_policy_resolver: Optional[Callable[[str], RiskPolicy]] = None,
        signal_source: str = "cloud"
        ) -> LiveEngine:
    """Build the engine for one ``competitions.json`` entry.

    The entry carries ``account_id`` / ``login`` / ``server`` /
    ``terminal_path`` (and optionally ``symbols`` as a comma-separated
    string or a list). An explicit ``symbols`` argument wins over the
    entry's. The same fail-closed validation as
    :func:`build_engine_for_account` applies.
    """
    entry_symbols = _symbols_from(entry.get("symbols"))
    return build_engine_for_account(
        str(entry.get("account_id") or ""),
        login=entry.get("login"), server=str(entry.get("server") or ""),
        terminal_path=str(entry.get("terminal_path") or ""),
        symbols=(list(symbols) if symbols is not None else entry_symbols),
        paper=paper, risk_policy_resolver=risk_policy_resolver,
        signal_source=signal_source)


def _is_worker_engine(engine: Any, account_id: str,
                      symbols: Sequence[str],
                      signal_source: str = "cloud") -> bool:
    """True only for an engine this factory built for this worker.

    The module-level singleton registers itself under whatever account
    the process's adapter reports -- in a worker process that is the
    worker's own account -- so the registry can already hold an engine
    for this id that is NOT a worker engine: the default scope, no
    sync evidence, the shared stop record, and disconnect-on-stop.
    Handing it back would give the worker the singleton's scope and
    starve its launch gate (no reconciliation evidence ever arrives).
    A genuine worker engine carries the factory's own markers: the
    deployment scope, a per-account stop record, and
    disconnect_on_stop=False. Only then is a rebuild a no-op.
    """
    if getattr(engine, "_stop_record_name", None) != account_id[:8]:
        return False
    if getattr(engine, "_disconnect_on_stop", True) is not False:
        return False
    if getattr(engine, "_signal_source", "cloud") != signal_source:
        return False
    configured = list(getattr(engine, "_configured_symbols", []) or [])
    return configured == list(symbols)


def build_engine_for_worker(
        account_id: str, *, adapter: Any, login: Any, server: str,
        symbols: Sequence[str],
        reconciliation_evidence: Any = None,
        risk_policy_resolver: Optional[Callable[[str], RiskPolicy]] = None,
        signal_source: str = "cloud"
        ) -> LiveEngine:
    """Build the engine for one account inside its own worker process.

    An engine already registered for the account is returned only if
    this factory built it for this worker (deployment scope,
    per-account stop record, no disconnect on stop). The import-time
    singleton registered under the worker's id fails that check and is
    replaced by the real worker engine, never handed back.

    The worker already owns a connected adapter for this account, so
    the adapter is taken as given -- never built here. The adapter's
    own login/server must match the requested account (fail closed: a
    worker engine bound to the wrong terminal is a misconfiguration,
    never a silent fall back). ``symbols`` is required and non-empty:
    the configured universe is the fail-closed scope control (for
    December: ``["BTCUSD"]``), so an engine without an explicit scope
    is never built. The engine never disconnects the shared adapter
    (``disconnect_on_stop=False``) and records its stops per account,
    so stopping it cannot kill the worker's terminal session or
    contaminate another engine's stop record. ``signal_source`` is
    'cloud' by default; 'venue' pins the engine's windows to the
    terminal's bars (step 6) -- the live cutover is a governance
    decision, never a default.
    """
    account_id = _clean(account_id, "account_id")
    login = _clean_login(login)
    server = _clean(server, "server")
    signal_source = _clean_signal_source(signal_source)
    if adapter is None:
        raise ValueError(
            "engine factory: a worker engine needs the worker's adapter")
    adapter_login = str(getattr(adapter, "login", "") or "").strip()
    adapter_server = str(getattr(adapter, "server", "") or "").strip()
    if adapter_login != str(login) or adapter_server.casefold() != server.casefold():
        raise ValueError(
            "engine factory: the worker adapter is attached to a "
            "different login/server than the requested account")
    symbols = [str(s).strip().upper() for s in (symbols or [])
               if str(s).strip()]
    if not symbols:
        raise ValueError(
            "engine factory: symbols is required for a worker engine")
    existing = get_engine(account_id)
    if existing is not None and _is_worker_engine(
            existing, account_id, symbols, signal_source):
        return existing
    engine = LiveEngine(
        symbols=list(symbols),
        adapter=adapter, account_id=account_id,
        risk_policy_resolver=risk_policy_resolver or policy_for_account,
        ledger_name=f"position_manager_{account_id[:8]}.json",
        plane=market_plane.scope(account_id),
        paper=False,
        disconnect_on_stop=False,
        reconciliation_evidence=reconciliation_evidence,
        stop_record_name=account_id[:8],
        signal_source=signal_source)
    return register_engine(engine)


__all__ = ["build_engine_for_account", "build_engine_for_managed_account",
           "build_engine_for_worker"]
