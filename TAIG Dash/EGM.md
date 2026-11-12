# TAIG Dash Blueprint

## Overview

This directory is the React/TypeScript dashboard package: `index.html` provides
the browser shell, `src/main.tsx` mounts the app, and Vite configures the
development/build pipeline. `src/App.tsx` owns the landing, login, onboarding,
and authenticated-shell screen transitions. Operational data and actions are
delegated to the API service layer rather than being authoritative in the UI.

## Interface

- `vite.config.ts:defineConfig` configures React, Tailwind, the Figma Make
  plugins, the `@` alias, and the development/preview ports.
- The application entry and feature contracts are indexed in
  [`src/EGM.md`](./src/EGM.md).

## Invariants

- Session restoration is confirmed through `restoreSession()` before `App`
  enters the shell; a locally stored token alone does not establish a session
  (`src/App.tsx`, `src/lib/api.ts`).
- Mutating API requests fail without being sent when the API facade is in
  non-live mode; a failed write is not reported as successful
  (`src/lib/api.ts:sendJson`).
- The frontend presents API state and does not become an independent
  authoritative source for operational state (`src/lib/api.ts`, `src/App.tsx`).

## Side Effects

- `src/lib/api.ts` performs HTTP requests and persists the server-issued session
  in browser `localStorage`.
- `src/lib/firebase.ts` invokes Firebase Authentication operations.
- `vite.config.ts:figmaSiteConfiguration` transforms the HTML shell and can
  serve or emit `robots.txt` when the configured site disables indexing.

## Subdirectories & System Boundaries

- [`src/`](./src/EGM.md) — application entry, dashboard composition, shared
  component packages, API/service modules, translations, and domain types.

## Verification

Run from `F:\TraderAIG\TAIG Dash`:

```powershell
node .\node_modules\typescript\bin\tsc --noEmit
node .\node_modules\vite\bin\vite.js build
```
