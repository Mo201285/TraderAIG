# Execution telemetry ↔ Truth Chain wiring (design, 2026-12-18)

Status: wiring/stamps merged to main at `a773159` with the flag
off. Store/surface prepared on branch
`feat/execution-telemetry-store-surface`; writer prepared on branch
`feat/execution-telemetry-writer`, local only. Not merged, not
deployed, not activated. Measurement only;
`live_effect: none` everywhere.

## Purpose

Measure spread, slippage, fill ratio and stage latencies from the
durable Truth Chain (`orders` + append-only `deals`) so execution
cost is evidence, not assumption — the same contract proven in the
strategy-pipeline telemetry module (point-in-time, unmeasurable
named, never zero).

## Seam map

| Seam | Today | Prepared |
|---|---|---|
| Caller | executor stamps in memory | writer from stamps + durable order/deals, flag off |
| Transport | in-process dicts | sanitized export only if it ever crosses |
| Receiver | — | `operations/execution_telemetry_wiring.py`, identity verified first |
| Stored state | orders/deals | sanitized `execution_telemetry_records`, immutable/idempotent |
| Surface | none | read-only `GET /ops/execution-telemetry` + Risk & Governance tab |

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

## Store and operator surface (prepared 2026-12-18)

`execution_telemetry_records` accepts only the sanitized export
shape: account alias plus opaque canonical-identity and attempt
hashes, venue/symbol/side/strategy, allowlisted metrics and named
unmeasurable gaps. It has no account_id, login, server,
credential or venue-reference column. Unknown fields/metrics are
refused by name. Recording the same attempt with the same payload
is idempotent; a conflicting payload is refused and never
overwrites the first measurement.

`GET /ops/execution-telemetry` is read-only. With the flag off it
returns `execution_telemetry_disabled` without reading the store.
With the flag on it groups the latest window strictly per account
alias, reports metric means with sample counts and named-gap
counts, and never combines totals across accounts. The Risk &
Governance page gains a bilingual قياس التنفيذ / Execution
Telemetry tab with the same disabled/empty/unavailable honesty.

## Writer (prepared 2026-12-18)

`operations/execution_telemetry_writer.py` consumes a stamp bundle
plus the durable order and its linked entry deals, measures the
attempt, and stores only the sanitized export. The MT5 adapter
keeps stamp bundles in a bounded pending queue (256) and attempts
the write after the execution outcome, after the local/worker
order row is persisted, and again after history sync ingests
deals. A filled attempt whose entry deals are not yet ingested —
or do not yet cover the requested quantity — is deferred by name
and stays pending (max 20 attempts); it is never stored as
fill_ratio zero, because the immutable store would then conflict
with the complete measurement forever. A non-terminal attempt
defers; a rejected attempt writes with its named terminal reason.
Identity resolves from the managed account list (same sorted
alias as the trips mirror) or the durable registry; unresolved
identity defers, never guesses. Flag off returns before importing
writer/persistence code, opening a session, or resolving identity.
Every writer failure is logged by code and swallowed — measurement
never blocks, resizes or alters a trade. Close/modify and CEX
executors are not wired; stamp bundles are in-memory only, so a
process restart loses pending bundles (named gap, not repaired by
reconstruction).

## Activation gates (separate decisions)

1. Merge + deploy store/surface/writer (Mohamed's tap).
2. Flag `TRADERAIG_EXECUTION_TELEMETRY=1` activation.
3. Any learning consumer — propose-only, governance decides;
   December accounts monitor-only.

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
held in memory as `_last_execution_stamps` and in the bounded
pending queue the writer above consumes. Flag off returns before
importing telemetry code, reading the clock, or resolving
identity, and stamp failures never block or alter execution.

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
executors are not wired. Merge, deploy and flag activation remain
separate decisions.

## Cloud mirror (prepared 2026-12-18)

`operations/execution_telemetry_mirror.py` carries recent sanitized
device records to the cloud store so the operator tab can read
them: the LiveState push cycle (`push --all-managed`, or
`push --execution-telemetry`) builds one batch from the device
store and POSTs it to `/mirror/execution-telemetry` with the
bridge token (session-exempt like the other mirror POSTs; the
handler authenticates the device token itself). Only the
sanitized export shape crosses -- alias plus opaque hashes;
login/server/account/order/venue references are refused by name
on both sides. The cloud stores into the same immutable,
idempotent store, preserving device `recorded_at`; a conflicting
batch is refused whole and stores nothing. The flag gates both
sides: device flag off reads nothing and sends nothing (named
inactive, cycle does not fail); cloud flag off refuses by name
and stores nothing. Activation therefore needs the flag on
device and cloud plus a worker/backend restart to reach the
executors -- separate decisions. The cloud never governs from
mirrored telemetry; `live_effect` stays `none`.
