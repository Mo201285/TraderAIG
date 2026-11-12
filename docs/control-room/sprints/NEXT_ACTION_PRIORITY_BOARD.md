# NEXT_ACTION_PRIORITY_BOARD

## Purpose
This board translates the current audit package into the next highest-value engineering actions.

Ranking logic:
1. production risk first
2. authority ambiguity second
3. data/execution truth third
4. account isolation fourth
5. product formalization after core safety

---

## Priority 1 â€” Prove Single Execution Authority
- **Stage:** P1 / P2
- **Why it matters:** No institutional system can go live with ambiguous execution ownership.
- **Goal:** Prove whether MT5 adapter, bridge, EA path, worker path, and live engine are parts of one execution authority or multiple competing authorities.
- **Deliverable:** `Single Execution Authority Decision Record`
- **Acceptance:** one named authority, adapters clearly classified, no parallel live-origin path left undefined.

## Priority 2 â€” Close Reconciliation Truth Path
- **Stage:** P2
- **Why it matters:** Execution without reconciled truth is operationally unsafe.
- **Goal:** identify the true reconciliation owner and mismatch-handling flow.
- **Deliverable:** `Reconciliation Ownership and Mismatch Flow Spec`
- **Acceptance:** mismatch states, restart recovery, and source-of-truth conflict resolution all explicit.

## Priority 3 â€” Certify Accounts / Ownership / Isolation
- **Stage:** P3
- **Why it matters:** multi-account operation without hard isolation invalidates institutional readiness.
- **Goal:** prove ownership enforcement and account isolation boundaries end-to-end.
- **Deliverable:** `Account Isolation Closure Report`
- **Acceptance:** no account-scoped access path remains weak or ambiguous.

## Priority 4 â€” Formalize ForTraders Tournament Hub
- **Stage:** P3A
- **Why it matters:** challenge/tournament logic is already strong and worth elevating into a first-class product subsystem.
- **Goal:** upgrade current program/policy model into provider-family + template + instance + lifecycle model.
- **Deliverable:** implementation-ready `Tournament Hub Domain Design`
- **Acceptance:** Monthly Clash / Wednesday Clash / Weekend Crypto Clash all represented as explicit instance-based products.

## Priority 5 â€” Prove Strategy Promotion Live Gate
- **Stage:** P1 / P6 / P8
- **Why it matters:** a strategy binding must never become an accidental live-trading permission.
- **Goal:** certify the path from strategy registry stage to live eligibility gate.
- **Deliverable:** `Strategy Promotion Authority Proof`
- **Acceptance:** bound strategy != live-eligible strategy unless promotion governance says so.

## Priority 6 â€” Confirm Root Owner Model in Code or Mark as Planned
- **Stage:** P3 / Commercial Governance
- **Why it matters:** the owner model now exists in architecture and must not remain implicit.
- **Goal:** determine whether root owner exists in code today; if not, define exact implementation path.
- **Deliverable:** `Root Owner Implementation Decision`
- **Acceptance:** either implemented and proven, or explicitly backlog-scoped with no ambiguity.

## Priority 7 â€” Audit Commercial Entitlement Chain
- **Stage:** P9 foundation
- **Why it matters:** offers/referrals/subscriptions must not bypass governance or incorrectly activate services.
- **Goal:** prove the activation chain from offer -> verification -> entitlement -> service access.
- **Deliverable:** `Commercial Entitlement Flow Audit`
- **Acceptance:** no unverified activation path remains.

## Priority 8 â€” Map Dashboard Truth Surfaces
- **Stage:** Operations / UX integrity
- **Why it matters:** dashboard honesty is a control-plane issue, not a cosmetic issue.
- **Goal:** confirm major dashboard surfaces read live or proven data and do not imply unsupported readiness.
- **Deliverable:** `Dashboard Truth Surface Map`
- **Acceptance:** high-risk surfaces mapped to registered routes and real source-of-truth providers.

## Priority 9 â€” Align Research / Strategy Architecture to Runtime
- **Stage:** P6 / P7 / P8
- **Why it matters:** research/strategy domains are large and must be tied to runtime authority, not just code presence.
- **Goal:** determine what is operational, what is experimental, and what is architectural only.
- **Deliverable:** `Research-to-Execution Runtime Alignment Report`
- **Acceptance:** strategy and research components clearly classified by runtime authority and maturity.

## Priority 10 â€” Build Release Gate Matrix from Real Evidence
- **Stage:** Pre-pilot / Pre-production
- **Why it matters:** launch readiness must be measurable.
- **Goal:** convert audit evidence into an executable go/no-go matrix.
- **Deliverable:** `Production Release Gate Matrix`
- **Acceptance:** each gate has concrete proof requirements, current status, and blocking items.

---

## Recommended Immediate Sequence
1. Single Execution Authority proof
2. Reconciliation truth path closure
3. Account isolation closure
4. Tournament Hub formalization
5. Strategy promotion live-gate proof

This order preserves capital safety and architectural integrity before product expansion.
