# S1-A4 — CEX candidate-to-order trace and close reconciliation

## Scope and disposition

This trace follows the inspected CEX engine, decision pipeline, gateway, and
venue adapters to the outbound order request and through close-fill
reconciliation. It is based on source and focused mocked tests; no
live/testnet credentials, venue account, or order were used.

The candidate-to-submit path and the BL-08 close-confirmation fix are
documented. Non-paper CEX execution now requires a registered canonical account
whose venue and account-scoped credentials match the runtime. A close intent is
persisted before submission and canonical position state changes only from
cumulative fill data returned by a venue order lookup. No live/testnet order
was sent, so this does not certify external connectivity or deployment setup.

## Entry path and authority hand-offs

1. **Engine wiring**
   - `operations.cex_engine.CexLiveEngine` builds the configured venue and a
     single `CexGateway`, then injects either a `PaperExecutor` in paper mode or
     the gateway into each symbol's `TradingLoop`.
   - The CEX cycle obtains public candles/quotes, updates the market plane, and
     calls `TradingLoop.on_new_candle()`.
   - If the venue is locked, the non-paper cycle refuses to run. The API start
     route is separately guarded by `Entitlement.CAN_TRADE`.

2. **Candidate and risk decision**
   - `core.pipeline.TradingLoop` builds evidence, thesis, and candidate, then
     calls `RiskGovernor.veto_reason()`.
   - A non-`APPROVED` result is recorded/surfaced and returns without dispatch.
     The candidate is checked again after sizing in the school-board path.
   - With the operator-confirmation gate enabled, an approved opportunity waits
     for confirmation and is checked by the governor again on the next bar.
     With the gate disabled, the pipeline dispatches the approved candidate to
     its configured executor.

3. **Gateway decision and canonical order**
   - `CexGateway.execute()` rejects any decision not marked `APPROVED`.
   - For an approved decision it creates a canonical `OrderState` with status
     `SUBMITTED`, stores it in canonical state, and emits `ORDER_SUBMITTED`
     before calling a paper fill or the venue path.
   - Non-paper execution fails closed unless `CEX_ACCOUNT_ID` resolves to a
     registered account for the configured venue, persistence is enabled, and
     account-scoped credentials are present. Global environment credentials
     are not a fallback for an account-bound venue.
   - Paper execution fills from canonical market state and does not send an
     order request.

4. **Venue gate and outbound boundary**
   - In testnet/live mode `CexGateway._venue_submit()` delegates to the selected
     adapter's `place_market_order()`.
   - `VenueAdapter._guard_order()` allows testnet only with a testnet key; live
     requires live mode, `CEX_LIVE_ALLOWED`, and live credentials.
   - The exact outbound boundary is each adapter's signed HTTP `POST`:
     Binance `/api/v3/order`, OKX `/api/v5/trade/order`, and Bybit
     `/v5/order/create`.
   - The gateway persists the order before sending and supplies its stable
     client order id. A venue acknowledgement without a confirmed fill remains
     `SUBMITTED`; a confirmed partial or full fill is recorded with its
     cumulative quantity and average price. Confirmed positions are persisted
     under the same canonical account.

5. **Pipeline result handling**
   - The pipeline considers only a ticket whose status is `filled` to be a
     fill. Other results are not recorded as executed opportunities.
   - The inspected CEX adapters do not expose an order-status/fill polling
     method in this path. An accepted but unpriced order can therefore remain
     `SUBMITTED` without a demonstrated path here to resolve its eventual
     venue state. The focused test covers the pending representation, not
     eventual fill reconciliation.

## Close path and BL-08

- `PositionManager` is constructed with the CEX gateway as its adapter and may
  call `close_position()` for a live time stop.
- `CexGateway.close_position()` reloads the account-scoped durable open
  position, creates a durable close intent with a stable client order id, then
  submits the opposite-side market order.
- Binance, OKX, and Bybit expose order lookup by their venue order id or the
  client id. Bybit lookup falls back from realtime results to order history.
  Venue acceptance alone leaves the intent submitted and the canonical
  position open.
- Reconciliation applies cumulative fill deltas and the corresponding position
  quantity / realized P&L in one database transaction. A partial fill leaves
  the remainder open; the position is marked closed only when its requested
  quantity is confirmed filled. Overfills, missing prices, mismatched
  accounts/venues, and unavailable persistence fail closed and remain
  explicitly reportable.
- Active intents are queried after restart and are not resent. Open durable
  positions are restored to canonical state at engine startup. A database
  uniqueness guard prevents simultaneous active close intents for one
  account-position pair.

BL-08 is resolved in the implementation and focused mocked tests. Venue
credentials, real order status responses, and the behavior of deployed
testnet/live accounts remain outside this evidence.

## Focused validation

Command:

```powershell
python -m pytest -q tests\test_execution\test_cex_reconciliation.py tests\test_execution\test_cex_gateway.py tests\test_execution\test_cex_live_engine.py tests\test_operations\test_cex_api.py tests\test_account_registry.py tests\test_operations\test_account_registry_routes.py
```

Result: **92 passed** (one third-party deprecation warning). Targeted Ruff,
`py_compile`, and the CEX source/test `git diff --check` also pass. A
repository-wide `git diff --check` still reports CRLF end-of-line whitespace
in the shared, already-dirty `OPERATOR_RUNBOOK.md`; no broad line-ending
normalization was applied. Tests use mocked venue replies and local state; they
do not certify live venue behavior.

Relevant tests include:

- `tests/test_execution/test_cex_gateway.py`: approval gate, paper fill/close,
  live lock, signed adapter request, and accepted-but-unpriced entry remains
  submitted without a position.
- `tests/test_execution/test_cex_reconciliation.py`: account-slot binding,
  Binance/OKX/Bybit lookup mappings, accepted-but-unconfirmed close remains
  open, no duplicate close submission, cumulative partial-fill application,
  and restart reconciliation.
- `tests/test_execution/test_cex_live_engine.py`: paper watch and locked live
  loop behavior.
- `tests/test_operations/test_cex_api.py`: CEX API lifecycle and paper endpoint
  isolation from an armed global live gateway.

## Evidence boundary

The trace supports the current source behavior and mocked contracts only. It
does not establish live deployment settings, successful live orders, external
venue connectivity, or live accounting. No testnet or live request was made.
