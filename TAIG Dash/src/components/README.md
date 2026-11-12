# `src/components` — Application Shell and Shared Panels

## Overview

Top-level React components that frame the TraderAIG paper-trading dashboard. `AppShell` owns navigation and chrome, `LoginPage` is the unauthenticated front door, `Dashboard` is the command-center landing view, and the remaining files are reusable panels rendered inside pages. Page-level screens and design primitives live in child directories documented at the end.

## Interface

- `AppShell.tsx:AppShell` — default export; accepts `user: User`, `lang: Language`, `onLangToggle`, and `onLogout`.
- `AppShell.tsx:Page` — string union of the nineteen routable screens switched in `AppShell`.
- `AppShell.tsx:NAV_EN` / `AppShell.tsx:NAV_AR` — ordered English and Arabic sidebar label lists paired by index with `AppShell.tsx` icon components.
- `AppShell.tsx:PLAN_COLORS` — maps plan ids (`institutional`, `pro`, `free`) to badge colors.
- `Dashboard.tsx:Dashboard` — default export; accepts `lang` and `user`, renders market regime, paper execution, promotion queue, theses, risk, monitoring, and research summaries.
- `Dashboard.tsx:Card`, `Dashboard.tsx:CardLabel`, `Dashboard.tsx:StateChip`, `Dashboard.tsx:ScoreBar` — local presentational helpers used only by the dashboard.
- `Dashboard.tsx:STATE_COLORS`, `Dashboard.tsx:VOL_COLORS`, `Dashboard.tsx:HEALTH_COLORS` — status-to-color lookup tables consumed by chips and gauges.
- `InvestmentIntelligence.tsx:InvestmentIntelligence` — default export; renders six `Tile` sections sourced from `api` reads; accepts only `lang`.
- `InvestmentIntelligence.tsx:Tile` — generic async panel that dispatches between `LoadingState`, `ErrorState`, `EmptyState`, and a render callback.
- `InvestmentIntelligence.tsx:opportunityEvidence` — derives a one-line veto/screen summary from `OpportunityRow` fields.
- `InvestmentIntelligence.tsx:STAGES` / `InvestmentIntelligence.tsx:STAGE_LABELS` — canonical strategy-stage ordering and bilingual labels.
- `NotificationCenter.tsx:NotificationCenter` — default export; bell popover accepting `lang` and `onNavigate(page: string)`.
- `NotificationCenter.tsx:Alert` — internal shape `{ id, page, severity, title, detail }` used for the merged alert feed.
- `NotificationCenter.tsx:UI`, `NotificationCenter.tsx:SEV_COLOR`, `NotificationCenter.tsx:SEV_ORDER` — bilingual copy, severity colors, and sort precedence.
- `LoginPage.tsx:LoginPage` — default export; accepts `onLogin(user)`, `lang`, `onLangToggle`; hosts Firebase and deployment-password flows.
- `LoginPage.tsx:DeploymentIdentity`, `LoginPage.tsx:FirebasePolicy`, `LoginPage.tsx:AuthResponse` — interfaces describing the health, policy, and auth response payloads read from the API.
- `LoginPage.tsx:UNREACHABLE` — sentinel identity used when `/system/health` cannot be read.
- `LoginPage.tsx:finishLogin`, `LoginPage.tsx:exchangeIdToken`, `LoginPage.tsx:handleFirebaseSubmit`, `LoginPage.tsx:handleGoogle`, `LoginPage.tsx:handleContinueAfterVerification`, `LoginPage.tsx:handleResendVerification`, `LoginPage.tsx:handleSignIn`, `LoginPage.tsx:handlePasswordReset` — authentication handlers inside `LoginPage`.
- `OpportunityDossier.tsx:OpportunityDossier` — default export; read-only evidence panel accepting `row: OpportunityRow` and `lang`.
- `OpportunityDossier.tsx:Sect` / `OpportunityDossier.tsx:Gate` — internal section wrapper and tri-state pass/fail indicator.
- `OpportunityDossier.tsx:fmt` / `OpportunityDossier.tsx:when` — numeric and timestamp formatters that render `—` for missing values.
- `ResearchLoopStrip.tsx:ResearchLoopStrip` — default export; metric strip accepting `lang`, reading `/research/growth` and `/research/knowledge`.

## Invariants

- `AppShell.tsx:AppShell` renders exactly one page at a time from the `Page` union; every page receives `lang`, and only `Dashboard`, `SubscriberPage`, and `EconomyPage` additionally receive `user`.
- `AppShell.tsx:AppShell` shows the `PAPER` chip only when `useBackendStatus` reports `reachable`; it never claims paper mode while the backend is down.
- `NotificationCenter.tsx:NotificationCenter` builds `alerts` only from sources whose `source === "live"`; mock data never appears as an alert.
- `NotificationCenter.tsx:NotificationCenter` caps the rendered list at eight entries and the badge at `9+`.
- `Dashboard.tsx:Dashboard` computes `backendState` as `checking` / `offline` / `live` / `mock`, so a mock preview is never presented as a live backend.
- `Dashboard.tsx:runExercise` disables the action unless `theses.source === "live"`, an exercise is not already running, and no request is in flight.
- `InvestmentIntelligence.tsx:InvestmentIntelligence` reports a `SOURCE: liveCount/total` ratio and never substitutes placeholder figures for unavailable sources.
- `OpportunityDossier.tsx:OpportunityDossier` renders `—` or the localized "no evidence" copy rather than inventing values for absent fields.
- `LoginPage.tsx:LoginPage` sets the `unauthenticated` gate banner from API health and policy, not from local form state.
- `LoginPage.tsx:LoginPage` blocks submissions while `loading`, `fbBusy`, `signingIn`, or when `ident.reachable` is false.

## Side Effects

- `LoginPage.tsx` performs direct `fetch` calls to `/system/health`, `/auth/firebase/policy`, `/auth/firebase`, `/auth/login`, and `/entitlements/status` under `LoginPage.tsx:API_BASE` (derived from `VITE_API_URL`).
- `LoginPage.tsx:finishLogin` calls `setSession` from `../lib/api` and then invokes the `onLogin` callback with a server-derived `User`.
- `AppShell.tsx:AppShell` invokes `onLangToggle` and `onLogout` from header buttons and navigates via `setPage` on sidebar clicks and `NotificationCenter` callbacks.
- `Dashboard.tsx:runExercise` calls `api.runExercise(15)`, then schedules a refetch by incrementing `exVer` after 1800 ms.
- `Dashboard.tsx`, `InvestmentIntelligence.tsx`, `NotificationCenter.tsx`, and `ResearchLoopStrip.tsx` issue `useData(() => api.*())` reads; no component writes domain data except the exercise trigger.
- `ResearchLoopStrip.tsx:ResearchLoopStrip` surfaces `claimed_by_no_evidence` as a warning instead of fabricating evidence rows.

## Verification

```powershell
cd "TAIG Dash"; node .\node_modules\typescript\bin\tsc --noEmit
```

## Subdirectories & Boundaries

- `./pages/README.md` — 24 page components rendered by `AppShell.tsx:AppShell`.
- `./ui/README.md` — shared layout primitives (`Card`, `SectionLabel`, `SourceBadge`, `MetricTile`, `ff`, `isRtl`, `fd`).
- `../design/README.md` — design-system states and `StatusChip` used across these components.
