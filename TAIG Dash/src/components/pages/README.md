# Components / Pages

## Overview

Route-level dashboard screens for the TAIG Dash application. Each file exports one
default React component that receives a `Language` (`"en" | "ar"`) and, where
navigation is involved, caller-supplied callbacks or the current `User`. Pages are
presentational shells: they read server state through `useData` from `../../lib/useData`,
render `Card`/`PageHeader`/`Tab` primitives from `../ui/shared`, and delegate
empty/loading/error rendering to `../../design`. All copy is bilingual and no page
invents live figures when a read is not `live`.

## Interface

- `AccountsPage.tsx:AccountsPage` — venue account onboarding, verification scanning and account list.
- `AIWorkforceExplorer.tsx:AIWorkforceExplorer` — AI workforce departments and agent roster.
- `ArchitectureExplorer.tsx:ArchitectureExplorer` — architecture map explorer backed by architecture data.
- `ChartPage.tsx:ChartPage` — instrument charting, regimes, strategy overlays and market flow.
- `DeveloperHubPage.tsx:DeveloperHubPage` — API contracts, gate status and developer token management.
- `EconomyPage.tsx:EconomyPage` — economy/billing surfaces and utility/verb tables.
- `ExecutionCenterPage.tsx:ExecutionCenterPage` — execution tabs: overview, orders, positions, learning, venues, partners, reconciliation.
- `GovernancePage.tsx:GovernancePage` — governance queue, gates and decision records.
- `IntelligencePage.tsx:IntelligencePage` — partners, evidence queue, packages, missions and router views.
- `LandingPage.tsx:LandingPage` — public marketing entry with `onOpenApp`, `onRequestAccess` and `onLangToggle`.
- `LearningPage.tsx:LearningPage` — experience ledger, lessons and learning signals.
- `LiveOpsPage.tsx:LiveOpsPage` — live operations event feed and payload rendering.
- `OffersPage.tsx:OffersPage` — offer/grant administration with `GRANT_KINDS` and `STATUSES`.
- `OnboardingPage.tsx:OnboardingPage` — guided setup, invoking `onLaunch` and `onBack`.
- `PaperWorkflowPage.tsx:PaperWorkflowPage` — paper request queue, dispatch, results, lessons and engine control.
- `ReaPage.tsx:ReaPage` — read-heavy reverse-engineering job ledger with one investigation mutation.
- `ResearchFactoryExplorer.tsx:ResearchFactoryExplorer` — research pipeline, evidence-backed growth and knowledge library.
- `ResearchPage.tsx:ResearchPage` — evidence board, thesis builder, notes and AI explain tabs.
- `RiskCenterPage.tsx:RiskCenterPage` — risk status band, constraints, allocation, vetoes and explainer.
- `RoadmapExplorer.tsx:RoadmapExplorer` — live `PROJECT_MAP.md` phases, open work and decision log.
- `StrategyBuilderPage.tsx:StrategyBuilderPage` — plain-language strategy intake and `EntryCard` journal.
- `StrategyLabPage.tsx:StrategyLabPage` — contracts, observations, promotion queue, audit trail and DSPy programs.
- `SubscriberPage.tsx:SubscriberPage` — subscriber plan entitlements, saved strategies and performance.
- `SystemHealthPage.tsx:SystemHealthPage` — component health, `LaunchGate` and `ReconciliationPanel`.

Notable internal symbols cited by the interface above:
`AccountsPage.tsx:StepBar`, `AccountsPage.tsx:ScanReport`, `AccountsPage.tsx:Field`,
`ChartPage.tsx:ChartCanvas`, `ChartPage.tsx:MarketFlow`,
`IntelligencePage.tsx:MissionCard`, `IntelligencePage.tsx:RouterCard`,
`IntelligencePage.tsx:PartnerRow`, `IntelligencePage.tsx:QueueRow`,
`DeveloperHubPage.tsx:Contract`, `DeveloperHubPage.tsx:DeveloperTokensCard`,
`PaperWorkflowPage.tsx:LessonsTab`, `StrategyBuilderPage.tsx:EntryCard`,
`StrategyLabPage.tsx:famName`, `StrategyLabPage.tsx:stageMeta`,
`SystemHealthPage.tsx:LaunchGate`, `SystemHealthPage.tsx:ReconciliationPanel`.

## Invariants

- Every page accepts `lang: Language`; `LandingPage.tsx:LandingPage`,
  `OnboardingPage.tsx:OnboardingPage` and `SubscriberPage.tsx:SubscriberPage`
  additionally require caller props (navigation callbacks or `user`).
- Reads are performed with `useData` and expose a `source` of `"live" | "mock" | "loading"`;
  non-live results are surfaced through `UnreachableState`/`ErrorState`, never replaced
  with fabricated numbers (`PaperWorkflowPage.tsx:PaperWorkflowPage`,
  `RiskCenterPage.tsx:RiskCenterPage`).
- Bilingual strings live in local `UI` maps keyed by `en`/`ar`, and layout direction is
  derived through `isRtl` (`PaperWorkflowPage.tsx:UI`, `ResearchPage.tsx:UI`).
- Chart data polling is bounded by `CHART_POLL_MS` and time formatting is centralised in
  `ChartPage.tsx:chartTime` (`ChartPage.tsx:CHART_POLL_MS`).
- The REA ledger is paged with a fixed `PAGE_SIZE` and reports backend totals rather than
  treating one page as history (`ReaPage.tsx:PAGE_SIZE`).
- Strategy promotion state is expressed through `STAGE_META`/`GATES`, not ad hoc colours
  (`StrategyLabPage.tsx:STAGE_META`, `StrategyLabPage.tsx:GATES`).
- Risk gate formatting is centralised in `RiskCenterPage.tsx:fmtGateValue` and
  `RiskCenterPage.tsx:fmtCheckDetail`, keeping units consistent across tabs.
- System health categories are fixed by `SystemHealthPage.tsx:STATUS_LABEL`; unknown
  statuses fall back to the raw key.

## Side Effects

- `PaperWorkflowPage.tsx:actEngine` calls `api.startPaperEngine`/`api.stopPaperEngine`;
  `PaperWorkflowPage.tsx:actTicket` calls `api.approveOpportunity`/`api.rejectOpportunity`,
  then bumps `version` to refetch all reads.
- `PaperWorkflowPage.tsx:openRow` fetches an `OpportunityDossier` by opportunity id on expand.
- `StrategyLabPage.tsx:doPromote`, `StrategyLabPage.tsx:doQuarantine` and
  `StrategyLabPage.tsx:doRevalidate` mutate strategy state, then increment `refresh`.
- `StrategyBuilderPage.tsx:submit` posts to `api.proposeIntake` and appends the accepted
  entry to the local result view.
- `ReaPage.tsx:submit` calls `api.investigateRea`; `ReaPage.tsx:openEvidence` lazily reads
  linked evidence and never fabricates a missing item.
- `ResearchFactoryExplorer.tsx:ResearchFactoryExplorer` re-reads factory/growth/knowledge
  data when its refresh button bumps `version`.
- `RiskCenterPage.tsx:RiskCenterPage` refreshes allocation and veto reads via `setVersion`;
  it performs no trading action.
- `SystemHealthPage.tsx:SystemHealthPage` is read-only; `LaunchGate` and
  `ReconciliationPanel` only re-read readiness and reconciliation state.

## Verification

From the `TAIG Dash` directory:

```powershell
node .\node_modules\typescript\bin\tsc --noEmit
```
