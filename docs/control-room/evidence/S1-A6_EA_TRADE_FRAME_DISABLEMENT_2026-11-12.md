# S1-A6 - Disable legacy EA trade-frame execution

## Status and scope

- Reviewed: 2026-11-12
- Task: S1-A6, following the S1-A5 single-execution-authority decision.
- Scope: repository source, Python file/WebSocket bridge behavior, and local
  regression proof.
- No live terminal, broker, account, deployment, or live order was exercised.

## Change

The current `mt5/TraderAIG.mq5` source is limited to market/session publishing.
Its legacy bridge handler recognizes `signal: trade` only to log an explicit
disabled-command message and write a `rejected` response; it has no `CTrade`,
`PositionOpen`, `SubmitOrder`, or trading-enable input.

The Python `MT5Bridge` no longer writes or broadcasts trade frames. The
terminal-side proxy returns `accepted: false` with an explicit reason instead
of forwarding a frame to disk. The local proof starts the real API app and
proxy, publishes a synthetic legacy signal over the WebSocket bridge, and
confirms rejection with no bridge file written.

Live MT5 orders remain on the governed Python path:
`RiskGovernor` -> `TradingLoop` -> `LiveMT5Executor` -> the account worker or
local `MT5Adapter`.

## Verification

- Focused EA, WebSocket bridge, pipeline, and rejection regression:
  **55 passed**.
- MetaEditor compiled the EA in portable mode: **0 errors, 1 warning** from
  the existing `Json.mqh` include.
- `ruff check` and `py_compile` passed for the changed Python files.
- `python scripts/mt5_bridge_live_proof.py` passed locally: the synthetic
  trade frame was rejected and no bridge file was written.
- Follow-up local artifact inspection (2026-11-12): after the operator stopped
  the terminal, the portable install and the supplied terminal data directory
  contained identical `TraderAIG.mq5` files (SHA-256
  `B24B3A1C6537F91E5560E35D40F2C3454D5C69B65914618A6243871676CB0929`) and
  identical `TraderAIG.ex5` files (SHA-256
  `122977FE650F8CDCE8E5AA8BE86D4C9E28685BA5F3284940A2D03E5D445D1553`).
  The shared Common Files directory and the inspected terminal file
  directories contained no `TraderAIG_bridge.json`, so there was no stale
  command to quarantine. No files were moved or changed.
- Saved chart-profile inspection (read-only): the supplied terminal data
  directory's `MQL5/Profiles/Charts/Default/chart01.chr` and the portable
  install's `chart02.chr` and `chart03.chr` reference
  `Experts\TraderAIG.ex5`; the two template directories had no EA markers.
  The EA source and binary hashes match across both inspected installs and the
  repository source. `expertmode` values were observed but not interpreted as
  a live-trading permission. These are saved profile references, not proof of
  the currently selected profile, a running chart, broker connectivity, or
  order capability.
- Re-ran the scratch-only WebSocket rejection proof (**PASS**) and
  `tests/test_execution/test_bridge_paths.py` (**5 passed**); Ruff and
  `py_compile` passed. A broader combined bridge/WebSocket pytest invocation
  stalled before completing and was stopped, so it is not counted as passed.
- Re-ran the non-compiling EA source guards:
  `python -m pytest -q tests/test_execution/test_ea_compile.py -k "not
  compiles_with_zero_errors"` (**6 passed**, compile test deliberately
  deselected to avoid writing into the terminal's installed `Experts`
  directory); Ruff passed. The `.ex5` hash was unchanged before and after.
- This inspected local state does not establish which EA is attached, verify
  a live account/deployment, or prove system-wide order-origin exclusivity.
  An uninspected deployment may still contain an older `.ex5` or ingress path.

## Boundary

This closes the repository-source execution path and confirms matching
updated EA artifacts in the two inspected local directories. Saved default
charts reference that EA, but no current attachment or automated-trading
permission was established. This does not close BL-01 or certify system-wide
order-origin exclusivity. At the time of this review, the terminal was stopped;
any later start requires operator review of the saved chart configuration and
intended account. Do not send a live test order.

## Read-only runtime follow-up (2026-11-15)

This follow-up records a later host observation without changing the terminal,
backend, scheduled tasks, or account state.

- `TAIG-Backend-API-Start` and `TAIG-Backend-API-Watchdog` are present and both
  run `ensure_backend.py --wait 60 --start-mt5-sync`. The watchdog log reports
  `mt5 rail -> OK watcher running`.
- A `terminal64.exe` process was running from `mt5-portable` during inspection.
  The associated MetaTrader user-data directory was under
  `%APPDATA%\MetaQuotes\Terminal\8665143FC106D4516280412B6EDFF214`.
- The 2026-11-15 MQL5 log in that data directory records the EA initialized on
  `BTCUSD,M5` and explicitly reports that legacy trade frames are disabled.
  The source there matches the repository source (SHA-256
  `B24B3A1C6537F91E5560E35D40F2C3454D5C69B65914618A6243871676CB0929`).
  Its EA binary matches the previously recorded data-directory binary
  (SHA-256 `122977FE650F8CDCE8E5AA8BE86D4C9E28685BA5F3284940A2D03E5D445D1553`).
- The separate `mt5-portable\MQL5\Experts\TraderAIG.ex5` copy differs
  (SHA-256 `7B8DE05C90E7B11C095C6603CC478AFD65536413CD7D97FB29135BD185E0BE67`,
  modified 2026-11-15). Do not assume that copy is the binary loaded by the
  running terminal or synchronize either copy while the terminal is running.
- The EA log records a market-file open error for `BTCUSD.json` at 14:37; the
  common market directory later contained a `BTCUSD.json` updated at 16:03.
  This confirms a later file write, not feed freshness or account identity.
- `MT5_LIVE_TRADING=0` was present in the repository `.env`. This does not
  establish the terminal's own automated-trading setting. No order was sent.
- TCP listeners existed on ports 8000 and 8443, and the dashboard returned
  HTTP 200. An unauthenticated `/health` request returned HTTP 401 under auth
  enforcement; authenticated read-only probes for `/health`,
  `/system/health`, and `/mt5/status` timed out. Therefore this observation
  does not establish current API health, connected account identity, or the
  terminal's `trade_allowed` value.

BL-01 remains open: the local EA source path is bounded, but the terminal's
account identity, terminal-level trading permission, and system-wide deployed
order ingress were not proven. Preserve the running state for operator review;
do not restart the terminal or send a test order as part of this evidence pass.

### Later same-day backend recovery

- At approximately 17:41 host-local time, port 8000 had no listener. The
  watchdog log recorded failed health waits after launches at 17:25 and 17:40.
  At 17:43, port 8000 was listening again and the watchdog recorded
  `mt5 rail -> OK watcher running`.
- The listener belonged to a newer `python main.py` process. An older
  `python main.py` process remained alive without a listening socket and had a
  working set of approximately 3.6 GB. No process was stopped.
- This confirms a stale-process case the port-only guard does not prevent:
  `ensure_backend.py` may start a new backend when an older backend process is
  still alive but no longer owns the API listener. The old process may still
  retain in-process state; this observation does not prove whether its watcher
  thread remains active.
- The unauthenticated HTTP 401 confirms the recovered API listener answered,
  not that every health component was healthy. The successful MT5 rail log
  confirms the watchdog's authenticated connect/watcher checks passed, but
  does not expose or independently certify the terminal-level automated-
  trading setting.

Do not terminate the older process or alter the scheduled tasks as part of this
read-only audit. Treat duplicate in-process state as an open operational risk
until an operator-approved maintenance action can identify and retire stale
processes safely.

### Direct terminal read-only observation (2026-11-15 19:23 UTC)

- The open FT Trading MT5 window title showed a Demo Account on
  `FTTrading-Server`; the displayed login matched the configured
  `MT5_LOGIN`. The exact login is omitted from this evidence note.
- The terminal's `Algo Trading` toolbar control was on. This is the terminal
  UI toggle only; it does not prove that the attached EA may trade or that the
  terminal reports `trade_allowed=true`.
- A read-only local settings comparison found the configured MT5 login and
  server matched the terminal window, and `MT5_LIVE_TRADING` was disabled.
  No password or credential value was read or emitted by the comparison.
- The window showed `TraderAIG` in the Navigator, but that is not proof that
  the EA is attached to a currently running chart. A screenshot capture was
  unavailable, so no chart-level attachment claim is made.
- At this observation, `terminal64.exe` was running but there was no listener
  on API port 8000. Consequently `/mt5/status` and server-side account
  reconciliation could not be verified in this pass.

No UI control was changed and no order was sent. BL-01 remains open: the
account is identified as a demo account and the UI/config identity match is
established, but current API-side identity, EA attachment, terminal
`trade_allowed`, and system-wide deployed order ingress remain unproven.

### Backend/dashboard follow-up (2026-11-15 19:28 UTC)

- `terminal64.exe` remained running. Port 8000 had a Python listener, and the
  dashboard on port 8443 displayed `غير متصل` (disconnected) with last sync
  `19:24:45`.
- Two `python main.py` processes were still alive: one started at 14:36 and the
  current listener process started at 17:25, both in host-local time. The older
  process was not stopped; duplicate in-process state remains an
  operator-managed risk.
- Unauthenticated GETs to `/health`, `/mt5/status`, and `/mt5/engine` returned
  HTTP 401. A GET to `/system/health` exceeded a 5-second read-only probe
  timeout. These results do not establish the corresponding authenticated
  health or MT5 status.
- The browser's page snapshot contained a frontend runtime error from the
  offers-page bundle while the displayed page was Strategy Builder. The
  attempted navigation to System Health did not complete, so no page-level
  health data was obtained.

No backend or terminal process was restarted, no authorization material was
retrieved, and no UI control or trading state was changed. BL-02 remains
subject to the independent watchdog evidence below; the unauthenticated probes
and page view alone did not establish authenticated API health.

### Scheduled MT5 rail confirmation (2026-11-15 19:27 host-local)

- The scheduled watchdog log records `already healthy on :8000` followed by
  `mt5 rail -> OK watcher running`.
- The current `start_mt5_rail` implementation considers the rail successful
  only after `/mt5/connect` confirms a connected session whose login matches
  the configured login and whose server/account ID are present, then
  `/mt5/watcher` confirms the same connected login, server, and account ID.
  This updates the earlier observation: at this watchdog cycle, the
  server-side MT5 identity match and watcher were confirmed by the application
  path.
- This watchdog outcome does not establish `trade_allowed`, the chart's EA
  attachment, feed freshness, or exclusive system-wide order ingress.
  `MT5_LIVE_TRADING` remains disabled in the local configuration.
- The watchdog's `backend_healthy` helper accepts any HTTP response as proof
  that a listener answers; therefore its `already healthy` line alone is not
  a comprehensive system-health verdict. The separate `/system/health` read
  in this pass exceeded its 5-second timeout.

No watchdog action was initiated by this evidence pass. BL-01 remains open
only for the unverified trading permission, chart attachment, and order-origin
exclusivity; BL-02 remains blocked on a human-approved stale-process
maintenance plan and dashboard authentication/connectivity diagnosis.

### System-health read (2026-11-15 19:33 host-local)

- An unauthenticated read-only GET to `/system/health` returned HTTP 200 after
  about 10 seconds. This explains why the earlier 5-second probe timed out;
  it does not support treating the service as unavailable.
- The measured overall result was `Degraded`: `ai` and `reconciliation` were
  degraded, while `api`, `database`, `market_data`, `dspy`, `governance`,
  `risk`, `execution`, `learning`, and `storage` reported healthy.
- `mt5_history_sync` reported `disabled`. The reconciliation result is not a
  fresh broker/account reconciliation.
- In `operations/api.py`, the `execution` health component is based on
  `mt5_adapter.available`, which reflects configured login/password presence;
  `Healthy` there is not proof of terminal connectivity or `trade_allowed`.
  The watchdog confirmation above is separate evidence of connected identity
  and watcher status.

The dashboard still displayed `غير متصل` on its prior page snapshot despite
the system-health endpoint responding. This leaves a dashboard session or
client-connectivity discrepancy to diagnose; no login or token was attempted.
