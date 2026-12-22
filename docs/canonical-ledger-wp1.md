# WP-1 Canonical ledger (per account, shadow)

`operations/canonical_ledger.py` — stdlib only, one book per account,
totals never combined.

- Schema: intent -> order -> fill -> position-per-strategy (manual kept
  separate) -> fees, keyed by `idempotency_key(account, strategy, intent)`.
  A retried intent or replayed venue event is a no-op; a conflicting reuse
  of the key/event id is a named break, never a silent merge.
- Monotonic order state incl. `unknown` / `partial` / `rejected`;
  terminal states never regress; illegal transitions are named breaks.
- `reconcile()` compares against normalized venue records (MT5 deals or
  CEX REST+user-stream, normalized by the caller): missing-at-venue,
  filled-quantity mismatch and venue-fill-without-intent are named breaks.
- Shadow rule: a break or an `unknown` order *would* block new risk;
  close/reduce/cancel/SL-TP are never blocked and manual positions are
  untouched. Every verdict: `allowed: True`, `live_effect: "none"`.
- `fingerprint()` gives deterministic replay of a recorded day.

Limits: not wired to live executors or venue feeds yet (separate shadow
step); persistence and the hard (non-shadow) block are governance
decisions. No clearance/consent/order authority is created here.
