PRODUCTION READINESS — status updated 2026-11-03
=================================================

The measurements below are a historical snapshot from 2026-10-12, not a
current health claim:

- API: http://127.0.0.1:8000 up; `/system/health` overall=Degraded.
- UI: http://127.0.0.1:5173 up.
- Official gate: 6/6 green; pytest 2276 passed / 0 failed; API routes 242.
- Governance/roadmap: S1..S12 had shipped slices, capped by the controlled
  launch-readiness gate (row 789).

## Current launch-gate contract

`GET /system/launch-readiness` is read-only. It never arms a rail and `ready`
does not authorize an operator to start it. MT5 is not considered armed from
terminal path/login/server alone: `MT5_LIVE_TRADING` must also be explicitly
enabled. If it is enabled, readiness additionally requires authentication,
an active owned MT5 account matching the configured login and server, the
owner's trade entitlement and a valid stop-loss-enforcing risk policy, and at
least one paper- or production-stage strategy.

For an account classified with challenge provider/program metadata, readiness
also requires the exact sourced `(login, server)` binding, a fully resolved
policy for that provider/program/server, and a gradeable declared baseline.
Operational evidence requires a connected terminal whose canonical account
matches the registry and permits trading, plus a successful reconciliation no
older than 120 seconds. Empty/flat accounts are reconciled too; an empty
mismatch list without an actual verification is not evidence.

The live MT5 start path repeats the preflight, connects and performs an initial
account read/reconciliation, then rechecks operational evidence before creating
the background loop. Refusals name failed check IDs and do not start the loop.
The paper path is not gated by `MT5_LIVE_TRADING`.

## This preparation pass

The requested scope is MT5 challenge readiness and a paper rehearsal only.
`MT5_LIVE_TRADING` was not enabled, no live engine was started, and no broker
orders were sent. The historical October measurements above do not establish
current readiness. Boot the API deliberately, inspect
`GET /system/launch-readiness`, and complete only its named blockers before
considering any later operator-approved live action.
