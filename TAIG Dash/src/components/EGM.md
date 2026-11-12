# Dashboard Components

## Overview

This package contains the application shell, shared dashboard-level views, and
the page and primitive UI subpackages.

## Interface

- `AppShell` selects dashboard pages and provides navigation, language
  direction, backend status, and logout callbacks.
- Other direct exports: `Dashboard`, `InvestmentIntelligence`, `LoginPage`,
  `NotificationCenter`, `OpportunityDossier`, and `ResearchLoopStrip`.
- Child contracts: [`pages`](./pages/EGM.md) and [`ui`](./ui/EGM.md).

## Invariants

- The page union and navigation catalog in `AppShell.tsx` define the shell's
  selectable destinations; the active page is local UI state.
- `Dashboard` and `NotificationCenter` derive their displayed operational
  values and alerts from `api` responses and their `source` state; they do not
  substitute fabricated live values when a live source is unavailable.
- Components receive `Language` and, where needed, `User` or view data as props.

## Side Effects

- `Dashboard`, `NotificationCenter`, and `ResearchLoopStrip` issue reads through
  `useData` and `api` (`Dashboard.tsx`, `NotificationCenter.tsx`,
  `ResearchLoopStrip.tsx`).
- `LoginPage` performs authentication and session exchange through
  `lib/firebase.ts` and `lib/api.ts`.
- User-triggered dashboard operations are delegated to API methods; the
  component package does not directly write backend storage.

## Verification

Run from `F:\TraderAIG\TAIG Dash`:

```powershell
node .\node_modules\typescript\bin\tsc --noEmit
node .\node_modules\vite\bin\vite.js build
```
