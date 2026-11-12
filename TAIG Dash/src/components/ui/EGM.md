# Shared UI Components

## Overview

`shared.tsx` provides presentation primitives and layout helpers reused by
dashboard components and pages.

## Interface

- Language/layout helpers: `ff`, `fd`, and `isRtl`.
- Components: `Card`, `SectionLabel`, `PageHeader`, `StateChip`, `Btn`,
  `ScoreBar`, `Divider`, `Tab`, `MetricTile`, `Sparkline`, `ProgressRing`,
  `StatusDot`, `SourceBadge`, `Timeline`, `Grid`, and `TwoCols`.
- `ProvenanceState` is `"checking" | "live" | "mock" | "offline"`.
- `shared.tsx` re-exports `StatusChip` from `design/StatusChip.tsx`.

## Invariants

- `isRtl` is true only for the `"ar"` language; `ff` and `fd` choose Arabic or
  English font variables from the supplied language.
- `SourceBadge` consumes an explicit provenance state; it does not determine
  whether backend data is live.
- These components format supplied values and do not own operational data or
  issue API requests.

## Side Effects

- None. `shared.tsx` exports render helpers and React components without
  network, storage, or timer operations.

## Verification

Run from `F:\TraderAIG\TAIG Dash`:

```powershell
node .\node_modules\typescript\bin\tsc --noEmit
node .\node_modules\vite\bin\vite.js build
```
