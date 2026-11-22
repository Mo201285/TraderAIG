"""Worker-rail session evidence and reconciliation for the backend.

The per-account worker owns the MT5 terminal session; the backend process
does not. Anything in the backend that needs terminal truth -- the launch
gate's operational checks and the reconciliation ledger that gate reads --
must therefore measure the worker rail through ``WorkerClient``, never the
backend's own unattached adapter.

Two services live here:

* ``probe_worker_session`` -- one-shot session evidence for one registered
  account: whether its recorded worker is attached to the configured
  login/server, whether that terminal permits trading, and the live session
  identity the saved-consent check verifies. ``None`` means the account has
  no recorded worker at all (a single-process deployment, where the local
  adapter is the real rail). A dict with ``connected`` False is a recorded
  worker that failed to prove itself; callers must not fall back to the
  local terminal for that account, because the local terminal is a
  different session (the WorkerClient doctrine).

* ``WorkerReconciliationLoop`` -- a background pass that polls the worker,
  compares its open positions against the canonical store's pre-sync
  snapshot for that account, and records the verdict in ``core.pipeline``'s
  reconciliation engine, so the gate's freshness check measures a pass that
  actually compared backend state against venue truth. A worker that
  cannot be read records nothing: an unreachable venue is not a failed
  comparison, and it is never dressed up as a successful one.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, Callable, Dict, List, Optional

log = logging.getLogger("operations.worker_reconciliation")

#: The launch gate requires a successful reconciliation no older than 120s;
#: the default poll keeps a healthy rail comfortably inside that window.
DEFAULT_INTERVAL_SECONDS = 60.0


def _client_for(account_id: str,
                client_factory: Optional[Callable[[str], Any]] = None):
    """Resolve the account's worker client, or None when none is recorded.

    Raises ``WorkerError`` when a worker *is* recorded but unusable; that
    distinction is the whole point, so it is never flattened into None.
    """
    if client_factory is not None:
        return client_factory(account_id)
    from execution.worker_client import WorkerClient, endpoint_for

    endpoint = endpoint_for(account_id)
    if endpoint is None:
        return None
    return WorkerClient(endpoint)


def probe_worker_session(account_id: str, *, login: Any = "",
                         server: Any = "",
                         client_factory: Optional[Callable[[str], Any]] = None
                         ) -> Optional[Dict[str, Any]]:
    """Measure one account's worker rail for the launch gate.

    Returns None when the account has no recorded worker. Otherwise returns
    the session evidence, with ``connected`` False and a naming ``detail``
    for every failure mode (unusable worker, unreachable worker, worker
    reporting no attached terminal, terminal on a different account).
    """
    from execution.worker_client import WorkerError

    account_id = str(account_id or "").strip()
    if not account_id:
        return None
    failed: Dict[str, Any] = {
        "connected": False, "account_matches": False,
        "trade_allowed": False, "identity": None, "detail": "",
    }
    try:
        client = _client_for(account_id, client_factory)
    except WorkerError as exc:
        return {**failed, "detail": f"recorded worker is unusable: {exc}"}
    if client is None:
        return None
    try:
        payload = client.account()
    except WorkerError as exc:
        return {**failed, "detail": f"worker account read failed: {exc}"}
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        detail = payload.get("error") if isinstance(payload, dict) else None
        return {**failed, "detail": (
            "worker reports no attached terminal"
            f"{f': {detail}' if detail else ''}")}
    account = payload.get("account") or {}
    matches = (
        str(account.get("login") or "").strip() == str(login or "").strip()
        and str(account.get("server") or "").strip()
        == str(server or "").strip())
    return {
        "connected": True,
        "account_matches": matches,
        "trade_allowed": payload.get("trade_allowed") is True,
        "identity": payload.get("identity"),
        "detail": (
            "worker terminal is attached to the configured account"
            if matches else
            "worker terminal is attached to a different login/server"),
    }


def reconcile_once(account_id: str, *, login: Any = "", server: Any = "",
                   client: Any = None, engine: Any = None,
                   state: Any = None,
                   client_factory: Optional[Callable[[str], Any]] = None
                   ) -> Dict[str, Any]:
    """One reconciliation pass for one account, through its worker.

    Compares the worker's venue positions against the canonical store's
    current open positions for the account (the pre-sync snapshot) and
    records the verdict in the reconciliation engine. Any failure to *read*
    the venue records nothing and reports ``recorded`` False.
    """
    from execution.worker_client import WorkerError

    account_id = str(account_id or "").strip()
    if not account_id:
        return {"ok": False, "recorded": False,
                "error": "account_id is required"}
    if engine is None:
        from core.pipeline import recon_engine as engine
    if state is None:
        from core.state import state as state
    if client is None:
        try:
            client = _client_for(account_id, client_factory)
        except WorkerError as exc:
            return {"ok": False, "recorded": False, "error": str(exc)}
        if client is None:
            return {"ok": False, "recorded": False,
                    "error": "no worker recorded for the account"}
    try:
        account_payload = client.account()
        positions_payload = client.positions()
    except WorkerError as exc:
        return {"ok": False, "recorded": False, "error": str(exc)}
    if not isinstance(account_payload, dict) \
            or account_payload.get("ok") is not True:
        detail = (account_payload.get("error")
                  if isinstance(account_payload, dict) else None)
        return {"ok": False, "recorded": False,
                "error": f"worker account read failed: {detail or 'unknown'}"}
    if login or server:
        account = account_payload.get("account") or {}
        if str(account.get("login") or "").strip() != str(login or "").strip() \
                or str(account.get("server") or "").strip() \
                != str(server or "").strip():
            return {"ok": False, "recorded": False,
                    "error": "worker terminal is attached to a different "
                             "login/server than the configured account"}
    if not isinstance(positions_payload, dict) \
            or positions_payload.get("ok") is not True:
        detail = (positions_payload.get("error")
                  if isinstance(positions_payload, dict) else None)
        return {"ok": False, "recorded": False,
                "error": f"worker positions read failed: {detail or 'unknown'}"}
    remote: List[Dict[str, Any]] = list(positions_payload.get("positions") or [])
    # Venue positions only. Simulated desks that share the canonical state
    # (the paper desk, the synthetic market exercise) tag their positions
    # venue="paper"/"" and those positions can never exist at the venue --
    # counting them here guarantees phantom "missing_remote" mismatches
    # that poison the live-start freshness gate. Real venue positions are
    # always tagged venue="mt5": adapter sync, the worker mirror and live
    # fills all set it.
    before = {
        p.position_id: p.as_dict()
        for p in state.open_positions()
        if (not getattr(p, "account_id", "") or p.account_id == account_id)
        and getattr(p, "venue", "") == "mt5"
    }
    ok = engine.verify(remote, baseline=before)
    return {"ok": bool(ok), "recorded": True,
            "remote_positions": len(remote),
            "local_positions": len(before)}


class WorkerReconciliationLoop:
    """Poll the configured account's worker and keep reconciliation fresh."""

    def __init__(self, *, interval: Optional[float] = None,
                 settings: Any = None, accounts: Any = None,
                 client_factory: Optional[Callable[[str], Any]] = None
                 ) -> None:
        if interval is None:
            try:
                interval = float(os.getenv(
                    "TRADERAIG_WORKER_RECON_INTERVAL_SECONDS", ""))
            except ValueError:
                interval = 0.0
        self._interval = min(max(interval or DEFAULT_INTERVAL_SECONDS, 10.0),
                             110.0)
        self._settings = settings
        self._accounts = accounts
        self._client_factory = client_factory
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last: Dict[str, Any] = {}
        self._cycles = 0

    def _configured_account(self) -> Optional[Dict[str, Any]]:
        settings = self._settings
        if settings is None:
            from core.config import settings as settings
        accounts = self._accounts
        if accounts is None:
            from persistence.repositories_accounts import (
                AccountRegistryRepository,
            )

            accounts = AccountRegistryRepository()
        login = str(getattr(settings.mt5, "login", 0) or "").strip()
        server = str(getattr(settings.mt5, "server", "") or "").strip()
        if not login or not server:
            return None
        account = accounts.get_by_identity("mt5", login, server)
        if not account:
            return None
        return {"account_id": str(account.get("account_id") or ""),
                "login": login, "server": server}

    def cycle(self) -> Dict[str, Any]:
        """One poll. Never raises; the outcome is the returned dict."""
        self._cycles += 1
        try:
            configured = self._configured_account()
        except Exception as exc:  # noqa: BLE001 - a registry outage is evidence
            self._last = {"ok": False, "recorded": False,
                          "error": f"account lookup failed: "
                                   f"{type(exc).__name__}"}
            return self._last
        if not configured or not configured["account_id"]:
            self._last = {"ok": False, "recorded": False,
                          "error": "no registered account matches the "
                                   "configured MT5 login/server"}
            return self._last
        self._last = reconcile_once(
            configured["account_id"], login=configured["login"],
            server=configured["server"],
            client_factory=self._client_factory)
        self._last["account_id"] = configured["account_id"]
        self._last["at"] = time.time()
        return self._last

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.cycle()
            except Exception as exc:  # noqa: BLE001 - the loop must survive
                log.warning("worker reconciliation cycle failed: %s", exc)
                self._last = {"ok": False, "recorded": False,
                              "error": f"{type(exc).__name__}: {exc}"}
            self._stop.wait(self._interval)

    def start(self) -> bool:
        if self._thread and self._thread.is_alive():
            return False
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="worker-reconciliation", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5.0)
        self._thread = None

    def status(self) -> Dict[str, Any]:
        return {
            "running": bool(self._thread and self._thread.is_alive()),
            "interval_seconds": self._interval,
            "cycles": self._cycles,
            "last": self._last,
            "is_authorisation": False,
            "trade_authority": "risk/governor.py",
        }


worker_reconciliation_loop = WorkerReconciliationLoop()

__all__ = [
    "DEFAULT_INTERVAL_SECONDS",
    "WorkerReconciliationLoop",
    "probe_worker_session",
    "reconcile_once",
    "worker_reconciliation_loop",
]
