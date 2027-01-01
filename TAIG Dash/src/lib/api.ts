// Typed service layer. All data flows through here; pages never import mocks
// directly. Swap `live` on for a real FastAPI backend (operations/api.py):
//   api.setBaseUrl("http://127.0.0.1:8000"); api.live = true;
import type {
  AccountRuntimeStartView,
  AccountRuntimeStopView,
  AlertRegisterEntry,
  AlertWindowPayload,
  AlertWindowState,
  ReferralFunnel,
  ReferralJourney,
  ReferralTrackingAlerts,
  AuditEntry,
  AuthSessionView,
  AccountRow,
  AccountRegistrationResult,
  Mt5RegistrationResult,
  Mt5AccountType,
  KnownMt5Server,
  AccountLiveAuthorizationStatus,
  LiveGrantRequest,
  LiveTradingSnapshotEnvelope,
  LabSummaryPayload,
  Okx10UsdtModelView,
  MirrorResponse,
  VenueCandlesPayload,
  AccountLearningRecord,
  AccountLearningView,
  AccountDecisionDeskView,
  AccountRiskPolicyLimits,
  AccountRiskProfileView,
  AccountTradingWindows,
  AccountTradingWindowsView,
  AccountStrategyBindingsView,
  AccountChallengeView,
  AutonomousOpsStatusView,
  ChallengeProgramBinding,
  ChallengePolicyRecord,
  ChallengePolicyRegistration,
  ForTradersPublicReference,
  ForTradersAffiliateTrackingView,
  ForTradersAccountCatalog,
  ChangeRequest,
  ChangeStatus,
  ChallengeStatusView,
  ChallengeWindowView,
  OnboardingApproval,
  OnboardingDiscovery,
  OnboardingScanView,
  OnboardingTournamentTemplate,
  OnboardingServerMemory,
  ChartContextResponse,
  ChartExternalEvidenceResponse,
  ChartEventsResponse,
  ChartStrategy,
  ChartTimeframes,
  CopyFollower,
  DriftStatusView,
  DspyGovernanceView,
  DspyModelsView,
  DspyRegistryView,
  DspyStatusView,
  EntitlementsStatus,
  AllocationProposalView,
  AllocationBoardView,
  CorrelationView,
  PnlAttributionView,
  StrategyNftView,
  ResearchRewardPolicyView,
  PartnerAttestationView,
  PartnerPolicyView,
  PartnerNetworkView,
  DeveloperPolicyView,
  DeveloperTokensView,
  EvidenceRow,
  ExecutionTruthView,
  ReconciliationView,
  VenueScorecardView,
  WorkforceSeatsView,
  WorkforceProposalsView,
  ExerciseStatus,
  GrowthView,
  HealthView,
  IntakeEntry,
  IntelligenceRouterView,
  OkxEquityInstrument,
  OkxEquityDailyCapture,
  OkxEquityMarketWindow,
  OkxEquityResearchPreview,
  KnowledgeView,
  LearningExperience,
  LearningGenerationProposal,
  LearningSplitView,
  LearningStatsView,
  LaunchReadinessView,
  MarketRegime,
  MissionsSummaryView,
  ObservationRecord,
  OpsEvent,
  OpportunityRow,
  PaperEngineStatus,
  PaperRequest,
  PaymentProvidersView,
  PaymentsStatusView,
  PortfolioStateView,
  ProductsView,
  QualityStatusView,
  Recommendation,
  RegimeSnapshot,
  ResearchFactoryView,
  ResearchGateRow,
  EvidencePartnerRow,
  ResearchMissionRow,
  ResearchMissionsListView,
  ResearchMissionRunStatus,
  ResearchMissionRunView,
  ResearchMarketAnalysis,
  ResearchMarketCandidateInput,
  ResearchPackageRow,
  ResearchPartnersSummary,
  ResearchPromotionsView,
  ResearchQueueItem,
  ResearchQueueSummary,
  ResearchSourceRow,
  ResearchSummaryView,
  ReviewQueueView,
  RiskPolicy,
  RiskLimitsView,
  RiskStateView,
  RiskVeto,
  StrategyContract,
  SubscriberPlan,
  SystemHealthReport,
  SystemRoutesView,
  RoadmapView,
  TenancyReport,
  Thesis,
  TrustSummary,
  ValidationReport,
  VerificationView,
  WalletView,
  CredentialStatus,
  OfferRow,
  OfferAttributionReviewsView,
  AvailableOffersView,
  RedemptionsView,
  RedeemResult,
  ReaAutoStatusView,
  ReaHealthView,
  ReaCapabilitiesView,
  ReaJobsView,
  ReaSummaryView,
  ReaInvestigateResult,
  ReaJobReadResult,
  ReaQueueAdmissionResult,
  ReaObservationReviewResult,
  ReaJobEvidenceView,
} from "../types";
import {
  mockAudit,
  mockAccounts,
  mockOffers,
  mockAvailableOffers,
  mockRedemptions,
  mockReaHealth,
  mockReaCapabilities,
  mockReaJobs,
  mockReaSummary,
  mockChangeRequests,
  mockCopyFollower,
  mockExperiences,
  mockObservations,
  mockOpsEvents,
  mockPaperRequests,
  mockRecommendations,
  mockRegimes,
  mockRiskPolicy,
  mockRiskVetoes,
  mockStrategies,
  mockSubscriber,
  mockSystemHealth,
  mockTheses,
  mockValidation,
} from "./mocks";
import {
  adaptAudit,
  adaptChangeRequest,
  adaptCopyFollower,
  adaptExecutionTruth,
  adaptExperience,
  adaptObservation,
  adaptOpsEvent,
  adaptChallengeStatus,
  adaptPortfolioState,
  adaptRegime,
  adaptRiskLimits,
  adaptRiskState,
  adaptStrategy,
  adaptThesis,
  adaptValidation,
  adaptVeto,
} from "./adapters";

interface Envelope<T> {
  ok: boolean;
  data: T;
  source: "live" | "mock";
  error?: string;
}

export type DrawdownModeKind = "governed" | "lab_veto" | "gov_approve";

export interface DrawdownPolicyState {
  mode: DrawdownModeKind;
  lab_cap_r: number;
  gov_cap_r: number;
  gov_override: boolean;
}

// -- §3.3 device read proxy (§3.3 of the Phase 3 plan) -----------------------
// Read-only shapes returned by the cloud backend's device read proxy
// (GET /device/accounts/:id/round-trips|orders|positions|truth|health).
// Field names match the live probe exactly; numeric fields are `number | null`
// where the probe can return null. `stop_price` is null today — never invented.
export interface DeviceRoundTripTotals {
  round_trips: number;
  total_realized_db: number | null;
  total_realized_true: number | null;
  swap_total: number | null;
  fees_total: number | null;
}

export interface DeviceRoundTrip {
  trip_number: number;
  round_trip_id: string;
  symbol: string;
  side: string;
  strategy_id: string | null;
  executor?: string;
  management?: string;
  quantity: number | null;
  entry_price: number | null;
  exit_price: number | null;
  gross_pnl: number | null;
  fees: number | null;
  swap: number | null;
  net_db: number | null;
  net_true: number | null;
  net_mismatch: boolean;
  deals_matched: number | null;
  exit_deal_id: number | null;
  exit_deal_ref: string | null;
  opened_at: string | null;
  closed_at: string | null;
  duration_seconds: number | null;
  outcome: string;
  status: string;
}

export interface DeviceRoundTrips {
  ok: boolean;
  source: string;
  account_id: string;
  account_login: string;
  venue: string;
  as_of: string;
  round_trips: DeviceRoundTrip[];
  totals: DeviceRoundTripTotals;
  abstentions: number;
  abstentions_note?: string;
  note?: string;
}

export interface DeviceOrder {
  order_id: string;
  symbol: string;
  side: string;
  order_type: string;
  status: string;
  requested_qty: number | null;
  filled_qty: number | null;
  limit_price: number | null;
  stop_price: number | null;
  avg_fill_price: number | null;
  fee_amount: number | null;
  strategy_id: string | null;
  candidate_id: string | null;
  risk_decision_id: string | null;
  venue_order_ref: string | null;
  submitted_at: string | null;
  filled_at: string | null;
  created_at: string | null;
}

export interface DeviceOrders {
  ok: boolean;
  source: string;
  account_id: string;
  account_login: string;
  venue: string;
  as_of: string;
  orders: DeviceOrder[];
  count: number;
  note?: string;
}

export interface DevicePosition {
  position_id: string;
  symbol: string;
  side: string;
  volume: number | null;
  entry_price: number | null;
  current_price: number | null;
  sl: number | null;
  tp: number | null;
  status: string;
  strategy_id: string | null;
  unrealized_pnl: number | null;
  realized_pnl: number | null;
  swap: number | null;
  opened_at: string | null;
}

export interface DevicePositions {
  ok: boolean;
  source: string;
  account_id: string;
  account_login: string;
  venue: string;
  as_of: string;
  positions: DevicePosition[];
  open_count: number;
  note?: string;
}

export interface DeviceTruthLink {
  count: number;
  source: string;
  as_of: string;
  by_status?: Record<string, number>;
  filled_qty?: number | null;
  open?: number | null;
  unit?: string;
  total_realized_db?: number | null;
  total_realized_true?: number | null;
}

export interface DeviceTruth {
  ok: boolean;
  source: string;
  account_id: string;
  account_login: string;
  venue: string;
  as_of: string;
  links: {
    intention: DeviceTruthLink;
    order: DeviceTruthLink;
    fill: DeviceTruthLink;
    position: DeviceTruthLink;
    close: DeviceTruthLink;
    real_pnl: DeviceTruthLink;
  };
  totals: DeviceRoundTripTotals;
  note?: string;
}

export interface DeviceHealthSection {
  running?: boolean | null;
  cycles?: number | null;
  would_start?: boolean | null;
  attempted?: number | null;
  last_ok?: boolean | null;
  connected?: boolean | null;
  account_matches?: boolean | null;
  trade_allowed?: boolean | null;
  source: string;
  as_of: string;
  error?: string | null;
}

export interface DeviceHealth {
  ok: boolean;
  source: string;
  account_id: string;
  account_login: string;
  venue: string;
  as_of: string;
  health: {
    engine: DeviceHealthSection | null;
    reconciliation: DeviceHealthSection | null;
    worker: DeviceHealthSection | null;
  };
  note?: string;
}

export interface ScorecardStage {
  verdict: string;
  deviation_code: string;
  evidence: Record<string, unknown>;
}

export interface ExecutionScorecard {
  scorecard_id: string;
  account_id: string;
  trade_ref: string;
  strategy_id: string;
  symbol: string;
  mode: string;
  live_effect: string;
  stages: Record<string, ScorecardStage>;
  alerts: Array<Record<string, unknown>>;
  deviations: string[];
  unmeasurable: string[];
  created_at: number;
}

export interface ScorecardSafetyAlert {
  code: string;
  stage?: string;
  kind?: string;
  authority?: string;
  trade_ref?: string;
  symbol?: string;
  created_at?: number;
}

export interface DeviceScorecards {
  ok: boolean;
  source: string;
  account_id: string;
  account_login: string;
  venue: string;
  as_of: string;
  scorecard_keys: string[];
  december_monitor_only: boolean;
  authority: string;
  live_effect: string;
  enabled: boolean;
  state: string;
  scorecards: ExecutionScorecard[];
  safety_alerts: ScorecardSafetyAlert[];
  pattern: {
    account_id: string;
    trades_in_window: number;
    sample_state: string;
    alerts: Array<{
      code: string;
      kind: string;
      authority: string;
      trades_in_window: number;
      deviation_count: number;
      trigger: string;
    }>;
    alerts_suppressed_by_cap: number;
    live_effect: string;
  };
  note?: string;
}

export interface AgenticTeamView {
  team_id: string;
  name_en: string;
  name_ar: string;
  state: string;
  authority: string;
  live_effect: string;
  owns: string[];
  never: string[];
  output: string;
  departments: string[];
  live_components: string[];
  named_gap: string;
  messages_in_window?: number;
}

export interface AgenticMessageView {
  message_id: string;
  message_ref: string;
  team_id: string;
  kind: string;
  status: string;
  goal: string;
  account_id: string;
  evidence_ref: string;
  requested_action: string;
  summary: string;
  mode: string;
  live_effect: string;
  created_at: number;
}

export interface AgenticSpecialistView {
  specialist_id: string;
  team_id: string;
  name_en: string;
  name_ar: string;
  goal: string;
  input_register: string;
  output: string;
  max_per_pass: number;
  daily_cap: number;
  assignment_state: string;
  assigned: number;
  waiting_evidence: number;
  live_effect: string;
}

export interface AgenticShadow {
  ok: boolean;
  enabled: boolean;
  state: string;
  authority: string;
  live_effect: string;
  teams: AgenticTeamView[];
  messages: AgenticMessageView[];
  waiting_queue: AgenticMessageView[];
  employment?: {
    state: string;
    mode: string;
    specialists: AgenticSpecialistView[];
    live_effect: string;
  };
  resource_guard?: {
    min_free_mb: number;
    max_concurrent_shadow_agents: number;
    priority_teams: string[];
  };
  note?: string;
}

export interface EdgeBreadthProposalView {
  proposal_id: string;
  cell_id: string;
  family: string;
  symbol: string;
  timeframe: string;
  strategy_id: string;
  trades: number;
  ev_r: number;
  pf: number;
  status: string;
  next_gate: string;
  created_at: number;
  live_effect: string;
}

export interface EdgeBreadthSurface {
  ok: boolean;
  enabled: boolean;
  state: string;
  authority: string;
  live_effect: string;
  next_gate: string;
  proposals: EdgeBreadthProposalView[];
  counts_by_status: Record<string, number>;
  note?: string;
}

export interface DeviceOwnerView {
  alias: string;
  plan: string;
  plan_status: string;
  account_cap: number | null;
  state: string;
  generation: number;
  last_sync_at: number;
  live_effect: string;
}

export interface DeviceIdentitySyncView {
  alias: string;
  kind: string;
  plan: string;
  plan_status: string;
  status: string;
  outcome_code: string;
  attempts: number;
  requested_at: number;
  resolved_at: number | null;
  live_effect: string;
}

export interface DeviceIdentityAuditView {
  alias: string;
  event: string;
  outcome_code: string;
  request_ref: string;
  created_at: number;
  live_effect: string;
}

export interface DeviceIdentitySurface {
  ok: boolean;
  enabled: boolean;
  state: string;
  authority: string;
  live_effect: string;
  owners: DeviceOwnerView[];
  sync_requests: DeviceIdentitySyncView[];
  audit: DeviceIdentityAuditView[];
  pending_count: number;
  note?: string;
}

export interface GovernanceGateView {
  gate: string;
  state: string;
  approve_enabled: boolean;
  reason: string | null;
  checks: Array<Record<string, unknown>>;
}

export interface GovernanceDecisionView {
  decision_id: string;
  proposal_source: string;
  proposal_id: string;
  decision: string;
  reason: string;
  decided_by: string;
  gate_state: string;
  created_at: number;
  live_effect: string;
}

export interface GovernanceProposalView {
  source: string;
  proposal_id: string;
  family: string;
  symbol: string;
  timeframe: string;
  strategy_id: string;
  status: string;
  next_gate: string;
  created_at: number;
  evidence: {
    trades: number | null;
    ev_r: number | null;
    pf: number | null;
    oos_ev_r: number | null;
    oos_trades: number | null;
    max_drawdown_pct: number | null;
    multiple_testing: unknown;
    cost_model: unknown;
    selection: unknown;
    unavailable: string[];
  };
  gate: GovernanceGateView;
  risk: {
    risk_per_trade_pct: number;
    daily_loss_pct: number;
    trailing_drawdown_pct: number;
    note: string;
  };
  decision: GovernanceDecisionView | null;
  decisions: GovernanceDecisionView[];
  live_effect: string;
}

export interface GovernanceBoardSurface {
  ok: boolean;
  authority: string;
  live_effect: string;
  state: string;
  queue: GovernanceProposalView[];
  audit: GovernanceDecisionView[];
  counts: Record<string, number>;
  note?: string;
}

export interface ExecutionTelemetryMetricSummary {
  mean: number;
  sample_count: number;
}

export interface ExecutionTelemetryAttemptView {
  account_alias: string;
  venue: string;
  symbol: string;
  side: string;
  strategy_id: string;
  metrics: Record<string, number>;
  unmeasurable: string[];
  recorded_at: number;
  live_effect: string;
}

export interface ExecutionTelemetryAccountView {
  account_alias: string;
  window_attempts: number;
  latest_recorded_at: number;
  venues: string[];
  symbols: string[];
  metrics: Record<string, ExecutionTelemetryMetricSummary>;
  unmeasurable_counts: Record<string, number>;
  recent_attempts: ExecutionTelemetryAttemptView[];
  live_effect: string;
}

export interface ExecutionTelemetrySurface {
  ok: boolean;
  enabled: boolean;
  authority: string;
  live_effect: string;
  state: string;
  source: string;
  window_limit: number;
  accounts: ExecutionTelemetryAccountView[];
  note?: string;
}

export type DeviceResult<T> = {
  data: T | null;
  stale: boolean;
  source: "live" | "stale" | "mock" | "not-found";
  error?: string;
  asOf?: string;
};

const envApiUrl =
  (import.meta.env.VITE_API_URL as string | undefined) ||
  (import.meta.env.VITE_API_BASE_URL as string | undefined) ||
  "";
// Production builds must never silently bake the loopback fallback: a
// local-env bundle published to the cloud breaks sign-in for every
// visitor (2026-12-14 incident). Fail loud instead.
if (import.meta.env.PROD && (!envApiUrl || /127\.0\.0\.1|localhost/.test(envApiUrl))) {
  throw new Error(
    "VITE_API_URL must be set to the public cloud API for production builds; refusing loopback fallback.",
  );
}
let baseUrl = (import.meta.env.VITE_API_URL as string | undefined) || (import.meta.env.VITE_API_BASE_URL as string | undefined) || "http://127.0.0.1:8000";

export function getApiBaseUrl(): string {
  const envUrl = (import.meta.env.VITE_API_URL as string | undefined) ||
    (import.meta.env.VITE_API_BASE_URL as string | undefined) ||
    "";
  const candidate = envUrl.trim();
  if (candidate) {
    baseUrl = candidate.replace(/\/$/, "");
    return baseUrl;
  }
  return baseUrl;
}

export function setBaseUrl(url: string) {
  baseUrl = url.replace(/\/$/, "");
}

getApiBaseUrl();

/**
 * The session the server actually issued, kept so every request can carry it.
 *
 * This exists because reads are gated too: with `TRADERAIG_AUTH=1` a GET with
 * no credential is a 401, so a client that cannot hold a token cannot use the
 * dashboard at all. The token is a bearer credential equivalent to a password
 * for its 12h lifetime, which is why it is dropped the moment the server's own
 * `expires_at` passes rather than trusted indefinitely, and dropped again on
 * logout and on any 401 (an expired or revoked token must not silently keep
 * failing as "no data").
 *
 * `localStorage` rather than `sessionStorage`: the deployment is a 24/7
 * dashboard that operators reload constantly, and being logged out by a refresh
 * teaches people to work around the login rather than through it. The
 * alternative — an HttpOnly cookie — would need CSRF protection this API does
 * not have, so a JS-held bearer token is the narrower risk of the two available.
 */
const SESSION_KEY = "traderaig.session.v1";

export interface StoredSession {
  token: string;
  expires_at: number;
  user_id: string;
  email: string;
  plan: string;
}

function readStoredSession(): StoredSession | null {
  try {
    const raw = localStorage.getItem(SESSION_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as StoredSession;
    if (!parsed?.token) return null;
    if (parsed.expires_at && parsed.expires_at * 1000 < Date.now()) {
      localStorage.removeItem(SESSION_KEY);
      return null;
    }
    return parsed;
  } catch {
    return null;
  }
}

let session: StoredSession | null = readStoredSession();

export function setSession(next: StoredSession | null) {
  session = next;
  try {
    if (next) localStorage.setItem(SESSION_KEY, JSON.stringify(next));
    else localStorage.removeItem(SESSION_KEY);
  } catch {
    // Storage can be unavailable (private mode). The in-memory session still
    // works for this tab; only persistence across reloads is lost.
  }
}

export function getSession(): StoredSession | null {
  return session;
}

/**
 * Confirm a stored session with the server before treating it as a login.
 *
 * `localStorage` is readable by any script on this origin, and a copy of a token
 * being present is not the same fact as the server still honouring it. Asking
 * `/auth/session` makes a reload restore only a session that is actually valid;
 * a revoked, expired or deleted-user token is dropped here rather than turning
 * every screen into an unexplained empty state.
 *
 * A network failure keeps the stored token (it may still be valid) but returns
 * null, so the caller shows the front door instead of pretending to be signed in.
 */
export async function restoreSession(): Promise<StoredSession | null> {
  const held = getSession();
  if (!held?.token) return null;
  try {
    const res = await authorizedFetch("/auth/session");
    if (!res.ok) {
      if (res.status === 401) dropSession();
      return null;
    }
    const body = await res.json();
    if (!body?.authenticated) {
      dropSession();
      return null;
    }
    const restored: StoredSession = {
      ...held,
      user_id: String(body.user_id ?? held.user_id),
      email: String(body.email ?? held.email),
      plan: String(body.plan ?? held.plan),
    };
    setSession(restored);
    return restored;
  } catch {
    return null;
  }
}

function dropSession() {
  setSession(null);
}
/**
 * Exchange a Cognito ID token for a TraderAIG session (POST /auth/cognito).
 *
 * Verification happens on the server; this only demands the same shape the
 * login page demands before it believes a response -- a real token, a user id
 * and email, a plan, and a session whose user matches and whose expiry is
 * still live. An incomplete or invalid response throws and no session is
 * stored, so a half-answer can never look like a login.
 */
export async function exchangeCognitoIdToken(
  idToken: string,
): Promise<StoredSession> {
  // Long timeout on purpose: the free-tier backend takes ~51s to verify a
  // token (measured 2026-11-25 for the old provider), so the 20s default
  // aborted every exchange with "Failed to fetch". 120s leaves room for a
  // cold container.
  const res = await fetch(`${getApiBaseUrl()}/auth/cognito`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id_token: idToken }),
    signal: AbortSignal.timeout(120000),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({} as Record<string, unknown>));
    throw new Error(String(body?.detail ?? `HTTP ${res.status}`));
  }
  const data: unknown = await res.json().catch(() => {
    throw new Error("invalid-auth-response");
  });
  if (typeof data !== "object" || data === null) {
    throw new Error("invalid-auth-response");
  }
  const d = data as Record<string, unknown>;
  const session = d.session as Record<string, unknown> | undefined;
  const valid =
    typeof d.token === "string" &&
    Boolean((d.token as string).trim()) &&
    typeof d.user_id === "string" &&
    Boolean((d.user_id as string).trim()) &&
    typeof d.email === "string" &&
    Boolean((d.email as string).trim()) &&
    typeof d.plan === "string" &&
    session !== undefined &&
    typeof session === "object" &&
    session !== null &&
    session.user_id === d.user_id &&
    typeof session.expires_at === "number" &&
    Number.isFinite(session.expires_at as number) &&
    (session.expires_at as number) > Date.now() / 1000;
  if (!valid) throw new Error("invalid-auth-response");
  const stored: StoredSession = {
    token: d.token as string,
    expires_at: session.expires_at as number,
    user_id: d.user_id as string,
    email: d.email as string,
    plan: d.plan as string,
  };
  setSession(stored);
  return stored;
}


function bearerHeaders(): Record<string, string> {
  return session?.token ? { Authorization: `Bearer ${session.token}` } : {};
}

async function authorizedFetch(path: string, token?: string): Promise<Response> {
  const headers: Record<string, string> = {
    Accept: "application/json",
    "Content-Type": "application/json",
    ...bearerHeaders(),
  };
  // An explicit token (the login call) wins over the stored session.
  if (token) headers.Authorization = `Bearer ${token}`;
  const res = await fetch(`${baseUrl}${path}`, {
    headers,
    signal: AbortSignal.timeout(20000),
  });
  // 401 means the credential we are holding is no longer good — expired,
  // revoked, or the account deleted. Keeping it would turn every screen into
  // an empty state with no explanation, so drop it and let the next login
  // happen.
  if (res.status === 401) dropSession();
  return res;
}

export async function postJson<T>(
  path: string,
  body: unknown,
  timeoutMs = 20000,
): Promise<Envelope<T>> {
  return sendJson<T>("POST", path, body, timeoutMs);
}

export async function putJson<T>(path: string, body: unknown): Promise<Envelope<T>> {
  return sendJson<T>("PUT", path, body);
}

export async function deleteJson<T>(path: string): Promise<Envelope<T>> {
  return sendJson<T>("DELETE", path, undefined);
}

async function sendJson<T>(
  method: "POST" | "PUT" | "DELETE",
  path: string,
  body: unknown,
  timeoutMs = 20000,
): Promise<Envelope<T>> {
  if (!health.live) {
    // A mutation that never left the browser is not a success. This branch used
    // to return ok:true, which told the operator a governed promote/quarantine
    // had been applied while the backend was unreachable and nothing had been
    // sent at all -- the one outcome a control-plane surface must never report.
    return {
      ok: false,
      data: {} as T,
      source: "mock",
      error: `backend not reachable; ${method} ${path} was not sent`,
    };
  }
  try {
    const res = await fetch(`${baseUrl}${path}`, {
      method,
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        ...bearerHeaders(),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (res.status === 401) {
      // Not just "not ok": 401 means our credential was refused, and returning
      // it as a generic failure would leave a governed promote or a quarantine
      // reported as "backend not reachable", which is a different lie than the
      // one this branch exists to avoid.
      dropSession();
      throw new Error(`HTTP 401 — session refused; sign in again`);
    }
    if (!res.ok) {
      // A refusal carries a reason ("venue_server is required", "already owned
      // by another user"); dropping it would make every governed refusal read
      // as a bare HTTP code in the UI.
      const detail = await res
        .json()
        .then((b) => refusalText(b && (b.detail ?? b.reason ?? b)))
        .catch(() => undefined);
      throw new Error(detail ? `HTTP ${res.status} — ${detail}` : `HTTP ${res.status}`);
    }
    return { ok: true, data: (await res.json()) as T, source: "live" };
  } catch (e) {
    return { ok: false, data: {} as T, source: "mock", error: String(e) };
  }
}

// Backend refusals frequently carry a structured object ({code, message, fields,
// detail}) rather than a plain string. Interpolating it directly produced
// "HTTP 409 — [object Object]", which destroys the reason the operator needs to
// tell "not configured" from "not permitted" from "blocked by policy/window".
function refusalText(detail: unknown): string | undefined {
  if (detail === undefined || detail === null || detail === "") return undefined;
  if (typeof detail === "string") return detail;
  if (typeof detail === "object") {
    const obj = detail as Record<string, unknown>;
    for (const key of ["message", "detail", "reason", "code"]) {
      const value = obj[key];
      if (typeof value === "string" && value.trim()) return value;
    }
    try {
      return JSON.stringify(detail);
    } catch {
      return String(detail);
    }
  }
  return String(detail);
}

const cache: Record<string, boolean> = {};

export const health = {
  live: true,
  async check(): Promise<Envelope<{ status: string }>> {
    if (!this.live) return { ok: true, data: { status: "mock" }, source: "mock" };
    try {
      // `/system/health` and not `/health`: the latter is gated now (it reports
      // the account balance), and the former is the documented open path a
      // caller may use to see WHY it was denied.
      const res = await authorizedFetch("/system/health");
      return {
        ok: true,
        data: { status: res.ok ? "ok" : "degraded" },
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: { status: "offline" }, source: "mock", error: String(e) };
    }
  },
  set liveFlag(v: boolean) {
    cache["health"] = v;
  },
};

let systemHealthRequest: Promise<Envelope<SystemHealthReport>> | null = null;

export function useLiveMode() {
  health.live = true;
}

/** Probe the backend once; if it answers, the whole app runs live instead of mocks. */
export function probeBackend(timeoutMs = 2500): Promise<boolean> {
  if (health.live) return Promise.resolve(true);
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  // `/system/health`, not `/health`: this probe runs before anyone has signed
  // in, and `/health` is gated because it reports the account balance.
  return fetch(`${baseUrl}/system/health`, {
    headers: { Accept: "application/json" },
    signal: controller.signal,
  })
    .then((res) => {
      if (!res.ok) return false;
      health.live = true;
      return true;
    })
    .catch(() => false)
    .finally(() => clearTimeout(timer));
}

// -- §3.3 device read proxy: in-memory last-known cache --------------------
// Keyed by account + endpoint. In-memory only, never localStorage: it is
// per-tab session state, and a stale cache must never survive as if it were
// fresh data. A failed read is never rendered as zero trips — with an empty
// cache a 503 returns data null, not an empty payload.
const deviceLastKnown = new Map<string, unknown>();

function deviceCacheKey(accountId: string, endpoint: string): string {
  return `${accountId}:${endpoint}`;
}

function deviceStaleFromCache<T>(
  accountId: string,
  endpoint: string,
  error: string,
): DeviceResult<T> {
  const cached = deviceLastKnown.get(deviceCacheKey(accountId, endpoint)) as
    | (T & { as_of?: string })
    | undefined;
  if (cached) {
    return { data: cached, stale: true, source: "stale", asOf: cached.as_of, error };
  }
  return { data: null, stale: true, source: "stale", error };
}

// Shared fetch for the five §3.3 device read-proxy endpoints. Never throws:
// 200 caches the payload and returns it live; 503 (device unreachable) and
// any other HTTP/network failure serve the last-known payload as stale, or
// data null when the cache is empty; 404 is a distinct "not-found"; 401 / no
// session falls back to "mock" (never demo-as-live). A non-MT5 200 (payload
// carries `note` and empty lists) is live data — the caller renders the note.
async function fetchDevice<T>(
  accountId: string,
  endpoint: string,
  path: string,
): Promise<DeviceResult<T>> {
  if (!health.live) {
    return { data: null, stale: false, source: "mock", error: "API is not live" };
  }
  if (!session?.token) {
    return { data: null, stale: false, source: "mock", error: "not signed in" };
  }
  try {
    const res = await authorizedFetch(path);
    if (res.status === 401) {
      // authorizedFetch already dropped the session.
      return { data: null, stale: false, source: "mock", error: "not signed in" };
    }
    if (res.status === 404) {
      return { data: null, stale: false, source: "not-found", error: "device_account_not_found" };
    }
    if (res.ok) {
      const payload = (await res.json()) as T & { as_of?: string };
      deviceLastKnown.set(deviceCacheKey(accountId, endpoint), payload);
      return { data: payload, stale: false, source: "live", asOf: payload.as_of };
    }
    const error = res.status === 503 ? "device_unreachable" : `HTTP ${res.status}`;
    return deviceStaleFromCache<T>(accountId, endpoint, error);
  } catch (e) {
    return deviceStaleFromCache<T>(accountId, endpoint, String(e));
  }
}

// Domain loaders — resolved through the live path when available, mock otherwise.
// The Strategy-Lab-backed collections (strategies, validation, observations,
// regime) map live payloads through ./adapters before returning.
export type BybitEnrolmentStatus = {
  ok: boolean;
  environment: "testnet" | "live";
  key_set: boolean;
  secret_set: boolean;
  pending_device_transfer: boolean;
  queued_at: number | null;
  last_refusal: string | null;
  enrolled_at: string | null;
  persistable: boolean;
  clearance_granted: boolean;
  consent_granted: boolean;
  execution_locked: boolean;
  consent_required: boolean;
  oauth?: {
    oauth_pending: boolean;
    awaiting_selection: boolean;
    candidates: Array<{
      selection_id: string;
      name: string;
      key_suffix: string;
    }>;
  };
};
export type BybitTestnetEnrolmentStatus = BybitEnrolmentStatus;
export type BybitLiveEnrolmentStatus = BybitEnrolmentStatus;

export type AdminUserRow = {
  user_id: string;
  email: string;
  display_name: string;
  plan: string;
  status: string;
  banned: boolean;
  banned_at: number | null;
  banned_reason: string | null;
  accounts: Array<{
    account_id: string;
    label: string | null;
    venue: string | null;
    status: string | null;
    visibility: string;
  }>;
};
export type GovernanceAlert = {
  code: string;
  severity: string;
  message_en: string;
  message_ar: string;
  decision_owner: string;
  live_effect: string;
};

export const api = {
  // Admin-only users/accounts + ban/unban + governance alerts. A
  // non-admin session is refused 403 and the card does not render.
  async getAdminUsers(): Promise<
    Envelope<{ ok: boolean; users: AdminUserRow[]; admin_only: boolean }>
  > {
    if (!health.live) {
      return { ok: false, data: { ok: false, users: [], admin_only: true }, source: "mock" };
    }
    try {
      const res = await authorizedFetch("/admin/users");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: await res.json(), source: "live" };
    } catch (e) {
      return { ok: false, data: { ok: false, users: [], admin_only: true }, source: "mock", error: String(e) };
    }
  },
  async getGovernanceAlerts(): Promise<
    Envelope<{ ok: boolean; missing_requirements: GovernanceAlert[]; recent_violations: Array<{ code: string; timestamp: number; target: string }> }>
  > {
    if (!health.live) {
      return { ok: false, data: { ok: false, missing_requirements: [], recent_violations: [] }, source: "mock" };
    }
    try {
      const res = await authorizedFetch("/admin/governance-alerts");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: await res.json(), source: "live" };
    } catch (e) {
      return { ok: false, data: { ok: false, missing_requirements: [], recent_violations: [] }, source: "mock", error: String(e) };
    }
  },
  async banUser(userId: string, reason: string): Promise<Envelope<{ ok: boolean; banned: boolean }>> {
    return postJson(`/admin/users/${userId}/ban`, { reason });
  },
  async unbanUser(userId: string): Promise<Envelope<{ ok: boolean; banned: boolean }>> {
    return postJson(`/admin/users/${userId}/unban`, {});
  },
  // Operator-only Bybit TESTNET enrolment. Status carries booleans and
  // timestamps only; a non-operator session is refused 403 and the form
  // simply does not render. Submitted values are never echoed back.
  async getBybitTestnetEnrolmentStatus(): Promise<
    Envelope<BybitTestnetEnrolmentStatus>
  > {
    if (!health.live) {
      return { ok: false, data: {} as BybitTestnetEnrolmentStatus, source: "mock" };
    }
    try {
      const res = await authorizedFetch(
        "/operator/bybit-testnet/credentials/status",
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as BybitTestnetEnrolmentStatus,
        source: "live",
      };
    } catch (e) {
      return {
        ok: false,
        data: {} as BybitTestnetEnrolmentStatus,
        source: "mock",
        error: String(e),
      };
    }
  },
  async submitBybitTestnetCredentials(input: {
    api_key: string;
    api_secret: string;
  }): Promise<Envelope<BybitTestnetEnrolmentStatus>> {
    return postJson("/operator/bybit-testnet/credentials", input);
  },
  // Operator-only Bybit LIVE enrolment, separate slots/routes from
  // testnet. Storage grants no clearance, consent or execution.
  async getBybitLiveEnrolmentStatus(): Promise<
    Envelope<BybitLiveEnrolmentStatus>
  > {
    if (!health.live) {
      return { ok: false, data: {} as BybitLiveEnrolmentStatus, source: "mock" };
    }
    try {
      const res = await authorizedFetch(
        "/operator/bybit-live/credentials/status",
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as BybitLiveEnrolmentStatus,
        source: "live",
      };
    } catch (e) {
      return {
        ok: false,
        data: {} as BybitLiveEnrolmentStatus,
        source: "mock",
        error: String(e),
      };
    }
  },
  async startBybitLiveOAuth(): Promise<
    Envelope<{ authorization_url: string; expires_at: number }>
  > {
    return postJson("/operator/bybit-live/oauth/start", {});
  },
  async submitBybitLiveOAuthToken(input: {
    access_token: string;
  }): Promise<Envelope<BybitLiveEnrolmentStatus>> {
    return postJson("/operator/bybit-live/oauth/token", input);
  },
  async selectBybitLiveOAuth(input: {
    selection_id: string;
    acknowledgement: boolean;
  }): Promise<Envelope<BybitLiveEnrolmentStatus>> {
    return postJson("/operator/bybit-live/oauth/select", input);
  },
  async cancelBybitLiveOAuth(): Promise<Envelope<BybitLiveEnrolmentStatus>> {
    return postJson("/operator/bybit-live/oauth/cancel", {});
  },
  async buildLearningDraft(
    spec: LearningGenerationProposal["spec"],
  ): Promise<Envelope<{ ok: boolean; strategy_id: string; stage: string }>> {
    return postJson("/strategy-factory/build", spec);
  },
  async validateLearningDraft(
    strategyId: string,
    input: { source: "mt5"; count: number; start_pos: number; cost_r: number },
  ): Promise<Envelope<{
    ok: boolean;
    result: {
      stage: string;
      trades: number;
      report: { passed: boolean; expected_value: number; oos_ev: number | null };
    };
  }>> {
    return postJson(
      `/strategy-factory/${encodeURIComponent(strategyId)}/validate`,
      input,
      240000,
    );
  },
  async runStrategyLab(input: {
    source: "mt5";
    count: number;
    cost_r: number;
  }): Promise<Envelope<{
    run_id: string;
    ranking: Array<{ passed: boolean }>;
    validation: Array<{ passed: boolean }>;
  }>> {
    return postJson("/research/run", input, 240000);
  },
  async getStrategies(): Promise<Envelope<StrategyContract[]>> {
    if (!health.live) return { ok: true, data: mockStrategies, source: "mock" };
    try {
      const res = await authorizedFetch("/strategies");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as Record<string, any>[];
      return { ok: true, data: raw.map(adaptStrategy), source: "live" };
    } catch (e) {
      return { ok: false, data: [], source: "mock", error: String(e) };
    }
  },
  async getObservations(): Promise<Envelope<ObservationRecord[]>> {
    if (!health.live) return { ok: true, data: mockObservations, source: "mock" };
    try {
      const res = await authorizedFetch("/observations");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const body = (await res.json()) as Record<string, any>;
      const raw = (Array.isArray(body) ? body : body.records ?? []) as Record<string, any>[];
      return { ok: true, data: raw.map(adaptObservation), source: "live" };
    } catch (e) {
      return { ok: false, data: [], source: "mock", error: String(e) };
    }
  },
  async getValidation(): Promise<Envelope<ValidationReport[]>> {
    if (!health.live) return { ok: true, data: mockValidation, source: "mock" };
    try {
      const res = await authorizedFetch("/validation/reports");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as Record<string, any>[];
      return { ok: true, data: raw.map(adaptValidation), source: "live" };
    } catch (e) {
      return { ok: false, data: [], source: "mock", error: String(e) };
    }
  },
  async getPaperRequests(): Promise<Envelope<PaperRequest[]>> {
    return resolve("paper", mockPaperRequests, "/paper/requests", []);
  },
  async getPaperEngine(): Promise<Envelope<PaperEngineStatus>> {
    const empty: PaperEngineStatus = { running: false, paper: true, cycles: 0, symbols: [], errors: [] };
    if (!health.live) return { ok: false, data: empty, source: "mock" };
    try {
      const res = await authorizedFetch("/paper/engine");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as PaperEngineStatus, source: "live" };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  async startPaperEngine(interval = 30): Promise<Envelope<{ started?: boolean }>> {
    return postJson<{ started?: boolean }>("/paper/engine/start", { interval });
  },
  async stopPaperEngine(): Promise<Envelope<{ stopped?: boolean }>> {
    return postJson<{ stopped?: boolean }>("/paper/engine/stop", {});
  },
  async approveOpportunity(id: string): Promise<Envelope<Record<string, unknown>>> {
    return postJson<Record<string, unknown>>(`/opportunities/${encodeURIComponent(id)}/approve`, {});
  },
  async rejectOpportunity(id: string, reason: string): Promise<Envelope<Record<string, unknown>>> {
    return postJson<Record<string, unknown>>(`/opportunities/${encodeURIComponent(id)}/reject`, { reason });
  },
  async getRegimes(): Promise<Envelope<MarketRegime[]>> {
    if (!health.live) return { ok: true, data: mockRegimes, source: "mock" };
    try {
      const res = await authorizedFetch("/regime/state");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as Record<string, any>[];
      return { ok: true, data: raw.map(adaptRegime), source: "live" };
    } catch (e) {
      return { ok: false, data: [], source: "mock", error: String(e) };
    }
  },
  async getTheses(): Promise<Envelope<Thesis[]>> {
    if (!health.live) return { ok: true, data: mockTheses, source: "mock" };
    try {
      const res = await authorizedFetch("/strategies");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as Record<string, any>[];
      return { ok: true, data: raw.map(adaptThesis), source: "live" };
    } catch (e) {
      return { ok: false, data: [], source: "mock", error: String(e) };
    }
  },
  async promote(strategyId: string): Promise<Envelope<{ to: string }>> {
    return postJson("/research/promote", { strategy_id: strategyId });
  },
  async quarantine(strategyId: string): Promise<Envelope<{ to: string }>> {
    return postJson("/research/quarantine", { strategy_id: strategyId });
  },
  async getDrawdownPolicy(): Promise<Envelope<DrawdownPolicyState>> {
    const fallback: DrawdownPolicyState = {
      mode: "governed", lab_cap_r: 3, gov_cap_r: 12, gov_override: false,
    };
    if (!health.live) return { ok: true, data: fallback, source: "mock" };
    try {
      const res = await authorizedFetch("/research/policy");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as DrawdownPolicyState, source: "live" };
    } catch (e) {
      return { ok: false, data: fallback, source: "mock", error: String(e) };
    }
  },
  async revalidatePolicy(
    body: DrawdownPolicyState,
  ): Promise<Envelope<{ evaluated: number; validated: number; registered: number; policy: DrawdownPolicyState }>> {
    return postJson("/research/revalidate", body);
  },
  async getRiskPolicy(): Promise<Envelope<RiskPolicy>> {
    return resolve("riskPolicy", mockRiskPolicy, "/risk/state", {
      maxDailyLossPct: 0,
      maxDailyTrades: 0,
      maxOpenPositions: 0,
      maxPerTradeRiskPct: 0,
      volatilityVeto: false,
      allowedSessions: [],
    });
  },
  async getRiskState(): Promise<Envelope<RiskStateView>> {
    const empty: RiskStateView = {
      open_positions: 0, breaches: [], risk_score: 0, daily_pnl: 0,
      current_drawdown: 0, exposure_by_symbol: {},
    };
    if (!health.live) return { ok: true, data: empty, source: "mock" };
    try {
      const res = await authorizedFetch("/risk/state");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as Record<string, any>;
      return { ok: true, data: adaptRiskState(raw), source: "live" };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  async getRiskLimits(): Promise<Envelope<RiskLimitsView>> {
    const empty: RiskLimitsView = {
      policy_source: "unavailable", limits: {}, gates: [],
      window: { vetoes: 0, failure_counts: {} },
    };
    if (!health.live) return { ok: true, data: empty, source: "mock" };
    try {
      const res = await authorizedFetch("/risk/policy/limits");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as Record<string, any>;
      return { ok: true, data: adaptRiskLimits(raw), source: "live" };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  async getVetoes(): Promise<Envelope<RiskVeto[]>> {
    if (!health.live) return { ok: true, data: mockRiskVetoes, source: "mock" };
    try {
      const res = await authorizedFetch("/risk/vetoes?limit=50");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as Record<string, any>[];
      return { ok: true, data: raw.map(adaptVeto), source: "live" };
    } catch (e) {
      return { ok: false, data: [], source: "mock", error: String(e) };
    }
  },
  async getPortfolioState(): Promise<Envelope<PortfolioStateView>> {
    const empty: PortfolioStateView = {
      equity: 0, gross_exposure: 0, net_exposure: 0, long_exposure: 0,
      short_exposure: 0, open_positions: 0, by_symbol: {}, by_strategy: {},
      concentration: { top_symbol: "", top_share: 0 }, unrealized_pnl: 0,
      realized_pnl: 0,
    };
    if (!health.live) return { ok: true, data: empty, source: "mock" };
    try {
      const res = await authorizedFetch("/portfolio/state");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as Record<string, any>;
      return { ok: true, data: adaptPortfolioState(raw), source: "live" };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  async getChallengeStatus(): Promise<Envelope<ChallengeStatusView>> {
    const empty: ChallengeStatusView = { ok: false, observed: false };
    if (!health.live) {
      return {
        ok: false,
        data: empty,
        source: "mock",
        error: "API is not live — challenge status was not observed",
      };
    }
    try {
      const res = await authorizedFetch("/challenge/status");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as Record<string, any>;
      return { ok: true, data: adaptChallengeStatus(raw), source: "live" };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  async getChallengeWindow(): Promise<Envelope<ChallengeWindowView>> {
    const empty: ChallengeWindowView = {
      window_open: false,
      clock_known: false,
      can_open_new_position: false,
    };
    if (!health.live) {
      return {
        ok: false,
        data: empty,
        source: "mock",
        error: "API is not live — challenge window is unknown (fail-closed)",
      };
    }
    try {
      const res = await authorizedFetch("/challenge/window");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as Record<string, any>;
      const bool = (v: unknown): boolean | undefined =>
        v === undefined || v === null ? undefined : Boolean(v);
      const data: ChallengeWindowView = {
        applies: bool(raw.applies),
        managed: bool(raw.managed),
        program: raw.program == null ? undefined : String(raw.program),
        window_open: bool(raw.window_open) ?? false,
        clock_known: bool(raw.clock_known) ?? false,
        opens_at: raw.opens_at == null ? undefined : String(raw.opens_at),
        closes_at: raw.closes_at == null ? undefined : String(raw.closes_at),
        can_open_new_position: bool(raw.can_open_new_position) ?? false,
        refusal_reason: raw.refusal_reason == null ? undefined : String(raw.refusal_reason),
        reason: raw.reason == null ? undefined : String(raw.reason),
        detail: raw.detail == null ? undefined : String(raw.detail),
        server_utc_offset_hours: raw.server_utc_offset_hours == null
          ? undefined : Number(raw.server_utc_offset_hours),
        server_utc_offset_source: raw.server_utc_offset_source == null
          ? undefined : String(raw.server_utc_offset_source),
        window_utc_offset_hours: raw.window_utc_offset_hours == null
          ? undefined : Number(raw.window_utc_offset_hours),
        window_utc_offset_source: raw.window_utc_offset_source == null
          ? undefined : String(raw.window_utc_offset_source),
      };
      return { ok: true, data, source: "live" };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  async getAllocationProposal(method = "risk_parity"): Promise<Envelope<AllocationProposalView | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const res = await authorizedFetch(`/portfolio/allocation-engine?method=${encodeURIComponent(method)}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as AllocationProposalView, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getCorrelation(): Promise<Envelope<CorrelationView | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/portfolio/correlation");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as CorrelationView, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getAllocationBoard(): Promise<Envelope<AllocationBoardView | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/portfolio/allocation");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as AllocationBoardView, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getPnlAttribution(ownership?: "system" | "manual"): Promise<Envelope<PnlAttributionView | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const q = ownership ? `?ownership=${encodeURIComponent(ownership)}` : "";
      const res = await authorizedFetch(`/company/pnl-attribution${q}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as PnlAttributionView, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getStrategyNft(tokenId: string): Promise<Envelope<StrategyNftView | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const res = await authorizedFetch(`/economy/nfts/${encodeURIComponent(tokenId)}`);
      if (res.status === 404) {
        return { ok: true, data: null, source: "live" };
      }
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as { token?: StrategyNftView };
      return { ok: true, data: (raw.token ?? null) as StrategyNftView | null, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getStrategyNfts(): Promise<Envelope<StrategyNftView[]>> {
    const empty: StrategyNftView[] = [];
    if (!health.live) return { ok: true, data: empty, source: "mock" };
    try {
      const res = await authorizedFetch("/economy/nfts");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as { nfts?: StrategyNftView[] };
      return { ok: true, data: raw.nfts ?? [], source: "live" };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  async getResearchRewardPolicy(): Promise<Envelope<ResearchRewardPolicyView | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/economy/research-reward/policy");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as ResearchRewardPolicyView, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getPartnerAttestations(): Promise<Envelope<PartnerAttestationView[]>> {
    if (!health.live) return { ok: true, data: [], source: "mock" };
    try {
      const res = await authorizedFetch("/partner-network/attestations");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as { attestations?: Record<string, any>[] };
      return { ok: true, data: (raw.attestations ?? []) as PartnerAttestationView[], source: "live" };
    } catch (e) {
      return { ok: false, data: [], source: "mock", error: String(e) };
    }
  },
  async getPartnerPolicy(): Promise<Envelope<PartnerPolicyView | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/partner-network/policy");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as PartnerPolicyView, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getPartnerNetwork(): Promise<Envelope<PartnerNetworkView | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/partner-network");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as PartnerNetworkView, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getExecutionTruth(): Promise<Envelope<ExecutionTruthView>> {
    const num = (v: unknown): number => Number(v ?? 0);
    const maybe = (v: unknown): number | null => v == null ? null : Number(v);
    const empty: ExecutionTruthView = {
      generated_at: 0,
      read_only: true,
      is_authorisation: false,
      source: "mock",
      account: {
        login: 0, broker: "", balance: 0, equity: 0, margin: 0,
        free_margin: 0, leverage: 0, currency: "USD", server: "",
        status: "active", last_update: 0,
      },
      orders: [],
      positions: [],
      venues: [],
      lifecycle: {
        intents: 0, pending: 0, submitted: 0, filled: 0, partial: 0,
        rejected: 0, cancelled: 0, expired: 0, fill_ratio: 0, rejections: 0,
        positions_open: 0, positions_closed: null, open_realized_pnl: 0,
      },
      metrics: {
        avg_slippage: null, avg_latency_ms: null, fees: null,
        realized_pnl: null, unrealized_pnl: num(0), total_volume: num(0),
      },
      learning: null,
    };
    if (!health.live) return { ok: true, data: empty, source: "mock" };
    try {
      const res = await authorizedFetch("/execution/truth");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as Record<string, any>;
      return { ok: true, data: adaptExecutionTruth(raw), source: "live" };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  async getReconciliation(): Promise<Envelope<ReconciliationView>> {
    const empty: ReconciliationView = {
      attempted: 0, last_ok: null, last_at: null, mismatch_count: 0,
      mismatches: [], read_only: true, is_authorisation: false,
      source: "mock", checked: "", note: "",
    };
    if (!health.live) return { ok: false, data: empty, source: "mock" };
    try {
      const res = await authorizedFetch("/execution/reconciliation");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as ReconciliationView, source: "live" };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  async getVenueScore(): Promise<Envelope<VenueScorecardView>> {
    const empty: VenueScorecardView = {
      generated_at: 0, read_only: true, is_authorisation: false,
      trade_authority: "risk/governor.py", method: "", min_samples: 0,
      weights: {}, venues: [], recommended: null, recommendation_basis: "",
      configured: { mt5_rail: true, cex_venue: "" }, account_broker: "",
      unattributed_orders: 0, note: "",
    };
    if (!health.live) return { ok: false, data: empty, source: "mock" };
    try {
      const res = await authorizedFetch("/execution/venue-score");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as VenueScorecardView, source: "live" };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  async getExercise(): Promise<Envelope<ExerciseStatus>> {
    if (!health.live) {
      return { ok: true, data: { running: false, last_run: null, duration_s: 0, error: null }, source: "mock" };
    }
    try {
      const res = await authorizedFetch("/ops/exercise");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as ExerciseStatus, source: "live" };
    } catch (e) {
      return { ok: false, data: { running: false, last_run: null, duration_s: 0, error: null }, source: "mock", error: String(e) };
    }
  },
  async runExercise(seconds = 15): Promise<Envelope<ExerciseStatus>> {
    return postJson<ExerciseStatus>(`/ops/exercise?seconds=${seconds}`, {});
  },
  async getExperiences(): Promise<Envelope<LearningExperience[]>> {
    if (!health.live) return { ok: true, data: mockExperiences, source: "mock" };
    try {
      const res = await authorizedFetch("/learning/experiences?limit=50");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as Record<string, any>[];
      return { ok: true, data: raw.map(adaptExperience), source: "live" };
    } catch (e) {
      return { ok: false, data: [], source: "mock", error: String(e) };
    }
  },
  async getAccountLearning(
    accountId: string,
  ): Promise<Envelope<AccountLearningView>> {
    const empty: AccountLearningView = {
      account_id: accountId,
      count: 0,
      records: [],
      history_sync_error: null,
      storage_enabled: false,
    };
    if (!health.live) return { ok: true, data: empty, source: "mock" };
    try {
      const res = await authorizedFetch(
        `/accounts/${encodeURIComponent(accountId)}/learning?limit=50`,
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const body = (await res.json()) as Record<string, any>;
      if (
        body.account_id !== accountId ||
        !Number.isInteger(body.count) ||
        body.count < 0 ||
        typeof body.storage_enabled !== "boolean" ||
        (body.history_sync_error !== null &&
          typeof body.history_sync_error !== "string") ||
        !Array.isArray(body.records) ||
        !body.records.every(
          (row: unknown) =>
            row !== null && typeof row === "object" && !Array.isArray(row),
        )
      ) {
        throw new Error("invalid account learning response");
      }
      const rows = body.records as Record<string, any>[];
      const records: AccountLearningRecord[] = rows.map((row) => {
        const experience = adaptExperience(row);
        const result =
          row.actual_result && typeof row.actual_result === "object"
            ? (row.actual_result as Record<string, unknown>)
            : {};
        const metadata =
          row.metadata && typeof row.metadata === "object"
            ? (row.metadata as Record<string, unknown>)
            : {};
        const pnl = Number(result.pnl);
        return {
          ...experience,
          strategyId:
            typeof metadata.strategy_id === "string"
              ? metadata.strategy_id
              : experience.strategyId,
          symbol: typeof result.symbol === "string" ? result.symbol : undefined,
          direction:
            typeof result.direction === "string"
              ? result.direction
              : undefined,
          pnl: Number.isFinite(pnl) ? pnl : undefined,
        };
      });
      return {
        ok: true,
        data: {
          account_id: body.account_id,
          count: body.count,
          records,
          history_sync_error: body.history_sync_error,
          storage_enabled: body.storage_enabled,
        },
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  async getAccountDecisionDesk(
    accountId: string,
  ): Promise<Envelope<AccountDecisionDeskView>> {
    const empty: AccountDecisionDeskView = {
      account_id: accountId,
      status: "not_started",
      running: false,
      symbols: [],
      timeframe: null,
      cycles: 0,
      worker: {},
      bindings: {
        account_id: accountId,
        count: 0,
        by_status: {},
        bindings: [],
        is_authorisation: false,
        authoritative_body: "risk/governor.py",
      },
      execution_readiness: {
        ready: false,
        status: "BLOCKED",
        blockers: [],
        eligible_strategies: [],
        is_authorisation: false,
      },
      positions_open: null,
      last_error: null,
      is_authorisation: false,
      trade_authority: "risk/governor.py",
    };
    if (!health.live) {
      return {
        ok: false,
        data: empty,
        source: "mock",
        error: "API is not live",
      };
    }
    try {
      const res = await authorizedFetch(
        `/accounts/${encodeURIComponent(accountId)}/decision-desk`,
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const body = (await res.json()) as Record<string, any>;
      const bindings = body.bindings as Record<string, any> | undefined;
      const worker = body.worker as Record<string, unknown> | undefined;
      const executionReadiness = body.execution_readiness as
        | Record<string, any>
        | undefined;
      const validExecutionReadiness =
        executionReadiness !== undefined &&
        typeof executionReadiness.ready === "boolean" &&
        ["LIVE", "BLOCKED"].includes(executionReadiness.status) &&
        Array.isArray(executionReadiness.blockers) &&
        executionReadiness.blockers.every(
          (blocker: unknown) =>
            blocker !== null &&
            typeof blocker === "object" &&
            !Array.isArray(blocker) &&
            typeof (blocker as Record<string, unknown>).code === "string" &&
            (blocker as Record<string, unknown>).status === "blocked" &&
            typeof (blocker as Record<string, unknown>).detail === "string",
        ) &&
        Array.isArray(executionReadiness.eligible_strategies) &&
        executionReadiness.eligible_strategies.every(
          (strategyId: unknown) => typeof strategyId === "string",
        ) &&
        executionReadiness.is_authorisation === false;
      const validBindings =
        bindings !== undefined &&
        bindings.account_id === accountId &&
        Number.isInteger(bindings.count) &&
        bindings.count >= 0 &&
        bindings.by_status !== null &&
        typeof bindings.by_status === "object" &&
        !Array.isArray(bindings.by_status) &&
        bindings.is_authorisation === false &&
        bindings.authoritative_body === "risk/governor.py" &&
        Array.isArray(bindings.bindings) &&
        bindings.count === bindings.bindings.length &&
        bindings.bindings.every(
          (row: unknown) =>
            row !== null &&
            typeof row === "object" &&
            !Array.isArray(row) &&
            typeof (row as Record<string, unknown>).account_id === "string" &&
            typeof (row as Record<string, unknown>).strategy_id === "string" &&
            typeof (row as Record<string, unknown>).variant_hash === "string" &&
            typeof (row as Record<string, unknown>).status === "string" &&
            typeof (row as Record<string, unknown>).in_registry === "boolean" &&
            ((row as Record<string, unknown>).registry_stage === null ||
              typeof (row as Record<string, unknown>).registry_stage ===
                "string"),
        );
      if (
        body.account_id !== accountId ||
        !["running", "stopped", "not_started"].includes(body.status) ||
        typeof body.running !== "boolean" ||
        !Array.isArray(body.symbols) ||
        !body.symbols.every((symbol: unknown) => typeof symbol === "string") ||
        !Number.isInteger(body.cycles) ||
        body.cycles < 0 ||
        worker === undefined ||
        !validBindings ||
        !validExecutionReadiness ||
        (body.positions_open !== null &&
          (!Number.isInteger(body.positions_open) || body.positions_open < 0)) ||
        (body.last_error !== null && typeof body.last_error !== "string") ||
        body.is_authorisation !== false ||
        body.trade_authority !== "risk/governor.py"
      ) {
        throw new Error("invalid account decision-desk response");
      }
      return {
        ok: true,
        data: body as AccountDecisionDeskView,
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  async bindAccountStrategy(
    accountId: string,
    strategyId: string,
  ): Promise<Envelope<AccountStrategyBindingsView>> {
    return putJson<AccountStrategyBindingsView>(
      `/accounts/${encodeURIComponent(accountId)}/bindings/${encodeURIComponent(strategyId)}`,
      {},
    );
  },
  async unbindAccountStrategy(
    accountId: string,
    strategyId: string,
    variantHash: string,
  ): Promise<Envelope<AccountStrategyBindingsView>> {
    const query = new URLSearchParams({ variant_hash: variantHash });
    return deleteJson<AccountStrategyBindingsView>(
      `/accounts/${encodeURIComponent(accountId)}/bindings/${encodeURIComponent(strategyId)}?${query.toString()}`,
    );
  },
  async startAccountDecisionDesk(
    accountId: string,
    payload: { symbols: string[]; timeframe: string; interval: number; paper: boolean },
  ): Promise<Envelope<AccountDecisionDeskView>> {
    return postJson<AccountDecisionDeskView>(
      `/accounts/${encodeURIComponent(accountId)}/decision-desk/start`,
      payload,
    );
  },
  async stopAccountDecisionDesk(
    accountId: string,
  ): Promise<Envelope<AccountDecisionDeskView>> {
    return postJson<AccountDecisionDeskView>(
      `/accounts/${encodeURIComponent(accountId)}/decision-desk/stop`,
      {},
    );
  },
  async getAccountRuntime(
    accountId: string,
  ): Promise<Envelope<Record<string, unknown>>> {
    if (!health.live) {
      return {
        ok: false,
        data: {},
        source: "mock",
        error: "API is not live — runtime state is unknown",
      };
    }
    try {
      const res = await authorizedFetch(
        `/accounts/${encodeURIComponent(accountId)}/runtime`,
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: await res.json(), source: "live" };
    } catch (e) {
      return { ok: false, data: {}, source: "mock", error: String(e) };
    }
  },
  async getAccountPositions(
    accountId: string,
  ): Promise<Envelope<Record<string, unknown>>> {
    if (!health.live) {
      return { ok: false, data: {}, source: "mock", error: "API is not live — positions are unknown" };
    }
    try {
      const res = await authorizedFetch(
        `/accounts/${encodeURIComponent(accountId)}/positions`,
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: await res.json(), source: "live" };
    } catch (e) {
      return { ok: false, data: {}, source: "mock", error: String(e) };
    }
  },
  async getLearningStats(): Promise<Envelope<LearningStatsView>> {
    if (!health.live) return { ok: true, data: { counts: {}, total: 0, distinct: 0 }, source: "mock" };
    try {
      const res = await authorizedFetch("/learning/stats");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const counts = (await res.json()) as Record<string, number>;
      return { ok: true, data: { counts, total: Object.values(counts).reduce((a, b) => a + b, 0), distinct: Object.keys(counts).length }, source: "live" };
    } catch (e) {
      return { ok: false, data: { counts: {}, total: 0, distinct: 0 }, source: "mock", error: String(e) };
    }
  },
  async getAudit(): Promise<Envelope<AuditEntry[]>> {
    if (!health.live) return { ok: true, data: mockAudit, source: "mock" };
    try {
      const res = await authorizedFetch("/audit?limit=100");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as Record<string, any>[];
      return { ok: true, data: raw.map(adaptAudit), source: "live" };
    } catch (e) {
      return { ok: false, data: [], source: "mock", error: String(e) };
    }
  },
  async getSubscriberPlan(): Promise<Envelope<SubscriberPlan>> {
    return resolve("plan", mockSubscriber, "/users/current/plan", {
      id: "",
      name: "",
      priceMonthly: 0,
      featureSet: [],
    });
  },
  async getAuthSession(): Promise<Envelope<AuthSessionView | null>> {
    if (!health.live) {
      return { ok: false, data: null, source: "mock", error: "API is offline" };
    }
    try {
      const res = await authorizedFetch("/auth/session");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as AuthSessionView,
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getRecommendations(): Promise<Envelope<Recommendation[]>> {
    return resolve("recommendations", mockRecommendations, "/recommendations", []);
  },
  async getChartTimeframes(): Promise<Envelope<ChartTimeframes>> {
    return resolve(
      "chartTimeframes",
      {
        symbols: ["EURUSD", "GBPUSD", "ETHUSD", "BTCUSD", "XAUUSD"],
        timeframes: ["M5", "M15", "H1"],
      },
      "/chart/timeframes",
      { symbols: [], timeframes: [] },
    );
  },
  async getChartContext(
    symbol: string,
    timeframe: string,
    bars = 300,
  ): Promise<Envelope<ChartContextResponse>> {
    try {
      const res = await authorizedFetch(
        `/chart/context?symbol=${encodeURIComponent(symbol)}&timeframe=${encodeURIComponent(timeframe)}&bars=${bars}`,
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as ChartContextResponse, source: "live" };
    } catch (e) {
      return {
        ok: false,
        data: {
          ok: false,
          symbol,
          timeframe,
          bars: 0,
          candles: [],
          context: null,
          mt5_status: { connected: false, attach_mode: null, last_error: null },
          cex_status: {
            venue: "binance", mode: "paper", live_armed: false, locked: false,
            gate_live_allowed: false, last_error: null,
            engine_running: false, engine_cycles: 0, engine_venue_locked: false,
            engine_last_errors: [],
          },
        },
        error: String(e),
        source: "mock",
      };
    }
  },
  async getChartExternalEvidence(
    symbol: string,
    limit = 5,
  ): Promise<Envelope<ChartExternalEvidenceResponse>> {
    try {
      const res = await authorizedFetch(
        `/chart/external-evidence?symbol=${encodeURIComponent(symbol)}&limit=${limit}`,
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as ChartExternalEvidenceResponse,
        source: "live",
      };
    } catch (e) {
      return {
        ok: false,
        data: {
          ok: false,
          symbol,
          macro_events: [],
          sentiment_snapshots: [],
          read_only: true,
          is_authorisation: false,
          trade_authority: "risk/governor.py",
          reason: "unavailable",
        },
        error: String(e),
        source: "mock",
      };
    }
  },
  async getChartEvents(
    symbol: string,
    timeframe: string,
    bars = 300,
  ): Promise<Envelope<ChartEventsResponse>> {
    try {
      const res = await authorizedFetch(
        `/chart/events?symbol=${encodeURIComponent(symbol)}&timeframe=${encodeURIComponent(timeframe)}&bars=${bars}`,
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as ChartEventsResponse, source: "live" };
    } catch (e) {
      return {
        ok: false,
        data: { ok: false, symbol, timeframe, bars: 0, count: 0, events: [] },
        error: String(e),
        source: "mock",
      };
    }
  },
  async getChartStrategies(symbol: string): Promise<Envelope<ChartStrategy[]>> {
    if (!health.live) return { ok: true, data: [], source: "mock" };
    try {
      const res = await authorizedFetch(
        `/chart/strategies?symbol=${encodeURIComponent(symbol)}`,
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as ChartStrategy[], source: "live" };
    } catch (e) {
      return { ok: false, data: [], source: "mock", error: String(e) };
    }
  },
  async getHealth(): Promise<Envelope<HealthView>> {
    const empty: HealthView = { status: "unknown", version: "" };
    if (!health.live) return { ok: false, data: empty, source: "mock" };
    try {
      const res = await authorizedFetch("/health");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as HealthView, source: "live" };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  async getSystemHealth(): Promise<Envelope<SystemHealthReport>> {
    const empty: SystemHealthReport = {
      ok: false,
      overall: "Disconnected",
      generated_at: "",
      governance: "",
      components: {},
    };
    if (!health.live) return { ok: false, data: mockSystemHealth, source: "mock" };
    if (systemHealthRequest) return systemHealthRequest;

    const request = (async (): Promise<Envelope<SystemHealthReport>> => {
      try {
        const res = await authorizedFetch("/system/health");
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return {
          ok: true,
          data: (await res.json()) as SystemHealthReport,
          source: "live",
        };
      } catch (e) {
        return { ok: false, data: empty, source: "mock", error: String(e) };
      }
    })();
    systemHealthRequest = request;
    try {
      return await request;
    } finally {
      if (systemHealthRequest === request) systemHealthRequest = null;
    }
  },
  // -- Cloud mirror (design §3): device-pushed display snapshots --------------
  // Read-only. The cloud never governs from these snapshots and there is no
  // write path back to the device. A missing payload reads as "no snapshot
  // yet", never as a silent zero.
  async getLabSummary(): Promise<Envelope<MirrorResponse<LabSummaryPayload>>> {
    const missing: MirrorResponse<LabSummaryPayload> = {
      ok: false, payload: null, received_at: null, state: "missing",
      provenance: "no lab summary published yet",
    };
    if (!health.live) return { ok: false, data: missing, source: "mock", error: "offline" };
    try {
      const res = await authorizedFetch("/mirror/lab-summary");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as MirrorResponse<LabSummaryPayload>, source: "live" };
    } catch (e) {
      return { ok: false, data: missing, source: "mock", error: String(e) };
    }
  },
  // Unified 10-USDT OKX model: one model for every OKX user, access by
  // each user's plan entitlements. Each user operates only their own
  // personal OKX account and sees only their own summary; read-only,
  // demo paper/shadow, learning propose-only, no orders.
  async getOkx10UsdtModel(): Promise<Envelope<Okx10UsdtModelView | null>> {
    if (!health.live) return { ok: false, data: null, source: "mock", error: "offline" };
    try {
      const res = await authorizedFetch("/models/okx-10usdt");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as Okx10UsdtModelView, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getVenueCandles(symbol: string, timeframe = "M15"): Promise<Envelope<MirrorResponse<VenueCandlesPayload>>> {
    const missing: MirrorResponse<VenueCandlesPayload> = {
      ok: false, payload: null, received_at: null, state: "missing",
      provenance: "no venue candles published yet",
    };
    if (!health.live) return { ok: false, data: missing, source: "mock", error: "offline" };
    try {
      const res = await authorizedFetch(
        `/mirror/venue-candles?symbol=${encodeURIComponent(symbol)}&timeframe=${encodeURIComponent(timeframe)}`,
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as MirrorResponse<VenueCandlesPayload>, source: "live" };
    } catch (e) {
      return { ok: false, data: missing, source: "mock", error: String(e) };
    }
  },
  // -- Go-live readiness (S12 controlled launch): evidence-only gate ---------
  async getLaunchReadiness(): Promise<Envelope<LaunchReadinessView>> {
    const empty: LaunchReadinessView = {
      present: false,
      ready: false,
      blocking: [],
      checks: [],
      note: "",
      is_authorisation: false,
      trade_authority: "",
    };
    if (!health.live) return { ok: false, data: empty, source: "mock" };
    try {
      const res = await authorizedFetch("/system/launch-readiness");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as LaunchReadinessView, source: "live" };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  // -- Developer Hub (row 756): catalogue generated by the registered API ----
  async getSystemRoutes(): Promise<Envelope<SystemRoutesView>> {
    const empty: SystemRoutesView = {
      ok: false,
      generated_at: "",
      title: "",
      api_version: "",
      counts: { operations: 0, paths: 0, methods: {} },
      tags: [],
      routes: [],
    };
    if (!health.live) return { ok: false, data: empty, source: "mock" };
    try {
      const res = await authorizedFetch("/system/routes");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as SystemRoutesView, source: "live" };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  // -- Developer Home (row 764): the measured gate run (verify_all) -----------
  async getVerification(): Promise<Envelope<VerificationView>> {
    const empty: VerificationView = {
      ok: false,
      present: false,
      generated_at: null,
      source: "",
      gates: {},
      summary: { gates_total: 0, passed: 0, failed: 0 },
    };
    if (!health.live) return { ok: false, data: empty, source: "mock" };
    try {
      const res = await authorizedFetch("/system/verification");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as VerificationView, source: "live" };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  // -- Roadmap Explorer (row 766): live from PROJECT_MAP.md -------------------
  async getRoadmap(): Promise<Envelope<RoadmapView>> {
    const empty: RoadmapView = {
      present: false,
      source: "",
      generated_at: null,
      counts: {
        phases: 0,
        milestones_total: 0,
        milestones_done: 0,
        milestones_open: 0,
        decision_rows: 0,
        open_work: 0,
        completed_work: 0,
      },
      phases: [],
      decision_log: [],
      open_work: [],
    };
    if (!health.live) return { ok: false, data: empty, source: "mock" };
    try {
      const res = await authorizedFetch("/roadmap/status");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as RoadmapView, source: "live" };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  // -- UX-14 Research Factory (row 768): one live read over the pipeline -----
  async getResearchFactory(): Promise<Envelope<ResearchFactoryView | null>> {
    if (!health.live) return { ok: false, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/research/factory");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as ResearchFactoryView,
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  // -- Evidence-Backed Growth (row 748): /research/growth --------------------
  async getResearchGrowth(): Promise<Envelope<GrowthView>> {
    const empty: GrowthView = {
      per_source: {},
      content_ready_markets: [],
      content_ready_by_anything: false,
      total_evidence: 0,
      total_packages: 0,
      claimed_by_no_evidence: false,
    };
    if (!health.live) return { ok: false, data: empty, source: "mock" };
    try {
      const res = await authorizedFetch("/research/growth");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as { growth?: GrowthView };
      return { ok: true, data: raw.growth ?? empty, source: "live" };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  // -- Research knowledge (row 749): /research/knowledge ---------------------
  async getResearchKnowledge(): Promise<Envelope<KnowledgeView>> {
    const empty: KnowledgeView = { total: 0, per_status: {}, cited_evidence_ids: 0, known_statuses: [] };
    if (!health.live) return { ok: false, data: empty, source: "mock" };
    try {
      const res = await authorizedFetch("/research/knowledge");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as { knowledge?: KnowledgeView };
      return { ok: true, data: raw.knowledge ?? empty, source: "live" };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  // -- Change Governance (audited change requests) ---------------------------
  async getChangeRequests(status?: ChangeStatus): Promise<Envelope<ChangeRequest[]>> {
    if (!health.live) {
      const rows = status ? mockChangeRequests.filter((c) => c.status === status) : mockChangeRequests;
      return { ok: true, data: rows, source: "mock" };
    }
    try {
      const q = status ? `?status=${encodeURIComponent(status)}` : "";
      const res = await authorizedFetch(`/governance/change-requests${q}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as { requests?: Record<string, any>[] };
      return { ok: true, data: (raw.requests ?? []).map(adaptChangeRequest), source: "live" };
    } catch (e) {
      return { ok: false, data: [], source: "mock", error: String(e) };
    }
  },
  async approveChangeRequest(id: string): Promise<Envelope<ChangeRequest>> {
    if (!health.live) {
      const row = mockChangeRequests.find((c) => c.id === id);
      if (row && row.status === "pending") {
        row.status = "approved";
        row.decidedBy = "admin";
        row.history.push("approved by admin");
      }
      return { ok: true, data: row ?? mockChangeRequests[0], source: "mock" };
    }
    const env = await postJson<ChangeRequest>(
      `/governance/change-requests/${encodeURIComponent(id)}/approve`,
      { decided_by: "operator" },
    );
    if (!env.ok) return env;
    return { ok: true, data: { ...env.data, status: "approved" }, source: "live" };
  },
  async denyChangeRequest(id: string, reason: string): Promise<Envelope<ChangeRequest>> {
    if (!health.live) {
      const row = mockChangeRequests.find((c) => c.id === id);
      if (row && row.status === "pending") {
        row.status = "denied";
        row.decidedBy = "admin";
        row.history.push(`denied by admin (${reason})`);
      }
      return { ok: true, data: row ?? mockChangeRequests[0], source: "mock" };
    }
    const env = await postJson<ChangeRequest>(
      `/governance/change-requests/${encodeURIComponent(id)}/deny`,
      { decided_by: "operator", reason },
    );
    if (!env.ok) return env;
    return { ok: true, data: { ...env.data, status: "denied" }, source: "live" };
  },
  // -- Live ops feed / copy engine ----------------------------------------
  async getOpsEvents(after = 0): Promise<Envelope<OpsEvent[]>> {
    if (!health.live) return { ok: true, data: mockOpsEvents, source: "mock" };
    try {
      const res = await authorizedFetch(`/ops/events?after=${after}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as { events?: Record<string, any>[] };
      return { ok: true, data: (raw.events ?? []).map(adaptOpsEvent), source: "live" };
    } catch (e) {
      return { ok: false, data: [], source: "mock", error: String(e) };
    }
  },
  async getCopyFollower(): Promise<Envelope<CopyFollower>> {
    const empty: CopyFollower = { decisionsConsumed: 0, cursor: 0, strategies: {}, overrides: [] };
    if (!health.live) return { ok: true, data: mockCopyFollower, source: "mock" };
    try {
      const res = await authorizedFetch("/ops/copy/follower");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as { portfolio: Record<string, any> };
      return { ok: true, data: adaptCopyFollower(raw.portfolio), source: "live" };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  // -- Research / Market Intelligence (rows 746-750) -------------------------
  async getResearchSources(): Promise<Envelope<ResearchSourceRow[]>> {
    if (!health.live) return { ok: true, data: [], source: "mock" };
    try {
      const res = await authorizedFetch("/research/sources");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as { sources?: Record<string, any>[] };
      return { ok: true, data: (raw.sources ?? []) as ResearchSourceRow[], source: "live" };
    } catch (e) {
      return { ok: false, data: [], source: "mock", error: String(e) };
    }
  },
  async getResearchQueue(status?: string): Promise<Envelope<ResearchQueueItem[]>> {
    if (!health.live) return { ok: true, data: [], source: "mock" };
    try {
      const q = status ? `?status=${encodeURIComponent(status)}` : "";
      const res = await authorizedFetch(`/research/queue${q}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as { items?: Record<string, any>[] };
      return { ok: true, data: (raw.items ?? []) as ResearchQueueItem[], source: "live" };
    } catch (e) {
      return { ok: false, data: [], source: "mock", error: String(e) };
    }
  },
  async enqueueResearchFromMarketEvidence(
    evidenceId: string,
    payload: ResearchMarketCandidateInput,
  ): Promise<Envelope<{ item: ResearchQueueItem; action: string }>> {
    return postJson(
      `/research/queue/from-market-evidence/${encodeURIComponent(evidenceId)}`,
      payload,
    );
  },
  async getResearchMarketAnalysis(
    evidenceId: string,
  ): Promise<Envelope<ResearchMarketAnalysis | null>> {
    if (!health.live) return { ok: false, data: null, source: "mock" };
    try {
      const res = await authorizedFetch(
        `/research/market-data/${encodeURIComponent(evidenceId)}/analysis`,
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as {
        analysis?: ResearchMarketAnalysis;
      };
      if (!raw.analysis) throw new Error("Market analysis payload was missing.");
      return { ok: true, data: raw.analysis, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getResearchQueueSummary(): Promise<Envelope<ResearchQueueSummary | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/research/queue/summary");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as { queue?: ResearchQueueSummary };
      return { ok: true, data: raw.queue ?? null, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getResearchPartners(kind?: string, status?: string): Promise<Envelope<EvidencePartnerRow[]>> {
    if (!health.live) return { ok: true, data: [], source: "mock" };
    try {
      const params = new URLSearchParams();
      if (kind) params.set("kind", kind);
      if (status) params.set("status", status);
      const qs = params.toString();
      const res = await authorizedFetch(`/research/partners${qs ? `?${qs}` : ""}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as { partners?: Record<string, any>[] };
      return { ok: true, data: (raw.partners ?? []) as EvidencePartnerRow[], source: "live" };
    } catch (e) {
      return { ok: false, data: [], source: "mock", error: String(e) };
    }
  },
  async getResearchPartnersSummary(): Promise<Envelope<ResearchPartnersSummary | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/research/partners/summary");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as ResearchPartnersSummary, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getEvidence(sourceKind?: string, minTrust?: number): Promise<Envelope<EvidenceRow[]>> {
    if (!health.live) return { ok: true, data: [], source: "mock" };
    try {
      const params = new URLSearchParams();
      if (sourceKind) params.set("source_kind", sourceKind);
      if (minTrust !== undefined) params.set("min_trust", String(minTrust));
      const qs = params.toString();
      const res = await authorizedFetch(`/evidence${qs ? `?${qs}` : ""}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as { evidence?: Record<string, any>[] };
      return { ok: true, data: (raw.evidence ?? []) as EvidenceRow[], source: "live" };
    } catch (e) {
      return { ok: false, data: [], source: "mock", error: String(e) };
    }
  },
  async getResearchTrust(): Promise<Envelope<TrustSummary | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/research/trust");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as { trust?: TrustSummary };
      return { ok: true, data: raw.trust ?? null, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getResearchPackages(): Promise<Envelope<ResearchPackageRow[]>> {
    if (!health.live) return { ok: true, data: [], source: "mock" };
    try {
      const res = await authorizedFetch("/research/packages");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as { packages?: Record<string, any>[] };
      return { ok: true, data: (raw.packages ?? []) as ResearchPackageRow[], source: "live" };
    } catch (e) {
      return { ok: false, data: [], source: "mock", error: String(e) };
    }
  },
  // -- User home band (row 755, UX-03): "Your Investment Intelligence" -------
  async getRegimeSnapshot(): Promise<Envelope<RegimeSnapshot[]>> {
    if (!health.live) return { ok: true, data: [], source: "mock" };
    try {
      const res = await authorizedFetch("/regime/state");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as Record<string, any>[];
      return {
        ok: true,
        data: raw.map((d) => ({
          symbol: String(d.symbol ?? ""),
          bars: Number(d.bars ?? 0),
          trades: Number(d.trades ?? 0),
          regime: String(d.regime ?? "unknown"),
        })),
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: [], source: "mock", error: String(e) };
    }
  },
  async getOpportunity(id: string): Promise<Envelope<OpportunityRow>> {
    const empty = {} as OpportunityRow;
    if (!health.live) return { ok: false, data: empty, source: "mock" };
    try {
      const res = await authorizedFetch(`/opportunities/${encodeURIComponent(id)}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as OpportunityRow, source: "live" };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  async getOpportunities(): Promise<Envelope<OpportunityRow[]>> {
    if (!health.live) return { ok: true, data: [], source: "mock" };
    try {
      const res = await authorizedFetch("/opportunities");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as Record<string, any>[];
      return { ok: true, data: raw as OpportunityRow[], source: "live" };
    } catch (e) {
      return { ok: false, data: [], source: "mock", error: String(e) };
    }
  },
  async getResearchSummary(): Promise<Envelope<ResearchSummaryView | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/research/summary");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as Record<string, any>;
      return {
        ok: true,
        data: {
          registered: Number(raw.registered ?? 0),
          validated: Number(raw.validated ?? 0),
          by_stage: (raw.by_stage ?? {}) as Record<string, number>,
          bottlenecks: (raw.bottlenecks ?? []) as { gate: string; fails: number; evaluated: number }[],
        },
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  // -- UX-04 Command Center (row 758): operational attention reads -----------
  async getResearchGates(): Promise<Envelope<ResearchGateRow[]>> {
    if (!health.live) return { ok: false, data: [], source: "mock" };
    try {
      const res = await authorizedFetch("/research/gates");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as ResearchGateRow[], source: "live" };
    } catch (e) {
      return { ok: false, data: [], source: "mock", error: String(e) };
    }
  },
  async getResearchPromotions(): Promise<Envelope<ResearchPromotionsView | null>> {
    if (!health.live) return { ok: false, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/research/promotions");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as ResearchPromotionsView, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getMonitoringDrift(): Promise<Envelope<DriftStatusView | null>> {
    if (!health.live) return { ok: false, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/monitoring/drift");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as DriftStatusView, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getLearningSplit(): Promise<Envelope<LearningSplitView | null>> {
    if (!health.live) return { ok: false, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/learning/split");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as LearningSplitView, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getMonitoringQuality(): Promise<Envelope<QualityStatusView | null>> {
    if (!health.live) return { ok: false, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/monitoring/quality");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as QualityStatusView, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getMonitoringReview(): Promise<Envelope<ReviewQueueView | null>> {
    if (!health.live) return { ok: false, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/monitoring/review");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as ReviewQueueView, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getAutonomousOpsStatus(): Promise<Envelope<AutonomousOpsStatusView | null>> {
    if (!health.live) return { ok: false, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/ops/autonomous/status");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as AutonomousOpsStatusView, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  // -- UX-06 Research Experience (row 760): missions + the intelligence router --
  async getResearchMissions(): Promise<Envelope<ResearchMissionsListView>> {
    if (!health.live) {
      return {
        ok: true,
        data: { missions: [], runner: null },
        source: "mock",
      };
    }
    try {
      const res = await authorizedFetch("/research/missions");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as Partial<ResearchMissionsListView>;
      return {
        ok: true,
        data: {
          missions: raw.missions ?? [],
          runner: raw.runner ?? null,
        },
        source: "live",
      };
    } catch (e) {
      return {
        ok: false,
        data: { missions: [], runner: null },
        source: "mock",
        error: String(e),
      };
    }
  },
  async getResearchMissionsSummary(): Promise<Envelope<MissionsSummaryView | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/research/missions/summary");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as { missions?: MissionsSummaryView };
      return { ok: true, data: raw.missions ?? null, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getResearchMissionRun(
    missionId: string,
  ): Promise<Envelope<ResearchMissionRunStatus | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const res = await authorizedFetch(
        `/research/missions/${encodeURIComponent(missionId)}/run`,
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as ResearchMissionRunStatus,
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async runResearchMission(
    missionId: string,
  ): Promise<Envelope<ResearchMissionRunView | null>> {
    const response = await postJson<{
      run: ResearchMissionRunView;
      created: boolean;
      action: string;
    }>(`/research/missions/${encodeURIComponent(missionId)}/run`, {
      confirm_model_processing: true,
    });
    if (!response.ok) return { ...response, data: null };
    return { ...response, data: response.data.run };
  },
  async getResearchIntelligence(): Promise<Envelope<IntelligenceRouterView | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/research/intelligence");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as { router?: IntelligenceRouterView };
      return { ok: true, data: raw.router ?? null, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  // -- UX-07 Strategy Builder (row 761): the user intake path ----------------
  async getIntakeBoard(): Promise<Envelope<IntakeEntry[]>> {
    if (!health.live) return { ok: true, data: [], source: "mock" };
    try {
      const res = await authorizedFetch("/strategies/intake");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = (await res.json()) as { entries?: Record<string, any>[] };
      return { ok: true, data: (raw.entries ?? []) as IntakeEntry[], source: "live" };
    } catch (e) {
      return { ok: false, data: [], source: "mock", error: String(e) };
    }
  },
  async proposeIntake(body: {
    description: string;
    asset?: string;
    family?: string;
  }): Promise<Envelope<{ entry: IntakeEntry }>> {
    return postJson("/strategies/intake", body);
  },
  async getOkxEquityInstruments(): Promise<Envelope<OkxEquityInstrument[]>> {
    if (!health.live) {
      return {
        ok: false,
        data: [],
        source: "mock",
        error: "The API must be reachable to read OKX market data.",
      };
    }
    try {
      const res = await authorizedFetch("/research/equities/okx/instruments");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const body = (await res.json()) as {
        instruments?: OkxEquityInstrument[];
      };
      return {
        ok: true,
        data: body.instruments ?? [],
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: [], source: "mock", error: String(e) };
    }
  },
  async getOkxEquityCandles(
    marketId: string,
    timeframe = "D1",
    limit = 60,
  ): Promise<Envelope<OkxEquityMarketWindow | null>> {
    if (!health.live) {
      return {
        ok: false,
        data: null,
        source: "mock",
        error: "The API must be reachable to read OKX market data.",
      };
    }
    try {
      const query = new URLSearchParams({
        inst_id: marketId,
        timeframe,
        limit: String(limit),
      });
      const res = await authorizedFetch(
        `/research/equities/okx/candles?${query.toString()}`,
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const body = (await res.json()) as {
        window?: OkxEquityMarketWindow;
      };
      return {
        ok: true,
        data: body.window ?? null,
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getOkxEquityDailyValidation(
    marketId: string,
    limit = 60,
  ): Promise<Envelope<OkxEquityResearchPreview | null>> {
    if (!health.live) {
      return {
        ok: false,
        data: null,
        source: "mock",
        error: "The API must be reachable to validate OKX daily bars.",
      };
    }
    try {
      const query = new URLSearchParams({
        inst_id: marketId,
        limit: String(limit),
      });
      const res = await authorizedFetch(
        `/research/equities/okx/daily-validation?${query.toString()}`,
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as OkxEquityResearchPreview,
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async captureOkxEquityDaily(
    marketId: string,
    limit = 60,
  ): Promise<Envelope<OkxEquityDailyCapture>> {
    const query = new URLSearchParams({
      inst_id: marketId,
      limit: String(limit),
    });
    return postJson<OkxEquityDailyCapture>(
      `/research/equities/okx/daily-capture?${query.toString()}`,
      {},
    );
  },
  // -- UX-08 Strategy Lab AI segment (row 762): DSPy + model registry --------
  async getDspyStatus(): Promise<Envelope<DspyStatusView | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/research/dspy/status");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as DspyStatusView,
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getDspyModels(): Promise<Envelope<DspyModelsView | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/research/dspy/models");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as DspyModelsView,
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getDspyRegistry(): Promise<Envelope<DspyRegistryView | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/research/dspy/registry");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as DspyRegistryView,
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getDspyGovernance(): Promise<Envelope<DspyGovernanceView | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/research/dspy/governance");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as DspyGovernanceView,
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getWorkforceSeats(): Promise<Envelope<WorkforceSeatsView | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/workforce/seats");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as WorkforceSeatsView,
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getWorkforceProposals(): Promise<Envelope<WorkforceProposalsView | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/workforce/proposals");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as WorkforceProposalsView,
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getDeveloperPolicy(): Promise<Envelope<DeveloperPolicyView | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/developer/policy");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as DeveloperPolicyView,
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getDeveloperTokens(): Promise<Envelope<DeveloperTokensView | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/developer/tokens");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as DeveloperTokensView,
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  // -- UX-09 XTAIG Economy (row 763): payments / service access --------------
  async getPaymentsStatus(): Promise<Envelope<PaymentsStatusView | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/payments/status");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as PaymentsStatusView,
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getPaymentProviders(): Promise<Envelope<PaymentProvidersView | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/payments/providers");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as PaymentProvidersView,
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getWallet(userId: string): Promise<Envelope<WalletView | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const res = await authorizedFetch(
        `/payments/wallet/${encodeURIComponent(userId)}`,
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as WalletView,
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getProducts(userId?: string): Promise<Envelope<ProductsView | null>> {
    if (!health.live) return { ok: true, data: null, source: "mock" };
    try {
      const query = userId ? `?user_id=${encodeURIComponent(userId)}` : "";
      const res = await authorizedFetch(`/payments/products${query}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as ProductsView,
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },

  // -- Accounts (Phase F onboarding) ---------------------------------------
  // Direct registration is explicitly unverified. The backend requires an
  // active subscription plus CAN_TRADE and resolves ownership from the session.
  async getEntitlementsStatus(): Promise<Envelope<EntitlementsStatus | null>> {
    if (!health.live) {
      return { ok: false, data: null, source: "mock", error: "API is not live" };
    }
    try {
      const res = await authorizedFetch("/entitlements/status");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: await res.json(), source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getAccounts(): Promise<Envelope<AccountRow[]>> {
    if (!health.live) return { ok: true, data: mockAccounts, source: "mock" };
    try {
      const res = await authorizedFetch("/accounts");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const body = (await res.json()) as unknown;
      const rows = (
        Array.isArray(body) ? body : ((body as Record<string, unknown>)?.accounts ?? [])
      ) as AccountRow[];
      return { ok: true, data: rows, source: "live" };
    } catch (e) {
      return { ok: false, data: [], source: "mock", error: String(e) };
    }
  },
  async registerAccount(input: {
    venue: string;
    venue_login: string;
    venue_server?: string;
    account_kind?: string;
    provider?: string;
    provider_product_type?: string;
    tournament_template_id?: string;
    display_name?: string;
    venue_currency?: string;
  }): Promise<Envelope<AccountRegistrationResult>> {
    return postJson<AccountRegistrationResult>("/accounts", {
      venue_server: "",
      display_name: "",
      venue_currency: "",
      ...input,
    });
  },
  // Orchestrated MT5 registration (POST /accounts/mt5/register): the
  // website form's single entry point. The browser sends login +
  // password + account type, plus the derived window for a
  // competition or the chosen server for an ordinary account; the
  // server derives provider, program, policy and size and performs
  // the whole registration. Never grants live consent, binds a
  // strategy, or starts an engine; a registered account stays
  // monitoring-only until those separate, governed steps happen.
  async registerMt5Account(input: {
    login: string;
    password: string;
    account_type: Mt5AccountType;
    server?: string;
    effective_from?: string;
    effective_until?: string | null;
  }): Promise<Envelope<Mt5RegistrationResult>> {
    return postJson<Mt5RegistrationResult>("/accounts/mt5/register", {
      login: input.login,
      password: input.password,
      account_type: input.account_type,
      ...(input.account_type === "ordinary"
        ? { server: input.server ?? "" }
        : {
            effective_from: input.effective_from,
            ...(input.effective_until
              ? { effective_until: input.effective_until }
              : {}),
          }),
    });
  },
  // The known MT5 servers the unified form offers for an ordinary
  // account (GET /accounts/mt5/servers). One server-side list; a
  // free-text server is verified server-side at registration.
  async getMt5KnownServers(): Promise<
    Envelope<{ servers: KnownMt5Server[]; account_types: string[] }>
  > {
    if (!health.live) {
      return {
        ok: false,
        data: { servers: [], account_types: [] },
        source: "mock",
        error: "API is not live",
      };
    }
    try {
      const res = await authorizedFetch("/accounts/mt5/servers");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: await res.json(), source: "live" };
    } catch (e) {
      return {
        ok: false,
        data: { servers: [], account_types: [] },
        source: "mock",
        error: String(e),
      };
    }
  },
  async setAccountCredentials(
    accountId: string,
    credentials: Record<string, string>,
  ): Promise<Envelope<CredentialStatus>> {
    if (!health.live) {
      return { ok: false, data: {} as CredentialStatus, source: "mock", error: "backend not reachable; credentials were not sent" };
    }
    try {
      const res = await fetch(
        `${baseUrl}/accounts/${encodeURIComponent(accountId)}/credentials`,
        {
          method: "PUT",
          headers: {
            Accept: "application/json",
            "Content-Type": "application/json",
            ...bearerHeaders(),
          },
          body: JSON.stringify(credentials),
          signal: AbortSignal.timeout(20000),
        },
      );
      if (res.status === 401) {
        dropSession();
        throw new Error("HTTP 401 — session refused; sign in again");
      }
      if (!res.ok) {
        const detail = await res
          .json()
          .then((b) => refusalText(b && (b.detail ?? b.reason ?? b)))
          .catch(() => undefined);
        throw new Error(detail ? `HTTP ${res.status} — ${detail}` : `HTTP ${res.status}`);
      }
      // The route returns the status under `status`; the fields under `fields`.
      const body = (await res.json()) as { status?: CredentialStatus; fields?: Record<string, boolean> };
      return { ok: true, data: (body.status ?? (body as unknown as CredentialStatus)), source: "live" };
    } catch (e) {
      return { ok: false, data: {} as CredentialStatus, source: "mock", error: String(e) };
    }
  },
  async getAccountCredentialStatus(accountId: string): Promise<Envelope<CredentialStatus>> {
    if (!health.live) {
      const mock = mockAccounts.find((a) => a.account_id === accountId);
      return { ok: true, data: mock?.credentials as CredentialStatus, source: "mock" };
    }
    try {
      const res = await authorizedFetch(
        `/accounts/${encodeURIComponent(accountId)}/credentials`,
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const body = (await res.json()) as { credentials?: CredentialStatus };
      return {
        ok: true,
        data: (body.credentials ?? (body as unknown as CredentialStatus)),
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: {} as CredentialStatus, source: "mock", error: String(e) };
    }
  },
  async getAccountLiveAuthorization(
    accountId: string,
  ): Promise<Envelope<AccountLiveAuthorizationStatus>> {
    if (!health.live) {
      return {
        ok: false,
        data: { account_id: accountId, authorized: false },
        source: "mock",
        error: "API is not live — account authorization is unknown",
      };
    }
    try {
      const res = await authorizedFetch(
        `/accounts/${encodeURIComponent(accountId)}/live-authorization`,
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as AccountLiveAuthorizationStatus,
        source: "live",
      };
    } catch (e) {
      return {
        ok: false,
        data: { account_id: accountId, authorized: false },
        source: "mock",
        error: String(e),
      };
    }
  },
  async getAccountRiskPolicy(
    accountId: string,
  ): Promise<Envelope<AccountRiskProfileView>> {
    if (!health.live) {
      return {
        ok: false,
        data: {} as AccountRiskProfileView,
        source: "mock",
        error: "API is not live — account risk policy is unknown",
      };
    }
    try {
      const res = await authorizedFetch(
        `/accounts/${encodeURIComponent(accountId)}/risk-policy`,
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as AccountRiskProfileView,
        source: "live",
      };
    } catch (e) {
      return {
        ok: false,
        data: {} as AccountRiskProfileView,
        source: "mock",
        error: String(e),
      };
    }
  },
  async updateAccountRiskPolicy(
    accountId: string,
    changes: Partial<AccountRiskPolicyLimits>,
  ): Promise<Envelope<AccountRiskProfileView>> {
    return putJson<AccountRiskProfileView>(
      `/accounts/${encodeURIComponent(accountId)}/risk-policy`,
      changes,
    );
  },
  async resetAccountRiskPolicy(
    accountId: string,
    confirmDropOnePositionOnly = false,
  ): Promise<Envelope<AccountRiskProfileView>> {
    // The one-position guard survives a reset unless the caller
    // confirms dropping it explicitly (decided 2026-12-03).
    const query = confirmDropOnePositionOnly
      ? "?confirm_drop_one_position_only=true"
      : "";
    return deleteJson<AccountRiskProfileView>(
      `/accounts/${encodeURIComponent(accountId)}/risk-policy${query}`,
    );
  },
  async getAccountTradingWindows(
    accountId: string,
  ): Promise<Envelope<AccountTradingWindowsView>> {
    if (!health.live) {
      return {
        ok: false,
        data: {} as AccountTradingWindowsView,
        source: "mock",
        error: "API is not live — trading windows are unknown",
      };
    }
    try {
      const res = await authorizedFetch(
        `/accounts/${encodeURIComponent(accountId)}/trading-windows`,
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as AccountTradingWindowsView,
        source: "live",
      };
    } catch (e) {
      return {
        ok: false,
        data: {} as AccountTradingWindowsView,
        source: "mock",
        error: String(e),
      };
    }
  },
  async updateAccountTradingWindows(
    accountId: string,
    changes: Partial<Omit<AccountTradingWindows, "mode">>,
  ): Promise<Envelope<AccountTradingWindowsView>> {
    return putJson<AccountTradingWindowsView>(
      `/accounts/${encodeURIComponent(accountId)}/trading-windows`,
      changes,
    );
  },
  // Re-verify stored MT5 credentials through the device identity
  // probe (POST /accounts/{id}/verify-identity): the exit path from
  // the declared stored_unverified state. Grants no consent and
  // starts no worker.
  async verifyAccountIdentity(
    accountId: string,
  ): Promise<Envelope<Record<string, unknown>>> {
    return postJson<Record<string, unknown>>(
      `/accounts/${encodeURIComponent(accountId)}/verify-identity`,
      {},
    );
  },
  async grantAccountLiveAuthorization(
    accountId: string,
  ): Promise<Envelope<AccountLiveAuthorizationStatus>> {
    return putJson<AccountLiveAuthorizationStatus>(
      `/accounts/${encodeURIComponent(accountId)}/live-authorization`,
      { consent: true },
    );
  },
  async revokeAccountLiveAuthorization(
    accountId: string,
  ): Promise<Envelope<AccountLiveAuthorizationStatus>> {
    return deleteJson<AccountLiveAuthorizationStatus>(
      `/accounts/${encodeURIComponent(accountId)}/live-authorization`,
    );
  },
  // -- Phase 1 live-trading bridge (bundle §3) ---------------------------
  // The device is the source of truth: the site reads the device-pushed
  // snapshot here, never the cloud's own authorization row. Grant/revoke
  // are deferred requests: the site records, the device verifies MT5
  // identity and reports the outcome back.
  async getLiveTradingSnapshot(
    accountId: string,
  ): Promise<Envelope<LiveTradingSnapshotEnvelope>> {
    if (!health.live) {
      return {
        ok: false,
        data: {
          account_id: accountId, state: "missing", fresh: false,
          max_age_seconds: 300, snapshot: null, received_at: null,
          source: null,
        },
        source: "mock",
        error: "API is not live — device live-trading state is unknown",
      };
    }
    try {
      const res = await authorizedFetch(
        `/live-state/snapshots/${encodeURIComponent(accountId)}`,
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as LiveTradingSnapshotEnvelope,
        source: "live",
      };
    } catch (e) {
      return {
        ok: false,
        data: {
          account_id: accountId, state: "missing", fresh: false,
          max_age_seconds: 300, snapshot: null, received_at: null,
          source: null,
        },
        source: "mock",
        error: String(e),
      };
    }
  },
  async requestLiveAuthorization(
    accountId: string,
    kind: "grant" | "revoke",
  ): Promise<Envelope<LiveGrantRequest>> {
    return postJson<LiveGrantRequest>(
      `/accounts/${encodeURIComponent(accountId)}/live-authorization/requests`,
      { kind, consent: true },
    );
  },
  async getLiveAuthorizationRequests(
    accountId: string,
  ): Promise<Envelope<{ account_id: string; requests: LiveGrantRequest[] }>> {
    if (!health.live) {
      return {
        ok: false,
        data: { account_id: accountId, requests: [] },
        source: "mock",
        error: "API is not live — live-authorization requests are unknown",
      };
    }
    try {
      const res = await authorizedFetch(
        `/accounts/${encodeURIComponent(accountId)}/live-authorization/requests`,
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as {
          account_id: string; requests: LiveGrantRequest[];
        },
        source: "live",
      };
    } catch (e) {
      return {
        ok: false,
        data: { account_id: accountId, requests: [] },
        source: "mock",
        error: String(e),
      };
    }
  },
  async deleteAccount(accountId: string): Promise<Envelope<Record<string, unknown>>> {
    return deleteJson<Record<string, unknown>>(
      `/accounts/${encodeURIComponent(accountId)}`,
    );
  },

  // -- Smart Account Onboarding --------------------------------------------
  // The one wizard for every account. `discover` is read-only and asks only for
  // what memory/catalogs cannot answer; `scan` verifies with a read-only probe
  // and returns an evidence report; `approve` adds the account row. Approval
  // never arms trading and never writes the vault -- credentials stay a
  // separate, gated `setAccountCredentials` call.
  async onboardingPolicy(): Promise<
    Envelope<{
      ok: boolean;
      probe_environment: { mt5_enabled: boolean; cex_enabled: boolean };
      tournament_templates: OnboardingTournamentTemplate[];
      scan_ttl_seconds: number;
      guarantees: Record<string, boolean>;
      is_authorisation: boolean;
      trade_authority: string;
    }>
  > {
    if (!health.live) {
      return {
        ok: true,
        data: {
          ok: true,
          probe_environment: { mt5_enabled: false, cex_enabled: true },
          tournament_templates: [],
          scan_ttl_seconds: 1800,
          guarantees: {},
          is_authorisation: false,
          trade_authority: "risk/governor.py",
        },
        source: "mock",
      };
    }
    try {
      const res = await authorizedFetch("/accounts/onboarding/policy");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: await res.json(), source: "live" };
    } catch (e) {
      return {
        ok: false,
        data: {
          ok: false,
          probe_environment: { mt5_enabled: false, cex_enabled: false },
          tournament_templates: [],
          scan_ttl_seconds: 0,
          guarantees: {},
          is_authorisation: false,
          trade_authority: "risk/governor.py",
        },
        source: "mock",
        error: String(e),
      };
    }
  },
  async onboardingDiscover(input: {
    source: string;
    account_kind: string;
    hint?: string;
    venue?: string;
  }): Promise<Envelope<OnboardingDiscovery>> {
    return postJson<OnboardingDiscovery>("/accounts/onboarding/discover", input);
  },
  async onboardingScan(input: {
    source: string;
    account_kind: string;
    venue: string;
    provider?: string;
    provider_product_type?: string;
    tournament_template_id?: string;
    login: string;
    server?: string;
    display_name?: string;
    credentials: Record<string, string>;
  }): Promise<Envelope<OnboardingScanView>> {
    return postJson<OnboardingScanView>("/accounts/onboarding/scan", input);
  },
  async getChallengePolicies(provider: string, program: string): Promise<Envelope<{
    detail: ChallengePolicyRecord[];
  }>> {
    const empty = { detail: [] as ChallengePolicyRecord[] };
    if (!health.live) {
      return { ok: false, data: empty, source: "mock", error: "API is not live" };
    }
    try {
      const qs = new URLSearchParams({ provider, program, detail: "1" });
      const res = await authorizedFetch(`/challenge/policies?${qs.toString()}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: await res.json(), source: "live" };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  async getForTradersPublicReference(): Promise<Envelope<ForTradersPublicReference>> {
    const empty = {} as ForTradersPublicReference;
    if (!health.live) {
      return { ok: false, data: empty, source: "mock", error: "API is not live" };
    }
    try {
      const res = await authorizedFetch(
        "/challenge/providers/fortraders/public-reference",
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: await res.json(), source: "live" };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  async getForTradersAccountCatalog(): Promise<Envelope<ForTradersAccountCatalog>> {
    const empty = {
      ok: false,
      provider: "For Traders",
      reviewed_at: "",
      reference_scope: "curated_public_product_catalog" as const,
      account_types: [],
      sources: [],
      is_authorisation: false as const,
      trade_authority: "risk/governor.py" as const,
    };
    if (!health.live) {
      return { ok: false, data: empty, source: "mock", error: "API is not live" };
    }
    try {
      const res = await authorizedFetch(
        "/challenge/providers/fortraders/account-catalog",
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: await res.json(), source: "live" };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  async registerChallengePolicy(input: ChallengePolicyRegistration): Promise<Envelope<Record<string, unknown>>> {
    return postJson<Record<string, unknown>>("/challenge/policies", input);
  },
  async getChallengeOperatorDefaults(accountType = ""): Promise<Envelope<Record<string, unknown>>> {
    const empty = { defaults: {} as Record<string, unknown> };
    if (!health.live) {
      return { ok: false, data: empty, source: "mock", error: "API is not live" };
    }
    try {
      const qs = accountType ? `?account_type=${encodeURIComponent(accountType)}` : "";
      const res = await authorizedFetch(`/challenge/operator-defaults${qs}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: await res.json(), source: "live" };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  async updateChallengeOperatorDefaults(input: Record<string, unknown>): Promise<Envelope<Record<string, unknown>>> {
    return postJson<Record<string, unknown>>("/challenge/operator-defaults", input);
  },
  async getChallengePrograms(): Promise<Envelope<{ bindings: ChallengeProgramBinding[] }>> {
    const empty = { bindings: [] as ChallengeProgramBinding[] };
    if (!health.live) {
      return { ok: false, data: empty, source: "mock", error: "API is not live" };
    }
    try {
      const res = await authorizedFetch("/challenge/programs");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: await res.json(), source: "live" };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  async getAccountChallenge(accountId: string): Promise<Envelope<AccountChallengeView>> {
    const empty = {} as AccountChallengeView;
    if (!health.live) {
      return { ok: false, data: empty, source: "mock", error: "API is not live" };
    }
    try {
      const res = await authorizedFetch(
        `/accounts/${encodeURIComponent(accountId)}/challenge`,
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: await res.json(), source: "live" };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  async bindAccountChallenge(input: {
    account_id: string;
    provider: string;
    program: string;
    source: string;
    replace?: boolean;
    reason?: string;
  }): Promise<Envelope<Record<string, unknown>>> {
    return postJson<Record<string, unknown>>(
      `/accounts/${encodeURIComponent(input.account_id)}/challenge-binding`,
      {
        provider: input.provider,
        program: input.program,
        source: input.source,
        replace: input.replace,
        reason: input.reason,
      },
    );
  },
  async unbindAccountChallenge(input: {
    account_id: string;
    reason: string;
  }): Promise<Envelope<Record<string, unknown>>> {
    return postJson<Record<string, unknown>>(
      `/accounts/${encodeURIComponent(input.account_id)}/challenge-binding/unbind`,
      { reason: input.reason },
    );
  },
  async declareAccountChallengeBaseline(input: {
    account_id: string;
    start_equity: number;
    source: string;
    verified: boolean;
    replace_existing?: boolean;
    reason?: string;
  }): Promise<Envelope<Record<string, unknown>>> {
    return postJson<Record<string, unknown>>(
      `/accounts/${encodeURIComponent(input.account_id)}/challenge-baseline`,
      {
        start_equity: input.start_equity,
        source: input.source,
        verified: input.verified,
        replace_existing: input.replace_existing,
        reason: input.reason,
      },
    );
  },
  // Governed challenge state controls. These are thin wrappers over guarded
  // routes: the server remains the only authority, and every caller must
  // re-read the authoritative status after a successful mutation.
  async getChallengeBaseline(
    accountId: string,
  ): Promise<Envelope<Record<string, unknown>>> {
    if (!health.live) {
      return { ok: false, data: {}, source: "mock", error: "API is not live — baseline is unknown" };
    }
    try {
      const res = await authorizedFetch(
        `/challenge/accounts/${encodeURIComponent(accountId)}/baseline`,
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: await res.json(), source: "live" };
    } catch (e) {
      return { ok: false, data: {}, source: "mock", error: String(e) };
    }
  },
  async withdrawChallengeBaseline(
    accountId: string,
    reason: string,
  ): Promise<Envelope<Record<string, unknown>>> {
    return postJson<Record<string, unknown>>(
      `/challenge/accounts/${encodeURIComponent(accountId)}/baseline/withdraw`,
      { reason },
    );
  },
  async transitionChallengeState(input: {
    account_id: string;
    state: string;
    reason: string;
  }): Promise<Envelope<Record<string, unknown>>> {
    return postJson<Record<string, unknown>>(
      `/challenge/accounts/${encodeURIComponent(input.account_id)}/state`,
      { state: input.state, reason: input.reason },
    );
  },
  async recoverChallengeAccount(input: {
    account_id: string;
    reason: string;
    authorized_by: string;
    conditions_met?: Record<string, unknown>;
  }): Promise<Envelope<Record<string, unknown>>> {
    return postJson<Record<string, unknown>>(
      `/challenge/accounts/${encodeURIComponent(input.account_id)}/recover`,
      { reason: input.reason, authorized_by: input.authorized_by,
        conditions_met: input.conditions_met },
    );
  },
  // MT5 terminal / engine surface. Read helpers fail closed; mutations never
  // flip local "connected/running" state — re-read the authoritative status.
  async getMt5Status(): Promise<Envelope<Record<string, unknown>>> {
    if (!health.live) {
      return { ok: false, data: {}, source: "mock", error: "API is not live — MT5 status is unknown" };
    }
    try {
      const res = await authorizedFetch("/mt5/status");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: await res.json(), source: "live" };
    } catch (e) {
      return { ok: false, data: {}, source: "mock", error: String(e) };
    }
  },
  async getMt5Engine(): Promise<Envelope<Record<string, unknown>>> {
    if (!health.live) {
      return { ok: false, data: {}, source: "mock", error: "API is not live — engine status is unknown" };
    }
    try {
      const res = await authorizedFetch("/mt5/engine");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: await res.json(), source: "live" };
    } catch (e) {
      return { ok: false, data: {}, source: "mock", error: String(e) };
    }
  },
  async getMt5Positions(): Promise<Envelope<Record<string, unknown>>> {
    if (!health.live) {
      return { ok: false, data: {}, source: "mock", error: "API is not live — positions are unknown" };
    }
    try {
      const res = await authorizedFetch("/mt5/positions");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: await res.json(), source: "live" };
    } catch (e) {
      return { ok: false, data: {}, source: "mock", error: String(e) };
    }
  },
  async mt5Connect(): Promise<Envelope<Record<string, unknown>>> {
    return postJson<Record<string, unknown>>("/mt5/connect", {});
  },
  async mt5Sync(): Promise<Envelope<Record<string, unknown>>> {
    return postJson<Record<string, unknown>>("/mt5/sync", {});
  },
  async mt5Watcher(input: Record<string, unknown>): Promise<Envelope<Record<string, unknown>>> {
    return postJson<Record<string, unknown>>("/mt5/watcher", input);
  },
  async mt5EngineStart(input: {
    account_id: string;
    interval?: number;
    symbols?: string[];
  }): Promise<Envelope<Record<string, unknown>>> {
    return postJson<Record<string, unknown>>("/mt5/engine/start", input);
  },
  async mt5EngineStop(): Promise<Envelope<Record<string, unknown>>> {
    return postJson<Record<string, unknown>>("/mt5/engine/stop", {});
  },
  async onboardingApprove(input: {
    scan_id: string;
    acknowledge_unverified?: boolean;
    display_name?: string;
  }): Promise<Envelope<OnboardingApproval>> {
    return postJson<OnboardingApproval>("/accounts/onboarding/approve", input);
  },
  async onboardingServers(
    source = "",
    hint = "",
  ): Promise<Envelope<{ ok: boolean; servers: OnboardingServerMemory[]; count: number }>> {
    if (!health.live) {
      return { ok: true, data: { ok: true, servers: [], count: 0 }, source: "mock" };
    }
    try {
      const qs = new URLSearchParams();
      if (source) qs.set("source", source);
      if (hint) qs.set("hint", hint);
      const res = await authorizedFetch(`/accounts/onboarding/servers?${qs.toString()}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: await res.json(), source: "live" };
    } catch (e) {
      return {
        ok: false,
        data: { ok: false, servers: [], count: 0 },
        source: "mock",
        error: String(e),
      };
    }
  },

  // -- Commercial offers (Phase G) -----------------------------------------
  // The operator routes (create/update/status) are gated by the acting
  // principal's entitlement; the client routes (available/redeem/redemptions)
  // resolve the user from the session and take no user id, so the UI never
  // sends one. A redemption is idempotent and fail-closed -- the response's
  // `status` ("granted" | "pending" | "declined" | "failed") is the honest
  // outcome, never a boolean the caller invents.
  async getOffers(): Promise<Envelope<OfferRow[]>> {
    if (!health.live) return { ok: true, data: mockOffers, source: "mock" };
    try {
      const res = await authorizedFetch("/offers");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const body = (await res.json()) as { offers?: OfferRow[] };
      return { ok: true, data: body.offers ?? [], source: "live" };
    } catch (e) {
      return { ok: false, data: [], source: "mock", error: String(e) };
    }
  },
  async createOffer(input: {
    title: string;
    provider_id: string;
    grant_kind: string;
    grant_ref: string;
    referral_code?: string;
    conditions?: Record<string, unknown>;
    starts_at?: number;
    ends_at?: number;
    max_redemptions?: number;
    note?: string;
  }): Promise<Envelope<{ ok: boolean; offer: OfferRow }>> {
    return postJson<{ ok: boolean; offer: OfferRow }>("/offers", {
      referral_code: "",
      conditions: {},
      starts_at: 0,
      ends_at: 0,
      max_redemptions: 0,
      note: "",
      ...input,
    });
  },
  async updateOffer(
    offerId: string,
    fields: Record<string, unknown>,
  ): Promise<Envelope<{ ok: boolean; offer: OfferRow }>> {
    return putJson<{ ok: boolean; offer: OfferRow }>(
      `/offers/${encodeURIComponent(offerId)}`,
      fields,
    );
  },
  async setOfferStatus(
    offerId: string,
    status: string,
  ): Promise<Envelope<{ ok: boolean; offer: OfferRow }>> {
    return postJson<{ ok: boolean; offer: OfferRow }>(
      `/offers/${encodeURIComponent(offerId)}/status`,
      { status },
    );
  },
  async getAvailableOffers(): Promise<Envelope<AvailableOffersView>> {
    if (!health.live) {
      return { ok: true, data: mockAvailableOffers, source: "mock" };
    }
    try {
      const res = await authorizedFetch("/offers/available");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as AvailableOffersView, source: "live" };
    } catch (e) {
      return { ok: false, data: null as unknown as AvailableOffersView, source: "mock", error: String(e) };
    }
  },
  async redeemOffer(offerId: string): Promise<Envelope<RedeemResult>> {
    return postJson<RedeemResult>(
      `/offers/${encodeURIComponent(offerId)}/redeem`,
      undefined,
    );
  },
  async getMyRedemptions(): Promise<Envelope<RedemptionsView>> {
    if (!health.live) {
      return { ok: true, data: mockRedemptions, source: "mock" };
    }
    try {
      const res = await authorizedFetch("/me/redemptions");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as RedemptionsView, source: "live" };
    } catch (e) {
      return { ok: false, data: null as unknown as RedemptionsView, source: "mock", error: String(e) };
    }
  },
  async getOfferReferralLink(
    offerId: string,
  ): Promise<Envelope<{ ok: boolean; attribution: Record<string, unknown> }>> {
    return postJson<{ ok: boolean; attribution: Record<string, unknown> }>(
      `/offers/${encodeURIComponent(offerId)}/referral-link`,
      undefined,
    );
  },
  async requestOfferVerification(
    offerId: string,
  ): Promise<Envelope<{ ok: boolean; attribution: Record<string, unknown> }>> {
    return postJson<{ ok: boolean; attribution: Record<string, unknown> }>(
      `/offers/${encodeURIComponent(offerId)}/verification-request`,
      undefined,
    );
  },
  async setOfferReminderConsent(
    attributionId: string,
    enabled: boolean,
  ): Promise<Envelope<{
    ok: boolean;
    reminder: { enabled: boolean; status: string; send_after: number };
  }>> {
    return putJson(
      `/offers/attributions/${encodeURIComponent(attributionId)}/reminder-consent`,
      { enabled },
    );
  },
  async getOfferAttributionReviews(): Promise<
    Envelope<OfferAttributionReviewsView>
  > {
    if (!health.live) {
      return {
        ok: false,
        data: null as unknown as OfferAttributionReviewsView,
        source: "mock",
        error: "API is offline",
      };
    }
    try {
      const res = await authorizedFetch("/offers/attributions/review");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as OfferAttributionReviewsView,
        source: "live",
      };
    } catch (e) {
      return {
        ok: false,
        data: null as unknown as OfferAttributionReviewsView,
        source: "mock",
        error: String(e),
      };
    }
  },
  async reviewOfferAttribution(
    attributionId: string,
    approved: boolean,
  ): Promise<Envelope<{
    ok: boolean;
    attribution: Record<string, unknown>;
    notification?: { queued: boolean; reason?: string };
  }>> {
    return postJson<{
      ok: boolean;
      attribution: Record<string, unknown>;
      notification?: { queued: boolean; reason?: string };
    }>(
      `/offers/attributions/${encodeURIComponent(attributionId)}/review`,
      { approved },
    );
  },
  async getMyOfferAttributions(): Promise<
    Envelope<{ ok: boolean; attributions: Record<string, unknown>[] }>
  > {
    if (!health.live) {
      return { ok: true, data: { ok: true, attributions: [] }, source: "mock" };
    }
    try {
      const res = await authorizedFetch("/offers/attributions/me");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as { ok: boolean; attributions: Record<string, unknown>[] },
        source: "live",
      };
    } catch (e) {
      return {
        ok: false,
        data: { ok: true, attributions: [] },
        source: "mock",
        error: String(e),
      };
    }
  },
  async getForTradersAffiliateTracking(): Promise<
    Envelope<ForTradersAffiliateTrackingView>
  > {
    if (!health.live) {
      return {
        ok: false,
        data: null as unknown as ForTradersAffiliateTrackingView,
        source: "mock",
        error: "API is offline",
      };
    }
    try {
      const res = await authorizedFetch("/fortraders/affiliate-tracking");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const payload = (await res.json()) as Omit<
        ForTradersAffiliateTrackingView,
        "share_url" | "share_url_error"
      >;
      let shareUrl = "";
      let shareUrlError = "";
      try {
        const base = new URL(getApiBaseUrl());
        if (
          base.protocol !== "https:" ||
          ["localhost", "127.0.0.1", "::1"].includes(base.hostname)
        ) {
          shareUrlError = "public_https_api_required";
        } else {
          shareUrl = new URL(payload.redirect_path, base).toString();
        }
      } catch {
        shareUrlError = "public_api_url_invalid";
      }
      return {
        ok: true,
        data: {
          ...payload,
          share_url: shareUrl,
          ...(shareUrlError ? { share_url_error: shareUrlError } : {}),
        },
        source: "live",
      };
    } catch (e) {
      return {
        ok: false,
        data: null as unknown as ForTradersAffiliateTrackingView,
        source: "mock",
        error: String(e),
      };
    }
  },

  // -- Reverse Engineering Agent (research/rea) ----------------------------
  // REA is an investigation seat. These reads/writes only ever touch the
  // registered /rea/* routes; investigations open jobs and observation reviews
  // record operator dispositions. Every payload says `is_authorisation: false`.
  // Offline the ledger is EMPTY -- a mock never fabricates a completed
  // investigation.
  async getReaAutoStatus(): Promise<Envelope<ReaAutoStatusView>> {
    if (!health.live) {
      return {
        ok: false,
        data: null as unknown as ReaAutoStatusView,
        source: "mock",
        error: "backend not reachable",
      };
    }
    try {
      const res = await authorizedFetch("/rea/auto/status");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const body = (await res.json()) as { rea?: ReaAutoStatusView };
      if (!body.rea) throw new Error("malformed /rea/auto/status payload");
      return { ok: true, data: body.rea, source: "live" };
    } catch (e) {
      return {
        ok: false,
        data: null as unknown as ReaAutoStatusView,
        source: "mock",
        error: String(e),
      };
    }
  },
  async runReaAutoCycle(): Promise<Envelope<Record<string, unknown>>> {
    return postJson<Record<string, unknown>>("/rea/auto/cycle", {});
  },
  async getReaHealth(): Promise<Envelope<ReaHealthView>> {
    if (!health.live) return { ok: true, data: mockReaHealth, source: "mock" };
    try {
      const res = await authorizedFetch("/rea/health");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const body = (await res.json()) as { rea?: ReaHealthView };
      if (!body.rea) throw new Error("malformed /rea/health payload");
      return { ok: true, data: body.rea, source: "live" };
    } catch (e) {
      return { ok: false, data: mockReaHealth, source: "mock", error: String(e) };
    }
  },
  async getReaCapabilities(): Promise<Envelope<ReaCapabilitiesView>> {
    if (!health.live) return { ok: true, data: mockReaCapabilities, source: "mock" };
    try {
      const res = await authorizedFetch("/rea/capabilities");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const body = (await res.json()) as { rea?: ReaCapabilitiesView };
      if (!body.rea) throw new Error("malformed /rea/capabilities payload");
      return { ok: true, data: body.rea, source: "live" };
    } catch (e) {
      return { ok: false, data: mockReaCapabilities, source: "mock", error: String(e) };
    }
  },
  async getReaJobs(opts?: {
    status?: string;
    command?: string;
    outcome?: string;
    limit?: number;
    offset?: number;
  }): Promise<Envelope<ReaJobsView>> {
    if (!health.live) return { ok: true, data: mockReaJobs, source: "mock" };
    const params = new URLSearchParams();
    if (opts?.status) params.set("status", opts.status);
    if (opts?.command) params.set("command", opts.command);
    if (opts?.outcome) params.set("outcome", opts.outcome);
    if (opts?.limit != null) params.set("limit", String(opts.limit));
    if (opts?.offset != null) params.set("offset", String(opts.offset));
    const qs = params.toString();
    const path = qs ? "/rea/jobs?" + qs : "/rea/jobs";
    try {
      const res = await authorizedFetch(path);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as ReaJobsView, source: "live" };
    } catch (e) {
      return { ok: false, data: mockReaJobs, source: "mock", error: String(e) };
    }
  },
  async getReaSummary(): Promise<Envelope<ReaSummaryView>> {
    if (!health.live) return { ok: true, data: mockReaSummary, source: "mock" };
    try {
      const res = await authorizedFetch("/rea/jobs/summary");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const body = (await res.json()) as { rea?: ReaSummaryView };
      if (!body.rea) throw new Error("malformed /rea/jobs/summary payload");
      return { ok: true, data: body.rea, source: "live" };
    } catch (e) {
      return { ok: false, data: mockReaSummary, source: "mock", error: String(e) };
    }
  },
  async getReaJob(jobId: string): Promise<Envelope<ReaJobReadResult | null>> {
    if (!health.live) return { ok: false, data: null, source: "mock", error: "backend not reachable" };
    try {
      const res = await authorizedFetch(`/rea/jobs/${encodeURIComponent(jobId)}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const body = (await res.json()) as ReaJobReadResult;
      if (!body.job) throw new Error("malformed /rea/jobs/{id} payload");
      return { ok: true, data: body, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async reviewReaObservation(
    jobId: string,
    observationId: string,
    input: { disposition: string; rationale: string },
  ): Promise<Envelope<ReaObservationReviewResult | null>> {
    return postJson<ReaObservationReviewResult>(
      `/rea/jobs/${encodeURIComponent(jobId)}/observations/${encodeURIComponent(observationId)}/review`,
      input,
    );
  },
  async enqueueReaObservation(
    jobId: string,
    observationId: string,
    input: {
      problem: string;
      expected_value: number;
      data_availability: number;
      research_cost: number;
      risk: number;
      novelty: number;
      reproducibility: number;
    },
  ): Promise<Envelope<ReaQueueAdmissionResult>> {
    return postJson<ReaQueueAdmissionResult>(
      `/research/queue/from-rea-observation/${encodeURIComponent(jobId)}/${encodeURIComponent(observationId)}`,
      input,
    );
  },
  async getReaJobEvidence(jobId: string): Promise<Envelope<ReaJobEvidenceView>> {
    if (!health.live)
      return { ok: false, data: null as unknown as ReaJobEvidenceView, source: "mock", error: "backend not reachable" };
    try {
      const res = await authorizedFetch(`/rea/jobs/${encodeURIComponent(jobId)}/evidence`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const body = (await res.json()) as { rea?: ReaJobEvidenceView };
      if (!body.rea) throw new Error("malformed /rea/jobs/{id}/evidence payload");
      return { ok: true, data: body.rea, source: "live" };
    } catch (e) {
      return { ok: false, data: null as unknown as ReaJobEvidenceView, source: "mock", error: String(e) };
    }
  },
  async investigateRea(input: {
    command: string;
    target: string;
    note?: string;
    feed_evidence?: boolean;
  }): Promise<Envelope<ReaInvestigateResult>> {
    return postJson<ReaInvestigateResult>("/rea/investigate", {
      note: "",
      feed_evidence: false,
      ...input,
    });
  },
  // -- §3.3 device read proxy (read-only; device-unreachable is 503) --------
  // Each method returns a DeviceResult: live data on 200, the last-known
  // payload marked stale on 503 / other failures, "not-found" on 404, and
  // "mock" when not signed in or the API is not live. Never throws.
  async getDeviceRoundTrips(
    accountId: string,
    limit?: number,
    before?: string,
  ): Promise<DeviceResult<DeviceRoundTrips>> {
    const params = new URLSearchParams();
    if (limit != null) params.set("limit", String(limit));
    if (before) params.set("before", before);
    const qs = params.toString();
    return fetchDevice<DeviceRoundTrips>(
      accountId,
      "round-trips",
      `/device/accounts/${encodeURIComponent(accountId)}/round-trips${qs ? `?${qs}` : ""}`,
    );
  },
  async getDeviceOrders(
    accountId: string,
    limit?: number,
  ): Promise<DeviceResult<DeviceOrders>> {
    const qs = limit != null ? `?limit=${encodeURIComponent(String(limit))}` : "";
    return fetchDevice<DeviceOrders>(
      accountId,
      "orders",
      `/device/accounts/${encodeURIComponent(accountId)}/orders${qs}`,
    );
  },
  async getDevicePositions(accountId: string): Promise<DeviceResult<DevicePositions>> {
    return fetchDevice<DevicePositions>(
      accountId,
      "positions",
      `/device/accounts/${encodeURIComponent(accountId)}/positions`,
    );
  },
  async getDeviceTruth(accountId: string): Promise<DeviceResult<DeviceTruth>> {
    return fetchDevice<DeviceTruth>(
      accountId,
      "truth",
      `/device/accounts/${encodeURIComponent(accountId)}/truth`,
    );
  },
  async getDeviceHealth(accountId: string): Promise<DeviceResult<DeviceHealth>> {
    return fetchDevice<DeviceHealth>(
      accountId,
      "health",
      `/device/accounts/${encodeURIComponent(accountId)}/health`,
    );
  },
  async getDeviceScorecards(
    accountId: string,
    limit?: number,
  ): Promise<DeviceResult<DeviceScorecards>> {
    const qs = limit != null ? `?limit=${encodeURIComponent(String(limit))}` : "";
    return fetchDevice<DeviceScorecards>(
      accountId,
      "scorecards",
      `/device/accounts/${encodeURIComponent(accountId)}/scorecards${qs}`,
    );
  },
  async getAgenticShadow(): Promise<Envelope<AgenticShadow | null>> {
    if (!health.live) return { ok: false, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/ops/agentic/shadow");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as AgenticShadow, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getEdgeBreadth(): Promise<Envelope<EdgeBreadthSurface | null>> {
    if (!health.live) return { ok: false, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/ops/edge-breadth");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as EdgeBreadthSurface, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getDeviceIdentity(): Promise<Envelope<DeviceIdentitySurface | null>> {
    if (!health.live) return { ok: false, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/ops/device-identity");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as DeviceIdentitySurface, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getGovernanceBoard(): Promise<Envelope<GovernanceBoardSurface | null>> {
    if (!health.live) return { ok: false, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/ops/governance/board");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as GovernanceBoardSurface, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async getExecutionTelemetry(): Promise<Envelope<ExecutionTelemetrySurface | null>> {
    if (!health.live) return { ok: false, data: null, source: "mock" };
    try {
      const res = await authorizedFetch("/ops/execution-telemetry");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { ok: true, data: (await res.json()) as ExecutionTelemetrySurface, source: "live" };
    } catch (e) {
      return { ok: false, data: null, source: "mock", error: String(e) };
    }
  },
  async recordGovernanceDecision(body: {
    source: string;
    proposal_id: string;
    decision: string;
    reason: string;
  }): Promise<Envelope<{ ok: boolean; decision: GovernanceDecisionView; live_effect: string }>> {
    return postJson("/ops/governance/decisions", body);
  },
  // --- merged from repo (alerts/referrals/runtime) ---
  async startAccountRuntime(
    accountId: string,
  ): Promise<Envelope<AccountRuntimeStartView>> {
    return postJson<AccountRuntimeStartView>(
      `/accounts/${encodeURIComponent(accountId)}/runtime/start`,
      {},
    );
  },
  async stopAccountRuntime(
    accountId: string,
  ): Promise<Envelope<AccountRuntimeStopView>> {
    return postJson<AccountRuntimeStopView>(
      `/accounts/${encodeURIComponent(accountId)}/runtime/stop`,
      {},
    );
  },
  // The recommendations register snapshot is a static same-origin object
  // published by the cloud publisher, not an API route; it is read through
  // the service layer so no page touches the network directly.
  async getRegisterSnapshot<T>(): Promise<T> {
    const res = await fetch(`${window.location.origin}/register-snapshot.json`, {
      cache: "no-store",
    });
    if (!res.ok) throw new Error(String(res.status));
    return (await res.json()) as T;
  },
  async getAlerts(params: {
    status?: string;
    venue?: string;
    symbol?: string;
    limit?: number;
  } = {}): Promise<Envelope<{ alerts: AlertRegisterEntry[]; count: number }>> {
    const empty = { alerts: [], count: 0 };
    if (!health.live) {
      return { ok: false, data: empty, source: "mock", error: "backend not reachable" };
    }
    try {
      const query = new URLSearchParams();
      if (params.status) query.set("status", params.status);
      if (params.venue) query.set("venue", params.venue);
      if (params.symbol) query.set("symbol", params.symbol);
      if (params.limit !== undefined) query.set("limit", String(params.limit));
      const qs = query.toString();
      const res = await authorizedFetch(`/mirror/alerts${qs ? `?${qs}` : ""}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const body = (await res.json()) as Record<string, any>;
      if (body.ok !== true || !Array.isArray(body.alerts)) {
        throw new Error("invalid mirror alerts response");
      }
      const alerts: AlertRegisterEntry[] = [];
      for (const row of body.alerts) {
        if (
          !row ||
          typeof row !== "object" ||
          !row.payload ||
          typeof row.payload !== "object" ||
          typeof row.payload.alert_id !== "string" ||
          !row.payload.alert_id.trim()
        ) {
          throw new Error("invalid mirror alert entry");
        }
        alerts.push(row as AlertRegisterEntry);
      }
      return {
        ok: true,
        data: {
          alerts,
          count: typeof body.count === "number" ? body.count : alerts.length,
        },
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  async getAlertWindow(alertId: string): Promise<
    Envelope<{ payload: AlertWindowPayload | null; state: AlertWindowState }>
  > {
    const empty = { payload: null, state: "missing" as AlertWindowState };
    if (!health.live) {
      return { ok: false, data: empty, source: "mock", error: "backend not reachable" };
    }
    try {
      const res = await authorizedFetch(
        `/mirror/alert-window?alert_id=${encodeURIComponent(alertId)}`,
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const body = (await res.json()) as Record<string, any>;
      if (body.ok !== true || !("payload" in body)) {
        throw new Error("invalid mirror alert-window response");
      }
      const state =
        body.state === "fresh" || body.state === "stale" || body.state === "missing"
          ? body.state
          : "missing";
      return {
        ok: true,
        data: {
          payload: (body.payload ?? null) as AlertWindowPayload | null,
          state,
        },
        source: "live",
      };
    } catch (e) {
      return { ok: false, data: empty, source: "mock", error: String(e) };
    }
  },
  async getReferralTracking(params?: {
    provider_id?: string;
    since?: string;
    until?: string;
  }): Promise<Envelope<{ ok: boolean; tracking: ReferralFunnel }>> {
    if (!health.live) {
      return {
        ok: false,
        data: null as unknown as { ok: boolean; tracking: ReferralFunnel },
        source: "mock",
        error: "API is offline",
      };
    }
    try {
      const query = new URLSearchParams();
      if (params?.provider_id) query.set("provider_id", params.provider_id);
      if (params?.since) query.set("since", params.since);
      if (params?.until) query.set("until", params.until);
      const suffix = query.toString() ? `?${query.toString()}` : "";
      const res = await authorizedFetch(`/referrals/tracking${suffix}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as { ok: boolean; tracking: ReferralFunnel },
        source: "live",
      };
    } catch (e) {
      return {
        ok: false,
        data: null as unknown as { ok: boolean; tracking: ReferralFunnel },
        source: "mock",
        error: String(e),
      };
    }
  },
  async getReferralJourney(
    providerId: string,
    code: string,
  ): Promise<Envelope<{ ok: boolean; journey: ReferralJourney }>> {
    if (!health.live) {
      return {
        ok: false,
        data: null as unknown as { ok: boolean; journey: ReferralJourney },
        source: "mock",
        error: "API is offline",
      };
    }
    try {
      const res = await authorizedFetch(
        `/referrals/${encodeURIComponent(code)}/journey?provider_id=${encodeURIComponent(providerId)}`,
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return {
        ok: true,
        data: (await res.json()) as { ok: boolean; journey: ReferralJourney },
        source: "live",
      };
    } catch (e) {
      return {
        ok: false,
        data: null as unknown as { ok: boolean; journey: ReferralJourney },
        source: "mock",
        error: String(e),
      };
    }
  },
  async checkReferralTrackingAlerts(): Promise<
    Envelope<{ ok: boolean; alerts: ReferralTrackingAlerts }>
  > {
    return postJson<{ ok: boolean; alerts: ReferralTrackingAlerts }>(
      "/referrals/tracking/check-alerts",
      {},
    );
  },

  // -- Reverse Engineering Agent (research/rea) ----------------------------
  // REA is an investigation seat. These reads/writes only ever touch the
  // registered /rea/* routes; investigations open jobs and observation reviews
  // record operator dispositions. Every payload says `is_authorisation: false`.
  // Offline the ledger is EMPTY -- a mock never fabricates a completed
  // investigation.,

};

async function resolve<T>(key: string, mock: T, livePath: string, empty: T): Promise<Envelope<T>> {
  if (!health.live) return { ok: true, data: mock, source: "mock" };
  try {
    const res = await authorizedFetch(livePath);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return { ok: true, data: (await res.json()) as T, source: "live" };
  } catch (e) {
    return { ok: false, data: empty, source: "mock", error: String(e) };
  }
}


export function setLiveMode(v: boolean) {
  health.live = v;
  (health as any).live = v;
}

// Phase-1 operator panels (2026-12-26): counts/status only behind a
// server-verified Cognito `operator` claim. The ID token travels in its
// own header; the server verifies signature/audience/issuer/expiry/claim
// on every request and answers 404 to everyone else. The client-side
// operator-mode toggle is cosmetic and opens nothing here. A 404 throws
// `operator-panel-not-found` so the page renders plain not-found.
export const OPERATOR_PANEL_IDS = [
  "flow-split",
  "simulation",
  "dec28-readouts",
  "generation-loops",
  "bf1-shadow",
  "scalping-collector",
  "register-snapshot",
] as const;

export type OperatorPanelId = (typeof OPERATOR_PANEL_IDS)[number];

export interface OperatorPanelPayload {
  panel: OperatorPanelId;
  as_of: string | number | null;
  source: string;
  freshness: "fresh" | "stale" | "unavailable" | "fixed";
  stale_after_seconds: number | null;
  data: Record<string, unknown> | null;
  unavailable_reason?: string;
}

export async function fetchOperatorPanel(
  panel: OperatorPanelId,
): Promise<OperatorPanelPayload> {
  const { currentIdToken } = await import("./cognito");
  let idToken: string;
  try {
    idToken = await currentIdToken();
  } catch {
    throw new Error("operator-panel-not-found");
  }
  const res = await fetch(`${getApiBaseUrl()}/operator/panels/${panel}`, {
    method: "GET",
    headers: { "X-Cognito-Id-Token": idToken },
    cache: "no-store",
    signal: AbortSignal.timeout(30000),
  });
  if (res.status === 404) throw new Error("operator-panel-not-found");
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as OperatorPanelPayload;
}

// Site phase 2 «حساباتي والمراقبة» (2027-01-01): owner-only monitoring
// accounts. The Cognito ID token travels in its own header; the server
// verifies it and the owner scope on every request and answers an
// indistinguishable 404 to everyone else. Registration is monitoring
// only -- no clearance, consent, Algo, signals or prices.
export interface MonitoringAccountView {
  account_ref: string;
  alias: string;
  platform: "mt5" | "cex";
  server: string;
  login_masked: string;
  status: "monitoring_only" | "identity_unverified" | "unavailable";
  monitoring_only: true;
  clearance: [];
  live_consent: "not_granted";
  snapshot: {
    open_positions_count: number;
    pending_orders_count: number;
    as_of: string;
    source: string;
  } | null;
}

async function myAccountsFetch(
  method: "GET" | "POST" | "DELETE",
  path: string,
  body?: unknown,
): Promise<Response> {
  const { currentIdToken } = await import("./cognito");
  let idToken: string;
  try {
    idToken = await currentIdToken();
  } catch {
    throw new Error("my-accounts-not-found");
  }
  const res = await fetch(`${getApiBaseUrl()}${path}`, {
    method,
    headers: {
      "X-Cognito-Id-Token": idToken,
      "Content-Type": "application/json",
    },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store",
    signal: AbortSignal.timeout(30000),
  });
  if (res.status === 404) throw new Error("my-accounts-not-found");
  return res;
}

export async function fetchMyAccounts(): Promise<MonitoringAccountView[]> {
  const res = await myAccountsFetch("GET", "/my/accounts");
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data = (await res.json()) as { accounts: MonitoringAccountView[] };
  return data.accounts;
}

export async function registerMyAccount(input: {
  alias: string;
  platform: "mt5" | "cex";
  server: string;
  login: string;
  secret?: string;
}): Promise<MonitoringAccountView> {
  const res = await myAccountsFetch("POST", "/my/accounts", input);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data = (await res.json()) as { account: MonitoringAccountView };
  return data.account;
}

export async function deleteMyAccount(accountRef: string): Promise<void> {
  const res = await myAccountsFetch(
    "DELETE",
    `/my/accounts/${encodeURIComponent(accountRef)}`,
  );
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
}

// Site phases 3-5 (2027-01-01): reports / chart honesty / launch
// status. GET-only closed-schema payloads; audience (public /
// registered / operator) is resolved server-side from the Cognito
// token, never from client state. No prices, orders, clearance or
// consent exist on these surfaces; missing data renders «غير متاح».
export interface SiteReportView {
  report_id: string;
  kind: "daily" | "weekly" | "recommendation" | "conference";
  title_ar: string;
  visibility: "public" | "registered" | "operator";
  status: "current" | "stale" | "corrected";
  source: string;
  as_of: string | null;
  stale_after_seconds: number | null;
  correction_of: string | null;
  summary_ar: string | null;
}

export interface SiteReportsPayload {
  audience: "public" | "registered" | "operator";
  reports: SiteReportView[];
  count: number;
  freshness: "fresh" | "stale" | "unavailable";
  unavailable_reason: string | null;
  as_of: string;
  source: string;
}

export interface ChartLayerView {
  layer_id: string;
  label_ar: string;
  source: string;
  as_of: string | null;
  age_seconds: number | null;
  stale_after_seconds: number | null;
  freshness: "fresh" | "stale" | "unavailable";
  inferred: boolean;
  truth_claim: false;
  measured_need: boolean;
  enabled: boolean;
}

export interface ChartHonestyPayload {
  layers: ChartLayerView[];
  count: number;
  freshness: "fresh" | "stale" | "unavailable";
  unavailable_reason: string | null;
  clean_by_default: true;
  as_of: string;
  source: string;
}

export interface LaunchStatusPayload {
  status_ar: string;
  production_strategies: 0;
  survivors: 0;
  holdout_opened: false;
  generation_slots_empty: true;
  bf1: "shadow_only";
  entitlements_enabled: false;
  activation_available: false;
  clearance: [];
  live_consent: "not_granted";
  promise: null;
  as_of: string;
  source: string;
  freshness: "fixed";
}

async function sitePhasesFetch<T>(path: string): Promise<T> {
  const headers: Record<string, string> = {};
  try {
    const { currentIdToken } = await import("./cognito");
    headers["X-Cognito-Id-Token"] = await currentIdToken();
  } catch {
    // No session: public layer only, resolved server-side.
  }
  const res = await fetch(`${getApiBaseUrl()}${path}`, {
    method: "GET",
    headers,
    cache: "no-store",
    signal: AbortSignal.timeout(30000),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as T;
}

export function fetchSiteReports(): Promise<SiteReportsPayload> {
  return sitePhasesFetch<SiteReportsPayload>("/site/reports");
}

export function fetchChartHonesty(): Promise<ChartHonestyPayload> {
  return sitePhasesFetch<ChartHonestyPayload>("/site/chart-honesty");
}

export function fetchLaunchStatus(): Promise<LaunchStatusPayload> {
  return sitePhasesFetch<LaunchStatusPayload>("/site/launch-status");
}
