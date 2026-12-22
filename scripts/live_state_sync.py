"""Device -> cloud live-trading state bridge (Phase 1, bundle §3).

Operator entry point for the device side of the bridge. Two commands:

    python -m scripts.live_state_sync push --account-id <id>
        Collect the device's authorization + readiness snapshot for one
        account and push it to the cloud (outbound HTTPS only).

    python -m scripts.live_state_sync push --all-managed
        Push one snapshot per account: the configured account plus
        every managed account in competitions.json, so the site shows
        the same readiness for every trading account (bundle §9:
        readiness lives in the cloud and is the same everywhere).

    python -m scripts.live_state_sync poll-grants
        Fetch pending deferred grant/revoke requests from the cloud,
        carry each out through the existing probe + grant/revoke path,
        and report the outcome back. The same cycle then polls the
        cloud->device link-sync queue (entry unification step 5).

    python -m scripts.live_state_sync poll-link-sync
        Fetch queued cloud MT5 links, probe-verify each through the
        unified entry on this device, and report verified / refused /
        deferred back; the cloud erases its credential copy on a
        terminal outcome. Monitoring only: no consent, no worker.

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
import threading
import time
from pathlib import Path
from typing import Callable, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from operations.live_state import (  # noqa: E402
    LIVE_STATE_CLOUD_URL_ENV,
    LIVE_STATE_TOKEN_ENV,
    LiveStateClient,
    LiveStateError,
    build_snapshot,
    live_state_log_path,
    process_pending_grant_requests,
    record_poll_outcome,
    record_push_outcome,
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


def _all_push_account_ids() -> List[str]:
    """The configured account plus every managed account.

    The configured account resolves through the registry (its
    login/server from settings); the managed accounts come from
    competitions.json. A missing configured account is not fatal: the
    managed accounts still push.
    """
    from operations.managed_accounts import load_managed_accounts

    ids: List[str] = []
    try:
        from core.config import settings as _settings
        from persistence.repositories_accounts import (
            AccountRegistryRepository,
        )

        login = str(getattr(_settings.mt5, "login", 0) or "").strip()
        server = str(getattr(_settings.mt5, "server", "") or "").strip()
        row = AccountRegistryRepository().get_by_identity(
            "mt5", login, server)
        if row:
            ids.append(str(row.get("account_id") or ""))
    except Exception as exc:  # noqa: BLE001 - a missing configured account is not fatal
        print(f"live_state_sync: configured account lookup skipped: {exc}",
              file=sys.stderr)
    for entry in load_managed_accounts():
        account_id = str(entry.get("account_id") or "").strip()
        if account_id and account_id not in ids:
            ids.append(account_id)
    return [account_id for account_id in ids if account_id]


def _cmd_push(args: argparse.Namespace) -> int:
    if getattr(args, "lab_summary", False):
        return _cmd_push_lab_summary(args)
    if getattr(args, "venue_candles", False):
        return _cmd_push_venue_candles(args)
    if getattr(args, "execution_telemetry", False):
        return _cmd_push_execution_telemetry(args)
    if getattr(args, "all_managed", False):
        return _cmd_push_all(args)
    if not str(getattr(args, "account_id", "") or "").strip():
        print("push needs --account-id or --all-managed", file=sys.stderr)
        return 2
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
        record_push_outcome(account_id=args.account_id, outcome="failed",
                            error=str(exc))
        return 1
    try:
        result = client.push_snapshot(snapshot)
    except LiveStateError as exc:
        print(f"push failed: {exc}", file=sys.stderr)
        record_push_outcome(
            account_id=args.account_id,
            login=str(snapshot.get("venue_login") or ""),
            outcome="failed", error=str(exc))
        return 1
    record_push_outcome(
        account_id=args.account_id,
        login=str(snapshot.get("venue_login") or ""),
        outcome="ok", received_at=result.get("received_at"))
    print(f"pushed snapshot for {args.account_id} "
          f"(received_at={result.get('received_at')})")
    return 0


# Per-stream guard (2026-12-22 audit): the scheduled push runs every
# 5 minutes with MultipleInstances=IgnoreNew and a 72h task limit, so
# one hung mirror stream silently stopped the whole cadence, and a
# sub-stream failure surfaced only as an unnamed exit 1 (stderr is not
# captured by the task). Each mirror stream now runs under a named
# timeout inside an overall budget, and every failure is recorded by
# stream name in the mirror log plus a one-line summary. The exit
# code stays 1 on any failure; the summary distinguishes snapshot
# failures from named stream failures.
STREAM_TIMEOUT_ENV = "TRADERAIG_LIVE_STATE_STREAM_TIMEOUT_SECONDS"
OVERALL_TIMEOUT_ENV = "TRADERAIG_LIVE_STATE_OVERALL_TIMEOUT_SECONDS"
DEFAULT_STREAM_TIMEOUT_SECONDS = 45.0
DEFAULT_OVERALL_TIMEOUT_SECONDS = 180.0


def _timeout_seconds(value, env_name: str, default: float) -> float:
    raw = value if value is not None else os.getenv(env_name, "")
    try:
        seconds = float(raw)
    except (TypeError, ValueError):
        return default
    return seconds if seconds > 0 else default


def _run_named_stream(
        name: str, fn: Callable[[argparse.Namespace], int],
        args: argparse.Namespace,
        timeout_seconds: float) -> Tuple[int, Optional[str]]:
    """Run one mirror stream under a timeout; name any failure.

    The stream runs on a daemon thread: Python cannot kill a hung
    thread, but the daemon never blocks process exit, so one stuck
    stream cannot stall the 5-minute cadence. A stream that finishes
    late may still write its own mirror-log line after the timeout
    record; the timeout record remains the named failure for the
    cycle. Exceptions escaping the stream (imports, config, identity
    lookups) are caught and named instead of vanishing into
    uncaptured stderr.
    """
    outcome: dict = {}

    def _target() -> None:
        try:
            outcome["rc"] = int(fn(args))
        except BaseException as exc:  # noqa: BLE001 - named below
            outcome["exc"] = exc

    thread = threading.Thread(
        target=_target, name=f"live-state-{name}", daemon=True)
    thread.start()
    thread.join(timeout_seconds)
    if thread.is_alive():
        error = (f"live_state_stream_timeout:{name}:"
                 f"{timeout_seconds:g}s")
    elif "exc" in outcome:
        exc = outcome["exc"]
        if isinstance(exc, KeyboardInterrupt):
            raise exc
        error = (f"live_state_stream_failed:{name}:"
                 f"{exc.__class__.__name__}:{exc}")
    elif outcome.get("rc", 1) != 0:
        error = f"live_state_stream_failed:{name}:rc={outcome['rc']}"
    else:
        return 0, None
    print(f"live_state_sync: {error}", file=sys.stderr)
    try:
        _record_mirror_outcome(
            account_id=f"stream-{name}", outcome="failed", error=error)
    except Exception as exc:  # noqa: BLE001 - summary still names it
        print(f"live_state_sync: mirror log write failed for {name}: "
              f"{exc.__class__.__name__}:{exc}", file=sys.stderr)
    return 1, error


def _cmd_push_all(_args: argparse.Namespace) -> int:
    """Push one snapshot per account (configured + managed)."""
    client = _client()
    _rehydrate_identity()
    account_ids = _all_push_account_ids()
    if not account_ids:
        print("no accounts to push", file=sys.stderr)
        return 1
    failures = 0
    for account_id in account_ids:
        try:
            snapshot = build_snapshot(account_id)
        except Exception as exc:  # noqa: BLE001 - unknown account, no snapshot
            print(f"snapshot failed for {account_id}: {exc}", file=sys.stderr)
            record_push_outcome(account_id=account_id, outcome="failed",
                                error=str(exc))
            failures += 1
            continue
        try:
            result = client.push_snapshot(snapshot)
        except LiveStateError as exc:
            print(f"push failed for {account_id}: {exc}", file=sys.stderr)
            record_push_outcome(
                account_id=account_id,
                login=str(snapshot.get("venue_login") or ""),
                outcome="failed", error=str(exc))
            failures += 1
            continue
        record_push_outcome(
            account_id=account_id,
            login=str(snapshot.get("venue_login") or ""),
            outcome="ok", received_at=result.get("received_at"))
        print(f"pushed snapshot for {account_id} "
              f"(received_at={result.get('received_at')})")
    # Mirror streams (design §8a): the lab summary once, then the venue
    # windows. Best-effort: a mirror failure adds to the failure count
    # but never aborts the account snapshots above, and never masks
    # them. Each stream is timeout-guarded and named on failure.
    snapshot_failures = failures
    stream_timeout = _timeout_seconds(
        getattr(_args, "stream_timeout_seconds", None),
        STREAM_TIMEOUT_ENV, DEFAULT_STREAM_TIMEOUT_SECONDS)
    overall_timeout = _timeout_seconds(
        getattr(_args, "overall_timeout_seconds", None),
        OVERALL_TIMEOUT_ENV, DEFAULT_OVERALL_TIMEOUT_SECONDS)
    deadline = time.monotonic() + overall_timeout
    streams = (
        ("lab-summary", _cmd_push_lab_summary),
        ("venue-candles", _cmd_push_venue_candles),
        ("account-trips", _cmd_push_account_trips),
        ("execution-telemetry", _cmd_push_execution_telemetry),
    )
    failed_streams: List[str] = []
    for name, fn in streams:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            error = (f"live_state_stream_skipped_overall_deadline:"
                     f"{name}:{overall_timeout:g}s")
            print(f"live_state_sync: {error}", file=sys.stderr)
            try:
                _record_mirror_outcome(
                    account_id=f"stream-{name}", outcome="failed",
                    error=error)
            except Exception:  # noqa: BLE001 - summary still names it
                pass
            failed_streams.append(name)
            failures += 1
            continue
        rc, _error = _run_named_stream(
            name, fn, _args, min(stream_timeout, remaining))
        if rc != 0:
            failed_streams.append(name)
            failures += 1
    summary = (
        "live_state_push_summary "
        f"snapshot_failures={snapshot_failures} "
        "stream_failures="
        + (",".join(failed_streams) if failed_streams else "none")
        + " live_effect=none")
    print(summary)
    if failures:
        print(summary, file=sys.stderr)
    return 1 if failures else 0


def _record_mirror_outcome(*, account_id: str, outcome: str,
                           error: str = "", received_at=None) -> None:
    """Record a mirror push outcome in the mirror log, not the push log.

    The account push log (live_state_push.jsonl) keeps its exact contract
    -- one line per account snapshot -- so the mirror streams never add
    lines to it. Mirror observability lives in live_state_mirror.jsonl.
    """
    record_push_outcome(
        account_id=account_id, outcome=outcome, error=error,
        received_at=received_at,
        log_path=live_state_log_path("live_state_mirror.jsonl"))


def _cmd_push_lab_summary(_args: argparse.Namespace) -> int:
    """Push the lab summary once (design §3.1)."""
    from pathlib import Path

    from operations.mirror import build_lab_summary

    client = _client()
    registry_path = Path(REPO_ROOT) / "research" / "strategy_lab" / "data" / "registry.json"
    try:
        payload = build_lab_summary(
            registry_path, published_by="TAIG-LiveState-Push-Lab")
    except Exception as exc:  # noqa: BLE001 - no summary, nothing is sent
        print(f"lab summary build failed: {exc}", file=sys.stderr)
        _record_mirror_outcome(account_id="lab-summary", outcome="failed",
                               error=str(exc))
        return 1
    try:
        result = client.push_lab_summary(payload)
    except Exception as exc:  # noqa: BLE001 - best-effort, never aborts
        print(f"lab summary push failed: {exc}", file=sys.stderr)
        _record_mirror_outcome(account_id="lab-summary", outcome="failed",
                               error=str(exc))
        return 1
    _record_mirror_outcome(account_id="lab-summary", outcome="ok",
                           received_at=result.get("received_at"))
    print(f"pushed lab summary "
          f"({payload['registry']['entries']} entries, "
          f"sha256={payload['registry']['sha256'][:12]}..., "
          f"received_at={result.get('received_at')})")
    return 0


def _cmd_push_venue_candles(_args: argparse.Namespace) -> int:
    """Push venue windows for December + chart symbols (M15/H1).

    Reads the running workers' /worker/candles endpoints -- the workers
    hold the terminal-ownership lock. Each (symbol, timeframe) window
    is pushed once per cycle; a down worker/window is skipped by name
    and never aborts the rest. The cloud chart reads these mirrored
    bars because it has no MT5 terminal.
    """
    import time as _time

    from execution.worker_client import WorkerClient, endpoint_for
    from operations.mirror import (CHART_MIRROR_SYMBOLS,
                                   CHART_MIRROR_TIMEFRAMES,
                                   MIRROR_VENUE_COUNT,
                                   build_venue_candles)

    client = _client()
    account_ids = _all_push_account_ids()
    if not account_ids:
        print("no accounts to push venue candles for", file=sys.stderr)
        return 1
    failures = 0
    pushed_windows = set()
    for account_id in account_ids:
        endpoint = endpoint_for(account_id)
        if endpoint is None:
            print(f"venue candles skipped for {account_id}: "
                  "no worker recorded", file=sys.stderr)
            _record_mirror_outcome(account_id=f"venue-{account_id}",
                                   outcome="failed",
                                   error="no worker recorded")
            failures += 1
            continue
        for symbol in CHART_MIRROR_SYMBOLS:
            for timeframe in CHART_MIRROR_TIMEFRAMES:
                if (symbol, timeframe) in pushed_windows:
                    continue
                try:
                    response = WorkerClient(endpoint).candles(
                        symbol, timeframe, MIRROR_VENUE_COUNT)
                    if not isinstance(response, dict) or not response.get("ok"):
                        raise ValueError(
                            str(response.get("error") or "worker refused")
                            if isinstance(response, dict) else "bad response")
                    candles = response.get("candles") or []
                    if not candles:
                        raise ValueError("no candles")
                    payload = build_venue_candles(
                        symbol, timeframe, candles,
                        published_by="TAIG-LiveState-Push-Venue",
                        collected_at=_time.time(),
                        fetched_at=response.get("fetched_at"),
                        served_from=str(response.get("served_from")
                                        or "mt5-cache"),
                        venue="mt5")
                    result = client.push_venue_candles(payload)
                except Exception as exc:  # noqa: BLE001 - skip window
                    print(f"venue candles skipped for {account_id} "
                          f"{symbol} {timeframe}: {exc}", file=sys.stderr)
                    _record_mirror_outcome(
                        account_id=f"venue-{account_id}", outcome="failed",
                        error=f"{symbol} {timeframe}: {exc}")
                    failures += 1
                    continue
                pushed_windows.add((symbol, timeframe))
                _record_mirror_outcome(account_id=f"venue-{account_id}",
                                       outcome="ok",
                                       received_at=result.get("received_at"))
                print(f"pushed venue candles for {account_id} {symbol} "
                      f"{timeframe} ({len(candles)} bars, "
                      f"received_at={result.get('received_at')})")
    return 1 if failures else 0


def _iso_or_none(value) -> object:
    if value is None or isinstance(value, str):
        return value
    try:
        import time as _t
        return _t.strftime("%Y-%m-%dT%H:%M:%SZ", _t.gmtime(float(value)))
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _account_venue_identity(account_id: str):
    """(venue, login, server) for one device account id, or None.

    The trips mirror is keyed by this canonical venue identity --
    the one identity the cloud account record also holds. The
    device account_id itself is a different opaque uuid from the
    cloud record's, so it must never be the mirror link key.
    Managed entries carry login/server; the configured account
    resolves through the device registry record.
    """
    from operations.managed_accounts import managed_account_entry

    entry = managed_account_entry(account_id)
    if entry is not None:
        return ("mt5", str(entry.get("login") or ""),
                str(entry.get("server") or ""))
    try:
        from persistence.repositories_accounts import (
            AccountRegistryRepository,
        )

        row = AccountRegistryRepository().get(account_id)
    except Exception:  # noqa: BLE001 - unresolved identity, named below
        row = None
    if row:
        return (str(row.get("venue") or ""),
                str(row.get("venue_login") or ""),
                str(row.get("venue_server") or ""))
    return None


def _cmd_push_account_trips(_args: argparse.Namespace) -> int:
    """Push sanitized per-account trips windows (cloud table mirror).

    Alias only + opaque hashed venue-identity key + whitelisted
    fields; the login never crosses. Best-effort per account,
    never aborts the cycle; an unresolved identity is a named
    per-account failure, never a push under a guessed key.

    The alias is assigned in sorted-LOGIN order (the register
    contract), resolved before any push: sorting the opaque
    device account uuids inverted حساب-أ/حساب-ب live. The window
    is the LATEST 200 trips in chronological order with their
    true trip numbers, not the oldest 200.
    """
    import time as _time

    from operations.mirror import build_account_trips
    from operations.register_snapshot import alias_by_sorted_login
    from persistence.repositories_trades import RoundTripRepository

    client = _client()
    account_ids = _all_push_account_ids()
    if not account_ids:
        return 1
    identities = {}
    for account_id in account_ids:
        try:
            identities[account_id] = _account_venue_identity(account_id)
        except Exception:  # noqa: BLE001 - named per account below
            identities[account_id] = None
    aliases = alias_by_sorted_login(
        (account_id, identity[1])
        for account_id, identity in identities.items()
        if identity is not None)
    failures = 0
    for account_id in account_ids:
        try:
            identity = identities.get(account_id)
            if identity is None:
                raise ValueError(
                    "account mirror identity unresolved for %s"
                    % account_id)
            repo = RoundTripRepository()
            rows = repo.list_round_trips(
                account_id, limit=200, latest=True)
            total = repo.count_round_trips(account_id)
            first_number = max(1, total - len(rows) + 1)
            trips = []
            for index, row in enumerate(rows, start=first_number):
                strategy = row.get("strategy_id") or None
                trips.append({
                    "trip_number": index,
                    "symbol": row.get("symbol"),
                    "side": row.get("side"),
                    "quantity": row.get("quantity"),
                    "net_true": row.get("net_pnl"),
                    "executor": ("system_engine" if strategy
                                 else "manual_or_unattributed"),
                    "strategy_id": strategy,
                    "management": ("governed_desk" if strategy
                                   else "manual_or_unattributed"),
                    "opened_at": _iso_or_none(row.get("opened_at")),
                    "closed_at": _iso_or_none(row.get("closed_at")),
                    "outcome": row.get("outcome") or "",
                })
            payload = build_account_trips(
                identity[0], identity[1], identity[2],
                aliases.get(str(account_id), "حساب"),
                trips, published_by="TAIG-LiveState-Push-Trips",
                collected_at=_time.time(),
                totals={"round_trips": total,
                        "window_trips": len(trips)})
            result = client.push_account_trips(payload)
        except Exception as exc:  # noqa: BLE001 - best-effort
            print(f"account trips push failed for {account_id}: {exc}",
                  file=sys.stderr)
            _record_mirror_outcome(account_id=f"trips-{account_id}",
                                   outcome="failed", error=str(exc))
            failures += 1
            continue
        _record_mirror_outcome(account_id=f"trips-{account_id}",
                               outcome="ok",
                               received_at=result.get("received_at"))
        print(f"pushed account trips for {account_id} "
              f"({len(trips)} trips, "
              f"received_at={result.get('received_at')})")
    return 1 if failures else 0


def _cmd_push_execution_telemetry(_args: argparse.Namespace) -> int:
    """Push sanitized execution telemetry records to the cloud mirror.

    Behind TRADERAIG_EXECUTION_TELEMETRY (default off): flag off
    is a named inactive state -- the device store is not read,
    nothing is sent, and the cycle does not fail. Alias + opaque
    hashes only; best-effort, never aborts the cycle.
    """
    # .env before the flag read and any persistence binding: a
    # fresh CLI process must see the operator flag and must not
    # bind SQLite instead of PostgreSQL.
    try:
        from dotenv import load_dotenv

        load_dotenv(REPO_ROOT / ".env", override=False)
    except Exception:  # noqa: BLE001
        pass
    from operations.execution_telemetry_wiring import (
        telemetry_enabled_by_env)

    if not telemetry_enabled_by_env():
        print("execution telemetry mirror inactive: "
              "execution_telemetry_disabled")
        return 0
    from operations.execution_telemetry_mirror import (
        build_execution_telemetry_mirror)
    from persistence.db import make_live_session

    session = make_live_session()
    try:
        payload = build_execution_telemetry_mirror(
            session, enabled=True)
    except Exception as exc:  # noqa: BLE001 - best-effort
        print(f"execution telemetry build failed: {exc}",
              file=sys.stderr)
        _record_mirror_outcome(
            account_id="execution-telemetry", outcome="failed",
            error=str(exc))
        return 1
    finally:
        session.close()
    if not payload["records"]:
        print("execution telemetry mirror: store_empty, "
              "nothing to push")
        return 0
    try:
        result = _client().push_execution_telemetry(payload)
    except Exception as exc:  # noqa: BLE001 - best-effort
        print(f"execution telemetry push failed: {exc}",
              file=sys.stderr)
        _record_mirror_outcome(
            account_id="execution-telemetry", outcome="failed",
            error=str(exc))
        return 1
    _record_mirror_outcome(
        account_id="execution-telemetry", outcome="ok",
        received_at=result.get("received_at"))
    print(f"pushed execution telemetry "
          f"({result.get('records')} records, "
          f"created={result.get('created')}, "
          f"existing={result.get('existing')}, "
          f"received_at={result.get('received_at')})")
    return 0


def _report_poll_outcomes(outcomes) -> None:
    for outcome in outcomes:
        print(f"{outcome['kind']} {outcome['request_id']} "
              f"account={outcome['account_id']} status={outcome['status']} "
              f"reported={outcome['reported']}"
              + (f" reason={outcome['reason']}" if outcome["reason"] else ""))
        record_poll_outcome(
            request_id=str(outcome.get("request_id") or ""),
            login=str(outcome.get("login") or ""),
            kind=str(outcome.get("kind") or ""),
            outcome=str(outcome.get("status") or ""),
            reason=str(outcome.get("reason") or ""),
            reported=bool(outcome.get("reported")))


def _cmd_poll_identity(_args: argparse.Namespace) -> int:
    """One cloud->device identity-provisioning poll.

    Rides the existing poll cadence before link-sync, so a freshly
    provisioned owner can link in the same cycle. Flag off is a
    named inactive state, not a failure: nothing is fetched and
    linking keeps today's behaviour.
    """
    # .env before any persistence binding (shadow-pass lesson):
    # a fresh CLI process must not bind SQLite instead of PG.
    try:
        from dotenv import load_dotenv

        load_dotenv(REPO_ROOT / ".env", override=False)
    except Exception:  # noqa: BLE001
        pass
    from accounts.device_identity_provisioning import (
        DeviceIdentityError)
    from accounts.device_identity_wiring import (
        device_poll_identity_requests)

    try:
        outcomes = device_poll_identity_requests(_client())
    except DeviceIdentityError as exc:
        print(f"device identity poll inactive: {exc.code}")
        return 0
    except LiveStateError as exc:
        print(f"device identity poll failed: {exc}",
              file=sys.stderr)
        return 1
    if not outcomes:
        print("no pending device-identity requests")
        return 0
    _report_poll_outcomes(outcomes)
    return 0


def _cmd_poll_link_sync(_args: argparse.Namespace) -> int:
    """One cloud->device link-sync poll (entry unification step 5).

    Identity rehydrates first: owner resolution reads the device
    identity mirror by email, and a fresh process starts empty.
    Outcomes log through the poll log (kind ``link_sync``); the
    queued credential never reaches stdout or the log.
    """
    from accounts.link_sync import process_pending_link_sync

    _rehydrate_identity()
    try:
        outcomes = process_pending_link_sync(_client())
    except LiveStateError as exc:
        print(f"link-sync poll failed: {exc}", file=sys.stderr)
        return 1
    if not outcomes:
        print("no pending link-sync requests")
        return 0
    _report_poll_outcomes(outcomes)
    return 0


def _cmd_poll_bybit_testnet(_args: argparse.Namespace) -> int:
    """One operator Bybit-testnet enrolment poll (cloud -> device).

    Rides the PollGrants cadence: a pair submitted on the site is
    pulled into the device vault and confirmed, which erases the
    cloud copy. The outcome line carries booleans/named reasons
    only; the credential never reaches stdout.
    """
    try:
        from dotenv import load_dotenv

        load_dotenv(REPO_ROOT / ".env", override=False)
    except Exception:  # noqa: BLE001
        pass
    from operations.bybit_testnet_enrolment import (
        process_pending_enrolment)

    try:
        outcome = process_pending_enrolment(_client())
    except LiveStateError as exc:
        print(f"bybit testnet enrolment poll failed: {exc}",
              file=sys.stderr)
        return 1
    if not outcome.get("pending"):
        print("no pending bybit testnet enrolment")
    else:
        print(f"bybit testnet enrolment: {outcome.get('outcome')}"
              + (f" ({outcome['reason']})"
                 if outcome.get("reason") else ""))
    return 0


def _cmd_poll_bybit_live(_args: argparse.Namespace) -> int:
    """One operator Bybit-live enrolment poll (cloud -> device).

    Separate slots/poll from testnet. Outcome carries booleans/named
    reasons only. Enrolment grants no clearance, consent or execution.
    """
    try:
        from dotenv import load_dotenv

        load_dotenv(REPO_ROOT / ".env", override=False)
    except Exception:  # noqa: BLE001
        pass
    from operations.bybit_live_enrolment import process_pending_enrolment

    try:
        outcome = process_pending_enrolment(_client())
    except LiveStateError as exc:
        print(f"bybit live enrolment poll failed: {exc}",
              file=sys.stderr)
        return 1
    if not outcome.get("pending"):
        print("no pending bybit live enrolment")
    else:
        print(f"bybit live enrolment: {outcome.get('outcome')}"
              + (f" ({outcome['reason']})"
                 if outcome.get("reason") else ""))
    return 0


def _cmd_poll_grants(_args: argparse.Namespace) -> int:
    try:
        outcomes = process_pending_grant_requests(_client())
    except LiveStateError as exc:
        print(f"poll failed: {exc}", file=sys.stderr)
        return 1
    if not outcomes:
        print("no pending deferred requests")
    else:
        _report_poll_outcomes(outcomes)
    # Identity provisioning rides the same cadence, before
    # link-sync; the link-sync queue rides it too (design §8):
    # the existing scheduled task carries all, no new task needed.
    identity_rc = _cmd_poll_identity(_args)
    link_rc = _cmd_poll_link_sync(_args)
    bybit_rc = _cmd_poll_bybit_testnet(_args)
    bybit_live_rc = _cmd_poll_bybit_live(_args)
    return identity_rc or link_rc or bybit_rc or bybit_live_rc


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Device -> cloud live-trading state bridge (Phase 1).")
    sub = parser.add_subparsers(dest="command", required=True)

    push = sub.add_parser("push", help="push account snapshots to the cloud")
    push.add_argument("--account-id", default="")
    push.add_argument("--all-managed", action="store_true",
                      help="push the configured account plus every managed account")
    push.add_argument("--lab-summary", action="store_true",
                      help="push the lab summary once (mirror, design §3.1)")
    push.add_argument("--venue-candles", action="store_true",
                      help="push venue candle windows (mirror, design §3.2b)")
    push.add_argument("--execution-telemetry", action="store_true",
                      help="push sanitized execution telemetry "
                           "(mirror, flag-gated)")
    push.add_argument("--stream-timeout-seconds", type=float, default=None,
                      help="per-mirror-stream timeout for --all-managed "
                           f"(default {DEFAULT_STREAM_TIMEOUT_SECONDS:g}s "
                           f"or ${STREAM_TIMEOUT_ENV})")
    push.add_argument("--overall-timeout-seconds", type=float, default=None,
                      help="overall mirror-stream budget for "
                           "--all-managed "
                           f"(default {DEFAULT_OVERALL_TIMEOUT_SECONDS:g}s "
                           f"or ${OVERALL_TIMEOUT_ENV})")
    push.set_defaults(func=_cmd_push)

    poll = sub.add_parser(
        "poll-grants",
        help="carry out pending deferred grant/revoke requests")
    poll.set_defaults(func=_cmd_poll_grants)

    link_poll = sub.add_parser(
        "poll-link-sync",
        help="verify queued cloud MT5 links on this device")
    link_poll.set_defaults(func=_cmd_poll_link_sync)

    identity_poll = sub.add_parser(
        "poll-identity",
        help="apply queued cloud identity provisioning on this device")
    identity_poll.set_defaults(func=_cmd_poll_identity)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except SystemExit:
        # Intentional refusals (missing bridge config, argparse) keep
        # their message and exit code.
        raise
    except Exception as exc:  # noqa: BLE001 - named, never silent
        # The scheduled task does not capture stderr; at minimum the
        # failure carries a stable name for a diagnostic run, and the
        # exit code stays non-zero.
        print(f"live_state_sync_failed:{args.command}:"
              f"{exc.__class__.__name__}:{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
