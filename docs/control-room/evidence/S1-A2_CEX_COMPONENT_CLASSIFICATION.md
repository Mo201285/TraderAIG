# S1-A2 — CEX execution component classification

## Snapshot

- Reviewed: 2026-11-11
- Repository revision: `85aea07f16e4ce6a35431b98d6f829d93c4e5e6e`
- Method: source and mocked-test inspection. No live or testnet order was sent.
- Result: the venue family and orchestration are classifiable. Two unsafe
  paths found during review were corrected and covered by tests. A remaining
  venue-close confirmation gap is recorded as `BL-08`.

## Evidence-backed roles

| Component | Role | Current behavior |
|---|---|---|
| `operations/cex_engine.py::CexLiveEngine` | Feed and loop orchestrator | Selects one configured venue, fetches its public feed, wires per-symbol `TradingLoop`s, and runs the cycles. In paper mode it injects `PaperExecutor`; otherwise it injects `CexGateway`. |
| `core/pipeline.py::TradingLoop` | Candidate decision and governed dispatch | Runs the candidate through the risk governor and sends only approved candidates to its configured executor. The CEX live engine supplies `CexGateway` only outside paper mode. |
| `execution/cex/gateway.py::CexGateway` | CEX execution facade and canonical-state adapter | Refuses non-approved decisions, creates canonical order state, dispatches to deterministic in-process paper fills or the selected venue adapter, maps results to tickets, and delegates closes. It is not itself the venue wire protocol. |
| `execution/cex/venues.py::VenueAdapter` | Shared venue transport contract and order gate | Owns paper/testnet/live mode checks, credential-backed `live_armed`, `_guard_order`, shared HTTP transport, and the health/read contract. |
| `BinanceVenue`, `OKXVenue`, `BybitVenue` | Venue-specific signed adapters | Build venue request paths, signatures/headers, order bodies, and response mappings. Each order method calls `_guard_order` before its request. They are spot-market paths in the inspected implementation. |
| `core/config.py::CexConfig` and `core/secrets_vault.py` | Configuration and credential resolution | Defaults to `CEX_MODE=paper`, `CEX_LIVE_ALLOWED=false`, selects one `CEX_VENUE`, and resolves venue credentials through the vault/environment bootstrap. No per-user or per-account CEX worker routing was found in this path. |
| `operations/api.py` and `main.py` | Control surfaces in the API process | `/cex/engine/start` and `main.py --cex` start the CEX loop; `main.py` then starts Uvicorn in the same process and binds the engine singleton for the API. `/cex/paper/execute` is an on-demand paper-only helper, not a second live order path after the correction below. |
| `execution/engine.py::ExecutionEngine` | Simulation-only default executor | Produces deterministic canonical fills from market state; it does not call a CEX venue. |

## Live order boundary and gates

The normal live/testnet path is:

`CexLiveEngine` → `TradingLoop` / `RiskGovernor` → `CexGateway.execute` →
`VenueAdapter.place_market_order` → signed venue REST request.

`VenueAdapter._guard_order` permits paper execution without network, testnet
only with a testnet key, and live only when mode is `live`, the explicit
`CEX_LIVE_ALLOWED` flag is true, and both live key and secret are present.
The CEX engine also refuses to cycle a locked non-paper venue. The tests verify
the default/locked behavior and a mocked signed Binance request; they do not
prove that a live venue or an account is currently armed.

## Findings and corrections

### BL-06 — paper endpoint reused the live gateway (resolved)

Before correction, `POST /cex/paper/execute` created a synthetic APPROVED
decision and invoked the process-wide `cex_gateway`. When that singleton was
configured for an armed live venue, the endpoint name and docstring did not
prevent it from sending a real order. The endpoint now builds a separate
`CexGateway` with an explicitly paper-mode venue, and its status reports the
actual gateway mode. A regression test replaces the global gateway with an
armed live trap and verifies the paper endpoint does not call it.

### BL-07 — filled quantity was used as execution price (resolved)

Before correction, `_venue_submit` treated `result["filled"]` as a fallback
price. `OKXVenue` reports an accepted order with `filled=qty` and `price=0`
while its status is `submitted`; that quantity could therefore become a
fabricated fill price and canonical position. The gateway now treats a
non-positive/missing execution price as pending. A mocked OKX acceptance test
verifies that it creates no position and leaves the order `SUBMITTED`.

### BL-08 — venue acceptance is treated as a completed close (open)

`CexGateway.close_position` currently marks a canonical position closed after
any `{"ok": true}` response. OKX/Bybit order adapters can return an accepted
order with `status="submitted"` and no execution price; that is acceptance,
not proof that the close filled. The code has no inspected venue-order poll or
fill-reconciliation path that closes this gap. Do not treat this classification
as proof of correct live close accounting; the issue remains open for the
candidate-to-order/reconciliation trace.

## Focused evidence

- `tests/test_execution/test_cex_gateway.py`: paper determinism, unapproved
  rejection, live gate locks, signed-request construction, and accepted-but-
  unpriced OKX order remains submitted.
- `tests/test_execution/test_cex_live_engine.py`: paper feed cycle and locked
  live-loop refusal.
- `tests/test_operations/test_cex_api.py`: API lifecycle and the armed-global-
  gateway trap for `/cex/paper/execute`.
- `tests/test_operations/test_cex_api.py::test_cex_paper_execute_stays_paper_when_live_gateway_is_armed`
- `tests/test_execution/test_cex_gateway.py::test_gateway_does_not_treat_filled_quantity_as_fill_price`
- Focused CEX regression: 28 passed; Ruff and Control Room validation passed.
- No live/testnet network, account, order, or position was exercised.

## Scope not certified

- No live runtime settings or secret values were inspected.
- No real exchange response, fill polling, cancellation, or restart recovery
  was exercised.
- Per-account isolation, venue reconciliation, and idempotent retry behavior
  remain for later tasks.
