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
