# Dashboard Pages

## Overview

This package contains the page-level React views composed by the dashboard shell. Each file default-exports one page component that renders a single operational surface, reads its data through the shared `useData` hook and `api` facade, and delegates every mutation to an API method. Pages never own canonical backend state; they re-read it after a successful write.

## Interface

All 26 pages below are default exports in their same-named `.tsx` file and accept `lang: Language` unless stated otherwise.

### Accounts and commerce
- `AccountsPage.tsx:AccountsPage` — account registry, vault credential status, onboarding discover/scan/approve, and credential/delete actions.
- `SubscriberPage.tsx:SubscriberPage` — subscriber dashboard; also receives `user: User`.
- `OffersPage.tsx:OffersPage` — operator offer catalogue, redemptions, referral links, and attribution reviews.
- `EconomyPage.tsx:EconomyPage` — payment status/providers, wallet, products, PnL attribution, and strategy NFTs; also receives `user: User`.
- `OnboardingPage.tsx:OnboardingPage` — local multi-step onboarding UI; receives `user`, `onLaunch`, and `onBack`.
- `ServicesCenterPage.tsx:ServicesCenterPage` — read-only identity/session, plan, billing activity, trading accounts, and service entitlements.

### Research and strategy
- `ResearchPage.tsx:ResearchPage` — theses and evidence board with scenarios.
- `IntelligencePage.tsx:IntelligencePage` — research sources, partners, queue, packages, evidence, and trust views.
- `ResearchFactoryExplorer.tsx:ResearchFactoryExplorer` — research factory stages, growth, and knowledge views.
- `StrategyLabPage.tsx:StrategyLabPage` — strategy contracts, validation, observations, AI registry, promotion, and quarantine.
- `StrategyBuilderPage.tsx:StrategyBuilderPage` — natural-language strategy intake and the intake board.
- `PaperWorkflowPage.tsx:PaperWorkflowPage` — paper engine controls, opportunity queue, and required-evidence workflow.
- `LearningPage.tsx:LearningPage` — experience records, learning split, recommendations, and monitoring drift/quality/review.
- `OKXEquityResearchPanel.tsx:OKXEquityResearchPanel` — read-only OKX X-stock instrument catalogue and confirmed daily candles; embedded by the strategy pages.

### Governance, risk, and operations
- `GovernancePage.tsx:GovernancePage` — change requests, audit, research gates, promotions, and approve/deny actions.
- `RiskCenterPage.tsx:RiskCenterPage` — vetoes, risk limits/state, portfolio, challenge status, allocation, and correlation.
- `ExecutionCenterPage.tsx:ExecutionCenterPage` — execution truth, reconciliation, venue score, partner network, attestations, and policy.
- `LiveOpsPage.tsx:LiveOpsPage` — operations event feed and copy-follower state.
- `SystemHealthPage.tsx:SystemHealthPage` — system components, reconciliation, and launch readiness.
- `ReaPage.tsx:ReaPage` — reverse-engineering capabilities, jobs, evidence, health, and investigation submission.

### Developer, architecture, and presentation
- `DeveloperHubPage.tsx:DeveloperHubPage` — mounted routes, system health, verification, developer policy, and developer-token ledger.
- `ArchitectureExplorer.tsx:ArchitectureExplorer` — interpreted architecture planes from the local `lib/architecture` catalogue; no API calls.
- `AIWorkforceExplorer.tsx:AIWorkforceExplorer` — research intelligence, missions, workforce seats, and proposals.
- `RoadmapExplorer.tsx:RoadmapExplorer` — roadmap phases and counts from the API.
- `ChartPage.tsx:ChartPage` — lightweight-charts price view with API-fed timeframes, strategies, context, and structural events.
- `LandingPage.tsx:LandingPage` — public product surface; receives `onOpenApp`, `onRequestAccess`, and `onLangToggle`; no API calls.

### Data access by page

`—` means the page makes no call of that kind.

| Page | Reads | Writes |
|---|---|---|
| `AccountsPage` | `getAccounts`, `getAccountCredentialStatus`, `onboardingPolicy`, `onboardingDiscover`, `onboardingScan` | `onboardingApprove`, `setAccountCredentials`, `deleteAccount` |
| `AIWorkforceExplorer` | `getResearchIntelligence`, `getResearchMissions`, `getResearchMissionsSummary`, `getWorkforceSeats`, `getWorkforceProposals` | — |
| `ArchitectureExplorer` | local `lib/architecture` | — |
| `ChartPage` | `getChartTimeframes`, `getChartStrategies`, `getChartContext`, `getChartEvents` | — |
| `DeveloperHubPage` | `getSystemRoutes`, `getHealth`, `getSystemHealth`, `getVerification`, `getDeveloperPolicy`, `getDeveloperTokens` | — |
| `EconomyPage` | `getPaymentsStatus`, `getPaymentProviders`, `getWallet`, `getProducts`, `getPnlAttribution`, `getStrategyNfts`, `getStrategyNft`, `getResearchRewardPolicy` | — |
| `ExecutionCenterPage` | `getExecutionTruth`, `getReconciliation`, `getVenueScore`, `getPartnerNetwork`, `getPartnerAttestations`, `getPartnerPolicy` | — |
| `GovernancePage` | `getChangeRequests`, `getAudit`, `getResearchGates`, `getResearchPromotions` | `approveChangeRequest`, `denyChangeRequest` |
| `IntelligencePage` | `getResearchSources`, `getResearchPartners`, `getResearchPartnersSummary`, `getResearchQueue`, `getResearchQueueSummary`, `getResearchPackages`, `getEvidence`, `getResearchTrust`, `getResearchIntelligence`, `getResearchMissions`, `getResearchMissionsSummary` | — |
| `LandingPage` | — | — |
| `LearningPage` | `getExperiences`, `getLearningSplit`, `getMonitoringDrift`, `getRecommendations`, `getMonitoringQuality`, `getMonitoringReview` | `buildLearningDraft`, `validateLearningDraft` |
| `LiveOpsPage` | `getOpsEvents`, `getCopyFollower` | — |
| `OffersPage` | `getOffers`, `getAvailableOffers`, `getMyRedemptions`, `getOfferAttributionReviews`, `getOfferReferralLink`, `getMyOfferAttributions` | `createOffer`, `setOfferStatus`, `redeemOffer`, `requestOfferVerification`, `reviewOfferAttribution` |
| `OKXEquityResearchPanel` | `getOkxEquityInstruments`, `getOkxEquityCandles` | — |
| `OnboardingPage` | — | — |
| `PaperWorkflowPage` | `getPaperEngine`, `getPaperRequests`, `getExperiences`, `getOpportunity` | `startPaperEngine`, `stopPaperEngine`, `approveOpportunity`, `rejectOpportunity` |
| `ReaPage` | `getReaHealth`, `getReaCapabilities`, `getReaSummary`, `getReaJobs`, `getReaJobEvidence` | `investigateRea` |
| `ResearchFactoryExplorer` | `getResearchFactory`, `getResearchGrowth`, `getResearchKnowledge` | — |
| `ResearchPage` | `getTheses`, `getEvidence` | — |
| `RiskCenterPage` | `getVetoes`, `getRiskState`, `getRiskLimits`, `getPortfolioState`, `getChallengeStatus`, `getAllocationBoard`, `getAllocationProposal`, `getCorrelation` | — |
| `RoadmapExplorer` | `getRoadmap` | — |
| `ServicesCenterPage` | `getAuthSession`, `getSubscriberPlan`, `getAccounts`, `getProducts`, `getWallet` | — |
| `StrategyBuilderPage` | `getIntakeBoard` | `proposeIntake` |
| `StrategyLabPage` | `getStrategies`, `getValidation`, `getObservations`, `getAudit`, `getDrawdownPolicy`, `getDspyGovernance`, `getDspyModels`, `getDspyRegistry`, `getDspyStatus` | `revalidatePolicy`, `promote`, `quarantine` |
| `SubscriberPage` | `getStrategies`, `getPaperRequests`, `getValidation`, `getAudit`, `getSubscriberPlan` | — |
| `SystemHealthPage` | `getSystemHealth`, `getReconciliation`, `getLaunchReadiness` | — |

## Invariants

- **One page per file, one default export.** Every component named above is the file's default export and receives `Language`; only the pages listed above take additional `User` or callback props.
- **Server state is never duplicated.** Mutating pages keep a local `version` counter and re-read through `useData` after success instead of patching a cached copy (`AccountsPage.tsx:AccountsPage`, `OffersPage.tsx:OffersPage`, `GovernancePage.tsx:GovernancePage`, `PaperWorkflowPage.tsx:PaperWorkflowPage`, `ReaPage.tsx:ReaPage`, `StrategyLabPage.tsx:StrategyLabPage`).
- **Unavailable data is shown as unavailable.** Pages branch on `source === "live"` and render `UnreachableState`, `ErrorState`, or `EmptyState` otherwise; they do not substitute fabricated live values (`PaperWorkflowPage.tsx:PaperWorkflowPage`, `ServicesCenterPage.tsx:ServicesCenterPage`, `OKXEquityResearchPanel.tsx:OKXEquityResearchPanel`).
- **Mutations go through the API.** UI actions call `api` methods and treat the response as the result; pages do not write backend state directly (`AccountsPage.tsx:AccountsPage`, `GovernancePage.tsx:GovernancePage`, `OffersPage.tsx:OffersPage`, `PaperWorkflowPage.tsx:PaperWorkflowPage`, `StrategyBuilderPage.tsx:StrategyBuilderPage`, `StrategyLabPage.tsx:StrategyLabPage`, `ReaPage.tsx:ReaPage`).
- **Learning-generated strategy drafts require explicit confirmation.** `LearningPage` registers a draft at `RESEARCH` through `/strategy-factory/build`, then separately validates it through `/strategy-factory/{strategy_id}/validate`; validation may advance it to `CANDIDATE`, but never places an order. The validation window starts at `source_start_pos + source_count`, so it does not overlap the source window. MT5 offsets point backward from the present, so this is a distinct older historical segment, not a forward holdout.
- **Identity is reported, not inferred.** `ServicesCenterPage` renders an authenticated identity only from `getAuthSession`; an unauthenticated response produces an explicit empty state and no substitute user (`ServicesCenterPage.tsx:ServicesCenterPage`).
- **`ServicesCenterPage` is read-only.** It displays session, plan, billing, accounts, and entitlements and performs no activation, renewal, cancellation, or deletion (`ServicesCenterPage.tsx:ServicesCenterPage`).
- **The OKX panel is a research preview.** It reads public instruments and confirmed `D1` candles, slices the latest 12 closed bars, and explicitly states that the data is not connected to the Strategy Lab validation runner, the live `MarketPlane`, or order execution (`OKXEquityResearchPanel.tsx:OKXEquityResearchPanel`).
- **The architecture explorer is descriptive, not live.** It renders the static `lib/architecture` catalogue and must not be read as runtime health or deployed topology (`ArchitectureExplorer.tsx:ArchitectureExplorer`).
- **Chart lifecycle is bounded.** `ChartPage` attaches a chart to a DOM ref and polls context on an interval plus `visibilitychange`, clearing both on unmount (`ChartPage.tsx:ChartPage`).

## Side Effects

- **HTTP reads** through `useData`/`api`, for example `getAccounts`, `getChangeRequests`, `getExecutionTruth`, `getResearchSources`, `getPaymentsStatus`, `getSystemHealth`, `getReaJobs`, and `getOkxEquityInstruments`.
- **HTTP writes**: `onboardingApprove`, `setAccountCredentials`, `deleteAccount`, `approveChangeRequest`, `denyChangeRequest`, `createOffer`, `setOfferStatus`, `redeemOffer`, `requestOfferVerification`, `reviewOfferAttribution`, `startPaperEngine`, `stopPaperEngine`, `approveOpportunity`, `rejectOpportunity`, `proposeIntake`, `promote`, `quarantine`, `revalidatePolicy`, `buildLearningDraft`, `validateLearningDraft`, and `investigateRea`.
- **Browser APIs**: `OffersPage` writes referral links to the clipboard; `ChartPage` registers a window interval and a `document` visibility listener; pages otherwise keep only local `useState` UI state.
- **Refetch triggers**: `OKXEquityResearchPanel` bumps its catalogue/window versions on refresh and instrument selection, causing new API reads.
- **No direct durable storage**: pages do not use `localStorage`, `sessionStorage`, or direct `fetch`; all persistence is server-side behind `lib/api.ts`.

## Verification

Run from `F:\TraderAIG\TAIG Dash`:

```powershell
node .\node_modules\typescript\bin\tsc --noEmit
node .\node_modules\vite\bin\vite.js build
```

For the page honesty tests, run from the repository root:

```powershell
python -m pytest -q tests/test_operations/test_dashboard_honesty.py
```
