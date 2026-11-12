# MT5 Expert Advisor

## Overview

`TraderAIG.mq5` is the MetaTrader 5 Expert Advisor at the terminal edge. It
consumes a JSON bridge signal, applies local execution limits, can submit an
order through `CTrade`, and publishes terminal quote/bar and trading-session
data for the Python service.

## Interface

- `OnInit`, `OnTick`, `OnTimer`, and `OnDeinit` are the EA lifecycle handlers.
- `InpSymbolFilter` selects the order symbol. The chart symbol (`_Symbol`) is
  tracked separately as `g_marketSymbol` for market and session publishing.
- Bridge inputs: `InpBridgeFileName` (default
  `TraderAIG_bridge.json`) and `InpBridgePollMS`.
- Risk-related inputs: `InpEnableTrading`, `InpHardMaxPosition`,
  `InpHardMaxLeverage`, `InpHardMaxDailyLoss`, and `InpMaxSpreadPoints`.
  `InpEnableTrading` is declared in the current source but is not consulted
  by its bridge order path.
- Market publishing inputs: `InpPublishMarket`, `InpMarketSubDir`,
  `InpMarketTimeframe`, and `InpMarketIntervalMS`.
- Session publishing inputs: `InpPublishSessions`, `InpSessionsSubDir`, and
  `InpSessionsIntervalMS`.
- `HandleBridgeFile` reads a JSON object with `signal`, `symbol`, `action`,
  `volume`, `sl`, `tp`, and `price`; it handles only `signal == "trade"`.
  `WriteBridgeFile` writes a status and ticket after a local rejection or
  successful order.
- `SubmitOrder` maps exactly `"buy"` to a buy order and every other `action`
  string to a sell order; it does not validate the action vocabulary.
- `MarketFrameJson` emits the chart symbol, timeframe, quote, and—when a real
  current bar is available—a single forming bar. `PublishMarketFrame` writes
  frames below the Common Files `market` directory by default.
- `SessionJsonFor` and `PublishSessionSchedules` serialize terminal-provided
  trading sessions to `sessions\\sessions.json` below Common Files by default.

## Invariants

- `g_symbol` (the configured trading filter) and `g_marketSymbol` (the chart
  symbol) serve different purposes and must not be conflated.
- An order signal must match the configured symbol and have positive volume.
  `IsWithinHardRiskLimits` additionally enforces spread, open-position count,
  stop-loss/take-profit presence, and the configured leverage ceiling.
- `InpEnableTrading` is not an enforcement gate in the current bridge order
  path; Python-side authorization must not be inferred from this input.
- `CheckHardDailyLossStop` compares equity with `g_sessionStartEquity`, which
  is initialized on EA startup. Once its latch trips, it prevents subsequent
  bridge orders until the EA is reinitialized.
- Market frames are omitted unless the EA has a supported timeframe and a
  valid, non-crossed bid/ask. A missing last trade is represented by the
  bid/ask midpoint with `last_source` set to `mid`; unavailable bars are not
  fabricated.
- Session schedules come from `SymbolInfoSessionTrade`; an unavailable
  schedule is not converted into an invented session.

## Side Effects

- `SubmitOrder` calls `CTrade.PositionOpen` on the attached MT5 terminal/account.
- The EA reads the configured bridge file and writes its acknowledgement or
  rejection status.
- The market and session publishers create directories and write JSON files
  under the terminal's shared Common Files area. The market publisher may also
  create `TraderAIG_probe.tmp` when diagnosing a write failure.
- Lifecycle, bridge, publisher, and order diagnostics are written with MQL5
  `Print`/`PrintFormat`.

## Verification

- Source: [`TraderAIG.mq5`](./TraderAIG.mq5).
- No MQL5 compile or test command is defined for this directory in the
  repository. Compile the EA with MetaEditor for the target terminal; do not
  treat the checked-in `.ex5` binary as a source-level verification.
