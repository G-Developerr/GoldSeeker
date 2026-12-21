// Mirrors backend schemas. Money values arrive as decimal strings.

export type Money = string;

export interface Me {
  username: string;
  role: string;
  totp_enabled: boolean;
}

export interface IncomeItem {
  label: string;
  kind: "salary" | "freelance" | "bonus" | "other";
  monthly_amount: Money;
}

export interface ExpenseItem {
  label: string;
  category: "housing" | "utilities" | "food" | "transport" | "subscriptions" | "family" | "health" | "other";
  monthly_amount: Money;
  essential: boolean;
}

export interface Liability {
  label: string;
  balance: Money;
  monthly_payment: Money;
}

export type ProtectionKey = "very_conservative" | "conservative" | "balanced";

export interface Objectives {
  desired_monthly_investment: Money | null;
  max_crypto_exposure_pct: string;
  profit_target_eur: Money | null;
  profit_target_date: string | null;
  horizon: "weeks" | "months" | "years";
  protection_profile: ProtectionKey;
  max_acceptable_monthly_loss_eur: Money | null;
  emergency_reserve_months: number;
  liquidity_needs_eur: Money;
}

export interface FinancialProfile {
  currency: "EUR";
  employment_status: string | null;
  occupation: string | null;
  income: IncomeItem[];
  expenses: ExpenseItem[];
  liabilities: Liability[];
  available_cash: Money;
  emergency_savings: Money;
  existing_investments: Money;
  crypto_holdings_value: Money;
  objectives: Objectives;
}

export interface FinanceWarning {
  code: string;
  severity: "info" | "warning" | "critical";
  message_el: string;
  message_en: string;
}

export interface ProtectionLimits {
  key: ProtectionKey;
  contribution_pct_of_surplus: string;
  monthly_loss_pct_of_surplus: string;
  max_risk_per_position_pct: string;
  drawdown_freeze_pct: string;
  max_open_positions: number;
}

export interface FinanceSummary {
  monthly_income: Money;
  monthly_expenses: Money;
  essential_expenses: Money;
  monthly_debt_payments: Money;
  disposable_income: Money;
  emergency_target: Money;
  emergency_savings: Money;
  emergency_gap: Money;
  phase: "deficit" | "build_reserve" | "invest";
  real_money_allowed: boolean;
  reserve_contribution_monthly: Money;
  months_to_full_reserve: number | null;
  crypto_monthly_cap: Money;
  crypto_cap_reason: string;
  savings_monthly: Money;
  max_monthly_loss: Money;
  crypto_exposure_pct: string;
  max_crypto_exposure_pct: string;
  exposure_headroom_eur: Money;
  limits: ProtectionLimits;
  warnings: FinanceWarning[];
}

export interface ProfileChange {
  field: string;
  before: unknown;
  after: unknown;
}

export interface ProfileResponse {
  active: { version: number; data: FinancialProfile; approved_at: string } | null;
  draft: {
    version: number;
    content_hash: string;
    data: FinancialProfile;
    created_at: string;
    changes: ProfileChange[];
    preview_summary: FinanceSummary;
  } | null;
}

export interface Venue {
  key: string;
  name: string;
  fee_model: "maker_taker" | "flat";
  maker_fee_pct: string | null;
  taker_fee_pct: string | null;
  flat_fee_pct: string | null;
  min_fee_eur: string | null;
  spread_estimate_pct: string | null;
  supports_limit_orders: boolean;
  enabled: boolean;
  is_active: boolean;
  mica_status: "unverified" | "owner_verified" | "not_authorised";
  fees_source_url: string | null;
  fees_verified_at: string | null;
  notes: string | null;
}

export interface FeeEstimate {
  venue_key: string;
  known: boolean;
  buy_fee_eur: string | null;
  sell_fee_eur: string | null;
  spread_cost_eur: string | null;
  round_trip_eur: string | null;
  round_trip_pct: string | null;
  reason: string | null;
}

export interface ProviderRow {
  key: string;
  name: string;
  category: string;
  paid: boolean;
  phase: number;
  docs_url: string;
  notes: string;
  budget_eur: string | null;
  spent_this_month_eur: string;
  locked: boolean;
}

export interface SpendOverview {
  rule: string;
  total_spent_this_month_eur: string;
  providers: ProviderRow[];
  pending_requests: {
    id: number;
    provider_key: string;
    monthly_amount_eur: string;
    reason: string;
    created_at: string;
    expires_at: string;
  }[];
}

export interface Health {
  status: string;
  version: string;
  database: string;
  server_time_utc: string;
  display_timezone: string;
  research_interval_hours: number;
  research_engine: string;
  scheduler: string;
}

// ---------------- Phase 2: market intelligence ----------------

export type CycleStatus = "running" | "completed" | "partial" | "failed";
export type Regime = "risk_on" | "neutral" | "risk_off" | "unknown";

export interface MarketSnapshot {
  total_market_cap_eur?: number | null;
  btc_dominance_pct?: number | null;
  eth_dominance_pct?: number | null;
  market_cap_change_24h_pct?: number | null;
  retrieved_at?: string;
  breadth_pct?: number | null;
  regime?: Regime;
  candidate_rules?: { min_score: number; max_candidates: number };
}

export interface ResearchCycle {
  id: number;
  trigger: "manual" | "scheduled";
  status: CycleStatus;
  started_at: string;
  finished_at: string | null;
  venue_key: string | null;
  venue_mode: string | null;
  engine_version: string;
  universe_size: number;
  passed_filters: number;
  analysed: number;
  candidates: number;
  market: MarketSnapshot;
  data_warnings: string[];
  summary_text: string | null;
  summary_source: string | null;
  error: string | null;
}

export interface Technical {
  sufficient_data: boolean;
  candles_daily: number;
  price: number | null;
  rsi_14: number | null;
  ema_20: number | null;
  ema_50: number | null;
  ema_200: number | null;
  atr_pct: number | null;
  volatility_annual_pct: number | null;
  max_drawdown_90d_pct: number | null;
  change_30d_pct: number | null;
  change_90d_pct: number | null;
  volume_trend: number | null;
  trend_4h_up: boolean | null;
  support: number | null;
  resistance: number | null;
  invalidation: number | null;
  score: number;
  components: Record<string, number>;
  flags: string[];
  notes: string[];
  spread_pct?: number;
  quote?: string;
  eur_per_quote?: number | null;
  support_eur?: number | null;
  resistance_eur?: number | null;
  invalidation_eur?: number | null;
}

export interface AssetRow {
  symbol: string;
  name: string;
  coingecko_id: string;
  rank: number | null;
  stage: "filtered" | "analysed" | "candidate";
  reasons: string[];
  reasons_el: string[];
  price_eur: number | null;
  market_cap_eur: number | null;
  volume_24h_eur: number | null;
  change_24h_pct: number | null;
  change_7d_pct: number | null;
  price_retrieved_at: string | null;
  venue_available: boolean | null;
  candle_pair: string | null;
  technical: Technical | null;
  technical_score: number | null;
  data_quality: number | null;
  status: string | null;
  rank_in_cycle: number | null;
}

export interface CycleDetail extends ResearchCycle {
  candidates_list: AssetRow[];
  analysed_list: AssetRow[];
  rejections: { reason: string; label: string; count: number }[];
  filtered_list: { symbol: string; name: string; rank: number | null; reasons_el: string[] }[];
}

export interface LedgerRow {
  id: number;
  cycle_id: number;
  created_at: string;
  symbol: string;
  venue_key: string | null;
  status: string;
  price_eur_at_publication: number;
  price_retrieved_at: string;
  technical_score: number;
  support: number | null;
  resistance: number | null;
  invalidation: number | null;
  engine_version: string;
}

export interface ResearchSchedule {
  enabled: boolean;
  interval_hours: number;
  next_run_at: string | null;
  running_cycle_id: number | null;
  ai_narrative: boolean;
}

export interface ProviderHealth {
  key: string;
  name: string;
  category: string;
  paid: boolean;
  phase: number;
  docs_url: string;
  notes: string;
  in_use: boolean;
  last_success_at: string | null;
  last_failure_at: string | null;
  last_error: string | null;
  consecutive_failures: number;
  total_calls: number;
  total_failures: number;
  last_latency_ms: number | null;
}

export interface ListingSummary {
  api_venues: string[];
  venues: Record<string, { count: number; source: "api" | "owner"; updated_at: string }>;
}

// ---------------- Asset page (charts + Phase 3) ----------------

export interface AssetDetail extends AssetRow {
  cycle_id: number;
  cycle_started_at: string | null;
  history: { cycle_id: number; at: string; stage: string; status: string | null; technical_score: number | null; price_eur: number | null }[];
}

export interface AssetChart {
  interval: "4h" | "1d" | "1w";
  pair: string | null;
  quote: string | null;
  eur_per_quote: number | null;
  available: boolean;
  reason: string | null;
  candles: import("@/components/price-chart").ChartCandle[];
  levels?: import("@/components/price-chart").ChartLevels;
}

export interface RedFlag {
  code: string;
  label: string;
  severity: "critical" | "warning";
}

export interface Fundamentals {
  coingecko_id: string;
  retrieved_at: string | null;
  stale: boolean;
  description: string | null;
  categories: string[];
  homepage: string | null;
  defi: {
    kind: "protocol" | "chain";
    name: string;
    url: string | null;
    tvl_usd: number | null;
    tvl_change_7d_pct: number | null;
    tvl_change_30d_pct: number | null;
    fees_30d_usd: number | null;
    revenue_30d_usd: number | null;
  } | null;
  github: {
    repo: string;
    url: string;
    pushed_at: string | null;
    stars: number | null;
    archived: boolean | null;
    commits_4w: number | null;
    commits_52w: number | null;
  } | null;
  github_repo: string | null;
  tokenomics: {
    circulating: number | null;
    total: number | null;
    max: number | null;
    market_cap_eur: number | null;
    fdv_eur: number | null;
    fdv_to_mcap: number | null;
    circulating_pct_of_max: number | null;
    supply_change_30d_pct: number | null;
    supply_history_days: number;
  };
  red_flags: RedFlag[];
  errors: string[];
}

export interface NewsItem {
  id: number;
  source: string;
  source_label: string;
  title: string;
  url: string;
  summary: string | null;
  published_at: string | null;
  symbols: string[];
  flags: { code: string; label: string }[];
}

export interface NewsResponse {
  items: NewsItem[];
  refreshed_at: string | null;
  sources: { key: string; label: string; ok: boolean | null; last_error: string | null }[];
}

// ---- Assistant (named agent)
export type AgentBrain = "auto" | "local" | "ollama" | "claude";

export interface AgentStatus {
  name: string;
  default_name: string;
  brain: AgentBrain;
  welcome: string;
  claude_ready: boolean;
  claude: {
    key_saved: boolean;
    budget_eur: string | null;
    spent_this_month_eur: string;
    remaining_eur: string | null;
    model: string;
  };
  ollama: { configured: boolean; model: string | null };
  message_count: number;
}

export interface AgentMessage {
  id: number;
  role: "user" | "agent";
  content: string;
  brain: "local" | "ollama" | "claude" | null;
  model: string | null;
  cost_eur: string | null;
  note: string | null;
  created_at: string;
}
