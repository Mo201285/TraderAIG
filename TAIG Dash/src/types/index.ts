export type Language = "en" | "ar";

export type UserMode = "observe" | "learn" | "paper";

export interface User {
  id: string;
  name: string;
  nameAr: string;
  email: string;
  plan: "free" | "pro" | "institutional";
  mode: UserMode;
}

export interface AuthState {
  user: User | null;
  isAuthenticated: boolean;
}

// ─── Domain model (mirrors research/strategy_lab/contracts.py + operations/api.py) ───

export type PromotionStage =
  | "research"
  | "candidate"
  | "validated"
  | "paper"
  | "production"
  | "quarantined";

export type TrustLevel = "RESEARCH" | "SOURCE" | "CANDIDATE" | "VALIDATED" | "PAPER" | "PRODUCTION";

export type VolatilityBucket = "low" | "medium" | "high" | "normal" | "extreme";
export type SpreadBucket = "tight" | "normal" | "wide";
export type Direction = "long" | "short";
export type ExitReason = "tp" | "sl" | "hard_stop" | "regime" | "school_reject" | "session_end";

export type TrendKind = "bullish" | "bearish" | "sideways";

export interface RegimeKey {
  trend: TrendKind;
  volatility: VolatilityBucket;
  label: string; // e.g. "sideways/high"
}

export interface MarketRegime {
  id: string;
  symbol: string;
  trend: TrendKind;
  volatility: VolatilityBucket;
  window: string; // session label
  score: number; // 0..100
  touchedAt: string;
}

export interface StrategyContract {
  id: string;
  variantHash?: string;
  name: string;
  symbol: string;
  family: string; // matrix family id (e.g. "ob_mitigation")
  stage: PromotionStage;
  trust: TrustLevel;
  score: number; // validation score 0..100
  minRr: number;
  triggerRequired: string[];
  exitModel: "pnl" | "tp_ladder" | "hard_stop";
  addedAt: string;
  observations: number;
  promoted: number;
  risk: "approved" | "pending" | "vetoed";
  desc: string;
  history?: string[];
}

export interface ObservationRecord {
  id: string;
  strategyId: string;
  symbol: string;
  time: string;
  session: string;
  direction: Direction;
  state: "pending_review" | "confirmed" | "dismissed" | "risk_blocked";
  score: number;
  regimeKey: string;
  pattern: string;
}

export interface LearningStatsView {
  counts: Record<string, number>;
  total: number;
  distinct: number;
}

export interface ValidationReport {
  id: string;
  strategyId: string;
  stage: PromotionStage;
  trades: number;
  winRate: number; // 0..1
  profitFactor: number;
  avgR: number;
  maxDrawdown: number; // positive %
  expectancy: number; // R per trade
  oosWindow: string;
  buckets: {
    session: { name: string; trades: number; pnl: number }[];
    regime: { name: string; trades: number; pnl: number }[];
  };
  gates?: Record<string, boolean>;
  drawdownGate?: { mode: string; cap_r: number; max_drawdown_r: number; ok: boolean };
}

export type PaperRequestState =
  | "queued"
  | "approved"
  | "vetoed"
  | "handoff"
  | "intake"
  | "dispatched"
  | "executed"
  | "outcome";

export interface PaperRequest {
  id: string;
  strategyId: string;
  symbol: string;
  direction: Direction;
  state: PaperRequestState;
  size: number;
  entry: number;
  sl: number;
  tp: number | null;
  createdAt: string;
  executedAt?: string;
  pnl?: number;
  exitReason?: ExitReason;
  barsHeld?: number;
  opportunityStatus?: string;
  screenReasons?: string[];
  riskReason?: string | null;
  score?: number | null;
  evidence?: OpportunityEvidence;
  history?: OpportunityHistoryEntry[];
}

export interface PaperEngineStatus {
  running: boolean;
  paper?: boolean;
  available?: boolean;
  connected?: boolean;
  attach_mode?: string;
  session_login?: string | null;
  server?: string | null;
  trade_allowed?: boolean | null;
  last_error?: string | null;
  cycles?: number;
  symbols?: string[];
  timeframe?: string;
  htf_timeframe?: string;
  errors?: string[];
}


export interface RiskPolicy {
  maxDailyLossPct: number;
  maxDailyTrades: number;
  maxOpenPositions: number;
  maxPerTradeRiskPct: number;
  volatilityVeto: boolean;
  allowedSessions: string[];
}

export interface RiskCheck {
  name: string;
  passed?: boolean;
  detail?: Record<string, number | string | boolean | null>;
}

export interface RiskVeto {
  id: string;
  at: string;
  rule: string;
  reason: string;
  severity: "info" | "warn" | "critical";
  strategyId?: string;
  blockedAction: string;
  checks: RiskCheck[];
}

export interface RiskBreach {
  rule?: string;
  reason?: string;
  message?: string;
}

export interface RiskStateView {
  open_positions: number;
  breaches: RiskBreach[];
  risk_score: number;
  daily_pnl: number;
  current_drawdown: number;
  exposure_by_symbol: Record<string, number>;
}

export interface RiskGate {
  name: string;
  enforced: number | boolean;
  unit: string;
  desc: string;
}

export interface RiskLimitsView {
  policy_source: string;
  limits: Record<string, number | boolean>;
  gates: RiskGate[];
  window: { vetoes: number; failure_counts: Record<string, number> };
}

export interface PortfolioStateView {
  equity: number;
  gross_exposure: number;
  net_exposure: number;
  long_exposure: number;
  short_exposure: number;
  open_positions: number;
  by_symbol: Record<string, Record<string, number>>;
  by_strategy: Record<string, Record<string, number>>;
  concentration: { top_symbol: string; top_share: number };
  unrealized_pnl: number;
  realized_pnl: number;
}

export interface ChallengeDimension {
  limit?: number;
  used?: number;
  remaining?: number;
  value?: number;
  [k: string]: number | string | boolean | null | undefined;
}

export interface ChallengeStatusView {
  ok: boolean;
  observed: boolean;
  account_id?: string;
  managed?: boolean;
  applies?: boolean;
  program?: string;
  window_open?: boolean;
  clock_known?: boolean;
  opens_at?: string | null;
  closes_at?: string | null;
  can_open_new_position?: boolean;
  refusal_reason?: string | null;
  reason?: string;
  detail?: string;
  server_utc_offset_hours?: number | null;
  server_utc_offset_source?: string | null;
  window_utc_offset_hours?: number | null;
  window_utc_offset_source?: string | null;
  headroom?: {
    account_id?: string;
    policy_known?: boolean;
    policy_key?: string;
    dimensions?: Record<string, ChallengeDimension>;
  };
  decision?: {
    permission?: string;
    checks?: Record<string, unknown>[];
  };
state?: { state?: string; is_terminal?: boolean };
  commercial?: Record<string, unknown>;
}

// Read-only view of /challenge/window. No authority is inferred client-side;
// every field is an observation from the backend's tournament status.
export interface ChallengeWindowView {
  applies?: boolean;
  managed?: boolean;
  program?: string;
  window_open: boolean;
  clock_known: boolean;
  opens_at?: string;
  closes_at?: string;
  can_open_new_position: boolean;
  refusal_reason?: string;
  reason?: string;
  detail?: string;
  server_utc_offset_hours?: number;
  server_utc_offset_source?: string;
  window_utc_offset_hours?: number;
  window_utc_offset_source?: string;
}

// ─── execution truth (from /execution/truth — the §7 Execution Truth Plane) ─

export interface ExecutionOrderView {
  order_id: string;
  symbol: string;
  order_type: string;
  direction: string;
  volume: number;
  price?: number | null;
  sl?: number | null;
  tp?: number | null;
  status: string;
  candidate_id?: string;
  strategy_id?: string;
  filled_price?: number | null;
  slippage: number;
  commission: number;
  account_id?: string;
  venue?: string;
  venue_order_ref?: string;
  risk_decision_id?: string;
  created_at: number;
  updated_at?: number;
}

export interface ExecutionPositionView {
  position_id: string;
  symbol: string;
  direction: string;
  volume: number;
  entry_price: number;
  current_price: number;
  status: string;
  unrealized_pnl: number;
  realized_pnl: number;
  account_id?: string;
  venue?: string;
  venue_position_ref?: string;
  strategy_id?: string;
  open_time?: number;
}

export interface ExecutionLifecycleView {
  intents: number;
  pending: number;
  submitted: number;
  filled: number;
  partial: number;
  rejected: number;
  cancelled: number;
  expired: number;
  fill_ratio: number;
  rejections: number;
  positions_open: number;
  positions_closed: number | null;
  open_realized_pnl: number;
}

export interface ExecutionMetricsView {
  avg_slippage: number | null;
  avg_latency_ms: number | null;
  fees: number | null;
  realized_pnl: number | null;
  unrealized_pnl: number;
  total_volume: number;
}

export interface ExecutionLearningView {
  track: string;
  count: number;
  win_rate: number;
  wins: number;
  losses: number;
  net_pnl: number;
  avg_pnl: number;
  avg_slippage: number;
  avg_delay_ms: number;
  avg_fees: number;
  error_counts: Record<string, number>;
  fill_count: number;
  storage: string;
}

export interface ExecutionTruthView {
  generated_at: number;
  read_only: boolean;
  is_authorisation: boolean;
  source: string;
  account: {
    login: number;
    broker: string;
    balance: number;
    equity: number;
    margin: number;
    free_margin: number;
    leverage: number;
    currency: string;
    server: string;
    status: string;
    last_update: number;
  };
  orders: ExecutionOrderView[];
  positions: ExecutionPositionView[];
  venues: string[];
  lifecycle: ExecutionLifecycleView;
  metrics: ExecutionMetricsView;
  learning: ExecutionLearningView | null;
}

export interface VenueScoreMetricsView {
  venue: string;
  orders: number;
  filled: number;
  partial: number;
  rejected: number;
  cancelled: number;
  terminal: number;
  fill_ratio: number;
  reject_rate: number;
  total_volume: number;
  avg_slippage: number | null;
  avg_commission: number | null;
}

export interface VenueScoreView {
  venue: string;
  scored: boolean;
  score: number | null;
  tier: string;
  samples: number;
  components: Record<string, number> | null;
  metrics: VenueScoreMetricsView;
  basis: string;
}

export interface VenueScorecardView {
  generated_at: number;
  read_only: boolean;
  is_authorisation: boolean;
  trade_authority: string;
  method: string;
  min_samples: number;
  weights: Record<string, number>;
  venues: VenueScoreView[];
  recommended: string | null;
  recommendation_basis: string;
  configured: { mt5_rail: boolean; cex_venue: string };
  account_broker: string;
  unattributed_orders: number;
  note: string;
}

export interface ReconciliationMismatchView {
  type: string;
  position_id: string;
  symbol?: string;
  local?: { vol?: number; ep?: number };
  remote?: { vol?: number; ep?: number };
}

export interface ReconciliationView {
  attempted: number;
  last_ok: boolean | null;
  last_at: number | null;
  mismatch_count: number;
  mismatches: ReconciliationMismatchView[];
  read_only: boolean;
  is_authorisation: boolean;
  source: string;
  checked: string;
  note: string;
}

export interface Thesis {
  id: string;
  symbol: string;
  title: string;
  status: "draft" | "under_review" | "validated" | "risk_blocked";
  score: number;
  tags: string[];
  scenarios: { label: string; prob: number; desc: string }[];
}

export interface LearningExperience {
  id: string;
  at: string;
  type: "mistake" | "lesson" | "win" | "pattern";
  title: string;
  detail: string;
  strategyId?: string;
  session?: string;
  regimeKey?: string;
  impact: "low" | "medium" | "high";
}

export interface AccountLearningRecord extends LearningExperience {
  symbol?: string;
  direction?: string;
  pnl?: number;
}

export interface AccountLearningView {
  account_id: string;
  count: number;
  records: AccountLearningRecord[];
  history_sync_error?: string | null;
  storage_enabled: boolean;
}

export interface AccountStrategyBinding {
  account_id: string;
  strategy_id: string;
  variant_hash: string;
  status: string;
  registry_stage: string | null;
  in_registry: boolean;
}

export interface AccountStrategyBindingsView {
  account_id: string;
  count: number;
  by_status: Record<string, number>;
  bindings: AccountStrategyBinding[];
  is_authorisation: false;
  authoritative_body: string;
}

export interface AccountDecisionDeskView {
  account_id: string;
  status: "running" | "stopped" | "not_started";
  running: boolean;
  symbols: string[];
  timeframe: string | null;
  cycles: number;
  worker: {
    known_connection?: boolean;
    pid?: number | null;
    process_alive?: boolean | null;
    connected?: boolean;
    health_error?: string | null;
    status?: string | null;
    port?: number | null;
    last_error?: string | null;
  };
  bindings: AccountStrategyBindingsView;
  execution_readiness: {
    ready: boolean;
    status: "LIVE" | "BLOCKED";
    blockers: Array<{
      code: string;
      status: "blocked";
      detail: string;
      missing_rules?: string[];
      origin?: string | null;
      eligible_strategies?: string[];
      enabled_binding_count?: number;
      paper_stage_count?: number;
    }>;
    eligible_strategies: string[];
    is_authorisation: false;
  };
  positions_open: number | null;
  last_error: string | null;
  is_authorisation: false;
  trade_authority: string;
}

export interface AccountRiskPolicyLimits {
  max_risk_per_trade: number;
  max_daily_loss: number;
  max_drawdown: number;
  max_open_positions: number;
  max_leverage: number;
  require_stop_loss: boolean;
  one_position_only: boolean;
}

export interface AccountRiskProfileView {
  account_id: string;
  policy: AccountRiskPolicyLimits;
  override: Partial<AccountRiskPolicyLimits>;
  source: "account" | "owner";
  is_authorisation: false;
  authoritative_body: "risk/governor.py";
}

export interface AccountTradingWindows {
  news_guard_enabled: boolean;
  weekend_guard_enabled: boolean;
  news_minutes_before: number;
  news_minutes_after: number;
  weekend_close_lead_minutes: number;
  mode: "shadow";
}

export interface AccountTradingWindowsView {
  account_id: string;
  trading_windows: AccountTradingWindows;
  stored: Partial<AccountTradingWindows>;
  source: "account" | "approved_defaults";
  mode: "shadow";
  live_effect: "none";
  is_authorisation: false;
}

export interface ExerciseStatus {
  running: boolean;
  last_run: string | null;
  duration_s: number;
  error: string | null;
}

// A structured refusal recorded in an audit entry's `details` object. Every
// field is optional and comes from the backend payload — the UI never invents
// a code or a field name. A row without one simply renders no expander.
export interface AuditEntryRefusal {
  code?: string;
  reason?: string;
  detail?: string;
  message?: string;
  fields?: Record<string, unknown>;
}

export interface AuditEntry {
  id: string;
  at: string;
  actor: string;
  action: string;
  detail: string;
  refusal?: AuditEntryRefusal;
  category: "risk" | "promotion" | "execution" | "auth" | "policy";
}

export interface SubscriberPlan {
  id: string;
  name: string;
  priceMonthly: number;
  status?: string;
  ownerOverride?: boolean;
  expiresAt?: number | null;
  featureSet: { label: string; unlocked: boolean; premium: boolean }[];
}

export interface AuthSessionView {
  authenticated: boolean;
  via: string | null;
  user_id?: string;
  email?: string;
  plan?: string;
  enforcement_enabled?: boolean;
  server_selected_principal?: string | null;
  session?: {
    issued_at: number;
    expires_at: number;
    ttl_seconds: number;
  };
  note?: string;
}

export interface Recommendation {
  id: string;
  priority: "now" | "review" | "later";
  title: string;
  detail: string;
  cta: string;
  page: string;
}

// ─── Market Chart (live candles + the system's market read) ────────────────

export interface ChartCandle {
  time: number; // unix seconds
  date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  tick_volume: number;
}

export interface ChartZone {
  kind: "support" | "resistance";
  price: number;
  width: number;
  touches: number;
  strength: number;
  first_index: number;
  last_index: number;
}

export interface ChartLiquidity {
  side: "buy" | "sell";
  price: number;
  touches: number;
  first_index: number;
  last_index: number;
}

export interface ChartHtfPoi {
  type: "fvg" | "order_block";
  side: string;
  top: number;
  bottom: number;
}

// Liquidity + SMC/ICT landmarks across the selected timeframe and its
// parent, with their interaction classified server-side.  Every
// landmark is inferred from candles and labelled by source timeframe.
export interface ChartLiquidityLandmark {
  side: "above" | "below";
  timeframe: string;
  price: number;
  touches: number;
  distance: number;
  distance_atr: number | null;
  inferred: boolean;
  live_effect: string;
  confluent?: boolean;
  source_timeframes?: string[];
}

export interface ChartPoiLandmark {
  timeframe: string;
  type: "fvg" | "order_block";
  side: string;
  top: number;
  bottom: number;
  price_relation: "inside" | "above" | "below";
  distance: number;
  inferred: boolean;
  live_effect: string;
}

export interface ChartSmcLandmarks {
  timeframe: string;
  liquidity_above: ChartLiquidityLandmark | null;
  liquidity_below: ChartLiquidityLandmark | null;
  poi: ChartPoiLandmark | null;
  structure_break: string;
  premium_discount: number;
  inferred: boolean;
  live_effect: string;
}

export interface ChartSmcHierarchy {
  current: ChartSmcLandmarks;
  higher: ChartSmcLandmarks | null;
  higher_timeframe: string | null;
  unavailable_reason: string | null;
  interaction: {
    trend_alignment: "aligned" | "counter" | "neutral";
    parent_trend: string;
    local_trend: string;
    poi_relation: string;
    price_vs_higher_poi: string | null;
    liquidity_confluence: Record<string, string>;
    current_structure_break: string;
    higher_structure_break: string;
    inferred: boolean;
    live_effect: string;
  } | null;
  drawn_liquidity: ChartLiquidityLandmark[];
  drawn_poi: ChartPoiLandmark | null;
  hidden_liquidity_count: number;
  hidden_poi_count: number;
  inferred: boolean;
  live_effect: string;
}

export interface TechnicalIndicators {
  method: string;
  as_of: number | null;
  periods: {
    rsi: number;
    macd: [number, number, number];
    bollinger: [number, number];
    stochastic: [number, number];
  };
  rsi_14: number | null;
  macd_12_26_9: {
    line: number;
    signal: number;
    histogram: number;
  } | null;
  bollinger_20_2: {
    middle: number;
    upper: number;
    lower: number;
    bandwidth: number | null;
    percent_b: number | null;
  } | null;
  stochastic_14_3: {
    percent_k: number;
    percent_d: number;
  } | null;
}

export interface MarketContext {
  symbol: string;
  timeframe: string;
  timestamp: number;
  candles: number;
  atr: number;
  last_close: number;
  regime: string;
  macro_trend: string;
  intermediate_trend: string;
  micro_trend: string;
  support_zones: ChartZone[];
  resistance_zones: ChartZone[];
  internal_structure: string;
  internal_break: string;
  external_structure: string;
  buy_side_liquidity: ChartLiquidity[];
  sell_side_liquidity: ChartLiquidity[];
  htf_poi: ChartHtfPoi | null;
  volatility: "low" | "medium" | "high" | "extreme";
  compression: number;
  premium_discount: number;
  market_story: { id: string; en: string; ar: string }[];
  context_score: number;
  score_breakdown: Record<string, number>;
  technical_indicators?: TechnicalIndicators;
  smc_hierarchy?: ChartSmcHierarchy | null;
}

// Where the chart's bars came from. This is the shared MarketPlane read (28.6),
// so the UI can state source and freshness honestly instead of assuming "live".
export interface ChartProvenance {
  symbol: string;
  timeframe: string;
  source: string | null;
  version: number;
  bars: number;
  read_at: number;
  quote_source: string | null;
  quote_age_seconds: number | null;
  freshness: "fresh" | "stale" | "missing";
  single_source: boolean | null;
  // MT5 venue bars are primary; TwelveData is the named fallback.
  primary_source?: string | null;
  fallback_reason?: string | null;
  last_bar_time?: number;
  last_close?: number;
  bar_age_seconds?: number;
  received_at?: number;
  age_seconds?: number;
  detail?: string;
}

export interface ChartPatternPoint {
  time: number;
  price: number;
  index: number;
  label: string;
}

export interface ChartPatternOverlay {
  kind: string;
  family: "geometric" | "harmonic" | "head_shoulders";
  direction: "long" | "short" | "flat";
  state: "forming" | "completed" | "broken";
  points: ChartPatternPoint[];
  lines: { role: string; points: { time: number; price: number }[] }[];
  zone: { top: number; bottom: number; role: string } | null;
  source_timeframe?: string;
  projected_to_timeframe?: string | null;
  projection?: {
    source_timeframe: string;
    target_timeframe: string;
    zone_top: number;
    zone_bottom: number;
    zone_role: string;
    pattern_start_time: number;
    pattern_end_time: number;
    visible_start_time: number;
    visible_end_time: number;
    price_relation: "inside_zone" | "above_zone" | "below_zone";
    distance_to_zone: number;
    inferred: boolean;
    live_effect: string;
  };
  inferred: boolean;
  live_effect: string;
}

export interface ChartPatterns {
  patterns: ChartPatternOverlay[];
  current_timeframe?: string;
  current_timeframe_patterns?: ChartPatternOverlay[];
  higher_timeframe?: {
    timeframe: string | null;
    patterns: ChartPatternOverlay[];
    provenance: unknown;
    unavailable_reason: string | null;
    inferred: boolean;
    live_effect: string;
  };
  candlestick: {
    patterns: { kind: string; direction: string }[];
    index: number | null;
    time: number | null;
    inferred: boolean;
    live_effect: string;
  };
  inferred: boolean;
  live_effect: string;
}

export interface ChartLivePrice {
  price: number;
  bar_time: number;
  age_seconds: number;
  source: string | null;
  freshness: string | null;
  is_tick: boolean;
  label: string;
}

export interface ChartContextResponse {
  ok: boolean;
  symbol: string;
  timeframe: string;
  bars: number;
  candles: ChartCandle[];
  context: MarketContext | null;
  patterns?: ChartPatterns | null;
  live_price?: ChartLivePrice | null;
  provenance?: ChartProvenance;
  mt5_status: { connected: boolean; attach_mode: string | null; last_error: string | null };
  cex_status?: {
    venue: string;
    mode: string;
    live_armed: boolean;
    locked: boolean;
    gate_live_allowed: boolean;
    last_error: string | null;
    engine_running: boolean;
    engine_cycles: number;
    engine_venue_locked: boolean;
    engine_last_errors: string[];
  };
  error?: string;
}

export interface ChartExternalEvidenceResponse {
  ok: boolean;
  symbol: string;
  macro_events: EvidenceRow[];
  sentiment_snapshots: EvidenceRow[];
  read_only: boolean;
  is_authorisation: false;
  trade_authority: string;
  reason?: string;
  detail?: string;
}

// A single structural event from the market timeline (read-only narrative):
// sweep -> displacement -> FVG -> retrace. Computed server-side from the same
// plane window; the UI only renders it and grants it no authority.
export interface ChartTimelineEvent {
  id: string;
  type: "sweep" | "displacement" | "fvg" | "retrace";
  side: "buy" | "sell" | "neutral";
  time: number;
  price: number;
  index: number;
  text_en: string;
  text_ar: string;
}

export interface ChartEventsResponse {
  ok: boolean;
  symbol: string;
  timeframe: string;
  bars: number;
  count: number;
  events: ChartTimelineEvent[];
  provenance?: ChartProvenance;
  error?: string;
}

export interface ChartTimeframes {
  symbols: string[];
  timeframes: string[];
}

export interface ChartStrategy {
  strategy_id: string;
  family: string;
  stage: string;
  trades: number;
  ev: number;
  passed: boolean;
  by_regime: Record<string, number>;
  history: string[];
}

// ─── System Health (mirrors GET /system/health, UPDATE.md §50) ─────────────

export type SystemHealthStatus = "Healthy" | "Degraded" | "Disconnected" | "Error";

export interface SystemHealthComponent {
  status: SystemHealthStatus;
  ok: boolean;
  detail: string;
  // "by-design-off" marks a component that is absent BY DESIGN on this
  // deployment (execution/ai/dspy on the cloud); the overall rollup counts
  // only active-mode components (cloud mirror, design §3.3).
  mode?: "active" | "by-design-off";
}

export interface MirrorHealthLine {
  last_device_snapshot_at: number | null;
  age_seconds: number | null;
  state: "fresh" | "stale" | "missing";
}

export interface SystemHealthReport {
  ok: boolean;
  overall: SystemHealthStatus;
  generated_at: string;
  governance: string;
  components: Record<string, SystemHealthComponent>;
  tenancy?: TenancyReport;
  mirror?: MirrorHealthLine;
}

// ─── Cloud mirror (device-pushed display snapshots, design §3) ────────────

export type MirrorState = "fresh" | "stale" | "missing";

export interface MirrorResponse<T> {
  ok: boolean;
  payload: T | null;
  received_at: number | null;
  state: MirrorState;
  provenance: string;
}

export interface LabSummaryPaperEntry {
  strategy_id: string;
  asset: string;
  family: string;
  stage: string;
  variant_hash: string;
  validation: Record<string, number | string | boolean | null>;
}

export interface LabSummaryPayload {
  schema: number;
  kind: "lab-summary";
  source: string;
  published_by: string;
  collected_at: number;
  content_hash: string;
  registry: {
    entries: number;
    bytes: number;
    sha256: string;
    stages: Record<string, number>;
    assets: Record<string, number>;
  };
  paper: LabSummaryPaperEntry[];
  fresh_until: number;
}

export interface Okx10UsdtModelView {
  ok: boolean;
  model_id: string;
  venue: string;
  environment: string;
  availability: {
    audience: string;
    unified_model: boolean;
    access_by_plan_entitlements: boolean;
    all_plans_equal: boolean;
    each_user_own_personal_account_only: boolean;
    shared_account: boolean;
    shared_data_service: boolean;
  };
  caller_access: {
    plan: string | null;
    subscription_status: string | null;
    entitlements: string[];
    features: Record<
      string,
      { entitlement: string; enabled: boolean; locked_reason: string | null }
    >;
  };
  plan_matrix: Record<string, string[]>;
  account_size_usdt: number;
  cells: string[];
  rules: Record<string, string | number>;
  personal_account_summary: {
    scope: string;
    environment: string;
    mode: string;
    account_size_usdt: number;
    closed_trades: number;
    orders: string;
    other_users_included: boolean;
  };
  shadow: {
    state: string;
    mode: string;
    closed_trades: number;
    orders: string;
    okx_demo_prices_are_market_evidence: boolean;
  };
  data_use: {
    scope: string;
    licence_gate: string;
    reason: string;
    shared_data_service: boolean;
    redistribution: string;
  };
  learning: {
    mode: string;
    closed_shadow_trades: number;
    governance_review_threshold: number;
    proposal: string | null;
  };
  clearance: string;
  live_consent: string;
  execution: string;
  live_effect: string;
}

export interface VenueBar {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  tick_volume: number;
}

export interface VenueCandlesPayload {
  schema: number;
  kind: "venue-candles";
  source: string;
  published_by: string;
  collected_at: number;
  content_hash: string;
  symbol: string;
  timeframe: string;
  venue: string;
  served_from: string;
  fetched_at: number;
  bars: VenueBar[];
  last_bar_time: number | null;
  last_close: number | null;
  fresh_until: number;
}

// Change Governance (audited change-request tracker, /governance/change-requests)

export type ChangeKind = "promote" | "quarantine" | "config";
export type ChangeStatus = "pending" | "approved" | "denied" | "cancelled";

export interface ChangeRequest {
  id: string;
  kind: ChangeKind;
  target: string;
  reason: string;
  status: ChangeStatus;
  requestedBy: string;
  decidedBy: string;
  history: string[];
  createdAt: string;
}

// Live operations feed (dashboard + copy-engine consumers of /ops/events)

export interface OpsEvent {
  id: number;
  at: string;
  kind: string;
  topic: string;
  actor: string;
  payload: Record<string, unknown>;
}

export interface FollowerEntry {
  state: string;
  event: string;
  actor: string;
  reason: string;
  at: string;
}

export interface CopyFollower {
  decisionsConsumed: number;
  cursor: number;
  strategies: Record<string, FollowerEntry>;
  overrides: Array<FollowerEntry & { key: string; previousState: string }>;
}

// ─── Research / Market Intelligence (Evidence plane, source registry, queue, packages) ───

export interface EvidenceRow {
  evidence_id: string;
  source_kind: string;
  external_id?: string | null;
  source_uri?: string | null;
  topic?: string | null;
  headline?: string | null;
  content_hash?: string | null;
  relevance?: number | null;
  confidence?: number | null;
  source_quality?: number | null;
  markets: string[];
  timeframes: string[];
  regimes: string[];
  hypothesis?: string | null;
  trust_ladder: number;
  note?: string | null;
  market_data_available?: boolean;
  created_at: string;
  updated_at: string;
  is_authorisation?: boolean;
  trade_authority?: string;
}

export interface ResearchPackageRow {
  package_id: string;
  title?: string | null;
  hypothesis?: string | null;
  method?: string | null;
  limits?: string | null;
  evidence_ids: string[];
  status: "recorded" | "retired";
  note?: string | null;
  created_at: string;
  updated_at: string;
  is_authorisation?: boolean;
  trade_authority?: string;
  evidence_lineage?: EvidenceRow[];
  evidence_ids_not_found?: string[];
  backed_trust?: number | null;
}

export interface ResearchSourceRow {
  source_id: string;
  source_type: string;
  provider: string;
  kind: string;
  url_or_feed?: string | null;
  frequency?: string | null;
  markets: string[];
  topics: string[];
  reliability: number;
  cost: string;
  license?: string | null;
  last_sync?: string | null;
  status: "active" | "paused" | "retired" | "error";
  note?: string | null;
  created_at: string;
  updated_at: string;
  is_authorisation?: boolean;
  trade_authority?: string;
}

export interface OkxEquityInstrument {
  market_id: string;
  symbol: string;
  quote_currency: "USDT" | "USDC";
  state: "live";
  tick_size: string | null;
  lot_size: string | null;
  listed_at: string | null;
}

export interface OkxEquityBar {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

export interface OkxEquityMarketWindow {
  source_id: string;
  provider: string;
  source_uri: string;
  instrument_type: "tokenized_equity";
  symbol: string;
  exchange: string;
  currency: string;
  timeframe: string;
  session_timezone: string;
  price_adjustment: string;
  delayed: boolean | null;
  fetched_at: number;
  data_as_of: number;
  bars: OkxEquityBar[];
  is_authorisation: false;
  trade_authority: string;
}

export interface OkxEquityDailyValidation {
  validation_version: string;
  status: "structurally_valid";
  scope: "daily_bar_structure_and_provenance_only";
  market_id: string;
  timeframe: "D1";
  session_timezone: "UTC";
  bar_count: number;
  first_bar_date: string;
  last_bar_date: string;
  observed_missing_utc_calendar_days: number;
  calendar_gaps_are_observations_only: true;
  session_calendar_verified: false;
  price_adjustment: string;
  delayed: boolean | null;
  strategy_performance_validated: false;
  content_hash: string;
  production_asset_eligibility: {
    eligible: false;
    reason: "tokenized_equity_research_only";
  };
  read_only: true;
  is_authorisation: false;
  trade_authority: string;
}

export interface OkxEquityResearchPreview {
  market_id: string;
  window: OkxEquityMarketWindow;
  validation: OkxEquityDailyValidation;
  read_only: true;
  is_authorisation: false;
  trade_authority: string;
}

export interface OkxEquityDailyCapture {
  market_id: string;
  validation: OkxEquityDailyValidation;
  evidence: {
    evidence_id: string;
    content_hash: string;
    is_new: boolean;
  };
  is_new: boolean;
  action: "captured";
  is_authorisation: false;
  trade_authority: string;
}

// ─── Evidence Partners (S9 ecosystem): /research/partners --------------------
export interface EvidencePartnerRow {
  partner_id: string;
  name: string;
  kind: "academic" | "data_vendor" | "community" | "institution" | "individual" | string;
  status: "active" | "suspended" | "retired" | string;
  contact: string;
  homepage: string;
  note: string;
  created_at: string;
  updated_at: string;
  is_authorisation?: boolean;
  trade_authority?: string;
}

export interface ResearchPartnersSummary {
  total: number;
  per_kind: Record<string, number>;
  per_status: Record<string, number>;
  active: number;
  attributed_evidence: number;
  unattributed_evidence: number;
  per_partner: Record<string, { evidence: number; sources: number }>;
  read_only?: boolean;
  is_authorisation?: boolean;
  trade_authority?: string;
}

export interface ResearchQueueItem {
  item_id: string;
  problem: string;
  expected_value: number;
  data_availability: number;
  research_cost: number;
  risk: number;
  novelty: number;
  reproducibility: number;
  priority_score: number;
  priority_label: string;
  market_type?: "fx" | "crypto";
  candidate_type?: "price_context" | "event_driven" | "volatility_shift" | "session_structure";
  symbol?: string;
  timeframe?: string;
  evidence_ids: string[];
  origin_ref?: string | null;
  status: "queued" | "active" | "completed" | "superseded";
  note?: string | null;
  created_at: string;
  updated_at: string;
  evidence_lineage?: EvidenceRow[];
  evidence_ids_not_found?: string[];
  backed_trust?: number | null;
  is_authorisation?: boolean;
  trade_authority?: string;
}

export type ResearchCandidateType =
  NonNullable<ResearchQueueItem["candidate_type"]>;

export interface ResearchMarketCandidateInput {
  problem: string;
  candidate_type: ResearchCandidateType;
  expected_value: number;
  data_availability: number;
  research_cost: number;
  risk: number;
  novelty: number;
  reproducibility: number;
}

export interface ResearchMarketAnalysis {
  method: string;
  evidence_id: string;
  evidence_content_hash: string | null;
  source_id: string;
  provider: string;
  symbol: string;
  timeframe: string;
  bar_count: number;
  first_bar_at: number;
  last_bar_at: number;
  data_as_of: number;
  window_hash: string;
  metrics: {
    close_change_fraction: number;
    up_close_steps: number;
    down_close_steps: number;
    unchanged_close_steps: number;
    mean_intrabar_range_fraction: number;
    mean_absolute_close_change_fraction: number | null;
    sample_std_close_change_fraction: number | null;
    max_close_drawdown_fraction: number;
  };
  read_only: boolean;
  is_authorisation: boolean;
  trade_authority: string;
}

export interface ResearchQueueSummary {
  total: number;
  per_status: Record<string, number>;
  queued_average_priority: number;
  next_up: Array<{ item_id: string; problem: string; priority_score: number }>;
  known_statuses: string[];
  dimension_weights?: Record<string, number>;
  is_authorisation?: boolean;
  trade_authority?: string;
}

export interface TrustSummary {
  total: number;
  per_source: Record<string, number>;
  per_ladder: Record<string, number>;
  ladder_labels: Record<string, string>;
  known_source_kinds: string[];
  is_authorisation?: boolean;
  trade_authority?: string;
}

// ─── User home band (row 755, UX-03): "Your Investment Intelligence" ─────────

export interface RegimeSnapshot {
  symbol: string;
  bars: number;
  trades: number;
  regime: string;
}

export interface OpportunityRiskCheck {
  name: string;
  passed: boolean;
  detail?: unknown;
  permission?: string;
}

export interface OpportunityEvidence {
  source?: string;
  risk_decision?: {
    decision_id?: string;
    candidate_id?: string;
    kind?: string;
    reason?: string;
    checks?: OpportunityRiskCheck[];
  };
  portfolio_allocation_check?: OpportunityRiskCheck;
  candidate?: {
    candidate_id?: string;
    thesis_id?: string;
    symbol?: string;
    direction?: string;
    entry?: number;
    stop_loss?: number;
    take_profit?: number;
    size?: number;
    risk_reward?: number;
    confidence?: number;
    priority?: number;
    status?: string;
    created_at?: number;
  };
  stage?: {
    strategy_id?: string | null;
    strategy_stage?: string | null;
    live_allowed?: boolean;
    note?: string;
  };
  screen?: { rubric?: string };
}

export interface OpportunityHistoryEntry {
  ts: string;
  status: string;
  note?: string;
}

export interface OpportunityRow {
  opportunity_id: string;
  symbol: string;
  direction: Direction;
  status: string;
  score: number;
  confidence: number;
  risk_ok: boolean;
  allocation_ok: boolean;
  live_eligible: boolean;
  strategy_stage: string;
  execute_pending: boolean;
  detected_at: string;
  source?: string;
  session_key?: string;
  thesis_id?: string;
  candidate_id?: string;
  strategy_id?: string | null;
  entry?: number;
  stop_loss?: number;
  take_profit?: number;
  size?: number;
  risk_reward?: number;
  priority?: number;
  risk_reason?: string | null;
  allocation_reason?: string | null;
  live_eligibility_reason?: string | null;
  screen_reasons?: string[];
  evidence?: OpportunityEvidence;
  qualified_at?: string | null;
  approved_at?: string | null;
  executed_at?: string | null;
  ticket_key?: string | null;
  history?: OpportunityHistoryEntry[];
}

export interface ResearchSummaryView {
  registered: number;
  validated: number;
  by_stage: Record<string, number>;
  bottlenecks: Array<{ gate: string; fails: number; evaluated: number }>;
}

// ─── UX-04 Command Center (row 758): operational attention reads ────────────

export interface TenancyReport {
  model: string;
  multi_tenant: boolean;
  authenticated: boolean;
  auth_enforcement: string;
  acting_principal: string | null;
  [key: string]: unknown;
}

export interface ResearchGateRow {
  strategy_id: string;
  stage: string | null;
  passed: boolean | null;
  samples: number | null;
  expected_value: number | null;
  gates: Record<string, boolean>;
  drawdown_gate: unknown;
}

export interface ResearchPromotionsView {
  ok: boolean;
  by_stage: Record<string, number>;
  timeline: Array<{ strategy_id: string; stage: string; events: Array<{ kind: string; value: string }> }>;
}

export interface DriftProposal {
  strategy_id: string;
  reasons: string[];
  current: Record<string, unknown>;
}

export interface DriftSignalView {
  strategy_id: string;
  status: "ok" | "watch" | "alert" | string;
  observations: number;
  baseline: Record<string, number>;
  current: Record<string, number>;
  reasons: string[];
}

export interface DriftStatusView {
  ok: boolean;
  watched: number;
  alerts: number;
  watch: number;
  signals?: DriftSignalView[];
  quarantine_proposals: DriftProposal[];
  contract?: string;
}

export interface StrategyLearnRow {
  strategy_id: string;
  passed: boolean;
  expected_value: number;
  [key: string]: unknown;
}

export interface ResearchLearnView {
  track: string;
  count: number;
  win_rate: number;
  expected_value: number;
  profit_factor: number;
  by_regime_edge: Record<string, number>;
  by_session_edge: Record<string, number>;
  strategies: StrategyLearnRow[];
  storage: string;
}

export interface ExecutionLearnView {
  track: string;
  count: number;
  win_rate: number;
  wins: number;
  losses: number;
  net_pnl: number;
  avg_pnl: number;
  avg_slippage: number;
  avg_delay_ms: number;
  avg_fees: number;
  fill_count: number;
  error_counts: Record<string, number>;
  storage: string;
}

export interface LearningGenerationProposal {
  source_strategy_id: string;
  source_asset: string;
  source_run_id: string | null;
  source: string;
  source_count: number;
  source_start_pos: number;
  validation_start_pos: number;
  source_cost_r: number;
  source_validation_oos_ev: number;
  bucket: { session: string; regime: string };
  bucket_oos_samples: number;
  bucket_oos_expected_value: number;
  spec: {
    spec_id: string;
    title: string;
    family: string;
    asset: string;
    notes: string;
    htf_tf: string;
    setup_tf: string;
    trigger_tf: string;
    trigger_model: string;
    exit_model: string;
    min_rr: number | null;
    sessions: string[];
    regimes_allowed: string[];
    tags: string[];
    requested_by: string;
  };
  definition: {
    strategy_id: string;
    family: string;
    asset: string;
    sessions: string[];
    regimes_allowed: string[];
  };
  variant_hash: string;
  requires_fresh_validation: boolean;
  registered: false;
  trade_authority: string;
}

export interface LearningGenerationProposalsView {
  eligible: boolean;
  reason: string | null;
  source?: string;
  cost_r?: number;
  run_id?: string | null;
  minimum_oos_bucket_samples?: number;
  proposals: LearningGenerationProposal[];
  registered: false;
  diagnostics?: {
    passing_source_reports: number;
    oos_observations: number;
    unsupported_session_observations: number;
    unsupported_sessions: Record<string, number>;
    missing_regime_observations: number;
    supported_bucket_count: number;
    insufficient_sample_buckets: number;
    non_positive_buckets: number;
    qualified_buckets: number;
    compiled_proposals: number;
  };
}

export interface LearningSplitView {
  generated_at: number;
  research: ResearchLearnView;
  execution: ExecutionLearnView;
  generation_proposals?: LearningGenerationProposalsView;
  note: string;
}

export interface QualityStatusView {
  ok: boolean;
  status: string;
  generated_at: number;
  areas: Record<string, { status: string }>;
}

export interface ReviewQueueItem {
  kind: string;
  strategy_id: string;
  asset: string;
  from_stage: string;
  to_stage: string;
  reasons: string[];
  engine_running: boolean;
  eligible: boolean;
}

export interface ReviewQueueView {
  ok: boolean;
  count: number;
  safe: number;
  quarantine_proposals: number;
  promotion_candidates: number;
  items: ReviewQueueItem[];
}

export interface AutonomousOpsResultItem {
  kind: string;
  strategy_id: string;
  asset?: string;
  from_stage?: string | null;
  to_stage?: string | null;
  reason?: string;
}

export interface AutonomousOpsLastCycle {
  cycle: number;
  at: number;
  queued?: number;
  applied?: AutonomousOpsResultItem[];
  deferred?: AutonomousOpsResultItem[];
  refused?: AutonomousOpsResultItem[];
  error?: string;
  contract?: string;
}

export interface AutonomousOpsStatusView {
  ok: boolean;
  running: boolean;
  enabled_by_env: boolean;
  interval_seconds: number;
  cycles: number;
  applied_total: number;
  errors: string[];
  last: AutonomousOpsLastCycle | null;
  contract: string;
}

// ─── UX-06 Research Experience (row 760): the RMI-03 mission widget ──────────

export interface MissionCrewSeat {
  role: string;
  task: string;
  task_class: string;
  model: string;
}

export interface MissionQueueRef {
  item_id: string;
  problem: string;
  status: string;
  priority_score: number;
}

export interface MissionPackageRef {
  package_id: string;
  title: string;
  status: string;
  backed_trust?: number | null;
}

export interface ResearchMissionRow {
  mission_id: string;
  queue_item_id: string;
  brief: string;
  crew: MissionCrewSeat[];
  model: string;
  status: "assigned" | "running" | "delivered" | "failed";
  output_package_id?: string | null;
  note?: string | null;
  created_at: string;
  updated_at?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  queue_item: MissionQueueRef | null;
  package: MissionPackageRef | null;
  is_authorisation?: boolean;
  trade_authority?: string;
}

export interface ResearchMissionRunnerView {
  enabled_by_env: boolean;
  running: boolean;
  is_authorisation?: boolean;
  trade_authority?: string;
}

export interface ResearchMissionsListView {
  missions: ResearchMissionRow[];
  runner: ResearchMissionRunnerView | null;
}

export interface ResearchMissionRunStep {
  role: string;
  task_class?: string;
  status: string;
  result?: Record<string, unknown> | null;
}

export interface ResearchMissionRunView {
  run_id: string;
  mission_id: string;
  status: "queued" | "running" | "completed" | "failed" | "interrupted";
  provider: string;
  model: string;
  steps: ResearchMissionRunStep[];
  result: {
    draft?: {
      title?: string;
      hypothesis?: string;
      method?: string;
      limits?: string;
      evidence_ids?: string[];
    };
  };
  error_code: string;
  error_detail: string;
  created_at: string;
  updated_at: string;
  started_at: string;
  finished_at: string;
}

export interface ResearchMissionRunStatus {
  run: ResearchMissionRunView | null;
  runner: { enabled_by_env: boolean; running: boolean };
  input_readiness: {
    ready: boolean;
    reason: string;
    detail: string;
  } | null;
}

export interface MissionsSummaryView {
  total: number;
  open: number;
  per_status: Record<string, number>;
  known_statuses: string[];
  is_authorisation?: boolean;
  trade_authority?: string;
}

export interface IntelligenceRouterView {
  routes: Array<{ task_class: string; tier: string; model: string; source: string; reachable: boolean }>;
  tiers: string[];
  task_classes: string[];
  probe: { reachable: boolean; models: string[]; model_count: number };
  configured_model: string | null;
  cloud_fallback: { wired: boolean; note: string };
}

// ─── UX-07 Strategy Builder (row 761): the user intake path ──────────────────

export interface IntakeSpec {
  description: string;
  asset: string;
  family_hint: string;
  htf_tf: string;
  setup_tf: string;
  trigger_tf: string;
  trigger_model: string;
  exit_model: string;
  min_rr: number | null;
  size_r: number | null;
  sessions: string[];
  count: number;
}

export interface IntakeAmbiguity {
  phrase: string;
  meaning: string;
  resolved_to: string;
}

export interface IntakeVet {
  verdict: string;
  family?: string | null;
  asset?: string;
  htf_tf?: string;
  setup_tf?: string;
  trigger_tf?: string;
  trigger_model?: string | null;
  exit_model?: string | null;
  params?: Record<string, number>;
  sessions?: string[];
  reasons?: string[];
  warnings?: string[];
  required_market_data?: Record<string, unknown>;
  required_features?: Record<string, unknown>;
  assumptions?: string[];
  ambiguities?: IntakeAmbiguity[];
}

export interface IntakeTestResult {
  ok: boolean;
  strategy_id: string;
  family: string;
  asset: string;
  source: string;
  count: number;
  feature_rows: number;
  trades: number;
  elapsed_seconds: number;
  stage: string;
  warnings?: string[];
}

export interface IntakeEntry {
  id: string;
  status: string;
  created_at: string;
  requested_by: string;
  spec: IntakeSpec;
  vet: IntakeVet;
  test: IntakeTestResult | null;
  registry_strategy_id: string | null;
}

// ─── UX-08 Strategy Lab UI (row 762): the DSPy / model segment ───────────────

export interface DspyProgramInfo {
  program_id: string;
  school: string;
  modules: string[];
  input_form: string;
  output_form: string;
}

export interface DspyStatusView {
  ok: boolean;
  enabled: boolean;
  reason: string;
  gate_env: string;
  dspy_installed: boolean;
  dspy_version: string | null;
  lm_configured: string[];
  lm: {
    ok: boolean;
    provider: string;
    model: string;
    base_url: string | null;
    error: string;
  };
  programs: DspyProgramInfo[];
  metric_weights: Record<string, number>;
  sources: Record<string, { observations: number }>;
  governance: string;
}

export interface DspyProviderInfo {
  provider: string;
  kind: string;
  key_present: boolean;
  base_url: string | null;
  reachable: boolean | null;
  model_count: number;
}

export interface DspyModelsView {
  ok: boolean;
  dspy_installed: boolean;
  providers: DspyProviderInfo[];
  models: Array<{ name: string; size_gb: number; digest: string }>;
  local_reachable: boolean;
  configured: {
    provider: string;
    model: string | null;
    api_key_present: boolean;
    auto_model: string | null;
  };
  adapter: { note: string; priority: string };
}

export interface DspyProgramVersion {
  program: string;
  version: string;
  status: string;
  dataset: string;
  optimizer: string;
  validation: string;
  created_at: string;
  compiled_score?: number;
  baseline_score?: number;
  lm_provider?: string;
  lm_model?: string;
  trials?: number;
}

export interface DspyRegistryView {
  ok: boolean;
  file: string;
  count: number;
  versions: DspyProgramVersion[];
}

// ─── Partner network (S11): provider registry joined to order venues ─────────

export interface PartnerView {
  provider_id: string;
  name: string;
  provider_type: string;
  supported_venues: string[];
  registry_status: string;
  attestation_status: string;
  attested_by: string;
  attested_at: string;
}

export interface PartnerVenuePartner {
  provider_id: string;
  name: string;
  attestation_status: string;
}

export interface PartnerVenueView {
  venue: string;
  executed: boolean;
  state: string;
  partners: PartnerVenuePartner[];
}

export interface PartnerCoverageView {
  registered_partners: number;
  attested_partners: number;
  pending_attestations: number;
  venues: number;
  venues_accounted: number;
  executing_venues_unaccounted: string[];
  executing_venues_pending: string[];
}

export interface PartnerNetworkView {
  generated_at: number;
  partners: PartnerView[];
  venues: PartnerVenueView[];
  coverage: PartnerCoverageView;
  note: string;
}

export interface PartnerAttestationView {
  provider_id: string;
  provider_name: string;
  provider_type: string;
  supported_venues: string[];
  status: string;
  attested_by: string;
  attested_at: string;
  note: string;
  created_at: string;
  updated_at: string;
  is_authorisation?: boolean;
  trade_authority?: string;
}

export interface PartnerPolicyView {
  policy: {
    attestation_statuses: string[];
    venue_states: string[];
    attestation_meaning: string;
    not_an_authority: string;
    data_feeds_note: string;
    evidence_note: string;
  };
  is_authorisation?: boolean;
  trade_authority?: string;
}

// ─── Company P&L attribution (S8, read-only accountability) ──────────────────

export interface PnlCompanySummary {
  net_pnl: number;
  trades: number;
  strategies: number;
  desks: number;
  owners: number;
  attributed_pnl: number;
  unattributed_pnl: number;
  attribution_coverage: number | null;
}

export interface PnlStrategyRow {
  strategy_id: string;
  desk: string;
  owner: string;
  total_trades: number;
  winning_trades: number;
  losing_trades: number;
  gross_pnl: number;
  net_pnl: number;
  win_rate: number;
  profit_factor: number;
  max_drawdown: number;
  proven: boolean;
}

export interface PnlDeskRow {
  desk: string;
  net_pnl: number;
  trades: number;
  strategies: number;
  proven: boolean;
  owners: string[];
}

export interface PnlOwnerRow {
  owner: string;
  net_pnl: number;
  trades: number;
  strategies: number;
  proven: boolean;
  desks: string[];
}

export interface PnlAttributionView {
  generated_at: number;
  company: PnlCompanySummary;
  by_strategy: PnlStrategyRow[];
  by_desk: PnlDeskRow[];
  by_owner: PnlOwnerRow[];
  min_samples: number;
}

// ─── Strategy NFTs (economy marketplace, read-only) ──────────────────────────

export interface NftListingView {
  price_usd: number;
  listed_at: string;
}

export interface NftHistoryEntry {
  event: string;
  at: string;
  price_usd?: number;
  from?: string;
  to?: string;
}

export interface StrategyNftView {
  token_id: string;
  strategy_id: string;
  provenance: string;
  owner: string;
  stage: string;
  family: string;
  asset: string;
  valuation_tier: string;
  valuation_score: number;
  created_at: string;
  for_sale: boolean;
  listing: NftListingView | null;
  history: NftHistoryEntry[];
}

export interface ResearchRewardPolicyView {
  ok: boolean;
  source: string;
  min_credits: number;
  max_credits: number;
  base_credits: number;
  quality_bonus: number;
  weights: Record<string, number>;
  bounded_by: string;
  rewarded_on: string;
}

// ─── Portfolio allocation engine + correlation (S4, read-only) ───────────────

export interface AllocationDetailRow {
  strategy_id: string;
  volatility: number;
  base_weight: number | null;
  correlation_penalty: number;
  cap: number;
  weight: number;
}

export interface AllocationProposalView {
  method: string;
  status: string;
  universe: string[];
  weights: Record<string, number>;
  cash: number;
  detail: AllocationDetailRow[];
  insufficient_data: string[];
  reason: string;
  generated_at: number;
}

export interface CorrelationPairView {
  a: string;
  b: string;
  correlation: number;
  samples: number;
  net_pnl_a: number;
  net_pnl_b: number;
  diversifying: boolean;
  concentrated: boolean;
}

export interface CorrelationView {
  generated_at: number;
  pairs: CorrelationPairView[];
  insufficient_data: string[];
  strategies_tracked: number;
}

export interface AllocationDecisionView {
  strategy_id: string;
  ok: boolean;
  used_fraction: number;
  cap_fraction: number;
  projected_gross: number;
  reason: string;
  checked_at: number;
}

export interface AllocationBoardView {
  institutional_default_cap: number;
  explicit_caps: Record<string, number>;
  live_gate: Record<string, AllocationDecisionView>;
}

// ─── DSPy model governance (row 784): report-only gate/drift detection ───────

export interface DspyGovernanceGate {
  state: string;
  compiled_score: number | null;
  baseline_score: number | null;
  margin: number | null;
}

export interface DspyGovernanceModel {
  state: string;
  compiled_on: string | null;
  served_model: string | null;
}

export interface DspyGovernanceProgram {
  program: string;
  version: string;
  status: string;
  promoted: boolean;
  gate: DspyGovernanceGate;
  model: DspyGovernanceModel;
  alert: boolean;
}

export interface DspyGovernanceAlert {
  kind: string;
  severity: string;
  program: string;
  version: string;
  status: string;
  detail: string;
}

export interface DspyGovernanceView {
  ok: boolean;
  route: string;
  served: {
    provider: string;
    model: string;
    local_reachable: boolean;
    available_models: string[];
  };
  programs: DspyGovernanceProgram[];
  alerts: DspyGovernanceAlert[];
  note: string;
}

// ─── Workforce Control Plane (row 5810-ish): governed worker loop ────────────

export interface WorkforceSeatView {
  seat_id: string;
  title: string;
  department: string;
  reports_to: string | null;
  layer: string;
  layer_role: string;
  task_class: string | null;
  mission: string;
  observes: string[];
  proposes_never_executes: boolean;
  is_authorisation: boolean;
  trade_authority: string;
}

export interface WorkforceLayerRole {
  layer: string;
  order: number;
  role: string;
}

export interface WorkforceSeatsView {
  ok: boolean;
  count: number;
  seats: WorkforceSeatView[];
  summary: {
    count: number;
    by_layer: Record<string, number>;
    by_department: Record<string, number>;
    layers: WorkforceLayerRole[];
  };
  proposals: number;
  open_proposals: number;
}

export interface WorkforceProposalView {
  proposal_id: string;
  seat_id: string;
  seat_title: string;
  department: string;
  layer: string;
  task_class: string | null;
  brief: string;
  task: string;
  model: string;
  note: string;
  status: string;
  executed: boolean;
  act: string;
  gateway: Record<string, unknown>;
  created_at: string;
}

export interface WorkforceProposalsView {
  ok: boolean;
  count: number;
  proposals: WorkforceProposalView[];
}

// ─── Developer Hub (row 756, M11.3): route catalogue from the registered app ─

export interface DeveloperPolicyView {
  ok: boolean;
  prefix: string;
  scopes: string[];
  write_scopes: string[];
  default_ttl_seconds: number;
  read_scope_needed_for_get: boolean;
  write_scope_needed_for_mutation: boolean;
  hashed_at_rest: boolean;
  revocable: boolean;
  durable: boolean;
  enforcement_enabled: boolean;
  note: string;
}

export interface DeveloperTokenView {
  token_id: string;
  user_id: string;
  label: string;
  scopes: string[];
  prefix: string;
  created_at: string;
  expires_at: string | null;
  revoked_at: string | null;
  last_used_at: string | null;
  active: boolean;
}

export interface DeveloperTokensView {
  ok: boolean;
  count: number;
  tokens: DeveloperTokenView[];
}

export interface RouteParameter {
  name: string;
  location: string;
  required: boolean;
  type: string | null;
}

export interface RouteRequestBody {
  content_type: string;
  required: boolean;
  type: string | null;
}

export interface RouteResponse {
  description: string;
  type: string | null;
}

export interface SystemRoute {
  path: string;
  method: string;
  operation_id: string | null;
  summary: string | null;
  description: string | null;
  tags: string[];
  parameters: RouteParameter[];
  request_body: RouteRequestBody | null;
  responses: Record<string, RouteResponse>;
}

export interface SystemRoutesView {
  ok: boolean;
  generated_at: string;
  title: string;
  api_version: string;
  counts: { operations: number; paths: number; methods: Record<string, number> };
  tags: string[];
  routes: SystemRoute[];
}

// ─── UX-09 XTAIG Economy (row 763): the payments / service-access segment ────

export interface PaymentsStatusView {
  service: string;
  mode: string;
  provider: string;
  locked: boolean;
  live_armed: boolean;
  gate_live_allowed: boolean;
  provider_configured: boolean;
  webhook_configured: boolean;
  ledger_succeeded: number;
  ledger_total: number;
  last_error: string | null;
}

export interface PaymentProviderRow {
  name: string;
  configured: boolean;
  live_wired: boolean;
}

export interface PaymentProvidersView {
  available: PaymentProviderRow[];
  selected: string;
}

export interface WalletEntry {
  entry_id: string;
  user_id: string;
  amount_usd: number;
  status: string;
  provider: string;
  charge_id: string;
  description: string;
  plan: string;
  created_at: number;
  details: Record<string, unknown>;
}

export interface WalletView {
  user_id: string;
  balance_usd: number;
  succeeded: number;
  refunded: number;
  pending: number;
  entries: WalletEntry[];
}

export interface ProductInfo {
  product_id: string;
  name: string;
  price_usd: number;
  entitlement: string;
  duration_days: number;
  grace_days: number;
  grants_trade_permission: boolean;
  description: string;
}

export interface ProductEntitlementInfo {
  entitlement_id: string;
  user_id: string;
  product_id: string;
  entitlement: string;
  state: string;
  price_usd: number;
  currency: string;
  charge_id: string;
  started_at: number;
  expires_at: number;
  grace_until: number;
  note: string;
}

export interface ProductsView {
  ok: boolean;
  catalog: ProductInfo[];
  actor: string | null;
  entitlements: {
    user_id: string;
    owner_override?: boolean;
    challenge_management: boolean;
    effective_entitlements?: string[];
    entitlements: ProductEntitlementInfo[];
    catalog: ProductInfo[];
  };
}

// -- UX-10 Developer Home (row 764): the measured verification signal ---------

export interface HealthView {
  status: string;
  version: string;
  account?: Record<string, unknown>;
}

export interface VerificationGate {
  ok: boolean;
  detail?: string;
  passed?: number;
  failed?: number;
  errors?: number;
  skipped?: number;
  total?: number;
  seconds?: number;
}

export interface VerificationView {
  ok: boolean;
  present: boolean;
  generated_at: string | null;
  source: string;
  gates: Record<string, VerificationGate>;
  summary: { gates_total: number; passed: number; failed: number };
  error?: string;
}

// -- UX-12 Roadmap Explorer (row 766): live from PROJECT_MAP.md ---------------

export interface RoadmapMilestone {
  ref: string;
  goal: string;
  status: string;
  done: boolean;
}

export interface RoadmapPhase {
  number: number;
  title: string;
  weeks: string;
  total: number;
  done: number;
  items: RoadmapMilestone[];
}

export interface RoadmapDecisionRow {
  row: number;
  date: string;
  summary: string;
}

export interface RoadmapWorkItem {
  title: string;
  done: boolean;
}

export interface RoadmapCounts {
  phases: number;
  milestones_total: number;
  milestones_done: number;
  milestones_open: number;
  decision_rows: number;
  open_work: number;
  completed_work: number;
}

export interface RoadmapView {
  present: boolean;
  source: string;
  generated_at: string | null;
  counts: RoadmapCounts;
  phases: RoadmapPhase[];
  decision_log: RoadmapDecisionRow[];
  open_work: RoadmapWorkItem[];
}

export interface ResearchFactoryStage {
  stage: string;
  count: number | null;
}

export interface ResearchFactoryView {
  ok: boolean;
  stages: ResearchFactoryStage[];
  read_only: boolean;
  is_authorisation: boolean;
  trade_authority: string;
}

export interface GrowthSource {
  evidence_count: number;
  package_count: number;
  content_ready: boolean;
}

export interface GrowthView {
  per_source: Record<string, GrowthSource>;
  content_ready_markets: string[];
  content_ready_by_anything: boolean;
  total_evidence: number;
  total_packages: number;
  claimed_by_no_evidence: boolean;
  is_authorisation?: boolean;
  trade_authority?: string;
}

export interface KnowledgeView {
  total: number;
  per_status: Record<string, number>;
  cited_evidence_ids: number;
  known_statuses: string[];
  is_authorisation?: boolean;
  trade_authority?: string;
}

// ─── Go-live readiness (S12 controlled launch): /system/launch-readiness ─────

export type LaunchCheckSeverity = "hard" | "advisory";

export interface LaunchCheck {
  id: string;
  label: string;
  ok: boolean;
  severity: LaunchCheckSeverity;
  detail: string;
}

export interface LaunchReadinessView {
  present: boolean;
  ready: boolean;
  blocking: string[];
  checks: LaunchCheck[];
  note: string;
  is_authorisation: boolean;
  trade_authority: string;
}

// -- Accounts (Phase F onboarding) -----------------------------------------

export interface TradingAccount {
  account_id: string;
  venue: string;
  venue_login: string;
  venue_server: string;
  owner_user_id: string;
  display_name: string;
  venue_currency: string;
  status: string;
  provider: string;
  program: string;
  provider_product_type?: string;
  tournament_template_id?: string;
  binding_source?: string;
  // Declared MT5 identity-verification state (entry unification
  // step 2). Absent/empty status = legacy row, unknown -- never
  // rendered as verified. stored_unverified blocks consent/worker.
  verification?: {
    status?: string;
    reason?: string;
    verified_at?: string | null;
  } | null;
  created_at: string;
  updated_at: string;
}

export interface AccountConnection {
  connection_id: string;
  account_id: string;
  connection_kind: string;
  credential_slot: string;
  status: string;
  last_connected_at?: string | null;
  last_heartbeat_at?: string | null;
  last_error?: string | null;
}

export interface CredentialStatus {
  venue: string;
  account_id: string;
  fields: Record<string, boolean>;
  complete: boolean;
  missing: string[];
  // Outcome of the last credential store (MT5 only; CEX has no probe
  // concept so these stay undefined there). verified is true only when a
  // probe accepted the credentials; false with a verification reason
  // when they were stored unverified; undefined when never recorded.
  verified?: boolean;
  verification?: string | null;
  verified_at?: string | null;
}

export interface AccountLiveAuthorizationStatus {
  ok?: boolean;
  account_id: string;
  authorized: boolean;
  account_environment?: string | null;
  consented_at?: string | null;
  is_authorisation?: false;
  trade_authority?: string;
  isolation?: {
    caller_authenticated: boolean;
    ownership_verified: boolean;
  };
}

/** One device-pushed live-trading snapshot (Phase 1 bridge, bundle §3).
 * The device is the single source of truth; the site never derives
 * authorization from the cloud's own row while a snapshot exists. */
export interface LiveTradingSnapshot {
  schema?: number;
  account_id: string;
  /** Venue identity the device snapshot is keyed by (MT5 login + server).
   * Device and cloud use different account_id namespaces, so the venue
   * identity is what links a snapshot to its account. */
  venue?: string;
  venue_login?: string;
  venue_server?: string;
  authorized: boolean;
  account_environment?: string | null;
  consented_at?: string | null;
  authorization_reason?: string;
  armed: boolean;
  engine_running: boolean;
  would_start: boolean;
  promotion_cleared: string[];
  launch_checks: {
    id: string;
    label?: string;
    ok: boolean;
    detail?: string;
  }[];
  refusals: string[];
  collected_at: number;
  source?: string;
}

export interface LiveTradingSnapshotEnvelope {
  account_id: string;
  state: "fresh" | "stale" | "missing";
  fresh: boolean;
  max_age_seconds: number;
  snapshot: LiveTradingSnapshot | null;
  received_at: number | null;
  source: string | null;
  isolation?: {
    caller_authenticated: boolean;
    ownership_verified: boolean;
  };
}

/** A deferred live-authorization request (bundle §5.3): the site records
 * it, the device carries it out and reports the outcome back. */
export interface LiveGrantRequest {
  request_id: string;
  account_id: string;
  owner_user_id: string;
  kind: "grant" | "revoke";
  status: "pending" | "granted" | "refused";
  reason: string;
  requested_at: number;
  resolved_at: number | null;
  resolved_by: string;
}

export interface AccountRow extends TradingAccount {
  // List visibility: "owner" for the caller's own accounts;
  // "operator_read_only" for another owner's account shown to an
  // allowlisted operator. Read-only rows carry no manage/consent actions.
  visibility?: "owner" | "operator_read_only";
  owned_by_caller?: boolean;
  owner_display_name?: string | null;
  // Cloud->device link-sync state (entry unification step 5): a
  // stored-unverified cloud link pending device verification, or
  // its terminal outcome. Absent = no sync row for this account.
  link_sync?: {
    status?: string;
    reason?: string;
    attempts?: number;
    credential_erased?: boolean;
    requested_at?: number;
    resolved_at?: number | null;
  } | null;
  connections?: AccountConnection[];
  credentials?: CredentialStatus;
  liveAuthorization?: AccountLiveAuthorizationStatus;
  liveTrading?: LiveTradingSnapshotEnvelope;
  riskPolicy?: AccountRiskProfileView;
  baseline?: {
    has_baseline?: boolean;
    start_equity?: number | null;
    source?: string | null;
  } | null;
}

export interface ChallengeRuleValue {
  value?: number | null;
  status: "known" | "unknown" | "conflicted" | "not_applicable";
  source?: string | null;
  note?: string | null;
}

export interface ChallengePolicyRecord {
  provider: string;
  program: string;
  account_type?: string | null;
  account_size: number;
  account_size_source?: string | null;
  server?: string | null;
  server_source?: string | null;
  policy_version: string;
  effective_from?: string | null;
  effective_until?: string | null;
  effective_window_source?: string | null;
  profit_target?: ChallengeRuleValue;
  daily_loss_limit?: ChallengeRuleValue;
  max_drawdown?: ChallengeRuleValue;
  minimum_trading_days?: ChallengeRuleValue;
  max_leverage?: ChallengeRuleValue;
  drawdown_type?: string | null;
  drawdown_type_source?: string | null;
  consistency_rule?: number | null;
  consistency_rule_source?: string | null;
  server_utc_offset_hours?: number | null;
  server_utc_offset_source?: string | null;
  window_utc_offset_hours?: number | null;
  window_utc_offset_source?: string | null;
  weekend_close_lead_minutes?: number | null;
  weekend_close_lead_source?: string | null;
  weekend_risk_multiplier?: number | null;
  weekend_risk_multiplier_source?: string | null;
  instruments?: {
    default?: string;
    allowed_symbols?: string[];
    denied_symbols?: string[];
    source?: string | null;
  };
  news?: {
    mode?: string;
    minutes_before?: number | null;
    minutes_after?: number | null;
    source?: string | null;
  };
  overnight?: string;
  overnight_source?: string | null;
  weekend?: string;
  weekend_source?: string | null;
  max_lot?: number | null;
  max_lot_source?: string | null;
  margin_level_stop_out?: number | null;
  margin_level_stop_out_source?: string | null;
  internal_margin_floor?: number | null;
  internal_margin_floor_source?: string | null;
  symbol_schedules?: Record<string, {
    observed_close: number;
    observed_at: number;
    next_open?: number | null;
    source?: string | null;
  }>;
  notes?: string | null;
  missing_rules?: string[];
  is_fully_specified?: boolean;
  is_fully_resolved?: boolean;
  [key: string]: unknown;
}

export interface ChallengeProgramBinding {
  account_login: string;
  server: string;
  provider: string;
  program: string;
  source: string;
}

export interface ChallengeBaselineStatus {
  account_id: string;
  has_baseline: boolean;
  gradeable: boolean;
  origin: string;
  source: string | null;
  restored: boolean;
  start_equity: number | null;
  equity_low: number | null;
  equity_peak: number | null;
  day_start_equity: number | null;
  day_low_equity: number | null;
  day_epoch: number | null;
  trading_days: number;
  last_seen: number | null;
  reason: string | null;
}

export interface AccountChallengeView {
  ok: boolean;
  account_id: string;
  account_login: string;
  server: string;
  binding: ChallengeProgramBinding | null;
  binding_conflict: boolean;
  baseline: ChallengeBaselineStatus;
  baseline_ambiguous: boolean;
  execution_readiness: {
    ready: boolean;
    status: "BLOCKED" | "LIVE";
    blockers: Array<{
      code: string;
      status: "blocked";
      detail: string;
      missing_rules?: string[];
      origin?: string | null;
      eligible_strategies?: string[];
      enabled_binding_count?: number;
      paper_stage_count?: number;
    }>;
    eligible_strategies: string[];
    is_authorisation: false;
  };
  durability?: Record<string, unknown>;
  is_authorisation: false;
  isolation?: {
    caller_authenticated: boolean;
    ownership_verified: boolean;
  };
}

export interface ForTradersPublicReference {
  ok: boolean;
  source_url: string;
  fetched_at: string;
  content: string;
  reference_scope: "generic_public_tournament_guidance";
  is_authorisation: false;
  policy_imported: false;
  trade_authority: "risk/governor.py";
}

export interface ForTradersAffiliateTrackingView {
  ok: boolean;
  provider_id: "fortraders";
  affiliate_code: string;
  redirect_path: string;
  redirect_requests: number;
  last_redirect_at: number | null;
  click_tracking_only: true;
  conversion_tracking: false;
  is_authorisation: false;
  read_only: true;
  share_url: string;
  share_url_error?: string;
}

export interface ForTradersAccountType {
  id: string;
  group: string;
  program_type: "tournament" | "challenge" | "funded";
  label_en: string;
  label_ar: string;
  availability: string;
  mt5_compatibility: string;
  fee_model_en: string;
  fee_model_ar: string;
  selection_enabled: boolean;
  source_url: string;
}

export interface ForTradersAccountCatalog {
  ok: boolean;
  provider: string;
  reviewed_at: string;
  reference_scope: "curated_public_product_catalog";
  account_types: ForTradersAccountType[];
  sources: string[];
  is_authorisation: false;
  trade_authority: "risk/governor.py";
}

export interface ChallengePolicyRegistration {
  provider: string;
  program: string;
  account_type?: string;
  policy_version: string;
  account_size: number;
  account_size_source: string;
  server?: string;
  server_source?: string;
  effective_from?: string;
  effective_until?: string;
  effective_window_source?: string;
  [key: string]: unknown;
}

export interface EntitlementsStatus {
  enforcement_active?: boolean;
  actor?: string | null;
  actor_email?: string | null;
  actor_display_name?: string | null;
  plan?: string | null;
  subscription_status?: string | null;
  bootstrap?: boolean;
  entitlements?: Record<string, boolean>;
  owner_override?: boolean;
  // Commercial product record, distinct from effective server-side authority.
  product_entitlements?: string[];
}

export interface AccountRegistrationResult {
  account: AccountRow;
  account_kind: string;
  kind_basis: string;
  verification: string;
  credentials_stored: boolean;
  baseline_created: boolean;
  arms_trading: boolean;
  credential_fields: string[];
  is_authorisation: boolean;
  trade_authority: string;
}

// Orchestrated MT5 registration (POST /accounts/mt5/register): one call
// from the browser, one report back. Never carries a password; the
// baseline is always pending terminal capture here. The unified form's
// account types are monthly / wednesday (For Traders competitions,
// server derived server-side) and ordinary (a general MT5 account
// whose server the user chooses and the server verifies). An ordinary
// report has no program, policy, binding, challenge state, or
// managed-list entry -- monitoring only, no worker started.
export type Mt5AccountType = "monthly" | "wednesday" | "ordinary";

export interface KnownMt5Server {
  server: string;
  provider: string;
}

export interface Mt5RegistrationResult {
  ok: boolean;
  account_id: string;
  account: AccountRow;
  program: string;
  account_type: Mt5AccountType;
  competition_type: string;
  provider: string;
  server: {
    resolved: boolean;
    server: string | null;
    status: string;
    known?: boolean;
    provider?: string;
  };
  policy: {
    registered?: boolean;
    already_registered?: boolean;
    key?: string;
    policy_version?: string;
    account_size?: number;
    is_fully_specified?: boolean;
    missing_rules?: string[];
  } | null;
  policy_version?: string | null;
  account_size?: number | null;
  verification: string;
  credentials: {
    complete: boolean;
    stored?: boolean;
    fields?: string[];
    reason?: string;
  };
  binding: { bound?: boolean; program?: string; in_force?: boolean };
  challenge_state: {
    applied?: boolean;
    already_active?: boolean;
    state?: string;
  };
  risk_policy_override?: {
    one_position_only: boolean;
    effective?: boolean;
  };
  managed_list: { action?: string; enabled?: boolean };
  // Step 5: present only when the link stored unverified here and
  // entered the cloud->device sync queue.
  link_sync?: {
    state?: string;
    request_id?: string;
    already_queued?: boolean;
    status?: string;
    reason?: string;
  } | null;
  baseline: { status: string };
  monitoring_only: boolean;
  ea_question?: { status: string; detail?: string };
  is_authorisation: false;
}

// Smart Account Onboarding: one discover -> scan -> approve flow for every
// account. The report is evidence, not permission: `is_authorisation` is always
// false and `trade_authority` always names the Risk Governor.
export interface OnboardingCandidate {
  provider: string;
  venue: string;
  server: string;
  account_kind: string;
  connector: string;
  confidence: string;
  sources: string[];
  last_verified_at?: number | null;
  hits?: number;
}

export interface OnboardingQuestion {
  field: string;
  reason: string;
  prefill?: string;
  options?: string[];
  secret?: boolean;
}

export interface OnboardingDiscovery {
  ok: boolean;
  source: string;
  requested_kind: string;
  connector: { id: string; read_only: boolean; venues: string[] };
  candidates: OnboardingCandidate[];
  needs: string[];
  questions: OnboardingQuestion[];
  is_authorisation: boolean;
  trade_authority: string;
}

export interface OnboardingUncertainty {
  code: string;
  detail: string;
}

export interface OnboardingReport {
  source: string;
  requested_kind: string;
  account_kind: string;
  kind_basis: string;
  kind_confirmed: boolean;
  kind_reason: string;
  identity: {
    venue: string;
    venue_login: string;
    venue_server: string;
    provider: string;
    provider_basis?: "probe" | "user_asserted" | "unknown";
    provider_observed?: string;
    program: string;
    provider_product_type?: string;
    provider_program_type?: "tournament" | "challenge" | "funded" | "";
    tournament_template_id?: string;
    display_name: string;
    currency: string;
  };
  connector: string;
  verification: {
    status: "verified" | "unverified" | "failed";
    credentials_verified: boolean;
    probe_available: boolean;
    reason: string;
    detail: string;
    checked_at: string;
  };
  permissions: Record<string, string>;
  risk_rules: {
    known: boolean;
    terms: Record<string, unknown>;
    missing: string[];
    source: string;
  };
  evidence: Record<string, unknown>[];
  uncertainties: OnboardingUncertainty[];
  approval: {
    allowed: boolean;
    refusals: string[];
    requires_acknowledgement: boolean;
    arms_trading: false;
    is_authorisation: false;
    trade_authority: string;
  };
  is_authorisation: false;
  trade_authority: string;
}

export interface OnboardingTournamentTemplate {
  id: string;
  label_en: string;
  label_ar: string;
  provider: string;
  source: "mt5";
  venue: "mt5";
  account_kind: "demo";
  recurrence: "monthly";
  auto_register_after_verified_scan: boolean;
  event_enrollment_required: boolean;
  event_rules_are_instance_specific: boolean;
  copies_previous_instance_rules: boolean;
  creates_event_binding: boolean;
  creates_baseline: boolean;
  arms_trading: boolean;
}

export interface OnboardingScanView {
  ok: boolean;
  scan_id: string;
  report: OnboardingReport;
  expires_at: number;
  is_authorisation: boolean;
  trade_authority: string;
}

export interface OnboardingApproval {
  ok: boolean;
  approved: boolean;
  idempotent: boolean;
  scan_id: string;
  account: AccountRow;
  account_kind: string;
  verification: string;
  credentials_stored: boolean;
  next_actions: string[];
  arms_trading: false;
  message: string;
  is_authorisation: false;
  trade_authority: string;
}

export interface OnboardingServerMemory {
  memory_id: string;
  source: string;
  venue: string;
  provider: string;
  server: string;
  account_kind: string;
  connector: string;
  last_verified_at: number;
  hits: number;
}

// Phase G (commercial offers). An offer is an operator-authored campaign a
// client redeems; it grants a catalogue product or a plan upgrade, never a trade
// permission (`is_authorisation` is False and the Risk Governor stays the only
// trade authority). `grant_kind` is "product" or "plan"; `conditions` is the
// operator's rule set (e.g. `requires_verification`, `allowed_plans`).
export interface OfferRow {
  offer_id: string;
  title: string;
  provider_id: string;
  grant_kind: string;
  grant_ref: string;
  referral_code: string;
  conditions: Record<string, unknown>;
  starts_at: number;
  ends_at: number;
  max_redemptions: number;
  redemption_count: number;
  status: string;
  created_by: string;
  note: string;
  created_at: string;
  updated_at: string;
  is_authorisation: boolean;
  trade_authority: string;
}

// One client's eligibility verdict for one offer. Ineligible offers are listed
// with the rule that excluded *this* user, never another user's data.
export interface OfferEligibilityEntry {
  offer_id: string;
  title: string;
  provider_id: string;
  grant_kind: string;
  grant_ref: string;
  requires_verification: boolean;
  reason: string;
}

export interface OfferAttributionReview {
  attribution_id: string;
  user_id: string;
  user_email: string;
  offer_id: string;
  offer_title: string;
  provider_id: string;
  grant_kind: string;
  grant_ref: string;
  duration_days: number | null;
  tracking_url: string;
  status: string;
  created_at: string;
  converted_at: number;
}

export interface OfferAttributionReviewsView {
  ok: boolean;
  reviews: OfferAttributionReview[];
  count: number;
}

export interface AvailableOffersView {
  user_id: string;
  eligible: OfferEligibilityEntry[];
  ineligible: OfferEligibilityEntry[];
  counts: { eligible: number; ineligible: number };
  note: string;
  is_authorisation: boolean;
  trade_authority: string;
}

export interface OfferRedemptionRow {
  redemption_id: string;
  offer_id: string;
  user_id: string;
  provider_id: string;
  referral_code: string;
  grant_kind: string;
  grant_ref: string;
  status: string;
  reason: string;
  created_at: string;
  updated_at: string;
}

export interface RedemptionsView {
  user_id: string;
  redemptions: OfferRedemptionRow[];
  count: number;
  is_authorisation: boolean;
  trade_authority: string;
}

export interface RedeemResult {
  offer_id: string;
  user_id: string;
  status: string;
  reason: string;
  granted: boolean;
  redeemed?: boolean;
  redemption?: OfferRedemptionRow;
  is_authorisation: boolean;
  trade_authority: string;
}

// ─── Reverse Engineering Agent (research/rea, /rea/*) ────────────────────────
// REA runs an external engine over a shipped artifact and records the run as a
// job. Every payload carries `is_authorisation: false` and the Risk Governor as
// the only trade authority: an investigation proposes findings, never authority.

export interface ReaCapability {
  command: string;
  title: string;
  target_kind: string;
  needs_native_engine: boolean;
  mission: string;
  proposes_never_executes: boolean;
  is_authorisation: boolean;
  trade_authority: string;
}

export interface ReaRegistrySummary {
  count: number;
  commands: string[];
  needs_native_engine: string[];
  known_but_routed: string[];
  read_only: boolean;
  is_authorisation: boolean;
  trade_authority: string;
}

export interface ReaAutoTargetView {
  command: string;
  target: string;
  note: string;
}

export interface ReaAutoResultView {
  command: string;
  target: string;
  job_id: string;
  status: string;
  outcome: string;
  ok: boolean;
  detail?: string;
}

export interface ReaAutoStatusView {
  enabled: boolean;
  running: boolean;
  interval_seconds: number;
  feed_evidence: boolean;
  targets: ReaAutoTargetView[];
  cycles: number;
  last_at: number | null;
  results: ReaAutoResultView[];
  read_only: boolean;
  is_authorisation: boolean;
  trade_authority: string;
}

export interface ReaHealthView {
  available: boolean;
  node_bin: string;
  package_dir: string;
  known_commands: string[];
  timeout_seconds: number;
  registry: ReaRegistrySummary;
  read_only: boolean;
  is_authorisation: boolean;
  trade_authority: string;
}

export interface ReaCapabilitiesView {
  count: number;
  capabilities: ReaCapability[];
  registry: ReaRegistrySummary;
  read_only: boolean;
  is_authorisation: boolean;
  trade_authority: string;
}

export type ReaObservationDisposition =
  | "unreviewed"
  | "needs_verification"
  | "needs_external_research"
  | "dismissed";

export interface ReaObservationReview {
  review_id: string;
  job_id: string;
  observation_id: string;
  disposition: Exclude<ReaObservationDisposition, "unreviewed">;
  rationale: string;
  reviewed_by: string;
  created_at: string;
}

export interface ReaObservation {
  observation_id: string;
  text: string;
  disposition: ReaObservationDisposition;
  review_history?: ReaObservationReview[];
}

export interface ReaJobSummary {
  evidence_id?: string;
  operation?: string;
  provider?: string;
  subject?: string;
  stdout_bytes?: number;
  limitations?: string[];
  observations?: ReaObservation[];
  inferences?: string[];
  unknowns?: string[];
}

export interface ReaJob {
  job_id: string;
  command: string;
  target: string;
  status: string;
  outcome: string;
  requested_by: string;
  evidence_id: string;
  summary: ReaJobSummary;
  progress: Array<Record<string, unknown>>;
  detail: string;
  note: string;
  created_at?: string;
  updated_at?: string;
  started_at?: string;
  finished_at?: string;
  is_authorisation: boolean;
  trade_authority: string;
}

export interface ReaJobsView {
  count: number;
  total: number;
  limit: number;
  offset: number;
  jobs: ReaJob[];
  read_only: boolean;
  is_authorisation: boolean;
  trade_authority: string;
}

export interface ReaSummaryView {
  total: number;
  per_status: Record<string, number>;
  per_outcome: Record<string, number>;
  open: number;
  known_statuses: string[];
  known_commands: string[];
  is_authorisation: boolean;
  trade_authority: string;
}

export interface ReaInvestigateResult {
  ok: boolean;
  job: ReaJob;
  action: string;
  reason?: string;
  is_authorisation: boolean;
  trade_authority: string;
}

export interface ReaJobReadResult {
  ok: boolean;
  job: ReaJob;
  read_only: boolean;
  is_authorisation: boolean;
  trade_authority: string;
}

export interface ReaObservationReviewResult {
  ok: boolean;
  job: ReaJob;
  review: ReaObservationReview;
  action: string;
  is_authorisation: boolean;
  trade_authority: string;
}

export interface ReaQueueAdmissionResult {
  ok: boolean;
  item: ResearchQueueItem;
  action: string;
  rea_origin: {
    job_id: string;
    observation_id: string;
    review_id: string;
  };
  is_authorisation: boolean;
  trade_authority: string;
}

export interface ReaEvidenceItem {
  evidence_id: string;
  source_kind?: string;
  topic?: string;
  headline?: string;
  trust_ladder?: number;
  external_id?: string;
  note?: string;
  created_at?: string;
  is_authorisation?: boolean;
  trade_authority?: string;
}

export interface ReaJobEvidenceView {
  job_id: string;
  linked: boolean;
  linked_evidence_id: string;
  evidence: ReaEvidenceItem | null;
  reason: string;
  summary: ReaJobSummary;
  read_only: boolean;
  is_authorisation: boolean;
  trade_authority: string;
}

// --- merged from repo (alerts/referrals/runtime) ---
export interface AccountRuntimeStartView {
  account_id: string;
  started: boolean;
  process_alive: boolean | null;
  is_authorisation: false;
  trade_authority: string;
}

export interface AccountRuntimeStopView {
  account_id: string;
  stopped: boolean;
  forgot_pid: number | null;
  port: number | null;
  shutdown_requested: boolean;
  process_alive_after: boolean | null;
  is_authorisation: false;
  trade_authority: string;
}

export interface AlertBarWindowRef {
  venue: string;
  symbol: string;
  timeframe: string;
  from: string | null;
  to: string | null;
  bars: number;
}

export interface AlertOutcome {
  status: AlertStatus;
  r: number | null;
  realised_r: number | null;
  unrealised_r: number | null;
  entry_price: number | null;
  exit_price: number | null;
  entry_bar: number | null;
  exit_bar: number | null;
  path: string[];
  gap_entry: boolean;
  no_tp: boolean;
  measured_from: {
    venue: string;
    symbol: string;
    timeframe: string;
    bars: number;
  };
  decided_at: string;
}

export interface AlertReason {
  strategy?: string;
  family?: string;
  decision?: string | null;
  expected_value_r?: number | null;
  profit_factor?: number | null;
  trades?: number | null;
  oos_ev_r?: number | null;
  walkforward?: string | null;
  survival?: number | null;
  gates_passed?: number | null;
  sensitivity_ev_r?: number | null;
  sensitivity_pf?: number | null;
  verdicts_file?: string | null;
  window_utc?: string | null;
}

export interface AlertRecord {
  alert_id: string;
  strategy_id: string;
  symbol: string;
  venue: string;
  account: string;
  timeframe: string;
  direction: "long" | "short";
  entry: number;
  entry_range: [number, number];
  entry_bar_time: string;
  issued_at: string;
  expires_at: string;
  stop_loss: number;
  sl_distance: number;
  take_profit_1: number;
  take_profit_2: number;
  lots: number;
  risk_usd: number;
  reason: AlertReason;
  invalidation: string;
  condition?: string | null;
  bar_window_ref: AlertBarWindowRef;
  status: AlertStatus;
  outcome?: AlertOutcome | null;
  revocation?: AlertRevocation | null;
  schema?: number;
  kind?: string;
  source?: string;
  runner?: string;
  published_by?: string;
  collected_at?: number;
  content_hash?: string;
}

export interface AlertRegisterEntry {
  alert_id: string;
  payload: AlertRecord;
  content_hash?: string;
  collected_at?: number;
  received_at?: number;
  source?: string;
  runner?: string;
  published_by?: string;
}

export interface AlertRevocation {
  status: "revoked";
  reason: string;
  revoked_at: string;
  revoked_by: string;
}

export type AlertStatus =
  | "open"
  | "entered"
  | "won"
  | "lost"
  | "expired_open"
  | "expired_untouched"
  | "indeterminate"
  | "revoked";

export interface AlertWindowBar {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume?: number;
  tick_volume?: number;
}

export interface AlertWindowPayload {
  alert_id: string;
  venue: string;
  symbol: string;
  timeframe: string;
  issued_at: number;
  bars: AlertWindowBar[];
  window_start: number;
  window_end: number;
  last_bar_time: number;
  last_close: number;
  fresh_until: number;
  schema?: number;
  kind?: string;
  source?: string;
  published_by?: string;
  collected_at?: number;
  content_hash?: string;
}

export type AlertWindowState = "fresh" | "stale" | "missing";

export interface ReferralFunnel {
  issued: number;
  attributed: number;
  verified: number;
  declined: number;
  pending: number;
  events_received: number;
  rewarded: number;
  reward_failed: number;
  orphaned_events: number;
  by_provider: Record<string, ReferralFunnelProviderRow>;
  by_code: ReferralFunnelCodeRow[];
  series: ReferralFunnelSeriesRow[];
  series_basis: string;
  orphans: ReferralOrphanRow[];
  clicks: ReferralFunnelClicks | null;
  scope: { programmes: string[] };
  is_authorisation: false;
  trade_authority: string;
  read_only: true;
}

export interface ReferralFunnelClicks {
  redirect_requests: number;
  last_redirect_at: number | null;
  click_tracking_only: true;
  conversion_tracking: false;
  provider_id: string;
  affiliate_code: string;
  redirect_path: string;
  note?: string;
}

export interface ReferralFunnelCodeRow {
  referral_code: string;
  provider_id: string;
  issued: number;
  attributed: number;
  verified: number;
  declined: number;
  pending: number;
  events_received: number;
  rewarded: number;
  reward_failed: number;
  orphaned_events: number;
}

export interface ReferralFunnelProviderRow {
  provider_id: string;
  issued: number;
  attributed: number;
  verified: number;
  declined: number;
  pending: number;
  events_received: number;
  rewarded: number;
  reward_failed: number;
  orphaned_events: number;
}

export interface ReferralFunnelSeriesRow {
  day: string;
  issued: number;
  attributed: number;
  verified: number;
  rewarded: number;
  events_received: number;
  orphaned: number;
}

export interface ReferralJourney {
  provider_id: string;
  referral_code: string;
  referral: Record<string, unknown>;
  events: ReferralJourneyEvent[];
  reward: ReferralJourneyReward | null;
  gaps: string[];
  clicks: ReferralFunnelClicks | null;
  is_authorisation: false;
  trade_authority: string;
  read_only: true;
}

export interface ReferralJourneyEvent {
  event_id: string;
  provider_id: string;
  referral_code: string;
  referral_id: string;
  external_registration_id: string;
  channel: string;
  referred_user_id: string;
  account_id: string;
  reward_product: string;
  event_status: string;
  reward_status: string;
  error_detail: string;
  note: string;
  created_at: string;
  updated_at: string;
  orphaned: boolean;
  orphan_kinds: string[];
}

export interface ReferralJourneyReward {
  granted: boolean;
  reward_status: string;
  reward_product: string;
  error_detail: string;
}

export interface ReferralOrphanRow {
  event_id: string;
  provider_id: string;
  referral_code: string;
  referral_id: string;
  external_registration_id: string;
  kinds: string[];
  created_at: string;
}

export interface ReferralTrackingAlerts {
  orphans_today: number;
  orphan_threshold: number;
  orphan_breached: boolean;
  webhook_failures_24h: number;
  webhook_failure_threshold: number;
  webhook_breached: boolean;
  alerted: string[];
}
