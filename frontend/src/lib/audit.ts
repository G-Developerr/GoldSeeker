const LABEL: Record<string, string> = {
  "agent.claude_key_deleted": "Διαγράφηκε το κλειδί του Claude",
  "agent.claude_key_saved": "Αποθηκεύτηκε κλειδί του Claude",
  "agent.history_cleared": "Σβήστηκε η συνομιλία",
  "auth.locked": "Κλείδωμα μετά από λάθος κωδικούς",
  "auth.login": "Σύνδεση",
  "auth.login_failed": "Αποτυχημένη σύνδεση",
  "auth.login_locked": "Σύνδεση ενώ ήταν κλειδωμένο",
  "auth.logout": "Αποσύνδεση",
  "auth.password_changed": "Άλλαξε ο κωδικός",
  "auth.setup_owner": "Δημιουργήθηκε ο λογαριασμός",
  "auth.totp_disabled": "Απενεργοποιήθηκε το 2FA",
  "auth.totp_enabled": "Ενεργοποιήθηκε το 2FA",
  "backtest.started": "Ξεκίνησε backtest",
  "backup.config": "Άλλαξαν οι ρυθμίσεις backup",
  "backup.created": "Έγινε backup",
  "backup.downloaded": "Κατέβηκε backup",
  "remote.on": "Άνοιξε η πρόσβαση για κινητό και τάμπλετ",
  "remote.off": "Έκλεισε η πρόσβαση για κινητό και τάμπλετ",
  "auth.session_revoked": "Αποσυνδέθηκε μία συσκευή",
  "backup.restore_started": "Ξεκίνησε επαναφορά",
  "backup.restored": "Έγινε επαναφορά",
  "daily_report.built": "Φτιάχτηκε η ημερήσια σύνοψη",
  "desktop.quit": "Έκλεισε η εφαρμογή",
  "desktop.settings_changed": "Άλλαξαν οι ρυθμίσεις παρασκηνίου",
  "fund.approved": "Έγκριση από το Ταμείο Ευκαιριών",
  "fund.revoked": "Ανάκληση έγκρισης Ταμείου",
  "improvement.key_deleted": "Αφαιρέθηκε η σύνδεση με το GitHub",
  "improvement.key_saved": "Συνδέθηκε το GitHub για τα αιτήματα",
  "improvement.sent": "Στάλθηκε αίτημα βελτίωσης",
  "journal.created": "Νέα σκέψη στο ημερολόγιο",
  "journal.deleted": "Διαγράφηκε σκέψη",
  "notifications.channel_deleted": "Αφαιρέθηκε κανάλι ειδοποιήσεων",
  "notifications.device_added": "Άνοιξαν οι ειδοποιήσεις σε κινητό ή τάμπλετ",
  "notifications.device_removed": "Έκλεισαν οι ειδοποιήσεις σε μια συσκευή",
  "notifications.channel_saved": "Αποθηκεύτηκε κανάλι ειδοποιήσεων",
  "notifications.settings_changed": "Άλλαξαν οι ειδοποιήσεις",
  "notifications.test_sent": "Στάλθηκε δοκιμαστικό μήνυμα",
  "paper.account_opened": "Άνοιξε εικονικός λογαριασμός",
  "paper.benchmark_set": "Άλλαξε το σχέδιο σύγκρισης",
  "paper.buy": "Εικονική αγορά",
  "paper.levels_set": "Άλλαξαν stop και στόχος",
  "paper.sell": "Εικονική πώληση",
  "portfolio.imported": "Εισαγωγή κινήσεων από αρχείο",
  "portfolio.transaction_added": "Καταχώριση κίνησης",
  "portfolio.transaction_deleted": "Διαγραφή κίνησης",
  "privacy.export": "Λήψη όλων των δεδομένων",
  "privacy.financial_data_deleted": "Διαγράφηκαν τα οικονομικά στοιχεία",
  "profile.approved": "Εγκρίθηκε το οικονομικό προφίλ",
  "profile.draft_saved": "Αποθηκεύτηκε πρόχειρο προφίλ",
  "profile.rejected": "Απορρίφθηκε το πρόχειρο προφίλ",
  "scoring.weights_changed": "Άλλαξαν τα βάρη της βαθμολογίας",
  "security.recovery_key_shown": "Εμφανίστηκε το κλειδί ανάκτησης",
  "spend.approved": "Εγκρίθηκε δαπάνη",
  "spend.rejected": "Απορρίφθηκε δαπάνη",
  "spend.budget_revoked": "Ανακλήθηκε όριο δαπάνης",
  "spend.budget_set": "Εγκρίθηκε όριο δαπάνης",
  "spend.overrun": "Υπέρβαση ορίου δαπάνης",
  "spend.requested": "Αίτημα δαπάνης",
  "venue.activated": "Άλλαξε η ενεργή πλατφόρμα",
  "venue.created": "Νέα πλατφόρμα",
  "venue.disabled": "Απενεργοποιήθηκε πλατφόρμα",
  "venue.enabled": "Ενεργοποιήθηκε πλατφόρμα",
  "venue.listings_set": "Άλλαξε η λίστα νομισμάτων πλατφόρμας",
  "venue.listings_synced": "Ενημερώθηκε η λίστα νομισμάτων",
  "venue.mode_changed": "Άλλαξε η λειτουργία πλατφορμών",
  "venue.updated": "Άλλαξαν οι χρεώσεις πλατφόρμας",
  "watchlist.added": "Προσθήκη στην Παρακολούθηση",
  "watchlist.removed": "Αφαίρεση από την Παρακολούθηση",
};

/** What happened, in Greek; an action without a translation keeps its name. */
export const auditLabel = (action: string) => LABEL[action] ?? action;

const KEY: Record<string, string> = { version: "έκδοση", ip: "από", percent: "%", count: "πλήθος", name: "όνομα", provider: "πάροχος", venue: "πλατφόρμα", channel: "κανάλι", file: "αρχείο" };
const VALUE: Record<string, string> = { buy: "αγορά", sell: "πώληση" };

/** The simple details of an entry; yes/no switches and nested ones stay out of the list. */
export function auditDetail(detail: Record<string, unknown>): string {
  return Object.entries(detail)
    .filter(([, v]) => typeof v === "string" || typeof v === "number")
    .map(([k, v]) => (k === "symbol" || k === "kind" ? (VALUE[String(v)] ?? String(v)) : `${KEY[k] ?? k}: ${v}`))
    .join(" · ");
}
