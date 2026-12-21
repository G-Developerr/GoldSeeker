import type { ProtectionKey } from "./types";

export const PHASE_LABEL: Record<string, { label: string; tone: "loss" | "warn" | "gain" }> = {
  deficit: { label: "Έλλειμμα · καμία επένδυση", tone: "loss" },
  build_reserve: { label: "Χτίσιμο αποθεματικού · μόνο paper trading", tone: "warn" },
  invest: { label: "Επενδύσεις επιτρέπονται εντός ορίων", tone: "gain" },
};

export const CAP_REASON: Record<string, string> = {
  no_surplus: "Δεν υπάρχει περίσσευμα",
  emergency_reserve_incomplete: "Πρώτα συμπληρώνεται το αποθεματικό",
  protection_profile: "Όριο προφίλ προστασίας",
  owner_desired_amount: "Το ποσό που όρισες εσύ",
  max_crypto_exposure: "Μέγιστη έκθεση σε κρυπτό",
};

export const PROTECTION_LABEL: Record<ProtectionKey, { label: string; text: string }> = {
  very_conservative: {
    label: "Πολύ συντηρητικό",
    text: "Έως 20% του περισσεύματος, ζημιά έως 2% του περισσεύματος τον μήνα, έως 3 θέσεις.",
  },
  conservative: {
    label: "Συντηρητικό",
    text: "Έως 30% του περισσεύματος, ζημιά έως 3% του περισσεύματος τον μήνα, έως 5 θέσεις.",
  },
  balanced: {
    label: "Ισορροπημένο",
    text: "Έως 40% του περισσεύματος, ζημιά έως 5% του περισσεύματος τον μήνα, έως 7 θέσεις.",
  },
};

export const CATEGORY_LABEL: Record<string, string> = {
  housing: "Στέγη",
  utilities: "Λογαριασμοί",
  food: "Φαγητό",
  transport: "Μετακίνηση",
  subscriptions: "Συνδρομές",
  family: "Οικογένεια",
  health: "Υγεία",
  other: "Άλλο",
};

export const INCOME_KIND_LABEL: Record<string, string> = {
  salary: "Μισθός",
  freelance: "Freelance",
  bonus: "Bonus",
  other: "Άλλο",
};

export const MICA_LABEL: Record<string, { label: string; tone: "default" | "gain" | "loss" }> = {
  unverified: { label: "MiCA: μη επαληθευμένο", tone: "default" },
  owner_verified: { label: "MiCA: επαληθεύτηκε από σένα", tone: "gain" },
  not_authorised: { label: "MiCA: χωρίς άδεια", tone: "loss" },
};

export const PROVIDER_CATEGORY: Record<string, string> = {
  market: "Αγορά",
  onchain: "On-chain",
  fundamentals: "Θεμελιώδη",
  derivatives: "Παράγωγα",
  news: "Ειδήσεις",
  ai: "AI",
};

const FIELD_LABEL: Record<string, string> = {
  currency: "Νόμισμα",
  employment_status: "Επαγγελματική κατάσταση",
  occupation: "Επάγγελμα",
  income: "Εισόδημα",
  expenses: "Έξοδο",
  liabilities: "Οφειλή",
  available_cash: "Διαθέσιμα μετρητά",
  emergency_savings: "Αποθεματικό έκτακτης ανάγκης",
  existing_investments: "Άλλες επενδύσεις",
  crypto_holdings_value: "Αξία κρυπτό",
  objectives: "Στόχοι",
  label: "περιγραφή",
  kind: "είδος",
  category: "κατηγορία",
  monthly_amount: "ποσό/μήνα",
  essential: "βασικό",
  balance: "υπόλοιπο",
  monthly_payment: "δόση/μήνα",
  desired_monthly_investment: "επένδυση/μήνα",
  max_crypto_exposure_pct: "μέγ. έκθεση %",
  profit_target_eur: "στόχος κέρδους",
  profit_target_date: "ημερομηνία στόχου",
  horizon: "ορίζοντας",
  protection_profile: "προφίλ προστασίας",
  max_acceptable_monthly_loss_eur: "μέγ. ζημιά/μήνα",
  emergency_reserve_months: "μήνες αποθεματικού",
  liquidity_needs_eur: "επιπλέον ρευστότητα",
};

/** "expenses[0].monthly_amount" -> "Έξοδο #1 · ποσό/μήνα" */
export function fieldLabel(path: string): string {
  return path
    .split(".")
    .map((part) => {
      const m = part.match(/^(\w+)\[(\d+)\]$/);
      if (m) return `${FIELD_LABEL[m[1]] ?? m[1]} #${Number(m[2]) + 1}`;
      return FIELD_LABEL[part] ?? part;
    })
    .join(" · ");
}
