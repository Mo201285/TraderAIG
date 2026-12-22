#!/usr/bin/env python3
"""Read-only probe for the CEX watch (CEX m9) — device side.

Runs ON the Windows device (invoked from the VM watch via tssh),
because the backend's CEX routes are loopback-only and need the
service token, which is read from the LIVE .env on the device and
must never leave it. Nothing here writes, orders, starts or stops an
engine, touches the Algo toggle, the vault, or any registry file.
The probe only reads:

  1. the registry ``config/account_profiles.json`` — every profile
     with venue ``cex`` (``okx-demo`` first);
  2. per CEX profile, a bind DRY-RUN (``bind_cex_engine`` constructs
     the bound engine but never starts it, never connects, never
     orders — keys resolve in-memory from the profile's
     ``credentials_ref`` only, and are never printed);
  3. the RUNNING engine via the backend on 127.0.0.1:8000
     (``GET /cex/engine``, ``/cex/status``, ``/cex/positions``) with
     ``X-Service-Token`` from the live .env — the running engine is
     whatever the backend started (today: the settings-built Binance
     paper engine, unbound); the probe reports it as-is and compares
     its ``bound``/``profile`` fields against the registry;
  4. balances, only for a profile that binds in a non-paper mode,
     via the bound venue's signed read path (paper mode has no
     exchange account read — reported as unavailable, never guessed);
  5. public feed freshness: the last public candle per watched
     symbol, from the running venue for the running engine's symbols
     and from the bound venue for a bound profile's active symbols.
     Stale is older than 2 hours (design section 8.3: two hours
     maximum freshness for crypto).

Exit 0 on a completed probe — even when the backend is down, the
engine is not running, no CEX profile is registered, or a bind
refuses, because those are states, not probe failures. Exit 2 only
when the probe itself failed (an unexpected error); the caller must
treat exit 2 as "blind", never as "nothing changed".
"""
from __future__ import annotations

import argparse
import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

LIVE_REPO_ROOT = r"C:\projac\TraderAIG"
BACKEND_BASE = "http://127.0.0.1:8000"
HTTP_TIMEOUT_S = 10.0
MAX_BODY = 65536
# Design section 8.3: crypto feed freshness, two hours maximum.
FEED_STALE_S = 2 * 3600


class ProbeError(Exception):
    """The probe itself failed (caller: treat as blind)."""


def _utc_now():
    return datetime.now(timezone.utc)


def _fmt_ts(epoch):
    try:
        return datetime.fromtimestamp(
            float(epoch), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def service_token(live_root=LIVE_REPO_ROOT):
    """The backend machine token, read from the LIVE .env on-device.

    Used only in-process, for the loopback backend reads below, and
    never printed. An empty string means "no token resolves" — the
    backend then refuses the reads and the probe reports the engine
    as unreachable (a state, not a failure)."""
    try:
        from dotenv import load_dotenv

        load_dotenv(os.path.join(live_root, ".env"), override=True)
    except Exception:  # noqa: BLE001 - no .env means no token
        return ""
    return str(os.getenv("AUTH_SERVICE_TOKEN", "") or "").strip()


def backend_get(base, path, token):
    """GET one backend route on 127.0.0.1. Returns the JSON payload.

    A 4xx/5xx that carries JSON is a meaningful answer, not a
    transport failure, so HTTPError bodies are parsed and returned
    with their status attached. Raises ProbeError on unreachable or
    invalid responses.
    """
    headers = {"Accept": "application/json"}
    if token:
        headers["X-Service-Token"] = token
    request = urllib.request.Request(
        "%s%s" % (base.rstrip("/"), path), headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_S) as resp:
            raw = resp.read(MAX_BODY + 1)
            status = resp.status
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read(MAX_BODY + 1)
        except Exception:  # noqa: BLE001 - no body at all
            raw = b""
        status = exc.code
        if not raw:
            raise ProbeError(
                "backend %s returned HTTP %d with no body" % (path, status))
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        # A timeout is NOT proof the backend is down: on 2026-12-22 the
        # backend answered every request, just slower than this probe's
        # budget while slow /mt5/engine computations queued ahead of it
        # under memory pressure.  Name it timeout so the watch never
        # reports a live backend as unreachable.
        reason = getattr(exc, "reason", exc)
        if isinstance(exc, TimeoutError) or isinstance(
                reason, TimeoutError) or "timed out" in str(exc).lower():
            raise ProbeError(
                "backend %s timeout after %ss (response too slow, "
                "not proof backend down): %s"
                % (path, HTTP_TIMEOUT_S, exc))
        raise ProbeError("backend %s unreachable: %s" % (path, exc))
    if len(raw) > MAX_BODY:
        raise ProbeError("backend %s returned an oversized response" % path)
    try:
        result = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ProbeError("backend %s returned invalid JSON: %s" % (path, exc))
    if isinstance(result, dict):
        result["_http_status"] = status
        return result
    return {"_http_status": status, "value": result}


def load_cex_profiles(repo_root):
    """CEX profiles from the registry. Returns (profiles, error).

    ``profiles`` maps name -> AccountProfile for every registry
    profile with venue ``cex``. ``error`` is None on success; on any
    registry problem (absent, corrupt, wrong version, empty) the
    profiles are {} and the error names the problem — the probe
    reports it, it does not fail.
    """
    try:
        from operations.account_profile import load_registry
    except Exception as exc:  # noqa: BLE001 - registry code unimportable
        return {}, "registry code unimportable: %s" % exc
    path = Path(repo_root) / "config" / "account_profiles.json"
    try:
        all_profiles = load_registry(path)
    except Exception as exc:  # noqa: BLE001 - absent/corrupt is a state
        return {}, str(exc)[:300]
    cex = {name: prof for name, prof in all_profiles.items()
           if getattr(prof, "venue", None) == "cex"}
    return cex, None


def profile_summary(profile):
    """The registry facts the watch needs, no secrets."""
    return {
        "name": getattr(profile, "name", None),
        "exchange": getattr(profile, "exchange", None),
        "mode": getattr(profile, "mode", None),
        "market_type": getattr(profile, "market_type", None),
        "execution_mode": getattr(profile, "execution_mode", None),
        "credentials_ref": getattr(profile, "credentials_ref", None),
        "cleared_file": getattr(profile, "cleared_file", None),
    }


def bind_check(profile):
    """One bind dry-run. Returns the binding report for this profile.

    ``bind_cex_engine`` constructs the bound engine; the probe never
    calls ``start()`` on it, never connects, never orders. A refusal
    is reported with its closed reason codes. On success the frozen
    binding evidence and the active symbols are reported, plus the
    bound venue object (for the balances + feed reads) — returned
    under the private key ``_venue`` and stripped before printing.
    """
    report = {"bound": False, "reasons": [], "binding": None,
              "symbols": [], "balances": {"available": False,
                                          "reason": "profile_not_bound"}}
    try:
        from operations.cex_registry_bind import (
            CexBindingError, bind_cex_engine)
    except Exception as exc:  # noqa: BLE001 - bind code unimportable
        report["reasons"] = ["bind_code_unimportable"]
        report["error"] = str(exc)[:300]
        return report
    try:
        engine = bind_cex_engine(profile)
    except CexBindingError as exc:
        report["reasons"] = list(getattr(exc, "reasons", []) or [exc.code])
        report["code"] = exc.code
        return report
    except Exception as exc:  # noqa: BLE001 - an unexpected bind failure
        report["reasons"] = ["bind_error"]
        report["error"] = str(exc)[:300]
        return report
    binding = getattr(engine, "_binding", None)
    report["bound"] = True
    report["binding"] = binding.as_dict() if binding is not None else None
    report["symbols"] = list(getattr(engine, "_symbols", []) or [])
    # The engine already built its venue from the profile during the
    # bind (keys resolved in-memory only, never stored); the probe
    # reuses that same venue object for the balances + feed reads.
    report["_venue"] = getattr(engine, "_venue", None)
    if getattr(profile, "mode", None) == "paper":
        report["balances"] = {
            "available": False,
            "reason": "paper mode has no exchange account read"}
        return report
    try:
        venue = report["_venue"]
        if venue is None:
            raise RuntimeError("bound engine carries no venue")
        balances = venue.fetch_balances()
    except Exception as exc:  # noqa: BLE001 - a failed read is a state
        report["balances"] = {"available": False,
                              "error": str(exc)[:300]}
        return report
    if isinstance(balances, dict) and balances.get("ok") is True:
        raw = balances.get("balances") or {}
        equity_usd, equity_note = _equity_usd(raw, balances)
        report["balances"] = {"available": True, "balances": raw,
                              "equity_usd": equity_usd,
                              "equity_note": equity_note}
    else:
        report["balances"] = {
            "available": False,
            "error": str((balances or {}).get("error") or "balance read failed")[:300]}
    return report


def _equity_usd(balances, result=None):
    """Account equity in USD, when it is well-defined.

    The venue's own valuation wins: OKX reports totalEq for the
    whole multi-currency account, so a BTC/ETH/USDT/OKB demo account
    shows its real equity instead of null. Without a venue total,
    only a USDT-only account (or an empty one) is well-defined; any
    other holding needs a market price the probe does not own, so
    equity is None — unknown, never guessed.
    Returns (equity_usd_or_None, note_or_None).
    """
    venue_equity = (result or {}).get("equity_usd")
    if isinstance(venue_equity, (int, float)):
        return float(venue_equity), None
    nonzero = {}
    for ccy, line in (balances or {}).items():
        if not isinstance(line, dict):
            continue
        try:
            free = float(line.get("free") or 0.0)
        except (TypeError, ValueError):
            continue
        if free != 0.0:
            nonzero[str(ccy)] = free
    if set(nonzero) == {"USDT"}:
        return nonzero["USDT"], None
    if not nonzero:
        return 0.0, None
    return None, "multi-currency holdings need valuation"


def feed_check(venue, symbols, timeframe):
    """Public-candle freshness per symbol. Returns {symbol: report}.

    ``venue`` is any object with ``fetch_candles`` (a public venue or
    a bound venue — the candle path needs no keys). A symbol whose
    candles cannot be read reports ``available: False`` with the
    reason; a symbol with no candles at all is stale, not missing.
    """
    out = {}
    now = _utc_now().timestamp()
    for symbol in symbols or []:
        try:
            candles = venue.fetch_candles(symbol, timeframe, 5)
        except Exception as exc:  # noqa: BLE001 - a failed read is a state
            out[symbol] = {"available": False, "error": str(exc)[:300]}
            continue
        if not candles:
            out[symbol] = {"available": False, "error": "no candles returned",
                           "stale": True}
            continue
        last = candles[-1]
        last_time = getattr(last, "time", None)
        if last_time is None and isinstance(last, dict):
            last_time = last.get("time")
        age = now - float(last_time) if last_time is not None else None
        out[symbol] = {
            "available": True,
            "last_bar_utc": _fmt_ts(last_time),
            "age_s": round(age, 1) if age is not None else None,
            "stale": bool(age is not None and age > FEED_STALE_S),
        }
    return out


def _public_venue(venue_name):
    """A keys-free venue for the running engine's public feed."""
    from execution.cex.venues import build_venue

    return build_venue(venue_name, mode="paper")


def probe(repo_root, backend_base=BACKEND_BASE, check_feed=True,
          token=None):
    """One read-only probe. Returns the result dict (never raises for
    expected states; raises ProbeError only when the probe itself
    failed).

    ``repo_root`` selects the REGISTRY file only
    (``<repo_root>/config/account_profiles.json``) — it is a plain
    filesystem path, never added to ``sys.path``. The probe's own
    imports resolve from the checkout the probe runs from (the
    worktree before merge, device-main after), so a registry root
    that predates the profile/bind modules (the live checkout today)
    cannot shadow them.
    """
    if token is None:
        token = service_token()

    result = {
        "checked_at_utc": _utc_now().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "repo_root": repo_root,
        "backend_base": backend_base,
        "registry": {"available": False, "path": None, "profiles": [],
                     "error": None},
        "engine": {"reachable": False, "error": None},
        "gateway": {"reachable": False, "error": None},
        "positions": {"ok": False, "error": None},
        "profiles": {},
        "feed": {},
        "notes": [],
    }

    profiles, registry_error = load_cex_profiles(repo_root)
    result["registry"]["path"] = str(
        Path(repo_root) / "config" / "account_profiles.json")
    result["registry"]["profiles"] = sorted(profiles)
    if registry_error is not None:
        result["registry"]["error"] = registry_error
        result["notes"].append("CEX registry unreadable: %s" % registry_error)
    else:
        result["registry"]["available"] = True
        if not profiles:
            result["notes"].append(
                "registry holds no CEX profile — nothing is bound")

    try:
        engine_status = backend_get(backend_base, "/cex/engine", token)
    except ProbeError as exc:
        engine_status = None
        result["engine"] = {"reachable": False, "error": str(exc)[:300]}
    if engine_status is not None:
        engine_status = dict(engine_status)
        engine_status["reachable"] = True
        result["engine"] = engine_status
        # A backend that predates the m8 binding never sends "bound":
        # such an engine is unbound by construction, not unknown.
        if "bound" not in engine_status:
            engine_status["bound"] = False
        if not engine_status.get("bound"):
            result["notes"].append(
                "running engine is unbound (settings-built %s %s, not "
                "registry-bound)"
                % (engine_status.get("venue"), engine_status.get("mode")))
        if engine_status.get("last_cycle_at") is None:
            result["notes"].append(
                "engine reports no last_cycle_at (backend predates the "
                "m9 status field — liveness falls back to the cycle "
                "counter)")
    try:
        gateway_status = backend_get(backend_base, "/cex/status", token)
    except ProbeError as exc:
        gateway_status = None
        result["gateway"] = {"reachable": False, "error": str(exc)[:300]}
    if gateway_status is not None:
        gateway_status = dict(gateway_status)
        gateway_status["reachable"] = True
        result["gateway"] = gateway_status
    try:
        positions = backend_get(backend_base, "/cex/positions", token)
    except ProbeError as exc:
        positions = None
        result["positions"] = {"ok": False, "error": str(exc)[:300]}
    if positions is not None:
        if isinstance(positions, dict) and "value" in positions:
            rows = positions.get("value")
        else:
            rows = positions
        result["positions"] = {
            "ok": isinstance(rows, list), "positions": rows or []}

    bound_venues = {}
    for name in sorted(profiles):
        profile = profiles[name]
        report = bind_check(profile)
        venue = report.pop("_venue", None)
        if venue is not None:
            bound_venues[name] = venue
        report["profile"] = profile_summary(profile)
        result["profiles"][name] = report

    if check_feed:
        engine = result["engine"]
        if engine.get("reachable") and engine.get("venue"):
            try:
                venue = _public_venue(str(engine.get("venue")))
                result["feed"].update(feed_check(
                    venue, engine.get("symbols") or [],
                    engine.get("timeframe") or "M15"))
            except Exception as exc:  # noqa: BLE001 - feed is advisory
                result["notes"].append(
                    "running-engine feed check failed: %s" % str(exc)[:200])
        for name, report in result["profiles"].items():
            if not report.get("bound") or not report.get("symbols"):
                continue
            venue = bound_venues.get(name)
            if venue is None:
                continue
            try:
                result["feed"].update(feed_check(
                    venue, report["symbols"], "M15"))
            except Exception as exc:  # noqa: BLE001 - feed is advisory
                result["notes"].append(
                    "feed check for %s failed: %s" % (name, str(exc)[:200]))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Read-only probe for the CEX watch (CEX m9).")
    parser.add_argument("--repo-root", default=LIVE_REPO_ROOT,
                        help="registry root: the checkout whose "
                        "config/account_profiles.json is read "
                        "(default: %(default)s)")
    parser.add_argument("--backend-base", default=BACKEND_BASE,
                        help="backend base URL (default: %(default)s)")
    parser.add_argument("--no-feed", action="store_true",
                        help="skip the public feed-freshness check")
    args = parser.parse_args(argv)
    try:
        result = probe(args.repo_root, args.backend_base,
                       check_feed=not args.no_feed)
    except ProbeError as exc:
        print(json.dumps({"probe_error": str(exc)[:500]},
                         ensure_ascii=True))
        return 2
    except Exception as exc:  # noqa: BLE001 - blind, never a false state
        print(json.dumps({"probe_error": "unexpected: %s" % str(exc)[:500]},
                         ensure_ascii=True))
        return 2
    print(json.dumps(result, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
