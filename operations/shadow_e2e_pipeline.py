"""Shadow end-to-end wiring of TraderAIG services (measurement only).

Approved by Mohamed 2026-12-22: connect data -> research -> simulation ->
governance queue -> risk gate -> virtual execution -> TCA/ledger ->
learning/agentic observers -> site visibility, all shadow.

Invariants:
- Every stage record carries ``live_effect: "none"``.
- Per-account: one pipeline run = one account; totals never combined.
- Cloud never governs: a run whose origin claims cloud governance is
  refused by name; the governance stage only *queues* a proposal with
  ``approve_enabled`` from recorded simulation evidence, it records no
  decision, clearance, or consent.
- Virtual execution is a ledger simulation, never an order. A pending
  simulation gate keeps approval disabled; shadow measurement may still
  run, labelled pre-governance.
- Missing measurement is named ``insufficient_data``, never zero/success.
- Manual intents are untouched by the gate and kept separate in ledger.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from operations import hard_gate, tca
from operations.canonical_ledger import CanonicalLedger
from operations.governance_board import gate_state

STAGES = (
    "data", "research", "simulation", "governance_queue", "risk_gate",
    "virtual_execution", "tca_ledger", "learning_agentic", "site_visibility",
)


def _stage(name: str, status: str, **detail: Any) -> Dict[str, Any]:
    out = {"stage": name, "status": status, "live_effect": "none"}
    out.update(detail)
    return out


def _audit_chain(stages: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    prev = "genesis"
    chain = []
    for s in stages:
        blob = json.dumps({"prev": prev, "stage": s}, sort_keys=True,
                          default=str)
        digest = hashlib.sha256(blob.encode()).hexdigest()
        chain.append({"stage": s["stage"], "prev_hash": prev,
                      "record_hash": digest})
        prev = digest
    return chain


def _data_stage(candles: Sequence[Dict[str, Any]],
                decision_ts: Optional[str]) -> Dict[str, Any]:
    if not candles:
        return _stage("data", "insufficient_data",
                      reason="no_candles_named")
    missing = [i for i, c in enumerate(candles)
               if c.get("known_at") is None or c.get("close") is None]
    if missing:
        return _stage("data", "insufficient_data",
                      reason="point_in_time_fields_missing",
                      candle_indexes=missing[:10])
    if decision_ts:
        future = [c for c in candles
                  if str(c["known_at"]) > str(decision_ts)]
        if future:
            return _stage("data", "blocked",
                          reason="lookahead_known_at_after_decision",
                          count=len(future))
    return _stage("data", "ok", candles=len(candles),
                  last_close=candles[-1]["close"])


def run_shadow_pipeline(*, account: Dict[str, Any],
                        proposal: Dict[str, Any],
                        candles: Sequence[Dict[str, Any]],
                        intent: Dict[str, Any],
                        simulation_evidence: Optional[Dict[str, Any]] = None,
                        virtual_fill: Optional[Dict[str, Any]] = None,
                        learning_evidence: Optional[Dict[str, Any]] = None,
                        origin: str = "device_shadow",
                        decision_ts: Optional[str] = None,
                        ) -> Dict[str, Any]:
    """Run one account through every service stage, shadow only."""
    account_id = str(account.get("account_id") or "")
    if not account_id:
        raise ValueError("shadow_e2e_account_id_required")
    if origin == "cloud_governance":
        raise ValueError("cloud_never_governs_refused")
    stages: List[Dict[str, Any]] = []

    stages.append(_data_stage(candles, decision_ts))

    sealed = proposal.get("sealed_sha256")
    stages.append(_stage(
        "research", "ok" if sealed else "insufficient_data",
        strategy_id=proposal.get("strategy_id"),
        mechanism=proposal.get("mechanism"),
        sealed=bool(sealed),
        reason=None if sealed else "proposal_not_sealed_named"))

    sim = gate_state({"live_stream_simulation": simulation_evidence}
                     if simulation_evidence else {})
    stages.append(_stage("simulation", sim["state"], checks=sim["checks"],
                         reason=sim["reason"]))

    stages.append(_stage(
        "governance_queue", "queued",
        approve_enabled=sim["approve_enabled"],
        decision_recorded=False, clearance_granted=False,
        consent_granted=False,
        note="queue_only_governance_decides_separately"))

    verdict = hard_gate.evaluate(intent, account, mode="shadow")
    stages.append(_stage("risk_gate",
                         "would_block" if verdict["would_block"] else "ok",
                         verdict=verdict))

    ledger = CanonicalLedger(account_id)
    strategy_id = str(proposal.get("strategy_id") or "unknown")
    intent_id = str(intent.get("intent_id") or "shadow-intent-1")
    if verdict["would_block"] and not intent.get("manual"):
        stages.append(_stage("virtual_execution", "would_block",
                             reason="risk_gate_would_block_no_virtual_fill"))
        stages.append(_stage("tca_ledger", "insufficient_data",
                             reason="no_virtual_fill_to_measure"))
    else:
        rec = ledger.record_intent(
            strategy_id=strategy_id, intent_id=intent_id,
            symbol=str(intent.get("symbol") or ""),
            side=str(intent.get("side") or "buy"),
            quantity=float(intent.get("quantity") or 0.0),
            manual=bool(intent.get("manual")))
        fill = virtual_fill or {}
        applied = []
        if rec.get("key") and fill:
            for i, state in enumerate(("submitted", "filled")):
                applied.append(ledger.apply_event(
                    event_id=f"{intent_id}-{state}", key=rec["key"],
                    state=state,
                    filled_quantity=(float(intent.get("quantity") or 0.0)
                                     if state == "filled" else None),
                    venue_order_id=f"virtual-{intent_id}",
                    fee=fill.get("fee")))
        stages.append(_stage(
            "virtual_execution", "ok" if fill else "insufficient_data",
            pre_governance=not sim["approve_enabled"],
            intent=rec, events=applied,
            reason=None if fill else "virtual_fill_not_supplied_named"))
        if fill:
            attempt = {
                "side": intent.get("side") or "buy", "action": "open",
                "venue": "shadow_virtual", "symbol": intent.get("symbol"),
                "quote": fill.get("decision_quote"),
                "submit_quote": fill.get("submit_quote"),
                "fills": [{"price": fill.get("price"),
                           "quantity": float(intent.get("quantity") or 0.0)}],
                "commission": fill.get("commission"),
            }
            decomposed = tca.decompose_attempt(attempt)
            stages.append(_stage(
                "tca_ledger", "ok", tca=decomposed,
                positions_by_strategy=ledger.positions_by_strategy(),
                ledger_fingerprint=ledger.fingerprint(),
                breaks=ledger.breaks,
                reconcile=ledger.reconcile([{
                    "venue_order_id": f"virtual-{intent_id}",
                    "symbol": intent.get("symbol"),
                    "filled_quantity": float(intent.get("quantity") or 0.0),
                    "state": "filled"}])))
        else:
            stages.append(_stage("tca_ledger", "insufficient_data",
                                 reason="no_virtual_fill_to_measure"))

    if learning_evidence:
        try:
            from operations.per_execution_learning import evaluate_trade
        except ImportError:
            stages.append(_stage(
                "learning_agentic", "insufficient_data",
                reason="learning_module_unavailable_named"))
            learning_evidence = None
    if learning_evidence:
        card = evaluate_trade({**learning_evidence,
                               "account_id": account_id})
        agentic = {
            "role": "observer", "authority": "propose_only",
            "message": "shadow_pipeline_measured",
            "evidence_ref": card["trade_ref"],
            "live_effect": "none",
        }
        stages.append(_stage("learning_agentic", "ok", scorecard=card,
                             agentic_message=agentic))
    elif not stages or stages[-1]["stage"] != "learning_agentic":
        stages.append(_stage("learning_agentic", "insufficient_data",
                             reason="learning_evidence_not_supplied_named"))

    stages.append(_stage(
        "site_visibility", "ok",
        payload={
            "account_alias": account.get("alias") or "shadow-account",
            "strategy_id": strategy_id,
            "stages": [{"stage": s["stage"], "status": s["status"]}
                       for s in stages],
            "approve_enabled": sim["approve_enabled"],
            "live_effect": "none",
        },
        note="alias_only_no_login_no_account_number"))

    return {
        "account_id": account_id, "mode": "shadow_e2e",
        "live_effect": "none", "origin": origin,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "stages": stages, "audit_chain": _audit_chain(stages),
    }


def run_many(runs: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Per-account runs; results keyed by account, never combined."""
    out: Dict[str, Any] = {}
    for kwargs in runs:
        result = run_shadow_pipeline(**kwargs)
        out[result["account_id"]] = result
    return {"accounts": out, "combined_totals": None,
            "live_effect": "none"}
