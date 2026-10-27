"""Read-only MT5 account probe, run as a separate process.

**Why a process.** ``MetaTrader5.initialize()`` binds the *whole process* to one
terminal and one login. Calling it from the API worker would hijack the
operator's live terminal, so onboarding verifies a candidate account in a
throwaway interpreter that exits immediately afterwards. The parent never
imports MetaTrader5.

**What it does.** It logs in with the credentials it is given, reads
``account_info()`` and ``terminal_info()``, and prints one JSON object. It does
not place orders, read history beyond the account snapshot, or write anything.
``shutdown()`` runs in ``finally`` so a failed probe still releases the
terminal.

**Contract.** The parent writes ``{"login","password","server"[,"path"]}`` to
stdin. The last stdout line is a JSON object with either ``ok: true`` and the
account/terminal snapshot, or ``ok: false`` and a reason. Credentials are never
echoed.

**Gate.** This script is only reachable through
``accounts.onboarding.MT5Probe``, which is disabled unless
``TRADERAIG_MT5_PROBE=1``. The script itself is safe to run by hand.
"""

from __future__ import annotations

import json
import sys
from typing import Any, Dict


def _fail(code: str, detail: str) -> int:
    print(json.dumps({"ok": False, "error_code": code, "error": detail},
                     ensure_ascii=True))
    return 0


def _plain(value: Any) -> Any:
    """Named tuples and enums are not JSON; turn them into plain values."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return str(value)


def main() -> int:
    raw = sys.stdin.read() if not sys.stdin.isatty() else ""
    try:
        request: Dict[str, Any] = json.loads(raw or "{}")
    except ValueError:
        return _fail("invalid_request", "stdin was not a JSON object")

    login = str(request.get("login") or "").strip()
    password = str(request.get("password") or "")
    server = str(request.get("server") or "").strip()
    path = str(request.get("path") or "").strip()
    if not login or not password or not server:
        return _fail("credentials_incomplete",
                     "login, password and server are all required")

    try:
        import MetaTrader5 as mt5  # type: ignore
    except Exception as exc:  # noqa: BLE001 - absence is a truthful refusal
        return _fail("mt5_unavailable",
                     f"MetaTrader5 is not importable in this interpreter: {exc}")

    kwargs: Dict[str, Any] = {
        "login": int(login) if login.isdigit() else login,
        "password": password,
        "server": server,
        "timeout": int(request.get("timeout") or 20000),
    }
    if path:
        kwargs["path"] = path

    try:
        initialized = mt5.initialize(**kwargs)
    except Exception as exc:  # noqa: BLE001
        return _fail("mt5_initialize_failed", str(exc))
    if not initialized:
        code, detail = mt5.last_error()
        return _fail("mt5_initialize_failed", f"[{code}] {detail}")

    try:
        info = mt5.account_info()
        if info is None:
            code, detail = mt5.last_error()
            return _fail("mt5_account_info_failed", f"[{code}] {detail}")
        terminal = mt5.terminal_info()
        account = {
            "login": getattr(info, "login", None),
            "trade_mode": getattr(info, "trade_mode", None),
            "name": getattr(info, "name", ""),
            "server": getattr(info, "server", ""),
            "currency": getattr(info, "currency", ""),
            "company": getattr(info, "company", ""),
            "balance": getattr(info, "balance", None),
            "equity": getattr(info, "equity", None),
            "margin_free": getattr(info, "margin_free", None),
            "leverage": getattr(info, "leverage", None),
            "trade_allowed": getattr(info, "trade_allowed", None),
            "trade_expert": getattr(info, "trade_expert", None),
        }
        return _print_ok({
            "account": _plain(account),
            "terminal": _plain({
                "company": getattr(terminal, "company", "") if terminal else "",
                "name": getattr(terminal, "name", "") if terminal else "",
                "path": getattr(terminal, "path", "") if terminal else "",
                "connected": getattr(terminal, "connected", None) if terminal else None,
                "trade_allowed": (getattr(terminal, "trade_allowed", None)
                                  if terminal else None),
            }),
        })
    except Exception as exc:  # noqa: BLE001
        return _fail("mt5_probe_failed", str(exc))
    finally:
        try:
            mt5.shutdown()
        except Exception:  # noqa: BLE001 - shutdown is best-effort
            pass


def _print_ok(payload: Dict[str, Any]) -> int:
    print(json.dumps({"ok": True, **payload}, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
