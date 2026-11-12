# Dashboard Design System

## Overview

This package centralizes status language, visual tokens, status chips, and
loading, empty, error, and unreachable-state components.

## Interface

- `tokens.ts`: `statusLanguage`, `StatusLanguage`, `Tone`, `toneColors`,
  `statusTone`, `statusLabel`, and `tokens`.
- `StatusChip.tsx`: `StatusChip`.
- `states.tsx`: `EmptyState`, `LoadingState`, `ErrorState`, and
  `UnreachableState`.
- `index.ts` re-exports the token, chip, and state APIs.

## Invariants

- `statusLanguage` contains the ordered 15 labels from `LIVE` through `ERROR`;
  `StatusChip` uses `muted` tone when `statusTone` has no matching key.
- `statusLabel` selects the English or Arabic label map and falls back to the
  original status string when no label exists.
- `UnreachableState` is an error presentation; `EmptyState` is a distinct
  presentation for an empty result.

## Side Effects

- None. The design system computes presentation values and renders components;
  it does not fetch or persist data.

## Verification

Run from `F:\TraderAIG\TAIG Dash`:

```powershell
node .\node_modules\typescript\bin\tsc --noEmit
node .\node_modules\vite\bin\vite.js build
```
