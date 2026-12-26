import { number, shortDay } from "./format";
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

export const HORIZON_LABEL: Record<string, string> = { weeks: "Εβδομάδες", months: "Μήνες", years: "Χρόνια" };

const FREE_TEXT = new Set(["label", "occupation", "employment_status"]);

/** A profile value as the owner reads it: "housing" → "Στέγη", true → "Ναι", "1234.50" → "1.234,5". */
export function fieldValue(path: string, value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (Array.isArray(value) && value.length === 0) return "κανένα";
  if (typeof value === "boolean") return value ? "Ναι" : "Όχι";
  const v = String(value);
  const key = path.split(".").pop() ?? path;
  if (FREE_TEXT.has(key)) return v;
  if (key === "category") return CATEGORY_LABEL[v] ?? v;
  if (key === "kind") return INCOME_KIND_LABEL[v] ?? v;
  if (key === "horizon") return HORIZON_LABEL[v] ?? v;
  if (key === "protection_profile") return PROTECTION_LABEL[v as ProtectionKey]?.label ?? v;
  if (/^\d{4}-\d{2}-\d{2}/.test(v)) return shortDay(v);
  return /^-?\d+(\.\d+)?$/.test(v) ? number(v) : v;
}

// ---------------- Phase 2 ----------------

type Tone = "default" | "gold" | "gain" | "loss" | "warn";

export const ASSET_STATUS: Record<string, { label: string; tone: Tone; text: string }> = {
  "WAIT FOR CONFIRMATION": {
    label: "Αναμονή επιβεβαίωσης",
    tone: "gold",
    text: "Καλή τεχνική εικόνα, αλλά ακόμη χωρίς αρκετά στοιχεία από θεμελιώδη, ειδήσεις ή ρίσκο για αναβάθμιση.",
  },
  "POTENTIAL OPPORTUNITY": {
    label: "Πιθανή ευκαιρία",
    tone: "gain",
    text: "Περνά το σκορ πολλών παραγόντων χωρίς λόγο αποκλεισμού. Είναι αποτέλεσμα έρευνας, όχι εντολή αγοράς.",
  },
  "STRONG RESEARCH CANDIDATE": {
    label: "Ισχυρός υποψήφιος",
    tone: "gain",
    text: "Όλοι οι παράγοντες γνωστοί και ισχυροί, χωρίς λόγο αποκλεισμού. Ακόμα και τότε: έρευνα, όχι εντολή αγοράς.",
  },
  "HOLD / MONITOR": { label: "Παρακολούθηση", tone: "default", text: "Ούτε αγορά ούτε αποφυγή: δεν υπάρχει καθαρή ευκαιρία τώρα." },
  AVOID: { label: "Αποφυγή", tone: "loss", text: "Πτωτική τάση ή αδύναμη εικόνα." },
  "HIGH RISK": { label: "Υψηλό ρίσκο", tone: "warn", text: "Απότομη άνοδος, υπερβολική απόσταση από τον μέσο όρο, ακραία μεταβλητότητα ή μεγάλο spread." },
  "INSUFFICIENT DATA": { label: "Ανεπαρκή δεδομένα", tone: "default", text: "Λιγότερες από 120 ημέρες ιστορικού: δεν βαθμολογείται." },
};

/** The picture is good and only Bitcoin's trend holds the coin back: say what it waits for. */
export const WAITS_FOR_BTC: (typeof ASSET_STATUS)[string] = {
  label: "Περιμένει το Bitcoin",
  tone: "gold",
  text: "Καλή τεχνική εικόνα, αλλά το Bitcoin είναι σε πτώση και ο κανόνας δεν μπαίνει σε τίποτα. Όταν γυρίσει, ακολουθεί ο πλήρης έλεγχος: θεμελιώδη, ειδήσεις, ρίσκο.",
};

export const REGIME_LABEL: Record<string, { label: string; tone: Tone }> = {
  risk_on: { label: "Θετικό κλίμα (risk-on)", tone: "gain" },
  neutral: { label: "Ουδέτερο κλίμα", tone: "default" },
  risk_off: { label: "Αρνητικό κλίμα (risk-off)", tone: "loss" },
  unknown: { label: "Άγνωστο κλίμα", tone: "warn" },
};

export const CYCLE_STATUS: Record<string, { label: string; tone: Tone }> = {
  running: { label: "Τρέχει", tone: "gold" },
  completed: { label: "Ολοκληρώθηκε", tone: "gain" },
  partial: { label: "Μερικά δεδομένα", tone: "warn" },
  failed: { label: "Απέτυχε", tone: "loss" },
};

export const COMPONENT_LABEL: Record<string, { label: string; max: number }> = {
  trend: { label: "Τάση", max: 30 },
  momentum: { label: "Ορμή", max: 25 },
  structure: { label: "Δομή", max: 20 },
  risk: { label: "Ρίσκο", max: 25 },
};

export const VERDICT_TONE: Record<string, "gain" | "loss" | "warn" | "default"> = {
  pass: "gain",
  veto: "loss",
  blocked: "warn",
  wait: "default",
};

export const RISK_STATE: Record<string, { label: string; tone: "gain" | "warn" | "loss" | "default" }> = {
  ok: { label: "Εντάξει", tone: "gain" },
  warn: { label: "Κοντά στο όριο", tone: "warn" },
  blocked: { label: "Στο όριο", tone: "loss" },
  unknown: { label: "Άγνωστο", tone: "default" },
};

const VENUE_NAME: Record<string, string> = { revolut_x: "Revolut X", revolut_app: "Revolut", crypto_com: "Crypto.com Exchange", crypto_com_app: "Crypto.com App", kraken: "Kraken", binance: "Binance", coinbase: "Coinbase" };
const venues = (w: string) => w.split(":")[1].split(",").map((k) => VENUE_NAME[k.trim()] ?? k.trim().replaceAll("_", " ")).join(", ");

export function warningLabel(w: string): string {
  if (w.startsWith("venue_listing_unknown:")) {
    return `Δεν ξέρουμε ποια νομίσματα έχει η πλατφόρμα σου (${venues(w)}). Συμπλήρωσε τη λίστα στις Πλατφόρμες Αγοράς.`;
  }
  if (w.startsWith("own_coins_unavailable")) return "Δεν ήρθαν τιμές για δικά σου νομίσματα που είναι έξω από τα 250 μεγαλύτερα. Θα ξαναδοκιμάσει στην επόμενη σάρωση.";
  if (w.startsWith("global_market_unavailable")) return "Δεν ήρθαν τα συνολικά στοιχεία αγοράς (κεφαλαιοποίηση, κυριαρχία BTC).";
  if (w.startsWith("listing_sync_failed:")) {
    return `Δεν ανανεώθηκε η λίστα νομισμάτων της πλατφόρμας (${venues(w)}). Χρησιμοποιήθηκε η προηγούμενη, αν υπάρχει.`;
  }
  if (w.startsWith("fx_reference_unavailable")) {
    return "Δεν βρέθηκε αξιόπιστη ισοτιμία USDT→€: τα επίπεδα τιμών δεν μετατράπηκαν και κανένα νόμισμα δεν προτάθηκε.";
  }
  if (w.startsWith("binance_pairs_unavailable")) return "Δεν ήρθε το ιστορικό τιμών από τη Binance: δεν έγινε τεχνική ανάλυση.";
  return w;
}
