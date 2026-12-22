// Turn the API's validation errors (field path + English message) into one clear
// Greek sentence that names the box to fix, e.g. "Οφειλές, γραμμή 1, Υπόλοιπο: γράψε μόνο αριθμό".

const SECTION: Record<string, string> = {
  income: "Εισόδημα",
  expenses: "Έξοδα",
  liabilities: "Οφειλές",
  objectives: "Στόχοι",
};

const FIELD: Record<string, string> = {
  label: "Περιγραφή",
  kind: "Είδος",
  category: "Κατηγορία",
  monthly_amount: "Ποσό / μήνα",
  balance: "Υπόλοιπο",
  monthly_payment: "Δόση / μήνα",
  available_cash: "Άλλα διαθέσιμα μετρητά",
  emergency_savings: "Αποθεματικό έκτακτης ανάγκης",
  existing_investments: "Άλλες επενδύσεις",
  crypto_holdings_value: "Αξία κρυπτό που έχεις",
  desired_monthly_investment: "Πόσα θέλεις να επενδύεις / μήνα",
  max_crypto_exposure_pct: "Μέγιστη έκθεση σε κρυπτό (%)",
  profit_target_eur: "Στόχος κέρδους",
  profit_target_date: "Μέχρι (ημερομηνία)",
  horizon: "Ορίζοντας",
  protection_profile: "Προφίλ προστασίας",
  max_acceptable_monthly_loss_eur: "Μέγιστη ζημιά που αντέχεις / μήνα",
  emergency_reserve_months: "Μήνες αποθεματικού",
  liquidity_needs_eur: "Επιπλέον ρευστότητα",
  occupation: "Επάγγελμα",
  employment_status: "Εργασιακή κατάσταση",
  maker_fee_pct: "Maker χρέωση",
  taker_fee_pct: "Taker χρέωση",
  flat_fee_pct: "Χρέωση ανά συναλλαγή",
  min_fee_eur: "Ελάχιστη χρέωση",
  spread_estimate_pct: "Spread",
  monthly_cap_eur: "Μηνιαίο όριο",
  username: "Όνομα χρήστη",
  password: "Κωδικός",
  current_password: "Τρέχων κωδικός",
  new_password: "Νέος κωδικός",
  totp_code: "Κωδικός 2FA",
  code: "Κωδικός 2FA",
  confirm: "Επιβεβαίωση",
  symbol: "Σύμβολο",
  symbols: "Νομίσματα",
  coingecko_id: "Νόμισμα",
  venue_key: "Πλατφόρμα",
  provider_key: "Υπηρεσία",
  quantity: "Ποσότητα",
  price_eur: "Τιμή ανά μονάδα",
  fee_eur: "Χρέωση",
  executed_at: "Ημερομηνία και ώρα",
  note: "Σημείωση",
  notes: "Σημειώσεις",
  amount: "Ποσό",
  amounts: "Ποσά",
  amount_eur: "Ποσό",
  start_eur: "Αρχικό ποσό",
  stop_eur: "Stop",
  target_eur: "Στόχος",
  percent: "Ποσοστό",
  alert_below_eur: "Ειδοποίηση κάτω από",
  alert_above_eur: "Ειδοποίηση πάνω από",
  history_days: "Ιστορικό (ημέρες)",
  train_days: "Εκπαίδευση (ημέρες)",
  test_days: "Δοκιμή (ημέρες)",
  fee_pct: "Χρέωση ανά κίνηση",
  slippage_pct: "Slippage",
  bot_token: "Token του bot",
  chat_id: "Chat id",
  host: "Διακομιστής",
  port: "Θύρα",
  security: "Ασφάλεια",
  from_addr: "Αποστολή από",
  to_addr: "Αποστολή προς",
  daily_report_hour: "Ώρα ημερήσιας σύνοψης",
  reasons: "Λόγοι",
  confidence: "Σιγουριά",
  horizon_days: "Να κριθεί σε",
  against: "Τι θα έδειχνε λάθος",
  lesson: "Τι έμαθες",
  weekly_review_hour: "Ώρα εβδομαδιαίας ανασκόπησης",
  monthly_eur: "Κάθε μήνα",
  btc_pct: "Μερίδιο BTC",
  start: "Από",
  end: "Έως",
  schedule: "Αυτόματο backup",
  keep: "Κράτα τα τελευταία",
  dir: "Φάκελος",
  name: "Όνομα",
  message: "Μήνυμα",
  api_key: "Κλειδί API",
  key: "Κλειδί",
};

type ValidationItem = { loc?: unknown[]; msg?: string; type?: string; ctx?: Record<string, unknown> };

function where(loc: unknown[]): string {
  const parts: string[] = [];
  for (const p of loc.slice(1)) {
    if (typeof p === "number") parts.push(`γραμμή ${p + 1}`);
    else if (typeof p === "string") parts.push(SECTION[p] ?? FIELD[p] ?? p);
  }
  return parts.join(", ");
}

function what(item: ValidationItem): string {
  const t = item.type ?? "";
  const ctx = item.ctx ?? {};
  if (t === "decimal_max_places") return `έως ${ctx.decimal_places} δεκαδικά ψηφία`;
  if (t === "decimal_max_digits" || t === "decimal_whole_digits") return "πάρα πολλά ψηφία";
  if (t.startsWith("date") || t.startsWith("time")) return "μη έγκυρη ημερομηνία ή ώρα";
  if (t.includes("decimal") || t.includes("float") || t.includes("int_") || t === "int_parsing")
    return "γράψε μόνο αριθμό, π.χ. 70 ή 70,50 (χωρίς «ευρώ» ή λέξεις)";
  if (t === "missing") return "είναι υποχρεωτικό";
  if (t === "string_too_short")
    return Number(ctx.min_length) > 1 ? `πολύ μικρό (τουλάχιστον ${ctx.min_length} χαρακτήρες)` : "δεν μπορεί να είναι κενό";
  if (t === "string_too_long") return `πολύ μεγάλο κείμενο (έως ${ctx.max_length ?? ""} χαρακτήρες)`;
  if (t === "greater_than_equal") return `πρέπει να είναι τουλάχιστον ${ctx.ge}`;
  if (t === "greater_than") return `πρέπει να είναι μεγαλύτερο από ${ctx.gt}`;
  if (t === "less_than_equal") return `πρέπει να είναι έως ${ctx.le}`;
  if (t === "string_pattern_mismatch") return "μη έγκυρη μορφή";
  if (t === "literal_error" || t === "enum") return "μη έγκυρη επιλογή";
  if (t === "too_long") return "πάρα πολλές γραμμές";
  if (t === "value_error" && item.msg) return item.msg.replace(/^Value error, /, "");
  return item.msg ?? "μη έγκυρη τιμή";
}

/** One Greek line per problem (first three), or null if this is not a validation error. */
export function validationMessage(detail: unknown): string | null {
  if (!Array.isArray(detail) || detail.length === 0) return null;
  const lines = (detail as ValidationItem[]).slice(0, 3).map((d) => {
    const w = Array.isArray(d.loc) ? where(d.loc) : "";
    return w ? `${w}: ${what(d)}` : what(d);
  });
  if (detail.length > 3) lines.push(`…και ${detail.length - 3} ακόμη.`);
  return lines.join("\n");
}
