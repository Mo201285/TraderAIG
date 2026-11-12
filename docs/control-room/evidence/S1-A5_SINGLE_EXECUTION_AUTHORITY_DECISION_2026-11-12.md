# Single Execution Authority Decision - Revalidation

## Status and scope

- Reviewed: 2026-11-12
- Decision task: S1-A5
- Basis: current source inspection and focused mocked regression tests.
- No live terminal, broker, exchange, account, deployment configuration, or order
  was exercised.
- This revalidation supplements the imported historical
  `SINGLE_EXECUTION_AUTHORITY_DECISION_RECORD.md`; that source snapshot remains
  unchanged. Where its provisional role descriptions differ from this report,
  this report records the current repository evidence.

## Decision

TraderAIG has one **governed application-generated order path per configured
venue**:

- **MT5:** `RiskGovernor` approval -> `TradingLoop` ->
  `LiveMT5Executor` -> the account worker or local `MT5Adapter` ->
  `mt5.order_send`. `LiveMT5Executor` is the application's governed MT5 order
  router; the adapter is the venue boundary. `execution/engine.py` is
  simulation-only, and `LiveEngine` is orchestration.
- **CEX:** `RiskGovernor` approval -> `TradingLoop` -> `CexGateway` ->
  the selected venue adapter -> its signed REST order request. `CexGateway` is
  the application's governed CEX order-origin facade; `CexLiveEngine` is
  orchestration. The paper endpoint constructs a separate paper-mode gateway.

This is a repository-level decision about the governed application paths, not
certification that the whole deployed system has exactly one live order origin.
**BL-01 remains a blocking live-certification gap:** `mt5/TraderAIG.mq5` still
accepts externally supplied trade frames and can submit orders through
`trade.PositionOpen`. The application no longer republishes Python fills to
that handler, but source inspection and mocked tests cannot establish that an
EA, stale frame, or external producer is absent from a deployed live account.
Until that independent capability is disabled or its exclusive control is
verified in the deployment, do not claim system-wide single-authority
certification or attach it to a live account.

## Component role map

| Component | Decision |
|---|---|
| `RiskGovernor` / Governance OS | Approval and policy gates; not a venue adapter. |
| `operations/live_engine.py::LiveEngine` | MT5 loop orchestration. |
| `execution/mt5_adapter.py::LiveMT5Executor` | Governed application MT5 order router and canonical ticket wrapper. |
| `MT5Adapter` and the account worker | Venue adapter and account-bound transport/hosting route; the worker does not approve or size trades. Both application routes converge on the Python adapter order boundary. |
| `execution/bridge.py::MT5Bridge` | Transport for terminal messages; not the application's post-fill order route. |
| `mt5/TraderAIG.mq5` | Independently order-capable handler for externally supplied trade frames; a retained capability and the BL-01 gap, not an approved parallel application authority. |
| `execution/engine.py::ExecutionEngine` | Simulation-only. |
| `operations/cex_engine.py::CexLiveEngine` | CEX feed and loop orchestration. |
| `execution/cex/gateway.py::CexGateway` | Governed application CEX order-origin facade and canonical-state adapter. |
| CEX venue adapters | Venue-specific signed request transport and final exchange boundary. |

## Evidence and boundaries

- `S1-A3_MT5_CANDIDATE_TO_ORDER_TRACE.md` traces approval through the worker or
  local adapter to `mt5.order_send`; it documents the EA's remaining external
  trade-frame capability and the no-local-fallback behavior for an unavailable
  recorded worker.
- `S1-A4_CEX_CANDIDATE_TO_ORDER_TRACE.md` traces the CEX route through the
  gateway and selected adapter and separates venue acknowledgement from
  confirmed close fills.
- Focused MT5/pipeline/worker/arming regression run for this revalidation:
  **86 passed**.
- Focused CEX/account-binding regression: **92 passed** using mocked venue
  responses. No testnet or live order was sent.

These results establish source and mocked-contract behavior only. They do not
prove live deployment configuration, broker/exchange connectivity, EA
exclusion, or live fill behavior. The CEX accepted-but-unpriced entry path also
does not have demonstrated eventual entry-fill reconciliation in this trace;
that execution-truth limitation is separate from the order-origin decision and
must not be treated as production certification.

## Required follow-up before live certification

1. Disable the EA's external trade-command handler for the live deployment, or
   provide verifiable controls proving that only the governed Python path can
   supply executable frames.
2. Verify the actual terminal, account, worker, bridge, and EA deployment
   configuration without sending an order.
3. Keep CEX entry-fill reconciliation and broader venue execution-truth
   certification tracked separately.

## Rejected alternatives

- **Declare whole-system single authority based on source and mocks:** rejected;
  the EA remains technically order-capable and deployed ingress was not checked.
- **Treat `MT5Adapter`, the worker, or the CEX venue adapters as independent
  business authorities:** rejected; they are the application route's
  account/venue boundary and do not replace the governed approval path.
- **Treat the simulation `ExecutionEngine` as the live authority:** rejected;
  the inspected implementation creates deterministic in-process fills and
  makes no venue call.
- **Call venue acceptance a confirmed fill or certify live execution from
  mocked tests:** rejected.

## Follow-up after S1-A6 (2026-11-12)

S1-A6 changed the repository EA source to reject legacy trade frames and
removed Python bridge forwarding. The local portable install and supplied
terminal data directory have matching updated source and `.ex5` hashes.
Saved Default chart profiles in both roots reference `Experts\TraderAIG.ex5`,
but the terminal was stopped and saved profiles do not establish active
attachment, global trading permission, or deployment ingress. No stale
`TraderAIG_bridge.json` was present in the inspected paths. This supersedes
the earlier source-state description above that the current EA still accepts
trade frames; the deployment blocker remains open. See
`S1-A6_EA_TRADE_FRAME_DISABLEMENT_2026-11-12.md` for the detailed evidence and
verification boundary.
