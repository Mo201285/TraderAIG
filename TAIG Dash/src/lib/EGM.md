# Dashboard Service and Data Layer

## Overview

This package contains the HTTP client, session handling, Cognito
Authentication adapter, API-to-view adapters, data hooks, development mock
fixtures, and static dashboard registries.

## Interface

- `api.ts`: `api`, `health`, `probeBackend`, `setBaseUrl`, `setSession`,
  `getSession`, `restoreSession`, and the `postJson`, `putJson`, and
  `deleteJson` helpers.
- `adapters.ts`: `strategyScore` and `adaptStrategy`, `adaptValidation`,
  `adaptObservation`, `adaptVeto`, `adaptRiskState`, `adaptRiskLimits`,
  `adaptPortfolioState`, `adaptChallengeStatus`, `adaptExecutionTruth`,
  `adaptExperience`, `adaptRegime`, `adaptThesis`, `adaptAudit`,
  `adaptChangeRequest`, `adaptOpsEvent`, and `adaptCopyFollower`.
- `useData.ts`: `AsyncData`, `BackendStatus`, `useData`, and
  `useBackendStatus`; it also re-exports `api`.
- `cognito.ts`: Cognito configuration/readiness exports and sign-in,
  registration, confirmation-code verification, reset, token, sign-out, and
  error-message functions.
- Static data modules: `mocks.ts` exports typed mock records;
  `architecture.ts`, `researchFactory.ts`, and `workforce.ts` export the
  architecture, research-factory, and AI-workforce registries.

## Invariants

- `api.ts:authorizedFetch` attaches the current bearer session and drops it on
  HTTP 401. `restoreSession` validates a saved session through
  `/auth/session`; an unavailable API returns no restored session.
- `sendJson` does not send a write when `health.live` is false and returns a
  failed envelope instead. HTTP writes are sent only through the API helper
  layer.
- API envelopes carry `source` (`"live"` or `"mock"`); callers must retain this
  provenance and not present fallback records as live data.
- `adapters.ts` is the translation boundary from raw API records to typed
  dashboard views. `mocks.ts` is the explicit location of development mock
  records.

## Side Effects

- `api.ts` uses `fetch` for backend requests and browser `localStorage` for the
  session key `traderaig.session.v1`.
- `cognito.ts` calls Amazon Cognito APIs (Amplify v6).
- `useBackendStatus` polls the system-health read on an interval and clears it
  on unmount.
- The exported mock and registry modules have no network or persistence
  side-effects.

## Verification

Run from `F:\TraderAIG\TAIG Dash`:

```powershell
node .\node_modules\typescript\bin\tsc --noEmit
node .\node_modules\vite\bin\vite.js build
```
