"""Shadow observer wiring for WP-1..WP-5 over existing measurements.

Read-only adapters: supplied measurement records (execution telemetry
attempts, trading-windows shadow log rows, BrightFunded monitor rows,
funding/cost collector rows, reconciliation/identity evidence and
backend health/latency probes) are normalised per account and fed to
the WP-1 canonical ledger, WP-2 TCA, WP-3 hard gate, WP-4 kill drill
state and WP-5 SLO observers.

Nothing here reads a venue, places/modifies/cancels an order, changes
executor or governor behaviour, or grants clearance/consent. Every
verdict carries ``allowed: True`` / ``would_block`` only and
``live_effect: "none"``. Missing measurement is named
``insufficient_data:<source>`` -- never zero, never success. Accounts
are observed one at a time and totals are never combined; a record
belonging to another account is named and excluded, never merged.
Manual intents/orders are never judged or touched.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from operations.canonical_ledger import CanonicalLedger
from operations.hard_gate import GateLimits, evaluate as gate_evaluate
from operations.kill_switch import KillSwitch
from operations.sre import DEFAULT_SLOS, error_budget_report
from operations.tca import decompose_attempt, scorecards

LIVE_EFFECT = "none"
# Proposed observer budgets (governance ratifies; measuring is shadow).
ACK_BUDGET_MS = 2000.0
STALE_BUDGET_S = 360.0  # shadow logs/collectors tick every ~5 minutes
PROBE_TIMEOUT_MS = 10000.0  # cex_probe timeout; timeout != down


def read_jsonl(path: Path, limit: int = 500) -> List[Dict[str, Any]]:
    """Read the tail of an append-only shadow JSONL log (read-only).

    A missing file is an empty list; the caller names the source
    insufficient_data. Malformed lines are skipped, never invented.
    """
    p = Path(path)
    if not p.exists():
        return []
    rows: List[Dict[str, Any]] = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows[-max(1, int(limit)):]


def _num(value: Any) -> Optional[float]:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out and abs(out) != float("inf") else None


def _ts(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(
            tzinfo=timezone.utc)
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(
        tzinfo=timezone.utc)


def _own(rows: Iterable[Dict[str, Any]], account_id: str,
         source: str, gaps: List[str]) -> List[Dict[str, Any]]:
    """Keep this account's rows; name and exclude foreign rows."""
    kept: List[Dict[str, Any]] = []
    for row in rows or []:
        owner = str(row.get("account_id") or row.get("account_alias")
                    or "").strip()
        if owner and owner != account_id:
            gaps.append(f"foreign_record_excluded:{source}")
            continue
        kept.append(row)
    return kept


def _age_s(row: Dict[str, Any], now: datetime) -> Optional[float]:
    for key in ("recorded_at", "ts", "timestamp", "observed_at",
                "collected_at", "time"):
        moment = _ts(row.get(key))
        if moment is not None:
            return max(0.0, (now - moment).total_seconds())
    return None


def _ledger_from_attempts(account_id: str,
                          attempts: Sequence[Dict[str, Any]],
                          venue_orders: Optional[Sequence[Dict[str, Any]]],
                          gaps: List[str]) -> Dict[str, Any]:
    """WP-1: replay telemetry attempts into the per-account ledger."""
    ledger = CanonicalLedger(account_id)
    for attempt in attempts:
        intent_id = str(attempt.get("attempt_id")
                        or attempt.get("order_id") or "").strip()
        side = str(attempt.get("side") or "").lower()
        qty = _num(attempt.get("quantity")
                   or attempt.get("requested_qty"))
        if qty is None:
            fills = attempt.get("fills") or []
            qty = sum(_num(f.get("quantity")) or 0.0 for f in fills) \
                or None
        if not intent_id or side not in ("buy", "sell") or not qty:
            gaps.append("telemetry_attempt_unmeasurable_for_ledger")
            continue
        recorded = ledger.record_intent(
            strategy_id=str(attempt.get("strategy_id") or "unlabelled"),
            intent_id=intent_id,
            symbol=str(attempt.get("symbol") or ""),
            side=side, quantity=qty,
            manual=bool(attempt.get("manual")))
        key = recorded["key"]
        fills = attempt.get("fills") or []
        filled = sum(_num(f.get("quantity")) or 0.0 for f in fills)
        venue_ref = str(attempt.get("venue_order_id")
                        or attempt.get("venue_order_ref") or "") or None
        state = str(attempt.get("state") or "").lower()
        if state not in ("acknowledged", "partial", "filled",
                         "rejected", "cancelled", "expired", "unknown"):
            state = ("filled" if filled >= qty else
                     "partial" if filled > 0 else "unknown")
        ledger.apply_event(event_id=f"submit:{intent_id}", key=key,
                           state="submitted")
        if state != "submitted":
            ledger.apply_event(
                event_id=f"venue:{intent_id}", key=key, state=state,
                filled_quantity=filled or None,
                venue_order_id=venue_ref)
    out: Dict[str, Any] = {
        "orders": len(ledger.orders),
        "unknown_orders": ledger.unknown_orders(),
        "positions_by_strategy": ledger.positions_by_strategy(),
        "fingerprint": ledger.fingerprint(),
        "new_risk": ledger.new_risk_verdict("open"),
        "close_reduce": ledger.new_risk_verdict("close"),
        "live_effect": LIVE_EFFECT,
    }
    if venue_orders is None:
        gaps.append("insufficient_data:venue_orders_for_reconciliation")
        out["reconciliation"] = {
            "status": "insufficient_data", "allowed": True,
            "live_effect": LIVE_EFFECT}
    else:
        out["reconciliation"] = ledger.reconcile(venue_orders)
    out["_ledger"] = ledger
    return out


def _tca(attempts: Sequence[Dict[str, Any]],
         funding: Sequence[Dict[str, Any]],
         gaps: List[str]) -> Dict[str, Any]:
    """WP-2: decompose attempts; funding rows only name cost evidence."""
    decomposed: List[Dict[str, Any]] = []
    for attempt in attempts:
        try:
            decomposed.append(decompose_attempt(attempt))
        except ValueError:
            gaps.append("telemetry_attempt_unmeasurable_for_tca")
    if not decomposed:
        gaps.append("insufficient_data:tca_attempts")
    fees_known = [r for r in funding
                  if _num(r.get("actual_fee")) is not None]
    if funding and not fees_known:
        # Collector records actual fees null until a personal Live
        # profile exists: named, never assumed zero.
        gaps.append("actual_account_fees_unavailable_named_null")
    return {
        "decomposed": decomposed,
        "scorecards": scorecards(decomposed) if decomposed else {},
        "complete": sum(1 for d in decomposed if d["complete"]),
        "incomplete": sum(1 for d in decomposed if not d["complete"]),
        "funding_rows": len(funding),
        "funding_fee_rows_known": len(fees_known),
        "live_effect": LIVE_EFFECT,
    }


def _gate(account_id: str, snapshot: Optional[Dict[str, Any]],
          intents: Sequence[Dict[str, Any]], ledger_view: Dict[str, Any],
          windows: Sequence[Dict[str, Any]],
          bright: Sequence[Dict[str, Any]], now: datetime,
          gaps: List[str],
          limits: Optional[GateLimits]) -> Dict[str, Any]:
    """WP-3: judge supplied intents against the observed snapshot."""
    if snapshot is None:
        gaps.append("insufficient_data:account_snapshot_for_gate")
        return {"status": "insufficient_data", "verdicts": [],
                "allowed": True, "live_effect": LIVE_EFFECT}
    account = dict(snapshot)
    account.setdefault("account_id", account_id)
    recon = ledger_view.get("reconciliation") or {}
    if "reconciliation_breaks" not in account:
        account["reconciliation_breaks"] = recon.get("breaks") or []
    if "unknown_orders" not in account:
        account["unknown_orders"] = len(
            ledger_view.get("unknown_orders") or [])
    # Shadow-log row age is not market-feed age; never substitute it.
    # Without a snapshot feed_age_s the gate names feed_age_blind.
    if not intents:
        gaps.append("insufficient_data:gate_intents")
    verdicts = [gate_evaluate(intent, account, limits)
                for intent in intents]
    return {"status": "measured" if verdicts else "insufficient_data",
            "verdicts": verdicts, "allowed": True,
            "live_effect": LIVE_EFFECT}


def _kill(account_id: str, ledger_view: Dict[str, Any],
          identity: Sequence[Dict[str, Any]],
          drill: Optional[Dict[str, Any]],
          gaps: List[str]) -> Dict[str, Any]:
    """WP-4: fresh shadow switch; agent may only request a halt."""
    switch = KillSwitch(account_id)
    reasons: List[str] = []
    if ledger_view.get("unknown_orders"):
        reasons.append("unknown_order_present")
    recon = ledger_view.get("reconciliation") or {}
    if recon.get("breaks"):
        reasons.append("reconciliation_break")
    for row in identity:
        if row.get("account_matches") is False or \
                row.get("identity_ok") is False:
            reasons.append("identity_mismatch")
        if row.get("connected") is False:
            reasons.append("identity_unreadable")
    request = None
    if reasons:
        request = switch.request_halt(
            "agent", ",".join(sorted(set(reasons))))
    out: Dict[str, Any] = {
        "state": switch.state,
        "would_request_halt_reasons": sorted(set(reasons)),
        "halt_request": request,
        "open": switch.check("open"),
        "close": switch.check("close"),
        "manual_open": switch.check("open", manual=True),
        "audit_valid": switch.verify_audit(),
        "live_effect": LIVE_EFFECT,
    }
    if drill is None:
        gaps.append("insufficient_data:kill_drill_open_orders")
        out["drill"] = {"status": "insufficient_data",
                        "allowed": True, "live_effect": LIVE_EFFECT}
    else:
        out["drill"] = switch.run_drill(
            "operator", drill.get("open_orders") or [],
            drill.get("ack_ms") or {}, reason="observer_drill")
    return out


def _slo_observations(attempts: Sequence[Dict[str, Any]],
                      ledger_view: Dict[str, Any],
                      windows: Sequence[Dict[str, Any]],
                      bright: Sequence[Dict[str, Any]],
                      funding: Sequence[Dict[str, Any]],
                      probes: Sequence[Dict[str, Any]],
                      now: datetime,
                      gaps: List[str]) -> Dict[str, Any]:
    """WP-5: (good,total) per declared SLO from existing records."""
    obs: Dict[str, Any] = {}

    ack_good = ack_total = 0
    for attempt in attempts:
        decision = _ts(attempt.get("decision_time"))
        ack = _ts(attempt.get("ack_time"))
        if decision is None or ack is None:
            continue
        ack_total += 1
        if (ack - decision).total_seconds() * 1000.0 <= ACK_BUDGET_MS:
            ack_good += 1
    if ack_total:
        obs["intent_to_ack_latency"] = (ack_good, ack_total)
    else:
        gaps.append("insufficient_data:intent_to_ack_latency")

    # Break age needs resolved/age evidence; a bare break count is
    # not an age measurement and is never scored as success.
    gaps.append("insufficient_data:reconciliation_break_age")

    ages = [a for a in (_age_s(r, now) for r in
                        list(windows) + list(bright) + list(funding))
            if a is not None]
    if ages:
        obs["stale_data_age"] = (
            sum(1 for a in ages if a <= STALE_BUDGET_S), len(ages))
    else:
        gaps.append("insufficient_data:stale_data_age")

    orders = int(ledger_view.get("orders") or 0)
    unknown = len(ledger_view.get("unknown_orders") or [])
    if orders:
        obs["unknown_state_orders"] = (orders - unknown, orders)
    else:
        gaps.append("insufficient_data:unknown_state_orders")

    probe_good = probe_total = 0
    for probe in probes:
        latency = _num(probe.get("latency_ms"))
        if latency is None and probe.get("ok") is None:
            continue
        probe_total += 1
        # A timeout is named slow, not down; either way it is not a
        # good probe response inside the declared timeout.
        if probe.get("ok") is True and latency is not None \
                and latency <= PROBE_TIMEOUT_MS:
            probe_good += 1
    if probe_total:
        obs["backend_probe_response"] = (probe_good, probe_total)
    else:
        gaps.append("insufficient_data:backend_probe_response")
    return obs


def observe_account(account_id: str, records: Dict[str, Any],
                    *, now: Optional[datetime] = None,
                    limits: Optional[GateLimits] = None
                    ) -> Dict[str, Any]:
    """Observe one account's existing measurements through WP-1..WP-5.

    ``records`` keys (all optional; absence is named, never zero):
    telemetry_attempts, venue_orders, account_snapshot, gate_intents,
    trading_windows, brightfunded, funding, identity, backend_probes,
    kill_drill {open_orders, ack_ms}.
    """
    account_id = str(account_id).strip()
    now = now or datetime.now(timezone.utc)
    gaps: List[str] = []

    attempts = _own(records.get("telemetry_attempts") or [],
                    account_id, "telemetry_attempts", gaps)
    windows = _own(records.get("trading_windows") or [],
                   account_id, "trading_windows", gaps)
    bright = _own(records.get("brightfunded") or [],
                  account_id, "brightfunded", gaps)
    funding = _own(records.get("funding") or [],
                   account_id, "funding", gaps)
    identity = _own(records.get("identity") or [],
                    account_id, "identity", gaps)
    probes = list(records.get("backend_probes") or [])
    for source, rows in (("telemetry_attempts", attempts),
                         ("trading_windows", windows),
                         ("brightfunded", bright),
                         ("funding", funding),
                         ("identity", identity),
                         ("backend_probes", probes)):
        if not rows:
            gaps.append(f"insufficient_data:{source}")

    ledger_view = _ledger_from_attempts(
        account_id, attempts, records.get("venue_orders"), gaps)
    ledger_view.pop("_ledger", None)
    tca_view = _tca(attempts, funding, gaps)
    gate_view = _gate(account_id, records.get("account_snapshot"),
                      records.get("gate_intents") or [],
                      ledger_view, windows, bright, now, gaps, limits)
    kill_view = _kill(account_id, ledger_view, identity,
                      records.get("kill_drill"), gaps)
    observations = _slo_observations(
        attempts, ledger_view, windows, bright, funding, probes,
        now, gaps)
    slo_view = error_budget_report(observations, DEFAULT_SLOS)

    windows_would_block = sum(
        1 for r in windows if r.get("would_block") is True)
    bright_would_block = sum(
        1 for r in bright if r.get("would_block") is True)
    return {
        "account_id": account_id,
        "mode": "shadow",
        "allowed": True,
        "live_effect": LIVE_EFFECT,
        "combined_across_accounts": False,
        "sources": {
            "telemetry_attempts": len(attempts),
            "trading_windows": len(windows),
            "trading_windows_would_block": windows_would_block,
            "brightfunded": len(bright),
            "brightfunded_would_block": bright_would_block,
            "funding": len(funding),
            "identity": len(identity),
            "backend_probes": len(probes),
        },
        "wp1_ledger": ledger_view,
        "wp2_tca": tca_view,
        "wp3_hard_gate": gate_view,
        "wp4_kill": kill_view,
        "wp5_slo": slo_view,
        "gaps": sorted(set(gaps)),
    }


def observe_many(records_by_account: Dict[str, Dict[str, Any]],
                 *, now: Optional[datetime] = None,
                 limits: Optional[GateLimits] = None
                 ) -> Dict[str, Any]:
    """Observe each account separately; never combined or summed."""
    return {
        "accounts": {
            account_id: observe_account(account_id, records,
                                        now=now, limits=limits)
            for account_id, records in sorted(
                records_by_account.items())
        },
        "combined_across_accounts": False,
        "mode": "shadow",
        "live_effect": LIVE_EFFECT,
    }
