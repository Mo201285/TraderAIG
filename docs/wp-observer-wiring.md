# WP-1..WP-5 shadow observer wiring

`operations/wp_observers.py` feeds existing measurement records into
the five institutional shadow packages, per account, read-only:

| Source record | Feeds |
|---|---|
| Execution telemetry attempts | WP-1 ledger replay, WP-2 TCA decomposition/scorecards, WP-5 ack-latency + unknown-order SLOs |
| Venue orders (normalized) | WP-1 reconciliation (absence = `insufficient_data`, never reconciled) |
| Account snapshot + gate intents | WP-3 hard gate (breaks/unknown injected from WP-1) |
| Identity/reconciliation evidence | WP-4 agent halt-request reasons (request only) |
| Kill drill open orders + acks | WP-4 timed simulated drill, manual untouched |
| Trading-windows / BrightFunded / funding rows | Source counts, would-block counts, WP-5 staleness; funding actual-fee `null` stays named |
| Backend probes | WP-5 probe-response SLO (timeout = slow, not down, not good) |

Invariants: `allowed: True` / `would_block` only, `live_effect:
"none"`, accounts never combined, foreign records named and
excluded, manual never judged/touched, missing measurement named
`insufficient_data:<source>` — never zero or success. Shadow-log row
age is never substituted for market-feed age. No executor/governor
behaviour changes; wiring observers into a live loop, persistence,
and any hard block remain separate governance decisions.
`read_jsonl` reads the tail of append-only shadow logs read-only.
