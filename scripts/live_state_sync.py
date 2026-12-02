"""Device -> cloud live-trading state bridge (Phase 1, bundle §3).

Operator entry point for the device side of the bridge. Two commands:

    python -m scripts.live_state_sync push --account-id <id>
        Collect the device's authorization + readiness snapshot for one
        account and push it to the cloud (outbound HTTPS only).

    python -m scripts.live_state_sync poll-grants
        Fetch pending deferred grant/revoke requests from the cloud,
        carry each out through the existing probe + grant/revoke path,
        and report the outcome back.

Configuration (operator-provisioned env; never generated here):
    TRADERAIG_LIVE_STATE_CLOUD_URL  -- cloud API base, e.g. the
                                       CloudFront API origin.
    TRADERAIG_LIVE_STATE_TOKEN      -- the provisioned bridge token
                                       (shared secret, Bearer).

The script refuses to run when either is unset. It never prints the
token. Scheduling (which Host cadence runs it) is an operator decision
(bundle §6, open). Nothing here grants, revokes, starts, or stops
anything except through the existing grant/revoke paths a poll cycle
carries out, and a grant never completes without the device probe.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from operations.live_state import (  # noqa: E402
    LIVE_STATE_CLOUD_URL_ENV,
    LIVE_STATE_TOKEN_ENV,
    LiveStateClient,
    LiveStateError,
    build_snapshot,
    process_pending_grant_requests,
)


def _rehydrate_identity() -> int:
    """Load the identity mirror into this pusher process (§55).

    Mirrors `scripts.account_worker._rehydrate_identity`: the snapshot's
    readiness checks resolve owners through `identity.get_user`, which
    reads the in-memory mirror, and a fresh process starts with an empty
    one. Without this step every snapshot reports the owner checks as
    failed (2026-12-02: the site card showed `owner_can_trade` and
    `risk_policy` refused for every account, including the demo account
    that traded 30 trips in November). A failed rehydrate only warns:
    the snapshot still carries the other checks, and the card degrades
    to the previous (false-refusal) state rather than going missing.
    """
    try:
        from governance.identity import identity

        restored = identity.rehydrate()
        print(f"live_state_sync: governance rehydrated: users={restored}",
              file=sys.stderr)
        return restored
    except Exception as exc:  # noqa: BLE001
        print(f"live_state_sync: identity rehydrate skipped: {exc}",
              file=sys.stderr)
        return 0


def _client() -> LiveStateClient:
    base_url = os.getenv(LIVE_STATE_CLOUD_URL_ENV, "").strip()
    token = os.getenv(LIVE_STATE_TOKEN_ENV, "").strip()
    if not base_url or not token:
        raise SystemExit(
            f"{LIVE_STATE_CLOUD_URL_ENV} and {LIVE_STATE_TOKEN_ENV} must both "
            "be set (operator-provisioned; see bundle section 6). Nothing was sent.")
    return LiveStateClient(base_url, token)


def _cmd_push(args: argparse.Namespace) -> int:
    # The client is built first: a missing bridge configuration refuses
    # before any registry read, and no snapshot is fabricated.
    client = _client()
    # Rehydrate before building: the readiness checks read owners from
    # the in-memory identity mirror, which a fresh process starts empty.
    _rehydrate_identity()
    try:
        snapshot = build_snapshot(args.account_id)
    except Exception as exc:  # noqa: BLE001 - unknown account, no snapshot
        print(f"snapshot failed: {exc}", file=sys.stderr)
        return 1
    try:
        result = client.push_snapshot(snapshot)
    except LiveStateError as exc:
        print(f"push failed: {exc}", file=sys.stderr)
        return 1
    print(f"pushed snapshot for {args.account_id} "
          f"(received_at={result.get('received_at')})")
    return 0


def _cmd_poll_grants(_args: argparse.Namespace) -> int:
    try:
        outcomes = process_pending_grant_requests(_client())
    except LiveStateError as exc:
        print(f"poll failed: {exc}", file=sys.stderr)
        return 1
    if not outcomes:
        print("no pending deferred requests")
        return 0
    for outcome in outcomes:
        print(f"{outcome['kind']} {outcome['request_id']} "
              f"account={outcome['account_id']} status={outcome['status']} "
              f"reported={outcome['reported']}"
              + (f" reason={outcome['reason']}" if outcome["reason"] else ""))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Device -> cloud live-trading state bridge (Phase 1).")
    sub = parser.add_subparsers(dest="command", required=True)

    push = sub.add_parser("push", help="push one account snapshot to the cloud")
    push.add_argument("--account-id", required=True)
    push.set_defaults(func=_cmd_push)

    poll = sub.add_parser(
        "poll-grants",
        help="carry out pending deferred grant/revoke requests")
    poll.set_defaults(func=_cmd_poll_grants)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
