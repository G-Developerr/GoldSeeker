// Mirrors backend schemas. Money values arrive as decimal strings.

export type Money = string;

export interface Me {
  username: string;
  role: string;
  totp_enabled: boolean;
  /** Opened from a phone or tablet, not on the computer that runs the app. */
  remote: boolean;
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
  fees_checked_on: string | null;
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
  /** Bitcoin's last daily close against its EMA200 (cycles since 0.9.0). */
  btc_trend?: { state: "above" | "below" | "unknown"; close: number | null; ema_200: number | null; gap_pct: number | null };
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
  /** Missing in scans of older versions. */
  flow?: (Flow & { as_of: string; days: (number | null)[] }) | null;
}

/** One week of a coin against its own past half year. Amounts are null without an exchange rate. */
export interface Flow {
  buyers_pct: number;
  usual_pct: number;
  pressure_rank: number;
  pressure: "buyers" | "sellers" | "usual";
  volume_7d_eur: number | null;
  net_7d_eur: number | null;
  trade_eur: number | null;
  trade_ratio: number;
  trade_rank: number;
  trades: "bigger" | "smaller" | "usual";
}

export interface FlowCoin extends Flow {
  symbol: string;
  name: string;
  coingecko_id: string;
  price_eur: number | null;
  change_7d_pct: number | null;
}

export interface FlowsOverview {
  scanned_at: string | null;
  analysed: number;
  market: { coins: number; buyers_pct: number; net_7d_eur: number; volume_7d_eur: number; buyers: number; sellers: number; bigger: number } | null;
  coins: FlowCoin[];
  study: { coins: number; readings: number; rows: { key: "buyers" | "sellers" | "bigger"; before: number; after: number }[] };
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
  /** Null when another process runs the scan. */
  progress: { pct: number; stage: "market" | "coins" | "filters" | "candles" | "scoring" | "own" | "summary"; detail: string | null } | null;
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

/** What happened in similar cases. The percentages are there only when there were enough of them. */
export interface Evidence {
  enough: boolean;
  cases: number;
  months: number;
  min_cases: number;
  like: string;
  days: number;
  period: string;
  coins: number;
  target_pct?: number;
  low_pct?: number;
  high_pct?: number;
  stop_pct?: number;
  avg_pct?: number;
  avg_low?: number;
  avg_high?: number;
}

export interface ActualExpense {
  label: string;
  category: string;
  amount: Money | null;
}

export interface MonthRecord {
  month: string;
  income: Money | null;
  expenses: ActualExpense[];
  spent: Money;
  missing: number;
  running: boolean;
  complete: boolean;
  left: Money | null;
  planned_income: Money | null;
  planned_spent: Money | null;
  over_plan: Money | null;
  updated_at: string;
}

export interface MonthsResponse {
  months: MonthRecord[];
  current: string;
  last: string;
  template: { label: string; category: string; planned: Money }[];
  planned_income: Money | null;
  average: { months: number; needed: number; spent: Money | null; income: Money | null; finding: "worse" | "better" | "same" | null };
}

export interface AssetDetail extends AssetRow {
  cycle_id: number;
  cycle_started_at: string | null;
  glance: { tone: "good" | "mid" | "bad"; text: string }[];
  evidence: Evidence | null;
  futures: Futures | null;
  history: { cycle_id: number; at: string; stage: string; status: string | null; technical_score: number | null; price_eur: number | null }[];
}

export interface AssetChart {
  range: "4h" | "1d" | "1w" | "1m" | "3m" | "6m" | "1y" | "all";
  interval: string;
  /** How long the range is; null: from the first price there is. */
  span_s: number | null;
  /** What the price did in the range. `whole` is false when the coin is younger than it. */
  summary?: { change_pct: number | null; low: number; high: number; from: number; whole: boolean } | null;
  pair: string | null;
  quote: string | null;
  eur_per_quote: number | null;
  available: boolean;
  reason: string | null;
  candles: import("@/components/price-chart").ChartCandle[];
  levels?: import("@/components/price-chart").ChartLevels;
  fibonacci?: Fibonacci | null;
  volume_profile?: VolumeProfile | null;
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
  hacks: { day: string; name: string; amount_usd: number | null; returned_usd: number | null; kind: string | null }[] | null;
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
  supply: SupplyYear | null;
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
  trust: { code: "official" | "several" | "single" | "unconfirmed" | "opinion" | "sponsored"; label: string; also: string[] };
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
  /** About holdings or the paper account: stored encrypted, never sent to an AI model. */
  private: boolean;
  links: { label: string; href: string }[];
  ask: string[];
  sources: string[];
  /** The request this answer is about: shown under it, with its state. */
  request: number | null;
  /** A request to the developers fits this answer. */
  offer: Improvement["kind"] | null;
  /** The question holds a reminder: it is checked and saved under the answer. */
  remind: boolean;
  created_at: string;
}

export interface Improvement {
  id: number;
  kind: "missing" | "broken" | "idea";
  kind_el: string;
  status: "draft" | "sent" | "fixed" | "declined";
  auto: boolean;
  count: number;
  title: string;
  text: string;
  findings: string[];
  url: string | null;
  compose_url: string | null;
  reply: string | null;
  reply_at: string | null;
  fixed_in: string | null;
  installed: boolean | null;
  created_at: string;
  last_at: string;
  sent_at: string | null;
  /** Asked to be sent, could not leave yet: it leaves by itself. */
  wanted: boolean;
  /** It was marked as sent by hand, and GitHub does not have it. */
  lost: boolean;
}

/** How a request leaves: with a key of its own, or the one that brings the new versions. `refused`: that key may not write. */
export interface GitHubLink {
  connected: boolean;
  refused: boolean;
  /** It has written before, or was checked when it was saved. */
  proven: boolean;
  key: "own" | "updates" | null;
}

export interface Improvements extends GitHubLink {
  repo: string;
  items: Improvement[];
}

export interface OllamaModels {
  running: boolean;
  models: string[];
  selected: string | null;
}

// ---------------- Phase 4 ----------------

export interface Evaluation {
  factors: Record<string, number | null>;
  weights: Record<string, number>;
  composite: number | null;
  coverage: number;
  vetoes: string[];
  warnings: string[];
  status: string;
  status_reason: string;
  thresholds: Record<string, number>;
  factor_labels: Record<string, string>;
  vetoes_el: string[];
  warnings_el: string[];
  status_reason_el: string;
  fundamentals_errors?: string[];
}

export interface SizingLimit {
  code: string;
  label: string;
  max_eur: Money;
  binding: boolean;
}

export interface Sizing {
  symbol: string;
  amount_eur: Money;
  venue_key: string | null;
  venue_name: string | null;
  venue_basis: string;
  limits: SizingLimit[];
  binding: string | null;
  blockers: string[];
  blockers_el: string[];
  warnings: string[];
  warnings_el: string[];
  stop_pct: number | null;
  loss_at_stop_eur: Money | null;
  round_trip_fee_pct: string | null;
  risk_budget_eur: Money | null;
  capital_eur: Money | null;
  fund_extra_eur: Money | null;
  correlated_with?: { symbol: string; correlation: number | null }[];
  volatility: { yearly_pct: number | null; btc_yearly_pct: number | null; times: number | null } | null;
}

export interface ValidationCheck {
  code: string;
  ok: boolean | null;
  label: string;
  kind: "veto" | "warning" | "limit" | "evidence";
}

export type Verdict = "veto" | "blocked" | "wait" | "pass";

export interface Validation {
  verdict: Verdict;
  verdict_el: string;
  reward_risk: number | null;
  checks: ValidationCheck[];
  note: string;
}

export type ScoredAsset = AssetRow & { composite_score: number | null };

export interface OpportunityItem {
  asset: ScoredAsset;
  evaluation: Evaluation | null;
  sizing: Sizing;
  validation: Validation;
  watched: boolean;
}

export interface OpportunitiesResponse {
  cycle: ResearchCycle | null;
  items: OpportunityItem[];
  vetoed: { asset: ScoredAsset; evaluation: Evaluation | null }[];
  waiting?: WaitingRow[];
  has_profile?: boolean;
  real_money_allowed?: boolean;
  phase?: string | null;
}

export interface ScenarioRow {
  label: string;
  move_pct: number;
  exit_value_eur: Money;
  fees_eur: Money;
  net_eur: Money;
  net_pct: number;
  exceeds_limit?: boolean;
}

export interface ScenarioResult {
  known: boolean;
  venue_key: string;
  venue_name: string;
  order_type?: string;
  amount_eur: Money;
  round_trip_cost_eur?: Money;
  breakeven_move_pct?: number | null;
  spread_included?: boolean;
  rows: ScenarioRow[];
  max_loss_eur?: Money | null;
  note?: string;
  reason?: string;
}

export interface ScenariosResponse {
  symbol: string | null;
  entry_eur: number | null;
  stop_eur: number | null;
  target_eur: number | null;
  default_amounts: number[];
  results: ScenarioResult[];
}

export interface WatchAlert {
  code: "below" | "above" | "invalidated" | "near_invalidation";
  label: string;
}

export interface WatchItem {
  id: number;
  coingecko_id: string;
  symbol: string;
  name: string;
  note: string | null;
  alert_below_eur: number | null;
  alert_above_eur: number | null;
  created_at: string;
  price_eur: number | null;
  price_retrieved_at: string | null;
  price_stale: boolean | null;
  change_24h_pct: number | null;
  status: string | null;
  reasons: string[];
  stage: string | null;
  technical_score: number | null;
  composite_score: number | null;
  vetoes_el: string[];
  support_eur: number | null;
  resistance_eur: number | null;
  invalidation_eur: number | null;
  alerts: WatchAlert[];
  history: { at: string; technical_score: number | null; composite_score: number | null; price_eur: number | null; status: string | null }[];
}

export interface Holding {
  symbol: string;
  coingecko_id: string | null;
  quantity: string;
  cost_eur: Money;
  avg_cost_eur: Money;
  price_eur: number | null;
  price_retrieved_at: string | null;
  price_stale: boolean | null;
  value_eur: Money | null;
  est_sell_fee_eur: Money | null;
  unrealized_eur: Money | null;
  unrealized_pct: number | null;
  realized_eur: Money;
  break_even_eur: number | null; // the price that gives back what it cost, after the fee of the sale
  to_even_pct: number | null; // how far the price is from it
  weight_pct?: number | null;
}

export interface Drawdown {
  pct: number | null;
  index: number | null;
  peak_index: number | null;
  known: boolean;
}

export interface PortfolioSummary {
  holdings: Holding[];
  open_positions: number;
  venue_key: string | null;
  totals: {
    cost_eur: Money;
    value_eur: Money | null;
    unrealized_eur: Money | null;
    realized_eur: Money;
    invested_eur: Money;
    received_eur: Money;
  };
  month: { key: string; invested_eur: Money; fund_used_eur: Money; realized_eur: Money };
  realized_by_month: { month: string; pnl_eur: Money }[];
  realized_by_asset: { symbol: string; pnl_eur: Money }[];
  realized_events: {
    tx_id: number;
    symbol: string;
    at: string;
    month: string;
    quantity: string;
    proceeds_eur: Money;
    cost_eur: Money;
    pnl_eur: Money;
  }[];
  drawdown: Drawdown;
}

export interface PortfolioTx {
  id: number;
  kind: "buy" | "sell";
  symbol: string;
  coingecko_id: string | null;
  venue_key: string | null;
  executed_at: string;
  quantity: string;
  price_eur: Money;
  fee_eur: Money;
  total_eur: Money;
  note: string | null;
  from_fund: boolean;
  exchanged: boolean; // paid with another coin
}

export interface FundApproval {
  id: number;
  symbol: string;
  amount_eur: Money;
  created_at: string;
  expires_at: string;
}

export interface FundState {
  accrued_eur: Money;
  used_eur: Money;
  hard_cap_eur: Money;
  balance_eur: Money;
  reserved_eur: Money;
  max_single_use_eur: Money;
  frozen: boolean;
  months: { month: string; cap_eur: Money | null; spent_eur: Money; unused_eur: Money }[];
  approvals: FundApproval[];
}

export interface RiskCheck {
  code: string;
  label: string;
  used: number | null;
  limit: number | null;
  unit: "eur" | "pct" | "count";
  state: "ok" | "warn" | "blocked" | "unknown";
  text: string;
}

export interface RiskOverview {
  has_profile: boolean;
  phase: string | null;
  real_money_allowed: boolean;
  limits: ProtectionLimits | null;
  checks: RiskCheck[];
  correlations: { a: string; b: string; correlation: number | null }[];
  fund: FundState | null;
  weights: Record<string, number>;
  default_weights: Record<string, number>;
  factor_labels: Record<string, string>;
  drawdown: Drawdown;
  open_positions: number;
  budget_left_eur?: Money;
  monthly_loss_left_eur?: Money;
  capital_eur?: Money;
  max_risk_per_position_eur?: Money;
}

// ---- Phase 5: daily report and notifications ----

export interface ReportCandidate {
  coingecko_id: string;
  symbol: string;
  name: string;
  status: string | null;
  composite_score: number | null;
  technical_score: number | null;
  price_eur: number | null;
  change_24h_pct: number | null;
  change_7d_pct: number | null;
  support_eur: number | null;
  resistance_eur: number | null;
  invalidation_eur: number | null;
  coverage: number | null;
  warnings_el: string[];
}

export interface RedFlag {
  id: number;
  title: string;
  source: string;
  url: string;
  published_at: string | null;
  symbols: string[];
  flags: string[];
  flags_el: string[];
  severity: "critical" | "warning";
}

type Ref = { symbol: string; coingecko_id: string };

export interface ReportDiff {
  first: boolean;
  new?: (Ref & { status: string | null; composite_score: number | null })[];
  dropped?: (Ref & { last_status: string | null; now_stage: string | null; now_status: string | null })[];
  status_changes?: (Ref & { from: string | null; to: string | null })[];
  score_changes?: (Ref & { from: number; to: number; delta: number })[];
  price_moves?: (Ref & { from: number; to: number; pct: number })[];
  invalidated?: (Ref & { invalidation_eur: number; price_eur: number })[];
  regime?: { from: string | null; to: string | null } | null;
  new_red_flags?: number;
}

export interface DailyReport {
  id: number;
  day: string;
  created_at: string;
  cycle_id: number | null;
  engine_version: string;
  cycle: {
    id: number;
    started_at: string | null;
    finished_at: string | null;
    status: string;
    venue_key: string | null;
    universe_size: number;
    analysed: number;
    candidates: number;
    regime: string | null;
    breadth_pct: number | null;
    data_warnings: string[];
    stale: boolean;
  };
  cycles_24h: { total: number; completed: number; partial: number; failed: number };
  candidates: ReportCandidate[];
  statuses: Record<string, number>;
  vetoed: (Ref & { vetoes_el: string[] })[];
  red_flags: RedFlag[];
  headlines: string[];
  diff: ReportDiff;
  status_labels: Record<string, string>;
}

export interface DailyResponse {
  report: DailyReport | null;
  days: string[];
  today: string;
  report_hour: number;
  next_at: string;
  personal: { lines: string[]; phase: string | null; real_money_allowed: boolean; checks: RiskCheck[] } | null;
}

export type Delivery = "off" | "held" | "sent" | "failed";

export interface NotificationItem {
  id: number;
  kind: string;
  kind_el: string;
  severity: "info" | "warning" | "critical";
  title: string;
  body: string;
  link: string | null;
  created_at: string;
  read: boolean;
  deliveries: Record<string, Delivery>;
  delivery_error: string | null;
}

export interface NotificationSettings {
  kinds: Record<string, boolean>;
  channels: Record<"push" | "telegram" | "email", boolean>;
  quiet: { enabled: boolean; start: string; end: string };
  critical_during_quiet: boolean;
  kind_labels: Record<string, string>;
  channel_state: {
    push: { configured: boolean; devices: number };
    telegram: { configured: boolean; chat: string | null };
    email: { configured: boolean; to: string | null; host: string | null };
  };
  in_quiet_hours: boolean;
  daily_report_hour: number;
  weekly_review_hour: number;
}

export interface WeeklyReviewData {
  start: string;
  end: string;
  headline: string;
  sections: { key: string; title: string; link: string; lines: string[] }[];
  todo: { text: string; link: string }[];
}

export interface WeeklyResponse {
  review: (WeeklyReviewData & { id: number; week_end: string; created_at: string }) | null;
  weeks: string[];
  hour: number;
  next_at: string;
}

export interface BenchmarkSide {
  value_eur: string;
  profit_eur: string;
  return_pct: number | null;
  fees_eur: string;
  max_drawdown_pct?: number | null;
  avg_in_market_pct?: number | null;
  trades?: number;
  purchases?: number;
  spent_eur?: string;
  cash_eur?: string;
}

export interface Comparison {
  known: boolean;
  reason: string | null;
  since: string;
  days: number;
  plan: { monthly_eur?: string; btc_pct: number };
  venue_name?: string | null;
  mine?: BenchmarkSide;
  simple?: BenchmarkSide;
  diff_eur?: string;
  verdict?: { code: "idle" | "early" | "even" | "ahead" | "behind"; text: string };
  curve?: { day: string; mine: number | null; simple: number | null }[];
}

export type BenchmarkResponse = { paper: Comparison | null; portfolio: Comparison | null };

// ---------------- Phase 6: learning ----------------

export type CalibrationBucket = { range: string; n: number; predicted_pct: number; observed_pct: number };
export type Calibration = {
  n: number;
  brier: number | null;
  reference: number | null;
  skill: number | null;
  base_rate_pct?: number;
  buckets: CalibrationBucket[];
};

export type OutcomeSummary = {
  n: number;
  n_done: number;
  n_unavailable: number;
  n_eur: number;
  hit_rate_pct: number | null;
  avg_return_pct: number | null;
  median_return_pct: number | null;
  best_pct: number | null;
  worst_pct: number | null;
  avg_mae_pct: number | null;
  avg_mfe_pct: number | null;
  beat_btc_pct: number | null;
  avg_excess_vs_btc_pct: number | null;
  avg_btc_pct: number | null;
  avg_eth_pct: number | null;
  stop_hit_pct: number | null;
  target_first_pct: number | null;
  small_sample: boolean;
};

export type HorizonStats = OutcomeSummary & {
  days: number;
  calibration: Calibration;
  by_status: Record<string, OutcomeSummary>;
};

export type OutcomeStats = {
  scope: "episodes" | "all";
  signals: number;
  episodes: number;
  pending: number;
  horizons: HorizonStats[];
  engine_version: string;
};

export type SignalOutcome = {
  horizon_days: number;
  status: "done" | "unavailable";
  reason: string | null;
  reason_label: string | null;
  pair: string | null;
  return_pct: number | null;
  return_eur_pct: number | null;
  mae_pct: number | null;
  mfe_pct: number | null;
  stop_hit: boolean | null;
  target_hit: boolean | null;
  first_touch: "stop" | "target" | "both" | null;
  btc_return_eur_pct: number | null;
  eth_return_eur_pct: number | null;
  evaluated_at: string;
};

export type SignalRow = {
  id: number;
  created_at: string;
  symbol: string;
  coingecko_id: string;
  status: string;
  price_eur: number;
  invalidation: number | null;
  resistance: number | null;
  score: number | null;
  episode: boolean;
  outcomes: Record<string, SignalOutcome>;
};

export type PaperPosition = {
  symbol: string;
  coingecko_id: string | null;
  pair: string;
  quantity: string;
  cost_eur: string | null;
  avg_cost_eur: string | null;
  price_eur: number | null;
  value_eur: string | null;
  unrealized_eur: string | null;
  unrealized_pct: number | null;
  stop_eur: string | null;
  target_eur: string | null;
  follow_rule: boolean;
  trail_stop_eur: string | null;
  loss_at_stop_eur: string | null;
};

export type PaperTradeRow = {
  id: number;
  kind: "buy" | "sell";
  symbol: string;
  reason: string;
  reason_label: string;
  executed_at: string;
  quantity: string;
  price_eur: string | null;
  fee_eur: string | null;
  total_eur: string | null;
  signal_id: number | null;
  note: string | null;
};

export type PaperSummary = {
  account: { id: number; created_at: string; days: number; venue_key: string | null; venue_name: string | null; active_venue_name: string | null; checked_at: string | null };
  start_eur: string;
  cash_eur: string;
  positions_value_eur: string | null;
  equity_eur: string | null;
  return_pct: number | null;
  btc_return_pct: number | null;
  realized_eur: string;
  fees_paid_eur: string;
  closed_trades: number;
  win_rate_pct: number | null;
  avg_win_eur: string | null;
  avg_loss_eur: string | null;
  drawdown_pct: number | null;
  max_drawdown_pct: number | null;
  positions: PaperPosition[];
  trades: PaperTradeRow[];
  realized: { tx_id: number; symbol: string; at: string; pnl_eur: string; reason: string | null }[];
  equity_curve: { day: string; equity: string; cash: string; value: string }[];
  prices_live: boolean;
};

export type PaperState = {
  summary: PaperSummary | null;
  accounts: { id: number; created_at: string; closed_at: string | null; start_eur: string; trades: number }[];
  auto: { on: boolean; since: string | null; last: { at: string; bought: string[]; why: string | null } | null; risk_pct: number; most_open: number };
};

export type BacktestParams = {
  symbols: string[];
  history_days: number;
  train_days: number;
  test_days: number;
  fee_pct: number;
  slippage_pct: number;
};

export type StrategyParams = { min_score: number; max_hold: number; use_target: boolean; trail_atr?: number | null; btc_regime?: boolean };

export type BacktestBlock = {
  return_pct: number;
  max_drawdown_pct: number;
  trades: number;
  win_rate_pct: number | null;
  avg_trade_pct: number | null;
  median_trade_pct: number | null;
  profit_factor: number | null;
  avg_hold_days: number | null;
  best_pct: number | null;
  worst_pct: number | null;
  by_exit: Record<string, number>;
};

export type BacktestResult = {
  period: { from: string; to: string; days: number };
  walk_forward: BacktestBlock;
  live_rule: BacktestBlock & { params: StrategyParams; exposure_pct: number };
  /** Missing in runs made before 0.9.0. */
  previous_rule?: BacktestBlock & { params: StrategyParams; exposure_pct: number };
  benchmarks: {
    btc: { return_pct: number; max_drawdown_pct: number } | null;
    equal_weight: { return_pct: number; max_drawdown_pct: number };
    cash: { return_pct: number; max_drawdown_pct: number };
  };
  overfitting: { avg_train_return_pct: number | null; avg_test_return_pct: number };
  folds: {
    train_from: string;
    train_to: string;
    test_from: string;
    test_to: string;
    params: StrategyParams;
    chosen_by: string;
    train_return_pct: number | null;
    train_trades: number;
    test_return_pct: number;
    test_trades: number;
  }[];
  chart: { days: string[]; walk_forward: number[]; live_rule: number[]; previous_rule?: number[]; btc: number[] | null; equal_weight: number[] };
  calibration: Calibration & {
    forward_days: number;
    step_days: number;
    by_status: Record<string, { n: number; avg_fwd_pct: number; up_pct: number }>;
  };
  trades: {
    symbol: string;
    entry_day: string;
    exit_day: string;
    score: number;
    return_pct: number;
    reason: string;
    reason_label: string;
    mae_pct: number;
    mfe_pct: number;
    hold_days: number;
  }[];
  trades_total: number;
  per_symbol: { symbol: string; pair: string; candles: number; first_day: string | null; fx_known: boolean }[];
  limits: string[];
  missing_symbols: string[];
  fx_note: string | null;
};

export type BacktestRun = {
  id: number;
  created_at: string;
  finished_at: string | null;
  status: "running" | "done" | "failed";
  progress: number;
  stage: string | null;
  params: BacktestParams;
  error: string | null;
  engine_version: string;
  headline?: { walk_forward_pct: number | null; live_rule_pct: number | null; btc_pct: number | null; trades: number | null };
  result?: BacktestResult | null;
};

export type BacktestList = {
  runs: BacktestRun[];
  suggestions: string[];
  default_fee_pct: number | null;
  limits: Record<string, [number, number]>;
  max_symbols: number;
  grid: { min_score: number[]; max_hold: number[]; use_target: boolean[] };
  live_rule: StrategyParams;
  previous_rule: StrategyParams;
};

// ---------------------------------------------------------------- Phase 7: health, backups, reports

export type HealthStatus = "ok" | "warning" | "critical" | "unknown";

export interface HealthCheck {
  key: string;
  title: string;
  status: HealthStatus;
  detail: string;
  at: string | null;
  link: string | null;
}

export interface JobRow {
  key: string;
  title: string;
  every_minutes: number | null;
  last_run_at: string | null;
  last_success_at: string | null;
  last_failure_at: string | null;
  last_error: string | null;
  last_duration_ms: number | null;
  consecutive_failures: number;
  total_runs: number;
  total_failures: number;
}

/** Access from the owner's phone and tablet, through their own Tailscale network. */
export interface RemoteState {
  supported: boolean;
  enabled: boolean;
  url: string | null;
  qr_svg: string | null;
  installed: boolean;
  ready: boolean;
  working: boolean;
  problem: string | null;
  link: string | null;
  devices: { name: string; kind: string; mobile: boolean; online: boolean }[];
  totp_enabled: boolean;
  /** This very page is open on the other device. */
  remote: boolean;
}

/** The desktop app's background engine; `supported` is false on a server install. */
/** «Ενημέρωση»: a newer version of the app itself (GET /api/updates). */
export interface Updates {
  current: string;
  supported: boolean;
  can_install: boolean;
  /** The new version goes in while the app stays open; otherwise the installer opens. */
  in_app: boolean;
  /** Being tested now, not out yet. */
  coming: string | null;
  /** A version that did not open here: the one before it came back by itself. */
  refused: string | null;
  /** Went in from inside the app a moment ago. */
  just_in: { version: string; notes: string[] } | null;
  new: { version: string; size: number; notes: string[] } | null;
  checked_at: string | null;
  error: string | null;
  needs_key: boolean;
  has_key: boolean;
  work: { stage: "idle" | "downloading" | "checking" | "restarting" | "opening" | "failed"; done: number; total: number; error: string | null };
}

export interface DesktopState {
  supported: boolean;
  background: boolean;
  autostart: boolean;
  autostart_available: boolean;
  autostart_blocked: boolean;
  system: "windows" | "mac" | "linux";
}

/** «Δοκίμασέ τα όλα»: what the app found when it tried itself just now. */
export interface SelfTest {
  status: HealthStatus;
  at: string;
  seconds: number;
  ok: number;
  total: number;
  groups: { title: string; items: { key: string; title: string; status: HealthStatus; detail: string; ms: number | null; link: string | null }[] }[];
}

export interface HealthReport {
  status: HealthStatus;
  checked_at: string;
  version: string;
  uptime_seconds: number;
  checks: HealthCheck[];
  jobs: JobRow[];
  failures: { job_key: string; title: string; at: string; error: string }[];
  spend: { spent_this_month_eur: Money; active_budgets: number; pending_requests: number; local_ai: string };
}

export interface BackupRunRow {
  id: number;
  kind: "backup" | "drill" | "restore";
  trigger: string;
  started_at: string;
  finished_at: string | null;
  status: "running" | "ok" | "failed";
  file_name: string | null;
  size_bytes: number | null;
  sha256: string | null;
  rows: number | null;
  error: string | null;
  detail: Record<string, unknown>;
}

export interface BackupsOverview {
  config: { schedule: "daily" | "weekly" | "off"; keep: number; dir: string; default_dir: string };
  schedules: string[];
  keep_limits: [number, number];
  files: { name: string; size_bytes: number }[];
  runs: BackupRunRow[];
  last_backup: BackupRunRow | null;
  last_drill: BackupRunRow | null;
  confirm_text: string;
}

export interface OutcomeBlock {
  n: number;
  unavailable: number;
  avg_return_eur_pct: number | null;
  median_return_eur_pct: number | null;
  win_rate_pct: number | null;
  avg_vs_btc_pct: number | null;
  beat_btc_pct: number | null;
  brier: number | null;
  brier_skill: number | null;
}

export interface MonthRow {
  month: string;
  label: string;
  partial: boolean;
  cycles: { total: number; completed: number; partial: number; failed: number };
  signals: { total: number; episodes: number; by_status: Record<string, number> };
  outcomes: Record<string, OutcomeBlock>;
  paper: {
    trades: number;
    realized_eur: Money | null;
    fees_eur: Money | null;
    equity_start_eur: Money | null;
    equity_end_eur: Money | null;
    return_pct: number | null;
  } | null;
  portfolio: {
    buys: number;
    sells: number;
    invested_eur: Money | null;
    received_eur: Money | null;
    realized_eur: Money | null;
    fees_eur: Money | null;
    value_end_eur: Money | null;
  } | null;
  spend_eur: Money | null;
  notifications: number;
}

export interface MonthlyReport {
  year: number;
  years: number[];
  months: MonthRow[];
  horizons: number[];
  generated_at: string;
  totals: {
    cycles: number;
    cycles_failed: number;
    signals: number;
    episodes: number;
    outcomes: Record<string, OutcomeBlock>;
    paper_realized_eur: Money | null;
    portfolio_realized_eur: Money | null;
    portfolio_invested_eur: Money | null;
    spend_eur: Money | null;
  };
}

// ---------------------------------------------------------------- Revolut X import

export type ImportRow = {
  line: number;
  ref: string | null; // the exchange's own number
  group: number | null; // movements of one trade go in together
  exchanged: boolean;
  type: string;
  symbol: string;
  name: string | null;
  kind: "buy" | "sell" | null;
  status: "new" | "possible_duplicate" | "duplicate" | "skipped" | "error";
  reason: string | null;
  executed_at: string | null;
  quantity: string | null;
  price_eur: string | null;
  fee_eur: string | null;
  total_eur: string | null;
};

export type ImportPreview = { source: string | null; counts: Partial<Record<ImportRow["status"], number>>; rows: ImportRow[] };

export type JournalSource = "real" | "paper" | "idea";
export type JournalAction = "buy" | "sell" | "skip" | "hold";

export interface JournalResult {
  days: number;
  due_at: string;
  status: "waiting" | "done" | "unavailable";
  return_pct?: number;
  btc_pct?: number | null;
  worst_pct?: number | null;
  best_pct?: number | null;
  reason?: string;
  verdict: "right" | "wrong" | "even" | null;
}

export interface JournalEntry {
  id: number;
  source: JournalSource;
  action: JournalAction;
  symbol: string;
  coingecko_id: string | null;
  decided_at: string;
  created_at: string;
  horizon_days: number;
  trade_deleted: boolean;
  reasons: string[];
  confidence: number;
  text: string | null;
  against: string | null;
  lesson: string | null;
  system: { status: string | null; score: number | null; btc_trend: string | null } | null;
  results: JournalResult[];
  editable: boolean;
  not_counted: string | null;
}

export interface JournalPending {
  source: "real" | "paper";
  trade_id: number;
  action: "buy" | "sell";
  symbol: string;
  decided_at: string;
  counts_until: string;
}

export interface JournalGroup {
  key: string;
  n: number;
  right: number;
  wrong: number;
  even: number;
  right_pct: number | null;
  avg_move_pct: number | null;
  avg_vs_btc_pct: number | null;
  state: "early" | "good" | "bad" | "mixed";
}

export interface JournalData {
  entries: JournalEntry[];
  pending: JournalPending[];
  stats: {
    total: Omit<JournalGroup, "key">;
    by_reason: JournalGroup[];
    by_confidence: JournalGroup[];
    by_action: JournalGroup[];
    by_source: JournalGroup[];
    entries: number;
    waiting: number;
    not_counted: number;
    next_at: string | null;
    min_n: number;
    lines: string[];
  };
  options: {
    reasons: Record<string, string>;
    confidence: Record<string, string>;
    actions: Record<string, string>;
    sources: Record<string, string>;
    horizons: number[];
    max_reasons: number;
    even_pct: number;
  };
}

export interface StatementRow {
  id: number;
  at: string;
  kind: "buy" | "sell";
  symbol: string;
  quantity: string;
  price_eur: string;
  fee_eur: string;
  total_eur: string;
  venue: string | null;
  cost_average_eur: string | null;
  result_average_eur: string | null;
  cost_fifo_eur: string | null;
  result_fifo_eur: string | null;
}

export interface StatementHolding {
  symbol: string;
  quantity: string;
  cost_average_eur: string;
  cost_fifo_eur: string;
}

export interface YearStatement {
  year: number;
  years: number[];
  in_progress: boolean;
  generated_at: string;
  buys: number;
  sells: number;
  totals: Record<string, string>;
  rows: StatementRow[];
  coins: ({ symbol: string } & Record<string, string>)[];
  opening: StatementHolding[];
  closing: StatementHolding[];
  warnings: string[];
  not_included: string[];
}

export interface TodayStep {
  text: string;
  link: string;
  cta: string;
  level: "urgent" | "todo" | "info";
}

export interface TodayGoal {
  key: string;
  label: string;
  value: number;
  target: number;
  unit: string;
  pct: number;
  text: string;
  link: string;
  done: boolean;
}

export interface TodayCoin {
  coingecko_id: string | null;
  symbol: string;
  name: string;
  kinds: ("real" | "paper" | "watch" | "market")[];
  price_eur: number | null;
  change_24h_pct: number | null;
  change_7d_pct: number | null;
  status: string | null;
  state: "alert" | "warn" | "signal" | "calm";
  note: string | null;
}

export interface TodayOverview {
  generated_at: string;
  steps: TodayStep[];
  goals: TodayGoal[];
  streak: { days: number | null; best: number | null; text: string };
  coins: TodayCoin[];
  ranking: {
    compared_at: string | null;
    rows: {
      place: number;
      coingecko_id: string;
      symbol: string;
      name: string;
      score: number;
      status: string | null;
      change_7d_pct: number | null;
      moved: number | null;
      is_new: boolean;
    }[];
  };
  cards: {
    paper: { equity_eur: Money | null; updated_at: string | null; return_pct: number | null; open_positions: number; series: number[] } | null;
    portfolio: { value_eur: Money | null; unrealized_eur: Money | null; unrealized_pct: number | null; open_positions: number; stale: boolean; series: number[] } | null;
    btc: { price_eur: number | null; change_24h_pct: number | null; change_7d_pct: number | null; at: string | null; trend: string | null; series: number[] } | null;
  };
}

export interface Precheck {
  symbol: string;
  name: string;
  coingecko_id: string;
  price_eur: number | null;
  price_at: string | null;
  amount_eur: Money;
  allowed_eur: Money;
  stop_eur: number | null;
  target_eur: number | null;
  quantity: number | null;
  verdict: "no" | "careful" | "ok";
  title: string;
  text: string;
  points: { level: "stop" | "warn" | "unknown" | "ok"; text: string }[];
  numbers:
    | { known: false }
    | {
        known: true;
        venue_name: string;
        round_trip_cost_eur: Money;
        spread_included: boolean;
        breakeven_move_pct: number | null;
        at_stop_eur: Money | null;
        at_target_eur: Money | null;
      };
  can_journal: boolean;
  evidence: Evidence | null;
  wait: { suggest: boolean; active: WaitRow | null; study: WaitStudy };
}

export interface Fibonacci {
  direction: "up" | "down";
  high: number;
  low: number;
  high_at: number;
  low_at: number;
  levels: { ratio: number; price: number }[];
}

export interface VolumeProfile {
  bins: { from: number; to: number; share_pct: number; in_value_area: boolean }[];
  busiest: number;
  area_low: number;
  area_high: number;
  candles: number;
}

/** Funding and open positions of perpetual futures, as two exchanges publish them. */
export interface Futures {
  exchanges: { name: string; funding_8h_pct: number | null; open_usd: number | null }[];
  crowded: "buyers" | "sellers" | "even";
  retrieved_at: string;
}

export type Picture<T> = { data: T | null; retrieved_at: string | null; failed: boolean; old: boolean };

export interface Network {
  name: string;
  coin_id: string | null;
  tvl_usd: number;
  tvl_7d_pct: number | null;
  tvl_30d_pct: number | null;
  volume_30d_usd: number | null;
  volume_30d_pct: number | null;
  fees_30d_usd: number | null;
  fees_30d_pct: number | null;
  trend: "growing" | "shrinking" | "steady" | "mixed" | null;
  history: number[];
}

export interface Sector {
  key: string;
  coins: number;
  cap_eur: number;
  change_24h_pct: number | null;
  change_7d_pct: number | null;
  change_30d_pct: number | null;
  median_7d_pct: number;
  rising_7d: number;
  counted_7d: number;
  best: { id: string; symbol: string; change_30d_pct: number }[];
}

export interface EthBtc {
  ratio: number;
  above_ema200: boolean | null;
  change_7d_pct: number | null;
  change_30d_pct: number | null;
  change_90d_pct: number | null;
  low_1y: number;
  high_1y: number;
  history: number[];
}

export interface Landscape {
  refreshing: boolean;
  networks: Picture<Network[]>;
  sectors: Picture<Sector[]>;
  eth_btc: Picture<EthBtc>;
  breadth: { beat_btc: number; coins: number; btc_30d_pct: number; scanned_at: string } | null;
  sector_names: Record<string, string>;
  coins: Record<string, { symbol: string; change_7d_pct: number | null }>;
}

export interface WalletCoin {
  coingecko_id: string;
  symbol: string;
  name: string;
  quantity: string;
  price_eur: number | null;
  value_eur: string | null;
  has_page: boolean;
}

export interface WatchedWallet {
  id: number;
  network: "bitcoin" | "ethereum" | "solana";
  network_name: string;
  service: string;
  label: string;
  address: string;
  short: string;
  coins: WalletCoin[];
  unknown_tokens: number;
  unlisted: boolean;
  checked_at: string | null;
  changed_at: string | null;
  failed: boolean;
}

export interface WalletsView {
  wallets: WatchedWallet[];
  total_eur: string | null;
  partial: boolean;
  more_than_written: { symbol: string; in_wallets: string; in_portfolio: string }[];
  max: number;
}

/** The first screen: everything important, from everywhere, as it is when the page opens. */
export interface DigestItem {
  level: "urgent" | "important" | "todo" | "info";
  area: "coin" | "limits" | "money" | "wallet" | "security" | "system" | "market" | "research" | "paper" | "step" | "reminder";
  title: string;
  text: string;
  link: string;
  cta: string;
  new: boolean;
  /** Fingerprints of what it says: closing it sends these. */
  marks: string[];
  coin?: string | null;
  kind?: string | null;
  /** Many coins that say the same are one item with the coins inside it. */
  parts?: DigestItem[];
}

/** What the real coins did in 24 hours. `missing`: coins left out because something about them is not known. */
export interface DigestDay {
  since: string;
  eur: Money | null;
  pct: number | null;
  coins: { symbol: string; coingecko_id: string | null; eur: Money; change_pct: number | null; traded: boolean }[];
  missing: string[];
}

export interface DigestNews {
  id: number;
  title: string;
  url: string;
  source: string;
  published_at: string;
  symbols: string[];
  flags_el: string[];
  severity: "critical" | "warning" | null;
  about_coin: boolean;
  trust: NewsItem["trust"];
}

export interface DigestCoin {
  mark: string;
  coingecko_id: string | null;
  symbol: string;
  name: string;
  kinds: ("real" | "wallet" | "paper" | "watch")[];
  has_page: boolean;
  price_eur: number | null;
  price_at: string | null;
  price_stale: boolean;
  change_1h_pct: number | null;
  big_1h_pct: number | null;
  checked_at: string | null;
  score_now: number | null;
  change_24h_pct: number | null;
  change_7d_pct: number | null;
  change_30d_pct: number | null;
  status: string | null;
  waits_for_btc: boolean;
  status_before: string | null;
  technical_score: number | null;
  score_before: number | null;
  composite_score: number | null;
  candidate: boolean;
  support_eur: number | null;
  resistance_eur: number | null;
  invalidation_eur: number | null;
  stop_eur: number | null;
  stop_broken: boolean;
  above_ema200: boolean | null;
  rsi_14: number | null;
  funding: { crowded: "buyers" | "sellers" | "even" | null; exchanges: { name: string; funding_8h_pct: number | null }[] } | null;
  vetoes_el: string[];
  red_flags: { code: string; label: string; severity: string }[];
  news: DigestNews[];
  news_count: number;
  series: number[];
  missing: string | null;
  holding: { quantity: string; value_eur: Money | null; cost_eur: Money; unrealized_eur: Money | null; unrealized_pct: number | null; weight_pct: number | null } | null;
  level: DigestItem["level"] | null;
  reasons: string[];
  text: string;
}

export interface AccountSafety {
  role: string;
  totp: boolean;
  failed_7d: number;
  last_failed_at: string | null;
  locked_until: string | null;
  sessions: number;
  other_devices: number;
  last_login_at: string | null;
  checks: { key: string; ok: boolean; label: string; text: string; link: string }[];
  done: number;
  of: number;
}

type DigestMove = { coingecko_id: string; symbol: string; change_24h_pct: number | null };
type DigestSector = { label: string; change_7d_pct: number };

/** «Σε ποιο να μπω;» as the rule answers it today (backend/app/services/entries.py). */
export interface DigestEntry {
  kind: "ready" | "confirm" | "waiting" | "nearest" | "old";
  answer: string;
  why: string;
  state: "above" | "below" | "unknown" | null;
  need_pct: number | null;
  min_score: number;
  more: number;
  avoid: number;
  analysed: number;
  /** When the research looked, and what passes everything except Bitcoin. */
  at: string;
  behind: string[];
  coins: { coingecko_id: string; symbol: string; name: string; status: string | null; technical_score: number | null; composite_score: number | null; change_7d_pct: number | null; passes: boolean; checks: Criterion[]; warnings_el: string[] }[];
}

/** One of our criteria. `ok` null: not known, and what is not known does not pass. */
export interface Criterion {
  key: string;
  label: string;
  ok: boolean | null;
  value: string;
}

export type WaitingRow = AssetRow & { composite_score: number | null; passes: boolean; checks: Criterion[] };

/** What the owner closed with the ✕ of the digest (/api/intelligence/digest/hidden). */
export interface PutAway {
  what: "item" | "coin" | "card" | "news";
  marks: string[];
  title: string;
  text: string;
  link: string;
  at: string;
}

export interface Digest {
  generated_at: string;
  verdict: { tone: "urgent" | "important" | "calm"; text: string };
  brief: string[];
  top: DigestItem[];
  folded: DigestItem[];
  /** Closed by the owner and still true, and the cards and coins that are closed as a whole. */
  hidden: DigestItem[];
  closed: string[];
  day: DigestDay | null;
  accuracy: {
    signals: { closed: number; won: number; lost: number; open: number; avg_pct: number | null; avg_btc_pct: number | null; verdict: string; min_sample: number };
    race: { verdict: string; days: number | null; early: boolean; rows: { key: string; label: string; return_pct: number; drawdown_pct: number }[] };
  };
  coins: DigestCoin[];
  money: {
    portfolio: TodayOverview["cards"]["portfolio"];
    paper: TodayOverview["cards"]["paper"];
    has_profile: boolean;
    phase: string | null;
    real_money_allowed: boolean;
    budget_left_eur: Money | null;
    loss_left_eur: Money | null;
    checks: RiskCheck[];
    expenses: { month: string; written: boolean; complete: boolean; spent: Money | null; planned: Money | null; over_plan: Money | null };
    app_spent_eur: string;
    month: { realized_eur: Money; invested_eur: Money } | null;
    year: number;
    fees_year_eur: Money | null;
    at_stops: { known: boolean; loss_eur: Money | null; left_eur: Money | null; loss_left_eur: Money | null; over: boolean; waiting: boolean; stands: "all" | "some" | "none" };
    no_buys: { why: string[]; until: string | null } | null; // nothing new may be bought for now
    btc_fall: { btc_pct: number; portfolio_pct: number; loss_eur: number } | null;
    drawdown_pct: number | null;
    freeze_pct: number | null;
    tax: { year: number; started: boolean; state: string; counts_eur: Money; room_eur: Money; tax_eur: Money; free_eur: Money; share_pct: number; missing_papers: number; buys: number };
    plan: { active: boolean; monthly_eur: Money; next_at: string | null; done: boolean; waiting: boolean; fits_eur: Money } | null;
  };
  market: {
    old: boolean; // the last scan is more than six hours old
    at: string;
    btc_gap_pct: number | null;
    futures: Record<string, "buyers" | "sellers" | "even">;
    regime: string | null;
    breadth_pct: number | null;
    btc_trend: "above" | "below" | "unknown" | null;
    total_cap_eur: number | null;
    total_change_24h_pct: number | null;
    btc_dominance_pct: number | null;
    buyers_pct: number | null;
    coins: (DigestMove & { price_eur: number | null; price_at: string | null; stale: boolean; change_7d_pct: number | null; series: number[] })[];
    beat_btc: { beat_btc: number; coins: number } | null;
    sectors_up: DigestSector[];
    sectors_down: DigestSector[];
    eth_btc_30d_pct: number | null;
    eth_btc_above: boolean | null;
    up: DigestMove[];
    down: DigestMove[];
  } | null;
  candidates: ReportCandidate[];
  entry: DigestEntry | null;
  news: DigestNews[];
  news_at: string | null;
  scan: { id: number; at: string; compared_at: string | null; universe: number; analysed: number } | null;
  ahead: { days: number; events: AheadEvent[]; reminders: (Reminder & { when: string })[]; known: boolean; next: AheadEvent | null };
  system: { status: "ok" | "unknown" | "warning" | "critical"; problems: number; backup_at: string | null; unread: number; safety: AccountSafety };
  status_labels: Record<string, string>;
}

// ---------------- 0.29 ----------------

/** What a year of the source's own counts says about new coins in circulation. */
export interface SupplyYear {
  day: string;
  days: number;
  recount: boolean;
  change_7d_pct: number | null;
  change_30d_pct: number | null;
  change_1y_pct: number | null;
  jumps: { day: string; pct: number }[];
  every_days: number | null;
  next_day: string | null;
  next_pct: number | null;
}

export interface TruthRow {
  id: number;
  symbol: string;
  coingecko_id: string;
  at: string;
  price_eur: number;
  score: number | null;
  state: "waiting" | "open" | "closed" | "unknown";
  return_pct: number | null;
  btc_pct: number | null;
  worst_pct: number | null;
  best_pct: number | null;
  days: number | null;
  until: string | null;
  why: string | null;
}

export interface Truth {
  rows: TruthRow[];
  totals: {
    closed: number;
    won: number;
    lost: number;
    open: number;
    unknown: number;
    avg_win_pct: number | null;
    avg_loss_pct: number | null;
    avg_pct: number | null;
    best_pct: number | null;
    worst_pct: number | null;
    beat_btc: number;
    with_btc: number;
    avg_btc_pct: number | null;
  };
  verdict: string;
  published: number;
  repeats: number;
  past: { year: string; trades: number; won: number; avg_win_pct: number; avg_loss_pct: number; avg_pct: number; best_pct: number; worst_pct: number }[];
  measured_at: string | null;
  failed: boolean;
  min_sample: number;
}

type RaceLine = { return_pct: number; drawdown_pct: number };

export interface RaceMove {
  symbol: string;
  entry: string;
  exit: string | null;
  score: number;
  return_pct: number;
  reason: string | null;
}

export interface Race {
  data: {
    start: string;
    end: string;
    days: number;
    points: { day: string; slow: number; rule: number; open: number; btc: number }[];
    slow: RaceLine & { trades: number; held: Record<string, number>; invested_pct: number };
    rule: RaceLine & { trades: number; open: number; btc_above: boolean | null; coins: number };
    /** The same rule without waiting for Bitcoin. */
    open: RaceLine & { trades: number; open: number; coins: number };
    btc: RaceLine;
    rule_trades: RaceMove[];
    open_trades: RaceMove[];
    missing: string[];
    stopped?: string[];
  } | null;
  verdict: string;
  study: { period: string; slow: RaceLine; rule: RaceLine; open: RaceLine | null; btc: RaceLine }[];
  recheck: { period: string; coins: number; rule: RaceLine; open: RaceLine };
  refreshing: boolean;
  start: string;
  retrieved_at: string | null;
  failed: boolean;
  early_days: number;
  old: boolean;
}

/** What protects the bought coins (/api/portfolio/guard). */
export interface GuardCoin {
  symbol: string;
  coingecko_id: string | null;
  state: "ok" | "near" | "broken" | "stale" | "stable" | "unknown";
  price_eur: number | null;
  price_stale: boolean;
  value_eur: string | null;
  unrealized_pct: number | null;
  stop_eur: number | null;
  first_eur: number | null;
  start: "research" | "atr" | "again" | null;
  since: string | null;
  leg: string | null; // when this stop began, if an earlier one broke
  raised_at: string | null;
  broken_at: string | null;
  room_pct: number | null;
  result_at_stop_pct: number | null;
  locked: boolean;
  beta: number | null;
  path: { day: string; close: number; stop: number }[];
}

export interface Guard {
  coins: GuardCoin[];
  at_stops: { known: boolean; loss_eur: string | null; left_eur: string | null; loss_left_eur: string | null; over: boolean };
  falls: { btc_pct: number; portfolio_pct: number; loss_eur: number }[];
  drawdown_pct: number | null;
  freeze_pct: number | null;
  freezes_at_btc_pct: number | null;
  losses_in_a_row: number;
  pause_until: string | null;
  checked_at: string | null;
  waiting: boolean; // just opened or just bought: not looked at yet
}

// ---------------- 0.32 ----------------

export interface AheadEvent {
  kind: "fed" | "cpi" | "ecb" | "options";
  at: string;
  title: string;
  text: string;
  when: string;
  where: string;
  source: string;
  link: string;
}

export type Repeat = "none" | "day" | "week" | "month";

export interface Reminder {
  id: number;
  due_at: string;
  text: string;
  /** Its words may travel with a message outside the app. */
  outside: boolean;
  repeat: Repeat;
  repeat_el: string;
  told_at: string | null;
  waiting: boolean;
}

export interface Wish {
  due_at: string | null;
  text: string;
  repeat: Repeat;
  past: boolean;
  saved: boolean;
}

export interface Sellable {
  symbol: string;
  quantity: string;
  value_eur: Money | null;
  price_eur: number | null;
  price_at: string | null;
  price_stale: boolean;
}

export interface Presell {
  symbol: string;
  price_eur: number;
  price_at: string | null;
  price_stale: boolean;
  everything: boolean;
  share_pct: number;
  quantity: string;
  gross_eur: Money;
  costs_eur: Money | null;
  net_eur: Money | null;
  cost_eur: Money;
  result_eur: Money | null;
  result_pct: number | null;
  left: { quantity: string; value_eur: Money; cost_eur: Money };
  month_eur: Money | null;
  month_after_eur: Money | null;
  venue_name: string | null;
  tax: SaleTax | null;
  points: { level: "warn" | "info" | "unknown"; text: string }[];
}

/** What one sale does to the tax of its year; before 2027 only that the rule has not started. */
export type SaleTax =
  | { started: false; start_year: number }
  | {
      started: true;
      start_year: number;
      year: number;
      gain_eur: Money;
      before_eur: Money;
      after_eur: Money;
      free_eur: Money;
      tax_before_eur: Money;
      tax_after_eur: Money;
      extra_eur: Money;
      crosses: boolean;
      room_eur: Money;
      most_quantity: string | null;
      most_pct: number | null;
    };

export interface TaxYear {
  year: number;
  years: number[];
  started: boolean;
  in_progress: boolean;
  sales: { id: number; at: string; symbol: string; quantity: string; received_eur: Money; cost_eur: Money; gain_eur: Money | null; swap: boolean }[];
  gain_eur: Money;
  counts_eur: Money;
  state: "under" | "near" | "over";
  room_eur: Money;
  tax_eur: Money;
  used_losses_eur: Money;
  older_losses_eur: Money;
  carry_eur: Money;
  share_pct: number;
  without_papers: { gain_eur: Money; tax_eur: Money; differs: boolean };
  buys: number;
  missing_papers: number;
  rule: { rate_pct: number; free_eur: Money; worse_until_eur: Money; carry_years: number; start_year: number; amnesty: string; law: string; swaps_taxed: boolean };
}

export interface Papers {
  documents: { id: number; name: string; kind: string; size: number; created_at: string; tx_ids: number[] }[];
  buys: { id: number; at: string; symbol: string; quantity: string; cost_eur: Money; venue: string | null; covered: boolean }[];
  used_bytes: number;
  all_bytes: number;
  file_bytes: number;
}

export interface WaitRow {
  id: number;
  coingecko_id: string;
  symbol: string;
  started_at: string;
  until: string;
  status: "waiting" | "measuring" | "done" | "unknown" | "stopped";
  amount_eur: Money | null;
  price_eur: number | null;
  change_pct: number | null;
  side: "cheaper" | "dearer" | "same" | null;
}

export interface WaitStudy {
  events: number;
  coins: number;
  cheaper_pct: number;
  low_pct: number;
  high_pct: number;
  median_pct: number;
  mean_pct: number;
  worst_missed_pct: number;
}

export interface Waits {
  items: WaitRow[];
  measured: number;
  cheaper: number;
  dearer: number;
  stopped: number;
  mean_pct: number | null;
  study: WaitStudy;
}

interface PlanPast {
  median_pct: number;
  worst_pct: number;
  loss_share_pct: number;
}

export interface MonthlyPlan {
  study: { starts: number; beats_pct: number; when_bad_pct: number; once: PlanPast; monthly: PlanPast };
  cap_eur: Money | null;
  real_money: boolean;
  last_day: number;
  plan: {
    monthly_eur: Money;
    btc_pct: number;
    day: number;
    active: boolean;
    next_at: string | null;
    now: {
      month: string;
      stopped: string[];
      done: boolean;
      fits_eur: Money;
      parts: { symbol: string; coingecko_id: string; planned_eur: Money; bought_eur: Money; done: boolean; fits_eur: Money; why: string[]; price_eur: number | null; price_at: string | null; quantity: number | null; small: boolean }[];
    };
    history: { month: string; bought_eur: Money }[];
  } | null;
}

export interface RevolutLink {
  linked: boolean;
  public_key: string | null;
  auto: boolean;
  last_ok_at: string | null;
  error: string | null;
  waiting: number;
  attention: number; // cannot go in as they are
}

export type RevolutRead = ImportPreview & RevolutLink & { differences: { symbol: string; there: string; here: string }[] };

/** The course of the real portfolio (backend/app/services/portfolio_path.py). */
export type CourseStretch = {
  key: string;
  since: string;
  from_start: boolean;
  days: number;
  eur: string | null;
  pct: number | null;
  new_money_eur: string;
  coins: { symbol: string; coingecko_id: string | null; eur: string; value_eur: string }[];
  missing: string[];
};
export type PortfolioCourse = {
  since: string;
  days: number;
  known: boolean;
  points: { day: string; have: number | null; put_in: number; gain: number | null }[];
  from_sales_eur: string;
  no_history: string[];
  gaps: number;
  stretches: CourseStretch[];
};

/** What changed since the owner last opened the digest (backend/app/services/since_visit.py). */
export type SinceVisit = {
  since: string;
  hours: number;
  scans: number;
  mine: { eur: string; pct: number | null; missing: string[]; coins: { symbol: string; coingecko_id: string | null; eur: string; change_pct: number | null; traded: boolean }[] } | null;
  btc_pct: number | null;
  told: number;
  serious: number;
  messages: { id: number; title: string; severity: string; link: string | null; at: string; ids: number[] }[];
};

/** Bitcoin against its EMA200, and how long earlier waits lasted (backend/app/services/btc_gate.py). */
export type BtcGate = {
  state: "above" | "below";
  day: string;
  close: number;
  ema_200: number;
  gap_pct: number;
  need_pct: number | null;
  since: string;
  days: number;
  points: { day: string; close: number; ema: number }[];
  before: { from: string; all: number; long_days: number; long: number; median: number | null; longest: number | null; as_long: number | null };
};

/** The link with the GoldSeeker that runs by itself inside the phone. */
export interface PhoneLink {
  on: boolean;
  repo: string;
  page: string;
  page_qr: string;
  sent_at: string | null;
  size: number | null;
  error: string | null;
  refused: boolean; // the key of GitHub is not valid any more
  devices: { id: string; name: string; seen_at: string | null; has: string | null; version: string | null }[];
  waiting: PhoneWaiting[];
  ask: number;
  results: { n: number; at: string; done_at: string; ok: boolean; why: string | null; lines: string[] }[];
}

/** What a phone wrote and waits for the owner's yes. */
export interface PhoneWaiting {
  device: string;
  name: string;
  upto: number;
  seal: string; // of what is shown: the yes counts for exactly this
  entries: {
    n: number;
    at: string;
    lines: string[];
    unknown: boolean;
    here: string[]; // trades of it that are on the computer already
    maybe: string[]; // trades here that look like one of it: the owner says
  }[];
  small: string[]; // nobody is asked about these one by one
}

export interface PhoneAnswer extends PhoneLink {
  added: number;
  left_out: { lines: string[]; why: string }[];
  notes: string[]; // about what went in
  stopped: boolean; // the rest still waits
}
