# S1-B2 — Venue synchronization responsibilities

## Snapshot

- Reviewed: 2026-11-12
- Method: source and mocked-test inspection. No live or testnet account read
  was performed.
- Result: MT5 has recurring account/position/history synchronization from the
  terminal. CEX has public market-data reads, and can read balances in limited
  paths, but no periodic private-position/order reconciliation was found.

## MT5 sources and writers

| Data | Venue source | Sync owner | Canonical/reporting effect |
|---|---|---|---|
| Account | `mt5.account_info()` | `MT5Adapter.sync_account()` | Updates `core.state.state.account`, account reference, sync statistics, and peak-equity tracking. |
| Symbols and market | `symbols_get()`, `symbol_info_tick()`, `symbol_info()`, rates | `MT5Adapter.sync_symbols`, `sync_market`, `sync_market_all`, and candle fetches | Quotes/candles are published to `MarketPlane` with source `mt5`; quote publication mirrors market state into the canonical state. |
| Open positions | `mt5.positions_get()` | `MT5Adapter.sync_positions()` | Rebuilds account-attributed `PositionState` rows and closes locally open positions absent from this terminal, scoped by account id (untagged rows keep legacy single-account behavior). A successful empty result closes absent rows; a `None` result now raises with `last_error()` and leaves canonical positions untouched. |
| Closed history | `history_deals_get()`; fallback `history_orders_get()` | `MT5Adapter.sync_history()` | Normalized MT5 deals/orders are idempotently recorded into the learning Experience Ledger; this is history ingestion, not the position comparison ledger. |
| Account-worker positions | `GET /worker/positions` from the worker's own adapter | `WorkerClient.positions()` called by `LiveMT5Executor.sync_remote_accounts()` | Mirrors only already-tracked worker accounts into main-process canonical state; worker process state is not canonical. This path does not call `ReconciliationEngine.verify`. |

`LiveEngine.cycle()` syncs the account, then captures a baseline, compares and
refreshes local-terminal positions through `_reconcile()` before history and
per-symbol decisions; remote-worker positions are mirrored later. The explicit
`POST /mt5/sync` route invokes `run_sync_cycle()`; `POST /mt5/watcher` starts the
same adapter sync loop in-process. `/mt5/positions` reads canonical state, not
the terminal directly. `/mt5/history` reads persisted MT5 Experience Ledger
rows when persistence is enabled, with the in-process ledger as fallback.

## CEX sources and limits

- `CexLiveEngine` reads public venue candles and tickers and publishes them to
  `MarketPlane`. Its paper path uses `PaperExecutor`; its armed venue path uses
  `CexGateway`.
- `VenueAdapter` implements signed `fetch_balances()` for Binance, OKX, and
  Bybit. The CEX paper engine uses that read only when seeding the shared
  account slot and only when no real MT5 login owns it; onboarding also uses it
  as a read-only credential probe. It is not a periodic CEX account/position
  reconciliation loop. A failed paper balance response now logs and records an
  error, does not seed a zero-balance account, and leaves seeding retryable on
  the next cycle. An exception is surfaced to the caller/background-loop error
  handler. The onboarding probe separately returns a failed `ProbeResult`.
- The CEX venue interface has no open-position fetch method in the inspected
  implementation. `CexGateway` creates/updates canonical state from its own
  order response when an execution price is available; there is no recurring
  private order/fill/position sync in `CexLiveEngine`.
- `GET /cex/positions` and `/account/positions` read the caller's canonical
  in-memory positions; neither queries the venue. The CEX positions route does
  not itself establish that its rows are venue-reconciled CEX truth.

## Persistence distinction

MT5 closed history enters the persisted Experience Ledger, but live account,
market, and open-position syncs update in-memory canonical state. The separate
trade SQL models/repositories are not wired into the synchronization path found
here. The reconciliation comparison ledger is also process-local, as recorded
in `S1-B1_RECONCILIATION_OWNERSHIP.md`.

## Focused evidence

- `tests/test_execution/test_mt5_adapter.py`: mocked account, market, position,
  and history synchronization, including
  `test_positions_sync_preserves_canonical_rows_when_terminal_read_fails`.
- `tests/test_worker_bridge.py`: `test_http_positions_route_returns_the_terminal_rows`
  and `test_remote_sync_closes_only_positions_owned_by_that_account`.
- `tests/test_execution/test_live_engine.py`: `test_live_engine_cycle_feeds_pipeline`,
  `test_live_engine_reconciles_positions`, and
  `test_live_engine_reconcile_uses_presync_baseline`.
- `tests/test_execution/test_cex_live_engine.py`: public CEX feed and paper
  watch-cycle behavior, including
  `test_cex_paper_seed_does_not_publish_zero_after_balance_read_failure`.
- `tests/test_execution/test_cex_gateway.py`: `test_gateway_paper_fills_deterministically`
  and `test_gateway_does_not_treat_filled_quantity_as_fill_price`.
- `tests/test_operations/test_cex_api.py`: CEX route and engine lifecycle
  behavior; `/cex/positions` itself reads canonical state.
- No live or testnet account read, order, or position was exercised.

## Verification

- Focused MT5, worker, live-engine, CEX, and API regression: 87 passed.
- Ruff passed for the changed Python files.
- `python scripts\control_room.py validate` passed.
