# CLOUD_NEVER_GOVERNS_DECISION_RECORD

## Decision
The cloud backend (`deploy/cloady`) NEVER governs. Governance decisions —
strategy promotion and demotion (`step_down`), quarantine, ReviewLoop
verdicts, the real-account evaluation cycle, and any change to a
strategy's stage — happen on the device only (main / live branch). The
cloud defines, registers, and serves; it does not judge.

Decided 2026-12-03 by the owner (site comprehensive review, build
step 7). The document shape was chosen over porting the governance
machinery to the cloud branch.

## Evidence (site comprehensive review 2026-12-03, C13/C14)
- `deploy/cloady` carries NO lab data and NO `step_down`: its strategy
  registry loads 0 entries. A `step_down` port would govern nothing.
- The real-account evaluation cycle (`evaluation_evidence` table,
  halt-time snapshot, facts brief) exists ONLY on main; the cloud
  branch lacks `risk/evaluation.py` entirely, so the §5.6 evaluation
  gate on the cloud fails closed for a real account ("cannot verify
  evaluation state"). No real account exists today, so nothing is
  blocked today — and no real account could start on the cloud branch
  until that module arrives, which this decision says it never will.
- The cloud's live roles are registration (MT5 accounts, policies),
  readiness / live-state snapshots, deferred grant requests (verified
  by the device, never by the cloud alone), and the market-data feed.
  None of these is a governance judgement.

## Consequences
1. Do NOT port `step_down`, the evaluation module, ReviewLoop, or lab
   data to `deploy/cloady`. A future cherry-pick that would carry
   governance machinery to the cloud branch must be refused or split.
2. The cloud registry staying empty is EXPECTED, not a bug: the cloud
   never loads strategies to govern.
3. If a cloud route ever needs a governance-shaped action (promote,
   demote, quarantine, evaluate), it must refuse or defer to the
   device — never implement the judgement locally.
4. The device remains the single governance authority: learning
   proposes, governance alone decides, on the device. The §5.6
   evaluation gate stays device-side; the cloud's copy of the gate
   failing closed for a real account is the correct behaviour under
   this decision, not a defect to fix by porting.

## Related
- Site comprehensive review, C13/C14 and build step 7:
  `~/workspace/goals/traderaig-institutional-trading-platform/files/site-comprehensive-review/review.md`
- Real-account evaluation cycle bundle:
  `~/workspace/goals/traderaig-institutional-trading-platform/files/real-account-evaluation-cycle/bundle.md`
