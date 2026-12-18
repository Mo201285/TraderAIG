# Execution telemetry ↔ Truth Chain wiring (design, 2026-12-18)

Status: prepared on branch `feat/execution-telemetry-truth-chain`,
local only. Not merged, not deployed, not activated. Measurement
only; `live_effect: none` everywhere.

## Purpose

Measure spread, slippage, fill ratio and stage latencies from the
durable Truth Chain (`orders` + append-only `deals`) so execution
cost is evidence, not assumption — the same contract proven in the
strategy-pipeline telemetry module (point-in-time, unmeasurable
named, never zero).

## Seam map

| Seam | Today | Prepared |
|---|---|---|
| Caller | none | future read-only derivation per account, or executor evidence stamps |
| Transport | in-process dicts | sanitized export only if it ever crosses |
| Receiver | — | `operations/execution_telemetry_wiring.py`, identity verified first |
| Stored state | orders/deals | no new writes; a store would be its own append-only table |
| Surface | none | future read-only, source named, gaps named |

## Identity and privacy

- Internal measurement keys on `account_id` + `order_id`; every
  deal must match account, venue and venue order ref, else the
  attempt is refused by name and never merged.
- Totals are per account, never combined across accounts/users.
- Anything crossing to the cloud uses `sanitized_export`: alias +
  opaque `account_mirror_key` (canonical venue/login/server hash,
  proven by the trips mirror 2026-12-18). Login, server,
  account_id and venue refs never cross.

## Honest gaps

The Truth Chain does not yet record the decision-time bid/ask
quote, a distinct decision timestamp, an ack timestamp, or
complete per-fill fee currency. Those metrics are
`unmeasurable_named` until an executor-side evidence stamp records
them when known. They are never reconstructed after the fact.

## Activation gates (separate decisions)

1. Merge + deploy (Mohamed's tap).
2. Flag `TRADERAIG_EXECUTION_TELEMETRY=1` activation.
3. Any surface or learning consumer — propose-only, governance
   decides; December accounts monitor-only.

## Executor evidence stamps (prepared 2026-12-18)

`operations/execution_evidence_stamps.py` builds decision
(bid/ask + quote/decision times), submit and ack stamps behind
the same default-off flag. Identity must agree across stamps,
chronology quote <= decision <= submit <= ack is enforced, and
`attempt_from_truth_chain(stamps=...)` refuses a stamp that
disagrees with the durable order's submit time or venue ref.
The MT5 entry executor now calls the stamps in `place_position`:
decision quote at the tick used to build the request, submit just
before dispatch, ack when the venue result returns. The bundle is
held in memory as `_last_execution_stamps` only; no store or surface
is wired. Flag off returns before importing telemetry code, reading
the clock, or resolving identity, and stamp failures never block or
alter execution.

Stamps now key on the durable Truth Chain `order_id` (candidate_id
is carried as lineage only): `LiveMT5Executor` passes the order it
created and persisted before local dispatch, and the worker rail
passes the frame's `order_id` (or the same deterministic fallback id
it persists). The bundle carries account/venue/order/candidate/
symbol/side, and `attempt_from_truth_chain(stamps=...)` refuses an
unlinked bundle or one whose identity disagrees with the durable
order, by name, never merged. The durable row is order intent
created before dispatch, so submit-relative metrics use the stamped
venue-submit time; a stamp predating the durable order is refused.
Without an `order_id` no stamp is taken. Close/modify and CEX
executors are not wired, and no store/surface consumes the bundle
yet. Merge, deploy and flag activation remain separate decisions.
