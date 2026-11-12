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
order-origin exclusivity. Keep the terminal stopped until the operator
reviews the saved chart configuration and intended account; do not send a live
test order.
