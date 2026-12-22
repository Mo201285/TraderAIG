# WP-3 hard gate + WP-4 out-of-band kill (shadow only)

Conference claim intake, not evidence: FIX EMEA pre-trade risk controls
/ TradeTech execution governance (WP-3) and IAQF agentic-AI + QuantMinds
model-risk + SREcon incident practice (WP-4), via the first-three
conference mechanisms card of 2026-12-22. Both modules are pure models:
no order is placed or blocked, no clearance/consent is granted, every
verdict carries `allowed: True`, `mode: "shadow"`, `live_effect:
"none"`. Wiring to executors, persistence, or any non-shadow block is a
separate governance decision. Accounts are never combined; manual
intents/orders are untouched; close/reduce/cancel/SL-TP edits are never
would-blocked.

## WP-3 — `operations/hard_gate.py`

Independent pre-trade gate judging one intent against one account
snapshot. Named vetoes (`would_block` in shadow):

- Exposure: `order_notional_limit`, `gross_notional_limit`,
  `net_notional_limit` (signed; an offsetting sell reduces net),
  `margin_at_risk_limit`.
- Owner template 1%/3%/10%: `stop_risk_limit`, `daily_loss_limit`,
  `daily_loss_projected_limit` (daily PnL minus this stop risk),
  `trailing_drawdown_limit`, and a drawdown ladder
  (`drawdown_ladder_limit`): at 5% drawdown the stop-risk budget
  halves, at 7.5% it quarters, at 10% it is zero.
- Market/book: `price_collar_breach` (default 50bps vs reference mid),
  `message_throttle` (default 60/min), `stale_feed` (default >30s),
  `clock_skew_limit` (default >5s), `reconciliation_break` (WP-1
  breaks feed this gate), `unknown_order_present`.
- Blindness vetoes by name, never passes silently:
  `account_equity_blind`, `peak_equity_blind`, `daily_pnl_blind`,
  `stop_risk_blind`, `margin_requirement_blind`, `price_collar_blind`,
  `message_rate_blind`, `feed_age_blind`, `clock_skew_blind`.
- `mode="live"` is refused: `hard_gate_mode_refused:live`.

Collar/throttle/staleness/notional defaults are proposals for
governance to ratify from measured distributions, not verified
thresholds.

## WP-4 — `operations/kill_switch.py`

Per-account state machine `normal -> halt_requested -> halting ->
halted -> normal` (resume governance-only; illegal transitions refused
and audited). Authority: agent may `propose`/`request_halt` only;
`place_order`, `modify_limits`, `hold_keys`, `approve`, `resume`
attempts by an agent are refused and recorded. Every transition and
refusal is hash-chained (`verify_audit()` detects tampering).

`run_drill` simulates the cancellation sweep from supplied ack times:
non-manual open orders cancel, manual orders are listed untouched,
missing/over-budget acks or pre-existing `unknown` state fail the drill
(zero tolerance), budget 5s per the conference card. Halted state
would-block new entries/adds only; risk-reducing actions stay allowed.

## Limits / gaps

- Not wired to executors, governor, or live feeds; snapshots and acks
  are caller-supplied. Real ack latency, venue cancel semantics, and
  cross-venue aggregate exposure are unmeasured.
- No persistence: audit chain and switch state are in-memory.
- Thresholds unratified; ladder tiers are proposals.
- Drill is simulation, not proof against a real venue.

## Tests

`tests/test_operations/test_hard_gate_kill.py` — 12 tests: clean pass,
each exposure/template/market/book veto by name, ladder tiers,
blindness names, risk-reducing + manual never blocked, live refused,
accounts never combined, drill pass/fail (unknown, over-budget,
pre-unknown), halted blocks new risk only, agent authority refusals,
audit tamper, illegal transition.
