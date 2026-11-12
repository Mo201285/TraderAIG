# Dashboard Domain Types

## Overview

`index.ts` defines the TypeScript contracts shared by dashboard components,
service adapters, and pages. The exported types describe UI identity and
operational views; they are compile-time shapes, not a runtime data store.

## Interface

- Identity and UI: `Language`, `UserMode`, `User`, and `AuthState`.
- Strategy and research: `PromotionStage`, `TrustLevel`, `StrategyContract`,
  `ObservationRecord`, `ValidationReport`, `MarketRegime`, and `RegimeKey`.
- Execution and learning: `PaperRequest`, `PaperEngineStatus`,
  `LearningStatsView`, `ExecutionTruthView`, and `LearningExperience`.
- Additional exported interfaces cover account onboarding, governance, risk,
  portfolio, payments, offers, and REA views; their definitions live in
  `index.ts`.

## Invariants

- `Language` is `"en" | "ar"`; `UserMode` is `"observe" | "learn" | "paper"`.
- `PromotionStage` has the declared research-to-production stages, including
  `quarantined`; `TrustLevel` is a separate, uppercase trust vocabulary.
- These definitions are compile-time contracts only. Runtime responses must
  still be obtained and validated through the service layer.

## Side Effects

- None. `index.ts` exports TypeScript types and interfaces without runtime
  requests or mutations.

## Verification

Run from `F:\TraderAIG\TAIG Dash`:

```powershell
node .\node_modules\typescript\bin\tsc --noEmit
node .\node_modules\vite\bin\vite.js build
```
