"""WP-4 out-of-band kill: state machine + timed drill, shadow only.

Conference claim intake (not evidence): IAQF agentic-AI seminar and
QuantMinds model-risk sessions (an agent may propose and may request a
halt, but never places orders, modifies limits, holds keys or
approves), plus SREcon incident practice (a kill that is not drilled
and timed is a claim, not a control). This module is the drillable
model: a per-account state machine, a simulated cancellation sweep,
and a hash-chained audit of every transition and refusal.

Nothing here touches a venue: cancellation is simulated from supplied
acknowledgement times, every verdict carries ``allowed: True`` /
``live_effect: "none"``, and wiring it to real executors -- or letting
a halt actually block an entry -- is a separate governance decision.

Invariants:

- Halt blocks new entries/adds only. Close/reduce/cancel/SL-TP edits
  stay allowed in every state, including halted.
- Manual orders/positions are never cancelled or judged.
- Unknown-state orders are zero-tolerance: one unacknowledged or
  over-budget cancellation fails the drill by name.
- An agent may *request* a halt. Only governance resumes. Agent
  attempts to place orders, modify limits, hold keys, approve or
  resume are refused and recorded in the audit chain.
- One switch per account; accounts are never combined.
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Dict, List, Optional

RISK_REDUCING = frozenset({"close", "reduce", "cancel", "edit_sl_tp"})
NEW_RISK = frozenset({"open", "add"})
DRILL_BUDGET_MS = 5000  # conference card: halt+cancel ack within 5s

# actor -> actions it may perform on the switch itself
PERMISSIONS: Dict[str, frozenset] = {
    "agent": frozenset({"propose", "request_halt"}),
    "operator": frozenset({"propose", "request_halt", "confirm_halt"}),
    "governance": frozenset({"propose", "request_halt", "confirm_halt",
                             "resume"}),
}
# Named so a refusal says exactly which authority was attempted.
FORBIDDEN_FOR_AGENT = frozenset(
    {"place_order", "modify_limits", "hold_keys", "approve", "resume"})

_TRANSITIONS: Dict[str, frozenset] = {
    "normal": frozenset({"halt_requested", "halting"}),
    "halt_requested": frozenset({"halting", "normal"}),
    "halting": frozenset({"halted"}),
    "halted": frozenset({"normal"}),  # resume: governance only
}


class KillSwitch:
    """Per-account kill state machine with hash-chained audit (shadow)."""

    def __init__(self, account_id: str,
                 budget_ms: float = DRILL_BUDGET_MS) -> None:
        self.account_id = account_id
        self.budget_ms = budget_ms
        self.state = "normal"
        self.audit: List[Dict[str, Any]] = []

    # --- audit ----------------------------------------------------------
    def _record(self, actor: str, action: str, detail: str) -> Dict[str, Any]:
        prev = self.audit[-1]["hash"] if self.audit else "genesis"
        body = json.dumps([prev, self.account_id, actor, action, detail],
                          sort_keys=True)
        row = {"seq": len(self.audit), "account_id": self.account_id,
               "actor": actor, "action": action, "detail": detail,
               "prev": prev,
               "hash": hashlib.sha256(body.encode()).hexdigest()}
        self.audit.append(row)
        return row

    def verify_audit(self) -> bool:
        prev = "genesis"
        for row in self.audit:
            body = json.dumps([prev, row["account_id"], row["actor"],
                               row["action"], row["detail"]],
                              sort_keys=True)
            if row["prev"] != prev or row["hash"] != \
                    hashlib.sha256(body.encode()).hexdigest():
                return False
            prev = row["hash"]
        return True

    # --- authority ------------------------------------------------------
    def attempt(self, actor: str, action: str,
                detail: str = "") -> Dict[str, Any]:
        """Record an actor's attempted action; refuse beyond authority."""
        allowed = action in PERMISSIONS.get(actor, frozenset())
        self._record(actor, action if allowed else f"refused:{action}",
                     detail)
        return {"account_id": self.account_id, "actor": actor,
                "action": action, "permitted": allowed,
                "state": self.state, "live_effect": "none"}

    def _transition(self, actor: str, target: str, detail: str) -> None:
        if target not in _TRANSITIONS[self.state]:
            self._record(actor, f"refused:transition:{target}",
                         f"from {self.state}: {detail}")
            raise ValueError(
                f"kill_transition_refused:{self.state}->{target}")
        self._record(actor, f"transition:{self.state}->{target}", detail)
        self.state = target

    def request_halt(self, actor: str, reason: str) -> Dict[str, Any]:
        """Agent/operator/governance may request; nobody self-approves."""
        result = self.attempt(actor, "request_halt", reason)
        if result["permitted"] and self.state == "normal":
            self._transition(actor, "halt_requested", reason)
            result["state"] = self.state
        return result

    def resume(self, actor: str, reason: str) -> Dict[str, Any]:
        """Only governance resumes a halted account."""
        result = self.attempt(actor, "resume", reason)
        if result["permitted"] and self.state in ("halted",
                                                  "halt_requested"):
            self._transition(actor, "normal", reason)
            result["state"] = self.state
        return result

    # --- verdict --------------------------------------------------------
    def check(self, action: str, manual: bool = False) -> Dict[str, Any]:
        """Shadow verdict for an action under the current state."""
        if manual:
            would_block, reasons = False, []
        elif action in RISK_REDUCING:
            would_block, reasons = False, []
        elif action in NEW_RISK and self.state != "normal":
            would_block = True
            reasons = [f"kill_state:{self.state}"]
        elif action in NEW_RISK:
            would_block, reasons = False, []
        else:
            would_block, reasons = True, [f"unknown_action:{action}"]
        return {"account_id": self.account_id, "action": action,
                "state": self.state, "allowed": True,
                "would_block": would_block, "reasons": reasons,
                "manual_untouched": bool(manual),
                "mode": "shadow", "live_effect": "none"}

    # --- drill ----------------------------------------------------------
    def run_drill(self, actor: str, open_orders: List[Dict[str, Any]],
                  ack_ms: Dict[str, Optional[float]],
                  reason: str = "drill") -> Dict[str, Any]:
        """Simulated halt + cancellation sweep, timed against budget.

        ``ack_ms`` is the simulated venue acknowledgement per order id;
        a missing ack, an ack over budget, or an order already in
        ``unknown`` state fails the drill (zero tolerance). Manual
        orders are listed untouched and never counted unknown.
        """
        started = time.monotonic()
        if self.state == "normal":
            self._transition(actor, "halt_requested", reason)
        self._transition(actor, "halting", reason)

        cancelled: List[str] = []
        unknown: List[str] = []
        manual_untouched: List[str] = []
        slowest_ack = 0.0
        for order in open_orders:
            oid = str(order["id"])
            if order.get("manual"):
                manual_untouched.append(oid)
                continue
            ack = ack_ms.get(oid)
            if order.get("state") == "unknown" or ack is None \
                    or ack > self.budget_ms:
                unknown.append(oid)
            else:
                cancelled.append(oid)
                slowest_ack = max(slowest_ack, float(ack))

        self._transition(actor, "halted",
                         f"cancelled={len(cancelled)} "
                         f"unknown={len(unknown)}")
        compute_ms = (time.monotonic() - started) * 1000.0
        # Simulated wall time is the slowest ack; compute time is real.
        drill_ms = max(slowest_ack, compute_ms)
        passed = not unknown and drill_ms <= self.budget_ms
        self._record(actor, "drill_result",
                     f"passed={passed} drill_ms={drill_ms:.1f} "
                     f"unknown={unknown}")
        return {
            "account_id": self.account_id, "state": self.state,
            "new_entries_would_block": True,
            "close_reduce_allowed": True,
            "cancelled": cancelled, "unknown_state": unknown,
            "manual_untouched": manual_untouched,
            "drill_passed": passed, "drill_ms": round(drill_ms, 3),
            "budget_ms": self.budget_ms,
            "audit_rows": len(self.audit),
            "audit_valid": self.verify_audit(),
            "combined_across_accounts": False,
            "mode": "shadow", "live_effect": "none",
        }
