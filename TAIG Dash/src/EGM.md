# Dashboard Source Package

## Overview

The `src` package contains the React entry point and application state shell,
plus the UI, design, localization, service, and type packages.

## Interface

- `main.tsx` mounts `App` with React `StrictMode` at `#root`.
- `App.tsx:App` selects the landing, login, onboarding, and authenticated shell
  screens; `userFromSession` maps a restored server session to the local `User`
  view.
- Child contracts: [`components`](./components/EGM.md),
  [`design`](./design/EGM.md), [`i18n`](./i18n/EGM.md),
  [`lib`](./lib/EGM.md), and [`types`](./types/EGM.md).

## Invariants

- `App` calls `restoreSession()` before showing the shell and uses
  `probeBackend()` to establish backend reachability.
- Login advances to onboarding; launch advances to the shell. These screen
  transitions do not themselves grant backend authority (`App.tsx`).
- The shell receives the current `User` and `Language` as props; operational
  pages use the service layer documented in `lib/EGM.md`.

## Side Effects

- `App` probes and restores through the API client, and starts a best-effort
  `POST /auth/logout` on logout before clearing the stored session.
- Logout also calls `signOutFirebase()` (`App.tsx`).
- `main.tsx` creates the React root and renders `App`.

## Verification

Run from `F:\TraderAIG\TAIG Dash`:

```powershell
node .\node_modules\typescript\bin\tsc --noEmit
node .\node_modules\vite\bin\vite.js build
```
