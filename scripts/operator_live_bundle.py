"""Operator bundle for the first live-engine start (MT5, configured account).

ONE human decision remains before the launch gate can go green, and this
script is that decision, packaged for review:

    python scripts/operator_live_bundle.py            # dry-run: report only
    python scripts/operator_live_bundle.py --apply    # grant live consent

What it does
------------
1. Rehydrates the identity service exactly as main.py does at startup, so
   every reading matches the running backend's own view.
2. Resolves the configured MT5 account (settings.mt5 login/server) and its
   registered owner.
3. Reports, read-only: the account's live-authorization status, the live
   worker session's authorization status, and the full launch gate.
4. With --apply, performs the single remaining grant --
   ``account_live_authorizations.grant(account_id, owner_user_id)`` --
   whose own checks (owner match, active MT5 account, verified stored
   credentials, verified account environment) all still apply, then
   re-reports so the effect is visible immediately.

What it deliberately does NOT do
--------------------------------
* It does not arm MT5_LIVE_TRADING (already enabled in the backend env).
* It does not grant entitlements or set the risk policy: the owner is the
  configured primary owner (CAN_TRADE holds) and the stored risk policy
  is already valid (positive limits, mandatory stop loss).
* It cannot flip the terminal's own trade_allowed flag. If the report
  shows the worker attached but ``trade_allowed`` false, enable
  Algo Trading in the MT5 terminal; the gate's connected check then
  passes on the next reading.
* Reconciliation freshness is not an operator action: it turns green
  when the live engine starts and the reconciliation loop records its
  first pass.

Revocation is the same service: ``account_live_authorizations.revoke``.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Runnable from any cwd, like the other scripts/: the repo root (this
# file's parent directory's parent) must be importable.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _report() -> dict:
    from core.config import settings
    from governance.identity import identity
    from persistence.repositories_accounts import AccountRegistryRepository
    from accounts.live_authorization import account_live_authorizations
    from operations.worker_reconciliation import probe_worker_session
    from operations.launch import collect_mt5_runtime_checks

    identity.rehydrate()
    accounts = AccountRegistryRepository()
    account = accounts.get_by_identity(
        "mt5", str(settings.mt5.login), settings.mt5.server)
    if account is None:
        raise SystemExit("no active registered account matches the "
                         "configured MT5 login/server")
    account_id = account["account_id"]
    owner_id = str(account.get("owner_user_id") or "")

    configured = account_live_authorizations.configured_status(
        login=str(settings.mt5.login), server=settings.mt5.server)
    probe = probe_worker_session(
        account_id, login=str(settings.mt5.login),
        server=settings.mt5.server)
    session = account_live_authorizations.session_status(
        (probe or {}).get("identity"))
    gate = collect_mt5_runtime_checks()

    report = {
        "account_id": account_id,
        "owner_user_id": owner_id,
        "venue_login": str(settings.mt5.login),
        "venue_server": settings.mt5.server,
        "authorization": configured,
        "worker_probe": probe,
        "session_authorization": session,
        "gate_red": [c["id"] for c in gate if not c.get("ok")],
    }
    return report


def _print(report: dict) -> None:
    auth = report["authorization"]
    probe = report["worker_probe"] or {}
    print(f"account        : {report['account_id']} "
          f"({report['venue_login']} @ {report['venue_server']})")
    print(f"owner          : {report['owner_user_id']}")
    print(f"live consent   : authorized={auth.get('authorized')} "
          f"{auth.get('reason') or ''}".rstrip())
    print(f"worker session : connected={probe.get('connected')} "
          f"account_matches={probe.get('account_matches')} "
          f"trade_allowed={probe.get('trade_allowed')}")
    print(f"session consent: authorized="
          f"{report['session_authorization'].get('authorized')} "
          f"{report['session_authorization'].get('reason') or ''}".rstrip())
    print(f"gate red       : {', '.join(report['gate_red']) or 'none'}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true",
                        help="perform the live-consent grant "
                             "(default: dry-run report only)")
    args = parser.parse_args()

    print("== BEFORE ==")
    report = _report()
    _print(report)

    if report["authorization"].get("authorized"):
        print("\nlive consent is already granted; nothing to do.")
        return 0
    if not args.apply:
        print("\nDRY-RUN: the grant below was NOT performed. "
              "Re-run with --apply to perform it.")
        print(f"  account_live_authorizations.grant("
              f"{report['account_id']!r}, {report['owner_user_id']!r})")
        return 0

    from accounts.live_authorization import account_live_authorizations

    result = account_live_authorizations.grant(
        report["account_id"], report["owner_user_id"])
    print("\nGRANT RESULT:", json.dumps(result, default=str))

    print("\n== AFTER ==")
    _print(_report())
    return 0


if __name__ == "__main__":
    sys.exit(main())
